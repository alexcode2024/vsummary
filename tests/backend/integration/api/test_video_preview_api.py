from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.api.http.app import create_app


def _client_for_source(source_path: Path, output_dir: Path) -> TestClient:
    source = SimpleNamespace(
        source_path=source_path,
        output_dir=output_dir,
        source_name=source_path.name,
        title=source_path.stem,
        source_type="video",
    )
    container = SimpleNamespace(
        root_dir=None,
        get_video_source=SimpleNamespace(run=lambda series_id, video_id: source),
    )
    return TestClient(create_app(container))


def test_transport_stream_preview_returns_cached_mp4(tmp_path: Path) -> None:
    source = tmp_path / "lesson.m2ts"
    source.write_bytes(b"original")
    output_dir = tmp_path / "workspace" / "s1" / "lesson"
    output_dir.mkdir(parents=True)
    (output_dir / "preview.mp4").write_bytes(b"preview")
    client = _client_for_source(source, output_dir)

    response = client.get("/api/videos/s1/lesson/preview")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("video/mp4")
    assert response.content == b"preview"


def test_ts_preview_returns_cached_mp4(tmp_path: Path) -> None:
    source = tmp_path / "lesson.ts"
    source.write_bytes(b"original")
    output_dir = tmp_path / "workspace" / "s1" / "lesson"
    output_dir.mkdir(parents=True)
    (output_dir / "preview.mp4").write_bytes(b"preview")
    client = _client_for_source(source, output_dir)

    response = client.get("/api/videos/s1/lesson/preview")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("video/mp4")
    assert response.content == b"preview"


def test_transport_stream_preview_reports_missing_artifact(tmp_path: Path) -> None:
    source = tmp_path / "lesson.ts"
    source.write_bytes(b"original")
    client = _client_for_source(source, tmp_path / "workspace" / "s1" / "lesson")

    response = client.get("/api/videos/s1/lesson/preview")

    assert response.status_code == 409
    assert "兼容预览不存在" in response.json()["detail"]


def test_mp4_preview_returns_original_file(tmp_path: Path) -> None:
    source = tmp_path / "lesson.mp4"
    source.write_bytes(b"original")
    client = _client_for_source(source, tmp_path / "workspace" / "s1" / "lesson")

    response = client.get("/api/videos/s1/lesson/preview")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("video/mp4")
    assert response.content == b"original"


def test_transport_stream_export_returns_original_file(tmp_path: Path) -> None:
    source = tmp_path / "lesson.m2ts"
    source.write_bytes(b"original")
    output_dir = tmp_path / "workspace" / "s1" / "lesson"
    output_dir.mkdir(parents=True)
    (output_dir / "preview.mp4").write_bytes(b"preview")
    client = _client_for_source(source, output_dir)

    response = client.get("/api/videos/s1/lesson/exports/video")

    assert response.status_code == 200
    assert response.content == b"original"
    assert "lesson.m2ts" in response.headers["content-disposition"]
