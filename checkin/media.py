"""Avatar downloads and temporary card cleanup, independent of image search."""
import base64
from io import BytesIO
from pathlib import Path
import tempfile
import time

import aiohttp
from PIL import Image, ImageOps
from astrbot.api import logger

from .network import create_http_session, normalize_proxy_url


AVATAR_MAX_EDGE = 512
AVATAR_TOTAL_TIMEOUT = 15.0  # download + local resize, kept well under the 60s card budget


def avatar_file_to_data_url(path: str, source_type: str = "unknown") -> str:
    started = time.perf_counter()
    payload = Path(path).read_bytes()
    original_bytes = len(payload)
    with Image.open(BytesIO(payload)) as image:
        original = f"{image.width}x{image.height}"
        mime = Image.MIME.get(image.format, "")
        if not mime.startswith("image/"):
            raise ValueError("不支援的頭像圖片格式")
        resized_to = ""
        if max(image.size) <= AVATAR_MAX_EDGE:
            image.load()
        else:
            if image.width * image.height > 40_000_000:
                raise ValueError("頭像圖片超過像素上限")
            resized = ImageOps.exif_transpose(image).convert("RGBA")
            resized.thumbnail((AVATAR_MAX_EDGE, AVATAR_MAX_EDGE), Image.Resampling.LANCZOS)
            resized_to = f"{resized.width}x{resized.height}"
            buffer = BytesIO()
            resized.save(buffer, format="PNG")
            payload = buffer.getvalue()
            mime = "image/png"
    logger.info(
        f"[FriendCard] avatar(頭像)處理完成: source_type={source_type} "
        f"original_size={original} original_bytes={original_bytes} "
        f"output_bytes={len(payload)} resized_to={resized_to or 'unchanged'} "
        f"elapsed_ms={(time.perf_counter() - started) * 1000:.1f}"
    )
    return f"data:{mime};base64,{base64.b64encode(payload).decode('ascii')}"


def cleanup(path: str):
    try:
        if path:
            Path(path).unlink(missing_ok=True)
    except OSError as exc:
        logger.warning(f"[FriendCard] 清理暫存圖片失敗: error_type={type(exc).__name__}")


class AvatarDownloader:
    def __init__(self, temp_dir: Path, proxy_url: str = ""):
        self.temp_dir = Path(temp_dir)
        self.proxy_url = normalize_proxy_url(proxy_url)
        self._session = None

    async def close(self):
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def download(self, url: str, timeout: float, size_limit_bytes: int = 0) -> tuple[str, int]:
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        if self._session is None or self._session.closed:
            self._session = create_http_session(self.proxy_url)
        limit = min(size_limit_bytes, 20 * 1024 * 1024) if size_limit_bytes > 0 else 20 * 1024 * 1024
        path = ""
        try:
            async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=timeout)) as response:
                response.raise_for_status()
                if response.content_length and response.content_length > limit:
                    raise ValueError("頭像圖片超過大小上限")
                size = 0
                with tempfile.NamedTemporaryFile(prefix="avatar-", suffix=".img", dir=self.temp_dir, delete=False) as output:
                    path = output.name
                    async for chunk in response.content.iter_chunked(64 * 1024):
                        size += len(chunk)
                        if size > limit:
                            raise ValueError("頭像圖片超過大小上限")
                        output.write(chunk)
            with Image.open(path) as image:
                image.verify()
            return path, size
        except BaseException:
            cleanup(path)
            raise
