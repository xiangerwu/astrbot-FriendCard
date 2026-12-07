import base64
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image as PILImage
from PIL import UnidentifiedImageError

from astrbot_plugin_friend_card.checkin import media


class FakeContent:
    def __init__(self, chunks: list[bytes]):
        self.chunks = chunks

    async def iter_chunked(self, _chunk_size: int):
        for chunk in self.chunks:
            yield chunk


class FakeResponse:
    def __init__(self, chunks: list[bytes]):
        self.content = FakeContent(chunks)
        self.content_length = sum(map(len, chunks))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return None

    def raise_for_status(self):
        return None


class FakeSession:
    closed = False

    def __init__(self, response: FakeResponse):
        self.response = response

    def get(self, url: str, *, timeout):
        self.url = url
        self.timeout = timeout
        return self.response

    async def close(self):
        self.closed = True


def png_bytes() -> bytes:
    stream = BytesIO()
    PILImage.new("RGB", (2, 3), color="navy").save(stream, format="PNG")
    return stream.getvalue()


@pytest.mark.parametrize(
    ("size", "expected_size", "resize_count"),
    [((512, 512), (512, 512), 0), ((600, 1200), (256, 512), 1)],
)
def test_avatar_inline_size(tmp_path, monkeypatch, size, expected_size, resize_count):
    path = tmp_path / "avatar.img"
    PILImage.new("RGB", size, color="navy").save(path, format="JPEG")
    original_resize = PILImage.Image.thumbnail
    calls = []

    def track_thumbnail(image, *args, **kwargs):
        calls.append(image.size)
        return original_resize(image, *args, **kwargs)

    monkeypatch.setattr(PILImage.Image, "thumbnail", track_thumbnail)
    header, encoded = media.avatar_file_to_data_url(str(path)).split(",", 1)
    payload = base64.b64decode(encoded)
    assert len(calls) == resize_count
    if resize_count == 0:
        assert header == "data:image/jpeg;base64"
        assert payload == path.read_bytes()
    with PILImage.open(BytesIO(payload)) as image:
        assert image.size == expected_size


@pytest.mark.asyncio
async def test_avatar_download_returns_verified_image_then_cleanup(tmp_path, monkeypatch):
    image = png_bytes()
    session = FakeSession(FakeResponse([image[:12], image[12:]]))
    monkeypatch.setattr(media, "create_http_session", lambda _proxy: session)
    downloader = media.AvatarDownloader(tmp_path)

    try:
        path, size = await downloader.download(
            "https://example.test/avatar.png", timeout=2, size_limit_bytes=1024
        )
        output = Path(path)
        assert output.read_bytes() == image
        assert size == len(image)
        assert session.url == "https://example.test/avatar.png"
        media.cleanup(path)
        assert not output.exists()
    finally:
        await downloader.close()


@pytest.mark.asyncio
async def test_invalid_avatar_image_is_removed(tmp_path, monkeypatch):
    session = FakeSession(FakeResponse([b"not an image"]))
    monkeypatch.setattr(media, "create_http_session", lambda _proxy: session)
    downloader = media.AvatarDownloader(tmp_path)

    try:
        with pytest.raises(UnidentifiedImageError):
            await downloader.download(
                "https://example.test/avatar.png", timeout=2, size_limit_bytes=1024
            )
        assert list(tmp_path.iterdir()) == []
    finally:
        await downloader.close()


def test_truncated_small_jpeg_avatar_raises_for_fallback(tmp_path):
    buf = BytesIO()
    PILImage.new("RGB", (128, 128), (12, 34, 56)).save(buf, format="JPEG")
    truncated = buf.getvalue()[:-20]
    path = tmp_path / "truncated.jpg"
    path.write_bytes(truncated)

    with pytest.raises(OSError):
        media.avatar_file_to_data_url(str(path), source_type="discord")
