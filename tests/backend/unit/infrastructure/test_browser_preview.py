from __future__ import annotations

import json
import subprocess
from pathlib import Path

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
