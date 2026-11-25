"""Avatar downloads and temporary card cleanup, independent of image search."""
from pathlib import Path
import tempfile

import aiohttp
from PIL import Image
from astrbot.api import logger

from .network import create_http_session, normalize_proxy_url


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
