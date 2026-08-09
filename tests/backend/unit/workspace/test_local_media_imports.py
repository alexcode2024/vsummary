from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

import pytest

from backend.video_summary.infrastructure.storage.filesystem_video_workspace import (
    FileSystemVideoWorkspace,
    _is_media_suffix,
)
from backend.video_summary.library.constants import PLAYGROUND_SERIES_ID


def test_transport_stream_suffixes_are_supported_case_insensitively() -> None:
    assert _is_media_suffix(".ts")
    assert _is_media_suffix(".M2TS")


class RecordingPreviewGenerator:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[tuple[Path, Path]] = []

    def generate(self, source_path: Path, output_path: Path) -> Path:
        self.calls.append((source_path, output_path))
        if self.fail:
            raise ValueError("preview failed")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"preview")
        return output_path


class ReadForbiddenStream(io.BytesIO):
    def read(self, *args: object, **kwargs: object) -> bytes:
        raise AssertionError("预检失败时不应读取上传流")


def test_import_m2ts_creates_cached_preview_and_keeps_original(tmp_path: Path) -> None:
    source_path = tmp_path / "lesson.M2TS"
    source_path.write_bytes(b"original")
    generator = RecordingPreviewGenerator()
    workspace = FileSystemVideoWorkspace(tmp_path, browser_preview_generator=generator)

    series = workspace.import_local_series_from_paths(
        title="Transport Course",
        source_paths=[source_path],
        storage_mode="copy",
    )

    imported = tmp_path / "videos" / series.id / "lesson.M2TS"
    preview = tmp_path / "workspace" / series.id / "lesson" / "preview.mp4"
    assert imported.read_bytes() == b"original"
    assert preview.read_bytes() == b"preview"
    assert generator.calls == [(imported, preview)]


def test_ts_preview_failure_rolls_back_imported_batch(tmp_path: Path) -> None:
    source_path = tmp_path / "broken.ts"
    source_path.write_bytes(b"original")
    series_id = "Broken Course"
    workspace = FileSystemVideoWorkspace(
        tmp_path,
        browser_preview_generator=RecordingPreviewGenerator(fail=True),
    )

    with pytest.raises(ValueError, match="preview failed"):
        workspace.import_local_series_from_paths(
            title=series_id,
            source_paths=[source_path],
            storage_mode="hardlink",
        )

    assert source_path.read_bytes() == b"original"
    assert not (tmp_path / "videos" / series_id).exists()
    assert not (tmp_path / "workspace" / series_id / "broken" / "preview.mp4").exists()


def test_mp4_import_does_not_generate_compatibility_preview(tmp_path: Path) -> None:
    source_path = tmp_path / "ready.mp4"
    source_path.write_bytes(b"video")
    generator = RecordingPreviewGenerator()
    workspace = FileSystemVideoWorkspace(tmp_path, browser_preview_generator=generator)

    workspace.import_local_series_from_paths(
        title="MP4 Course",
        source_paths=[source_path],
        storage_mode="copy",
    )

    assert generator.calls == []


def test_stream_import_rejects_existing_preview_before_reading_batch(tmp_path: Path) -> None:
    generator = RecordingPreviewGenerator()
    workspace = FileSystemVideoWorkspace(tmp_path, browser_preview_generator=generator)
    series = workspace.import_local_series(
        title="Existing Course",
        files=[("existing.mp4", io.BytesIO(b"existing"))],
    )
    preview = tmp_path / "workspace" / series.id / "blocked" / "preview.mp4"
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"old preview")

    with pytest.raises(ValueError, match="已存在浏览器预览"):
        workspace.import_local_series_videos(
            series_id=series.id,
            files=[
                ("first.mp4", ReadForbiddenStream(b"first")),
                ("blocked.ts", io.BytesIO(b"blocked")),
            ],
        )

    assert preview.read_bytes() == b"old preview"
    assert not (tmp_path / "videos" / series.id / "first.mp4").exists()
    assert not (tmp_path / "videos" / series.id / "blocked.ts").exists()
    assert generator.calls == []


def test_path_import_rejects_existing_playground_preview_before_writing_batch(tmp_path: Path) -> None:
    first_source = tmp_path / "first.mp4"
    blocked_source = tmp_path / "blocked.ts"
    first_source.write_bytes(b"first source")
    blocked_source.write_bytes(b"blocked source")
    generator = RecordingPreviewGenerator()
    workspace = FileSystemVideoWorkspace(tmp_path, browser_preview_generator=generator)
    preview = tmp_path / "workspace" / PLAYGROUND_SERIES_ID / "blocked" / "preview.mp4"
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"old preview")

    with pytest.raises(ValueError, match="已存在浏览器预览"):
        workspace.import_local_playground_videos_from_paths(
            source_paths=[first_source, blocked_source],
        )

    assert preview.read_bytes() == b"old preview"
    assert first_source.read_bytes() == b"first source"
    assert blocked_source.read_bytes() == b"blocked source"
    assert not (tmp_path / "videos" / PLAYGROUND_SERIES_ID / "first.mp4").exists()
    assert not (tmp_path / "videos" / PLAYGROUND_SERIES_ID / "blocked.ts").exists()
    assert generator.calls == []


def test_rollback_preserves_mp4_preview_when_ts_preview_generation_fails(tmp_path: Path) -> None:
    workspace = FileSystemVideoWorkspace(
        tmp_path,
        browser_preview_generator=RecordingPreviewGenerator(fail=True),
    )
    series = workspace.import_local_series(
        title="Existing Course",
        files=[("existing.mp4", io.BytesIO(b"existing"))],
    )
    preview = tmp_path / "workspace" / series.id / "ordinary" / "preview.mp4"
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"old mp4 preview")

    with pytest.raises(ValueError, match="preview failed"):
        workspace.import_local_series_videos(
            series_id=series.id,
            files=[
                ("ordinary.mp4", io.BytesIO(b"ordinary")),
                ("broken.ts", io.BytesIO(b"broken")),
            ],
        )

    assert preview.read_bytes() == b"old mp4 preview"
    assert not (tmp_path / "videos" / series.id / "ordinary.mp4").exists()
    assert not (tmp_path / "videos" / series.id / "broken.ts").exists()


def test_stream_import_rejects_existing_preview_temp_before_writing_media(tmp_path: Path) -> None:
    workspace = FileSystemVideoWorkspace(tmp_path, browser_preview_generator=RecordingPreviewGenerator())
    series = workspace.import_local_series(
        title="Existing Course",
        files=[("existing.mp4", io.BytesIO(b"existing"))],
    )
    preview_temp = tmp_path / "workspace" / series.id / "blocked" / "preview.tmp.mp4"
    preview_temp.parent.mkdir(parents=True)
    preview_temp.write_bytes(b"old temp preview")

    with pytest.raises(ValueError, match="已存在浏览器预览"):
        workspace.import_local_series_videos(
            series_id=series.id,
            files=[("blocked.ts", ReadForbiddenStream(b"blocked"))],
        )

    assert preview_temp.read_bytes() == b"old temp preview"
    assert not (tmp_path / "videos" / series.id / "blocked.ts").exists()


def test_new_series_stream_conflict_preserves_existing_metadata(tmp_path: Path) -> None:
    series_id = "New Stream Course"
    meta_path = tmp_path / "workspace" / series_id / "series_meta.json"
    preview = tmp_path / "workspace" / series_id / "blocked" / "preview.mp4"
    meta_path.parent.mkdir(parents=True)
    meta_path.write_bytes(b"old metadata")
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"old preview")
    workspace = FileSystemVideoWorkspace(tmp_path, browser_preview_generator=RecordingPreviewGenerator())

    with pytest.raises(ValueError, match="已存在浏览器预览"):
        workspace.import_local_series(
            title=series_id,
            files=[("blocked.ts", ReadForbiddenStream(b"blocked"))],
        )

    assert meta_path.read_bytes() == b"old metadata"
    assert preview.read_bytes() == b"old preview"
    assert not (tmp_path / "videos" / series_id).exists()


def test_new_series_path_conflict_preserves_existing_metadata(tmp_path: Path) -> None:
    series_id = "New Path Course"
    source_path = tmp_path / "blocked.ts"
    source_path.write_bytes(b"source")
    meta_path = tmp_path / "workspace" / series_id / "series_meta.json"
    preview = tmp_path / "workspace" / series_id / "blocked" / "preview.mp4"
    meta_path.parent.mkdir(parents=True)
    meta_path.write_bytes(b"old metadata")
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"old preview")
    workspace = FileSystemVideoWorkspace(tmp_path, browser_preview_generator=RecordingPreviewGenerator())

    with pytest.raises(ValueError, match="已存在浏览器预览"):
        workspace.import_local_series_from_paths(
            title=series_id,
            source_paths=[source_path],
            storage_mode="copy",
        )

    assert meta_path.read_bytes() == b"old metadata"
    assert preview.read_bytes() == b"old preview"
    assert source_path.read_bytes() == b"source"
    assert not (tmp_path / "videos" / series_id).exists()


@pytest.mark.parametrize("entrypoint", ["paths", "uploads"])
def test_new_series_import_rejects_existing_metadata(tmp_path: Path, entrypoint: str) -> None:
    series_id = "Metadata Course"
    meta_path = tmp_path / "workspace" / series_id / "series_meta.json"
    meta_path.parent.mkdir(parents=True)
    original_metadata = b"existing metadata"
    meta_path.write_bytes(original_metadata)
    source_path = tmp_path / "lesson.mp4"
    source_path.write_bytes(b"source")
    workspace = FileSystemVideoWorkspace(tmp_path)

    with pytest.raises(ValueError, match="系列已存在"):
        if entrypoint == "paths":
            workspace.import_local_series_from_paths(
                title=series_id,
                source_paths=[source_path],
                storage_mode="copy",
            )
        else:
            workspace.import_local_series(
                title=series_id,
                files=[("lesson.mp4", ReadForbiddenStream(b"source"))],
            )

    assert meta_path.read_bytes() == original_metadata
    assert not (tmp_path / "videos" / series_id).exists()


class LocalMediaImportTests(unittest.TestCase):
    def test_import_local_series_accepts_audio_files(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            workspace = FileSystemVideoWorkspace(Path(temp_dir))

            series = workspace.import_local_series(
                title="Audio Course",
                files=[("lesson-1.mp3", io.BytesIO(b"audio"))],
            )

            self.assertEqual(series.videos[0].id, "lesson-1")
            self.assertEqual(series.videos[0].source_name, "lesson-1.mp3")
            self.assertEqual(series.videos[0].source_type, "audio")
            source = workspace.get_video_source(series.id, "lesson-1")
            self.assertIsNotNone(source)
            self.assertEqual(source.source_type, "audio")

    def test_import_local_series_rejects_duplicate_media_stems(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            workspace = FileSystemVideoWorkspace(Path(temp_dir))

            with self.assertRaisesRegex(ValueError, "重复媒体名"):
                workspace.import_local_series(
                    title="Mixed Course",
                    files=[
                        ("lesson-1.mp4", io.BytesIO(b"video")),
                        ("lesson-1.mp3", io.BytesIO(b"audio")),
                    ],
                )

    def test_import_local_series_from_paths_creates_hardlinks_and_persists_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root_dir = Path(temp_dir)
            source_path = root_dir / "source.mp4"
            source_path.write_bytes(b"video")
            workspace = FileSystemVideoWorkspace(root_dir)

            series = workspace.import_local_series_from_paths(
                title="Hardlink Course",
                source_paths=[source_path],
                storage_mode="hardlink",
            )

            imported_path = root_dir / "videos" / series.id / source_path.name
            self.assertEqual(source_path.stat().st_ino, imported_path.stat().st_ino)
            self.assertEqual(2, imported_path.stat().st_nlink)
            self.assertIn('"storage_mode": "hardlink"', (root_dir / "workspace" / series.id / "series_meta.json").read_text(encoding="utf-8"))

    def test_append_from_paths_inherits_hardlink_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root_dir = Path(temp_dir)
            first_source = root_dir / "first.mp4"
            second_source = root_dir / "second.mp4"
            first_source.write_bytes(b"first")
            second_source.write_bytes(b"second")
            workspace = FileSystemVideoWorkspace(root_dir)
            series = workspace.import_local_series_from_paths(
                title="Hardlink Course",
                source_paths=[first_source],
                storage_mode="hardlink",
            )

            workspace.import_local_series_videos_from_paths(
                series_id=series.id,
                source_paths=[second_source],
            )

            imported_path = root_dir / "videos" / series.id / second_source.name
            self.assertEqual(second_source.stat().st_ino, imported_path.stat().st_ino)

    def test_legacy_series_defaults_to_copy_for_path_imports(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root_dir = Path(temp_dir)
            source_path = root_dir / "source.mp4"
            source_path.write_bytes(b"video")
            workspace = FileSystemVideoWorkspace(root_dir)
            series = workspace.import_local_series(
                title="Legacy Course",
                files=[("first.mp4", io.BytesIO(b"first"))],
            )
            meta_path = root_dir / "workspace" / series.id / "series_meta.json"
            meta_path.write_text('{"title": "Legacy Course"}', encoding="utf-8")

            workspace.import_local_series_videos_from_paths(
                series_id=series.id,
                source_paths=[source_path],
            )

            imported_path = root_dir / "videos" / series.id / source_path.name
            self.assertNotEqual(source_path.stat().st_ino, imported_path.stat().st_ino)


if __name__ == "__main__":
    unittest.main()
