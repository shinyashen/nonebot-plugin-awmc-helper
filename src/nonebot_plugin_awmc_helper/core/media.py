"""大媒体临时托管。宿主加载 FileHost 后才可生成可访问的 URL。"""

from pathlib import Path

from nonebot import logger


async def temporary_media_url(path: Path) -> str | None:
    """托管失败时返回 None，调用方按适配器与文件大小决定能否降级。"""
    try:
        from nonebot_plugin_filehost import FileHost

        return await FileHost(path, suffix=path.suffix).to_url()
    except Exception as exc:
        logger.warning(f"FileHost 临时托管失败（{exc!r}）")
        return None
