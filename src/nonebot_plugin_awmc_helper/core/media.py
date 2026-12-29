"""大媒体临时托管。宿主加载 FileHost 后才可生成可访问的 URL。"""

from pathlib import Path
from importlib import import_module

from nonebot import logger


async def temporary_media_url(path: Path) -> str | None:
    """托管失败时返回 None，调用方按适配器与文件大小决定能否降级。"""
    try:
        filehost = import_module("nonebot_plugin_filehost")

        return await filehost.FileHost(path, suffix=path.suffix).to_url()
    except Exception as exc:
        logger.warning(f"FileHost 临时托管失败（{exc!r}）")
        return None
