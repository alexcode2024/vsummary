from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event, Lock
from typing import Callable

import pytest

from backend.video_summary.infrastructure.storage import filesystem_video_workspace as workspace_module
from backend.video_summary.infrastructure.storage.filesystem_video_workspace import FileSystemVideoWorkspace


class BlockingPreviewGenerator:
    def __init__(self) -> None:
        self.started = Event()
        self.release = Event()

    def generate(self, source_path: Path, output_path: Path) -> Path:
        self.started.set()
        if not self.release.wait(timeout=5):
            raise TimeoutError("未释放预览生成调用")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"preview")
        return output_path


class CriticalSectionWorkspace(FileSystemVideoWorkspace):
    def __init__(self, root_dir: Path, generator: BlockingPreviewGenerator) -> None:
        super().__init__(root_dir, browser_preview_generator=generator)
        self.observe_imports = False
        self.second_critical_entry = Event()
        self._critical_guard = Lock()
        self._critical_entries = 0
        self._observed_series_id = ""

    def _series_exists(self, series_id: str) -> bool:
        if self.observe_imports and series_id.casefold() == self._observed_series_id.casefold():
            return True
        return super()._series_exists(series_id)

    def _copy_video_streams(self, *, series_dir: Path, files: list[tuple[str, object]]) -> list[Path]:
        if self.observe_imports:
            with self._critical_guard:
                self._critical_entries += 1
                entry_number = self._critical_entries
            if entry_number == 2:
                self.second_critical_entry.set()
                raise ValueError("第二个事务进入导入关键区")
        return super()._copy_video_streams(series_dir=series_dir, files=files)


class PreflightBarrierWorkspace(FileSystemVideoWorkspace):
    def __init__(self, root_dir: Path, barrier: Barrier) -> None:
        super().__init__(root_dir)
        self._preflight_barrier = barrier
        self._preflight_guard = Lock()
        self._preflight_waited = False

    def _validate_browser_preview_conflicts(self, series_id: str, media_paths: list[Path]) -> None:
        super()._validate_browser_preview_conflicts(series_id, media_paths)
        with self._preflight_guard:
            should_wait = not self._preflight_waited
            self._preflight_waited = True
        if should_wait:
            self._preflight_barrier.wait(timeout=5)


def _capture_result(operation: Callable[[], object]) -> object:
    try:
        return operation()
    except Exception as error:
        return error


def test_import_lock_key_casefolds_series_id() -> None:
    assert workspace_module._import_lock_key("Course") == workspace_module._import_lock_key("course")


@pytest.mark.parametrize("second_series_id", ["Existing Course", "existing course"])
def test_import_lock_serializes_same_and_case_variant_keys(tmp_path: Path, second_series_id: str) -> None:
    generator = BlockingPreviewGenerator()
    workspace = CriticalSectionWorkspace(tmp_path, generator)
    series = workspace.import_local_series(
        title="Existing Course",
        files=[("existing.mp4", io.BytesIO(b"existing"))],
    )
    workspace.observe_imports = True
    workspace._observed_series_id = series.id
    second_submitted = Event()

    def append(target_series_id: str) -> object:
        return workspace.import_local_series_videos(
            series_id=target_series_id,
            files=[("lesson.ts", io.BytesIO(b"original"))],
        )

    def append_second() -> object:
        second_submitted.set()
        return append(second_series_id)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(_capture_result, lambda: append(series.id))
        assert generator.started.wait(timeout=5)
        second = executor.submit(_capture_result, append_second)
        assert second_submitted.wait(timeout=5)
        assert not workspace.second_critical_entry.wait(timeout=0.2)
        generator.release.set()
        first_result = first.result(timeout=5)
        second_result = second.result(timeout=5)

    assert not isinstance(first_result, Exception)
    assert isinstance(second_result, ValueError)
    assert workspace.second_critical_entry.is_set()
    assert (tmp_path / "videos" / series.id / "lesson.ts").read_bytes() == b"original"
    assert (tmp_path / "workspace" / series.id / "lesson" / "preview.mp4").read_bytes() == b"preview"


@pytest.mark.parametrize("entrypoint", ["paths", "uploads"])
def test_concurrent_new_series_import_preserves_winner_ownership(tmp_path: Path, entrypoint: str) -> None:
    barrier = Barrier(2)
    workspaces = [PreflightBarrierWorkspace(tmp_path, barrier) for _ in range(2)]
    sources: list[Path] = []
    for index in range(2):
        source_dir = tmp_path / f"source-{index}"
        source_dir.mkdir()
        source_path = source_dir / "lesson.mp4"
        source_path.write_bytes(f"source-{index}".encode())
        sources.append(source_path)

    def import_series(index: int) -> object:
        if entrypoint == "paths":
            return workspaces[index].import_local_series_from_paths(
                title="Concurrent Course",
                source_paths=[sources[index]],
                storage_mode="copy",
            )
        return workspaces[index].import_local_series(
            title="Concurrent Course",
            files=[("lesson.mp4", io.BytesIO(f"source-{index}".encode()))],
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda index: _capture_result(lambda: import_series(index)), range(2)))

    successes = [result for result in results if not isinstance(result, Exception)]
    failures = [result for result in results if isinstance(result, Exception)]
    assert len(successes) == 1
    assert len(failures) == 1
    series_dir = tmp_path / "videos" / "Concurrent Course"
    meta_path = tmp_path / "workspace" / "Concurrent Course" / "series_meta.json"
    assert (series_dir / "lesson.mp4").read_bytes() in {b"source-0", b"source-1"}
    assert meta_path.is_file()
