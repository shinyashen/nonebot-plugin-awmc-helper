"""谱面预览视频的短期 HTTP 媒体传输。

默认发送 Base64，只有配置了 OneBot 协议端可达的基础地址时才注册路由。
路由复用 NoneBot 现有的 FastAPI 服务，不新增进程或端口；URL 中只携带随机
token，不暴露 localstore 路径。
"""

import time
import secrets
from typing import Any
from pathlib import Path
from dataclasses import dataclass
from urllib.parse import urlsplit

from nonebot import logger, get_driver
from nonebot.drivers import ASGIMixin

from ...config import plugin_config

MEDIA_ROUTE_PREFIX = "/awmc/chart-preview/media"
"""媒体下载路由前缀（由 NoneBot ASGI 服务直接提供）。"""

MEDIA_URL_TTL_SECONDS = 300.0
"""短时授权有效期；可用于合并转发失败后的立即降级重试。"""

_MAX_GRANTS = 1024


@dataclass(frozen=True)
class _MediaGrant:
    path: Path
    expires_at: float


_grants: dict[str, _MediaGrant] = {}
_route_registered = False


def _configured_base_url() -> str | None:
    """读取并校验协议端访问 NoneBot 媒体路由所用的 HTTP 基础地址。"""
    raw = plugin_config.awmc_chart_preview_media_base_url
    if raw is None or not raw.strip():
        return None
    base = raw.strip().rstrip("/")
    try:
        parsed = urlsplit(base)
    except ValueError:
        parsed = None
    if (
        parsed is None
        or parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
    ):
        logger.warning(
            "谱面预览媒体基础地址无效：AWMC_CHART_PREVIEW_MEDIA_BASE_URL "
            "需为不带查询参数或片段的 http(s) 地址；继续使用 Base64"
        )
        return None
    return base


def _prune_grants(now: float) -> None:
    """清理过期授权；数量满时淘汰最早创建的授权，避免无界增长。"""
    for token, grant in list(_grants.items()):
        if grant.expires_at <= now:
            _grants.pop(token, None)
    while len(_grants) >= _MAX_GRANTS:
        oldest = next(iter(_grants), None)
        if oldest is None:
            break
        _grants.pop(oldest, None)


def _resolve_grant(token: str) -> Path | None:
    """把不透明 token 解析为仍有效的缓存视频；不接收或拼接外部路径。"""
    if len(token) > 128:
        return None
    grant = _grants.get(token)
    if grant is None:
        return None
    now = time.monotonic()
    if grant.expires_at <= now or not grant.path.is_file():
        _grants.pop(token, None)
        return None
    return grant.path


def register_media_route(app: object | None = None) -> bool:
    """在现有 FastAPI 应用上注册短期媒体下载路由。

    ``app`` 仅用于测试注入独立应用；生产路径取当前 NoneBot ASGI 应用的
    ``server_app``。非 FastAPI 驱动、依赖缺失或地址未配置均退回 Base64。
    """
    global _route_registered
    _route_registered = False
    if not plugin_config.awmc_chart_preview_enabled:
        return False
    if _configured_base_url() is None:
        return False

    try:
        from fastapi import FastAPI, HTTPException
        from fastapi.responses import FileResponse
    except ModuleNotFoundError:
        logger.warning("未安装 FastAPI，谱面预览媒体 URL 不可用；继续使用 Base64")
        return False

    candidate = app
    if candidate is None:
        driver = get_driver()
        if not isinstance(driver, ASGIMixin):
            logger.warning("当前 NoneBot 驱动不支持 ASGI 路由；谱面预览继续使用 Base64")
            return False
        candidate = driver.server_app
    if not isinstance(candidate, FastAPI):
        logger.warning("当前 ASGI 应用不是 FastAPI；谱面预览媒体 URL 不可用")
        return False

    route_path = f"{MEDIA_ROUTE_PREFIX}/{{token}}"

    async def _serve_media(token: str) -> Any:
        path = _resolve_grant(token)
        if path is None:
            raise HTTPException(status_code=404, detail="Not Found")
        return FileResponse(
            path,
            media_type="video/mp4",
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    route_exists = any(
        getattr(route, "path", None) == route_path for route in candidate.routes
    )
    if not route_exists:
        candidate.add_api_route(
            route_path,
            _serve_media,
            methods=["GET", "HEAD"],
            include_in_schema=False,
        )
    _route_registered = True
    logger.debug(f"谱面预览媒体路由已启用：{MEDIA_ROUTE_PREFIX}/<token>")
    return True


def issue_media_url(path: Path) -> str | None:
    """为缓存 MP4 签发短期下载 URL；未启用 HTTP 或文件无效时返回 None。"""
    if not _route_registered:
        return None
    base = _configured_base_url()
    if base is None:
        return None
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        return None
    if not resolved.is_file() or resolved.suffix.lower() != ".mp4":
        logger.warning(f"谱面预览媒体文件无效，回退 Base64：{resolved}")
        return None

    now = time.monotonic()
    _prune_grants(now)
    token = secrets.token_urlsafe(24)
    _grants[token] = _MediaGrant(resolved, now + MEDIA_URL_TTL_SECONDS)
    return f"{base}{MEDIA_ROUTE_PREFIX}/{token}"


def pinned_cache_paths() -> set[Path]:
    """返回仍处于授权期内的缓存文件，供 LRU 清理避让。"""
    _prune_grants(time.monotonic())
    return {grant.path for grant in _grants.values()}
