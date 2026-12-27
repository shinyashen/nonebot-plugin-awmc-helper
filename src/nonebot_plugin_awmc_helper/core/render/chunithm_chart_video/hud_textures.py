"""落雪 ``hud/hudTextures.ts`` 的公开 HUD 纹理装载入口。"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any
from urllib.parse import urljoin
from collections.abc import Mapping, Callable, Sequence

from .pack import Pack
from .hud_loader import (
    Fetcher,
    AbortSignalHandle,
    HudLoadAbortedError,
    _fetch_ok,
)
from .hud_renderer import HudTextureImage


def _get(value: Any, *keys: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for key in keys:
            if key in value:
                return value[key]
        return default
    for key in keys:
        if hasattr(value, key):
            return getattr(value, key)
    return default


def _close_image(image: Any) -> None:
    close = getattr(image, "close", None)
    if callable(close):
        close()


async def load_hud_texture_images(
    scene: Any,
    manifest_url: str,
    jacket: Any | None,
    signal: AbortSignalHandle,
    *,
    fetcher: Fetcher | None = None,
    decode_image: Callable[..., Any] | None = None,
) -> tuple[Any | None, ...]:
    """按 scene 顺序装载全部 HUD 纹理，并保留调用方曲绘对象身份。"""
    if signal.aborted:
        raise HudLoadAbortedError("HUD loading was aborted")
    meta = _get(scene, "meta", default=scene)
    textures = _get(meta, "textures", default=())
    scene_bytes = _get(scene, "bytes", default=None)
    if scene_bytes is None and isinstance(scene, Pack):
        scene_bytes = scene.read("hud/scene")
    if not isinstance(textures, Sequence):
        raise TypeError("HUD scene textures must be a sequence")
    if not isinstance(scene_bytes, (bytes, bytearray, memoryview)):
        raise TypeError("HUD scene must expose packed scene bytes")
    raw_scene = bytes(scene_bytes)

    async def load_one(texture: Any) -> Any | None:
        source = _get(texture, "source")
        if not isinstance(source, Mapping):
            raise TypeError("HUD texture source must be a mapping")
        kind = source.get("kind")
        width = int(_get(texture, "width"))
        height = int(_get(texture, "height"))
        owner = str(_get(texture, "id", default="texture"))
        if kind == "jacket":
            return jacket
        if kind == "packed":
            offset = source.get("offset")
            length = source.get("length")
            if type(offset) is not int or type(length) is not int:
                raise ValueError(f"Interface texture {owner} is missing offset/length")
            if offset < 0 or length <= 0 or offset + length > len(raw_scene):
                raise ValueError(f"Interface texture {owner} is outside the scene")
            expected = width * height * 4
            if length != expected:
                raise ValueError(
                    f"Interface texture {owner} has unexpected byte length"
                )
            return HudTextureImage(width, height, raw_scene[offset : offset + length])
        if kind == "encoded":
            offset = source.get("offset")
            length = source.get("length")
            if type(offset) is not int or type(length) is not int:
                raise ValueError(f"Interface texture {owner} is missing offset/length")
            if offset < 0 or length <= 0 or offset + length > len(raw_scene):
                raise ValueError(f"Interface texture {owner} is outside the scene")
            data = raw_scene[offset : offset + length]
        elif kind == "file":
            url = source.get("url")
            if not isinstance(url, str) or not url:
                raise ValueError(f"Interface texture {owner} is missing its file URL")
            data = await _fetch_ok(
                urljoin(manifest_url, url),
                signal,
                fetcher,
            )
        else:
            raise ValueError(f"Interface texture {owner} uses an unsupported source")

        if decode_image is None:
            from .hud import _load_texture_image

            if kind == "encoded":
                decoded = _load_texture_image(
                    source,
                    raw_scene,
                    {},
                    width=width,
                    height=height,
                    owner=owner,
                )
            else:
                decoded = _load_texture_image(
                    {"kind": "file", "url": str(_get(source, "url"))},
                    raw_scene,
                    {str(_get(source, "url")): data},
                    width=width,
                    height=height,
                    owner=owner,
                )
            return HudTextureImage(
                width,
                height,
                decoded.pixels,
            )
        loaded = decode_image(data)
        if inspect.isawaitable(loaded):
            loaded = await loaded
        loaded_width = _get(loaded, "width", default=width)
        loaded_height = _get(loaded, "height", default=height)
        if int(loaded_width) != width or int(loaded_height) != height:
            _close_image(loaded)
            raise ValueError(f"Interface texture {owner} has unexpected dimensions")
        return loaded

    tasks = [asyncio.create_task(load_one(texture)) for texture in textures]
    settled = await asyncio.gather(*tasks, return_exceptions=True)
    failure = next(
        (result for result in settled if isinstance(result, BaseException)),
        None,
    )
    aborted = signal.aborted
    if failure is not None or aborted:
        for result in settled:
            if (
                not isinstance(result, BaseException)
                and result is not None
                and result is not jacket
            ):
                _close_image(result)
        if failure is not None:
            raise failure
        raise HudLoadAbortedError("HUD loading was aborted")
    return tuple(settled)


loadHudTextureImages = load_hud_texture_images

__all__ = ["loadHudTextureImages", "load_hud_texture_images"]
