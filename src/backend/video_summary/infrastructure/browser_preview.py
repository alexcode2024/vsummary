from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Callable, Protocol


BROWSER_PREVIEW_SOURCE_SUFFIXES = frozenset({".ts", ".m2ts"})
CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


class BrowserPreviewGenerator(Protocol):
    def generate(self, source_path: Path, output_path: Path) -> Path:
        """Create a browser-compatible MP4 preview and return its path."""


class FfmpegBrowserPreviewGenerator:
    def __init__(self, runner: CommandRunner = subprocess.run) -> None:
        self._runner = runner

    def generate(self, source_path: Path, output_path: Path) -> Path:
        video_codec, audio_codec = self._probe_codecs(source_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = output_path.with_name(f"{output_path.stem}.tmp{output_path.suffix}")
        temporary_path.unlink(missing_ok=True)
        command = [
            "ffmpeg", "-nostdin", "-y", "-i", str(source_path),
            "-map", "0:v:0", "-map", "0:a:0?",
        ]
        if video_codec == "h264":
            command.extend(["-c:v", "copy"])
        else:
            command.extend(["-c:v", "libx264", "-preset", "medium", "-crf", "20"])
        if audio_codec is None:
            command.append("-an")
        elif audio_codec == "aac":
            command.extend(["-c:a", "copy"])
        else:
            command.extend(["-c:a", "aac", "-b:a", "192k"])
        command.extend(["-movflags", "+faststart", str(temporary_path)])
        try:
            self._runner(command, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if not temporary_path.is_file() or temporary_path.stat().st_size == 0:
                raise ValueError(f"FFmpeg 未生成有效预览：{source_path.name}")
            temporary_path.replace(output_path)
            return output_path
        except (OSError, subprocess.CalledProcessError, ValueError) as error:
            temporary_path.unlink(missing_ok=True)
            output_path.unlink(missing_ok=True)
            detail = getattr(error, "stderr", None) or str(error)
            raise ValueError(f"无法生成浏览器兼容预览：{source_path.name}：{detail}") from error

    def _probe_codecs(self, source_path: Path) -> tuple[str, str | None]:
        command = [
            "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name",
            "-of", "json", str(source_path),
        ]
        try:
            result = self._runner(command, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
            streams = json.loads(result.stdout).get("streams", [])
        except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as error:
            raise ValueError(f"无法读取媒体编码：{source_path.name}") from error
        video_codec = next((str(item.get("codec_name", "")) for item in streams if item.get("codec_type") == "video"), "")
        audio_codec = next((str(item.get("codec_name", "")) for item in streams if item.get("codec_type") == "audio"), None)
        if not video_codec:
            raise ValueError(f"媒体不含视频流：{source_path.name}")
        return video_codec, audio_codec
