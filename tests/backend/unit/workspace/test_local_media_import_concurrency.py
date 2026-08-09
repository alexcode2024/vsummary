from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, BrokenBarrierError, Lock
from typing import Callable

import pytest

from backend.video_summary.infrastructure.storage.filesystem_video_workspace import FileSystemVideoWorkspace


class RecordingPreviewGenerator:
    def generate(self, source_path: Path, output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"preview")
        return output_path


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


def test_concurrent_same_name_ts_append_keeps_winner_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    generator = RecordingPreviewGenerator()
    workspace = FileSystemVideoWorkspace(tmp_path, browser_preview_generator=generator)
    series = workspace.import_local_series(
        title="Existing Course",
        files=[("existing.mp4", io.BytesIO(b"existing"))],
    )
    target_path = tmp_path / "videos" / series.id / "lesson.ts"
    open_barrier = Barrier(2)
    original_open = Path.open

    def synchronized_open(path: Path, mode: str = "r", *args: object, **kwargs: object):
        if path == target_path and mode == "wb":
            try:
                open_barrier.wait(timeout=1)
            except BrokenBarrierError:
                pass
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", synchronized_open)

    def append() -> object:
        return workspace.import_local_series_videos(
            series_id=series.id,
            files=[("lesson.ts", io.BytesIO(b"original"))],
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: _capture_result(append), range(2)))

    successes = [result for result in results if not isinstance(result, Exception)]
    failures = [result for result in results if isinstance(result, Exception)]
    assert len(successes) == 1
    assert len(failures) == 1
    assert "目标目录中已存在同名媒体" in str(failures[0])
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
