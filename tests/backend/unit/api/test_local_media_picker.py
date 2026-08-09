from backend.api.local_media_picker import _FILE_TYPES


def test_media_picker_lists_transport_stream_video_extensions() -> None:
    media_pattern = _FILE_TYPES[0][1]

    assert "*.ts" in media_pattern.split()
    assert "*.m2ts" in media_pattern.split()
