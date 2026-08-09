from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Lock

import pytest

from backend.video_summary.infrastructure.browser_preview import FfmpegBrowserPreviewGenerator


class RecordingRunner:
    def __init__(self, *, video_codec: str = "h264", audio_codec: str | None = "aac", fail_ffmpeg: bool = False):
        self.video_codec = video_codec
        self.audio_codec = audio_codec
        self.fail_ffmpeg = fail_ffmpeg
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        if command[0] == "ffprobe":
            streams = [{"codec_type": "video", "codec_name": self.video_codec}]
            if self.audio_codec is not None:
                streams.append({"codec_type": "audio", "codec_name": self.audio_codec})
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps({"streams": streams}), stderr="")
        if self.fail_ffmpeg:
            raise subprocess.CalledProcessError(1, command, stderr="conversion failed")
        Path(command[-1]).write_bytes(b"mp4")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")


class InterleavingRunner:
    def __init__(self) -> None:
        self.first_temporary_ready = Event()
        self.release_first = Event()
        self.temporary_paths: list[Path] = []
        self._guard = Lock()

    def __call__(self, command: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        if command[0] == "ffprobe":
            streams = [
                {"codec_type": "video", "codec_name": "h264"},
                {"codec_type": "audio", "codec_name": "aac"},
            ]
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps({"streams": streams}), stderr="")
        temporary_path = Path(command[-1])
        with self._guard:
            self.temporary_paths.append(temporary_path)
            call_number = len(self.temporary_paths)
        if call_number == 1:
            temporary_path.write_bytes(b"first preview")
            self.first_temporary_ready.set()
            if not self.release_first.wait(timeout=5):
                raise TimeoutError("未释放第一个 FFmpeg 调用")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        raise subprocess.CalledProcessError(1, command, stderr="conversion failed")


def _generate(tmp_path: Path, runner: RecordingRunner) -> list[str]:
    source = tmp_path / "lesson.m2ts"
    source.write_bytes(b"source")
    output = tmp_path / "preview.mp4"
    FfmpegBrowserPreviewGenerator(runner=runner).generate(source, output)
    assert output.read_bytes() == b"mp4"
    assert not (tmp_path / "preview.tmp.mp4").exists()
    return runner.commands[-1]


def test_h264_aac_preview_copies_both_streams(tmp_path: Path) -> None:
    command = _generate(tmp_path, RecordingRunner())
    assert command[command.index("-c:v") + 1] == "copy"
    assert command[command.index("-c:a") + 1] == "copy"


def test_h264_ac3_preview_transcodes_only_audio(tmp_path: Path) -> None:
    command = _generate(tmp_path, RecordingRunner(audio_codec="ac3"))
    assert command[command.index("-c:v") + 1] == "copy"
    assert command[command.index("-c:a") + 1] == "aac"


def test_hevc_preview_transcodes_video_to_h264(tmp_path: Path) -> None:
    command = _generate(tmp_path, RecordingRunner(video_codec="hevc"))
    assert command[command.index("-c:v") + 1] == "libx264"
    assert "-crf" in command


def test_video_without_audio_generates_video_only_preview(tmp_path: Path) -> None:
    command = _generate(tmp_path, RecordingRunner(audio_codec=None))
    assert "-an" in command
    assert "-c:a" not in command


def test_failed_conversion_removes_temporary_preview(tmp_path: Path) -> None:
    source = tmp_path / "broken.ts"
    source.write_bytes(b"source")
    output = tmp_path / "preview.mp4"

    with pytest.raises(ValueError, match="无法生成浏览器兼容预览"):
        FfmpegBrowserPreviewGenerator(runner=RecordingRunner(fail_ffmpeg=True)).generate(source, output)

    assert not output.exists()
    assert not (tmp_path / "preview.tmp.mp4").exists()


def test_failed_conversion_preserves_existing_preview(tmp_path: Path) -> None:
    source = tmp_path / "broken.ts"
    source.write_bytes(b"source")
    output = tmp_path / "preview.mp4"
    output.write_bytes(b"existing preview")

    with pytest.raises(ValueError, match="无法生成浏览器兼容预览"):
        FfmpegBrowserPreviewGenerator(runner=RecordingRunner(fail_ffmpeg=True)).generate(source, output)

    assert output.read_bytes() == b"existing preview"
    assert not (tmp_path / "preview.tmp.mp4").exists()


def test_each_generation_uses_unique_mp4_temporary_path(tmp_path: Path) -> None:
    source = tmp_path / "lesson.ts"
    source.write_bytes(b"source")
    output = tmp_path / "preview.mp4"
    runner = RecordingRunner()
    generator = FfmpegBrowserPreviewGenerator(runner=runner)

    generator.generate(source, output)
    generator.generate(source, output)

    temporary_paths = [Path(command[-1]) for command in runner.commands if command[0] == "ffmpeg"]
    assert len(set(temporary_paths)) == 2
    assert all(path.suffix == ".mp4" for path in temporary_paths)


def test_failed_generation_does_not_delete_another_calls_temporary_file(tmp_path: Path) -> None:
    source = tmp_path / "lesson.ts"
    source.write_bytes(b"source")
    output = tmp_path / "preview.mp4"
    output.write_bytes(b"existing preview")
    runner = InterleavingRunner()
    generator = FfmpegBrowserPreviewGenerator(runner=runner)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(generator.generate, source, output)
        assert runner.first_temporary_ready.wait(timeout=5)
        second = executor.submit(generator.generate, source, output)
        with pytest.raises(ValueError, match="无法生成浏览器兼容预览"):
            second.result(timeout=5)
        try:
            assert runner.temporary_paths[0].read_bytes() == b"first preview"
            assert output.read_bytes() == b"existing preview"
        finally:
            runner.release_first.set()
        assert first.result(timeout=5) == output

    assert output.read_bytes() == b"first preview"
    assert all(not path.exists() for path in runner.temporary_paths)
