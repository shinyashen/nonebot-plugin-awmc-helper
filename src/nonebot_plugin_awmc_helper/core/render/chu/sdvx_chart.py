"""sdvx.in 中二静态谱面的叠图与本地缓存。

三层 WebP 已由 sdvx.in 切分并对齐，不在这里重排小节：按页面层序
``bg → obj → bar`` 直接 alpha 合成在深色底上即可。缓存同时保存原层与
合成 PNG，使用 ETag/Last-Modified 条件请求更新，避免站点修订时永久命中
旧图。
"""

from __future__ import annotations

import io
import os
import json
import asyncio
import hashlib
from pathlib import Path
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError
from nonebot import logger
from nonebot_plugin_localstore import get_cache_dir

from ....config import plugin_config
from ...ext.sdvx import (
    SDVX_LAYER_ORDER,
    SdvxChartRef,
    SdvxChartNotAvailableError,
    parse_chart_link,
    resolve_chart_ref,
    fetch_chart_layers,
)

_CACHE_SUBDIR = "chart_preview_sdvx"
_FINAL_NAME = "chart.png"
_META_NAME = "meta.json"
_LAYER_FILES = {
    "bg": "bg.webp",
    "obj": "obj.webp",
    "bar": "bar.webp",
}
_LOCKS: dict[str, asyncio.Lock] = {}


class SdvxImageError(ValueError):
    """sdvx 三层图无法安全合成（尺寸不一致或图片损坏）。"""


@dataclass(frozen=True)
class SdvxPreview:
    """合成完成的 PNG 及其自然尺寸。"""

    path: Path
    width: int
    height: int
    cached: bool


def cache_dir() -> Path:
    """静态图缓存根目录（localstore cache 区，测试可替换）。"""
    path = get_cache_dir("nonebot_plugin_awmc_helper") / _CACHE_SUBDIR
    path.mkdir(parents=True, exist_ok=True)
    return path


def _ref_dir(ref: SdvxChartRef) -> Path:
    return cache_dir() / ref.cache_key


def _decode_layer(data: bytes, layer: str) -> Image.Image:
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.convert("RGBA")
    except (OSError, UnidentifiedImageError) as exc:
        raise SdvxImageError(f"sdvx {layer} 图层不是有效图片") from exc


def compose_sdvx_layers(layers: dict[str, bytes]) -> Image.Image:
    """按 ``bg → obj → bar`` 直接合成，返回 RGB、自然尺寸的结果。

    页面 ``.score-layers`` 的深色背景不会出现在透明 PNG 中；离线图片使用
    不透明黑色底，保证各层之外的空白与站点展示一致，也避免聊天客户端按
    透明图自行补黑白底。
    """
    missing = [layer for layer in SDVX_LAYER_ORDER if layer not in layers]
    if missing:
        raise SdvxImageError(f"sdvx 谱面缺少图层：{', '.join(missing)}")
    decoded = {layer: _decode_layer(layers[layer], layer) for layer in SDVX_LAYER_ORDER}
    size = decoded["bg"].size
    mismatched = [layer for layer, image in decoded.items() if image.size != size]
    if mismatched:
        details = "、".join(
            f"{layer}={decoded[layer].size[0]}×{decoded[layer].size[1]}"
            for layer in SDVX_LAYER_ORDER
        )
        raise SdvxImageError(f"sdvx 谱面图层尺寸不一致（{details}）")
    canvas = Image.new("RGBA", size, (0, 0, 0, 255))
    for layer in SDVX_LAYER_ORDER:
        canvas.alpha_composite(decoded[layer])
    return canvas.convert("RGB")


def _png_bytes(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _atomic_write(path: Path, data: bytes) -> None:
    """同目录临时文件 + replace，避免中断后把缓存留成半个文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read_meta(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _validators(meta: dict) -> dict[str, tuple[str | None, str | None]]:
    raw = meta.get("validators")
    if not isinstance(raw, dict):
        return {}
    result: dict[str, tuple[str | None, str | None]] = {}
    for layer in SDVX_LAYER_ORDER:
        item = raw.get(layer)
        if isinstance(item, dict):
            etag = item.get("etag")
            modified = item.get("last_modified")
            result[layer] = (
                etag if isinstance(etag, str) and etag else None,
                modified if isinstance(modified, str) and modified else None,
            )
    return result


def _touch_group(directory: Path) -> None:
    for item in directory.iterdir():
        if item.is_file():
            os.utime(item, None)


def _sweep_cache(cap_mb: int, *, protect: str | None = None) -> None:
    """按缓存组（整张谱面）的最近使用时间淘汰；不拆散同一谱面的五份文件。"""
    if cap_mb <= 0:
        return
    root = cache_dir()
    cap = cap_mb * 1024 * 1024
    groups: list[tuple[float, int, Path, list[Path]]] = []
    total = 0
    for child in root.iterdir():
        if not child.is_dir():
            continue
        files = [item for item in child.iterdir() if item.is_file()]
        if not files:
            continue
        size = sum(item.stat().st_size for item in files)
        total += size
        groups.append((max(item.stat().st_mtime for item in files), size, child, files))
    for _, size, child, files in sorted(groups, key=lambda item: item[0]):
        if total <= cap:
            break
        if protect is not None and child.name == protect:
            continue
        for item in files:
            item.unlink(missing_ok=True)
        try:
            child.rmdir()
        except OSError:
            # 与另一请求的清理/写入竞争时不强删目录，文件已经不可用，下次重下。
            logger.debug(f"sdvx 静态图缓存目录暂不能删除：{child}")
        total -= size


async def load_sdvx_preview(
    chart_link: str | None,
    *,
    title: str | None = None,
    designer: str | None = None,
    we_kanji: str | None = None,
) -> SdvxPreview:
    """抓取/更新三层素材并合成 PNG；同谱并发只下载一次。

    WE 的 otoge 链接不再等于站点资源路径，需带曲名/谱师先解析当前 WE id。
    """
    parsed = parse_chart_link(chart_link)
    if parsed is None:
        raise SdvxChartNotAvailableError("该谱面暂无 sdvx 静态图片预览")
    ref = await resolve_chart_ref(
        parsed,
        title=title,
        designer=designer,
        we_kanji=we_kanji,
    )
    lock = _LOCKS.setdefault(ref.cache_key, asyncio.Lock())
    async with lock:
        directory = _ref_dir(ref)
        final_path = directory / _FINAL_NAME
        meta_path = directory / _META_NAME
        layer_paths = {
            layer: directory / _LAYER_FILES[layer] for layer in SDVX_LAYER_ORDER
        }
        complete = final_path.is_file() and all(
            path.is_file() for path in layer_paths.values()
        )
        meta = _read_meta(meta_path) if complete else {}
        validators = _validators(meta) if complete else None
        fetched = await fetch_chart_layers(ref, validators=validators)

        if complete and all(item.not_modified for item in fetched.values()):
            _touch_group(directory)
            _sweep_cache(
                plugin_config.awmc_chart_preview_cache_mb,
                protect=ref.cache_key,
            )
            width = meta.get("width")
            height = meta.get("height")
            if isinstance(width, int) and isinstance(height, int):
                return SdvxPreview(final_path, width, height, cached=True)
            with Image.open(final_path) as image:
                width, height = image.size
            return SdvxPreview(final_path, width, height, cached=True)

        layer_bytes: dict[str, bytes] = {}
        changed = not complete
        for layer in SDVX_LAYER_ORDER:
            item = fetched[layer]
            path = layer_paths[layer]
            if item.not_modified:
                # 只有 complete 时才带条件请求头；304 必须对应已有文件。
                if not path.is_file():
                    raise SdvxImageError(f"sdvx {layer} 缓存缺失但服务端返回 304")
                data = path.read_bytes()
                old = data
            else:
                if item.data is None:
                    raise SdvxImageError(f"sdvx {layer} 拉取结果为空")
                data = item.data
                old = path.read_bytes() if path.is_file() else None
            layer_bytes[layer] = data
            if old != data:
                changed = True

        if changed or not final_path.is_file():
            image = compose_sdvx_layers(layer_bytes)
            final_bytes = _png_bytes(image)
            for layer in SDVX_LAYER_ORDER:
                _atomic_write(layer_paths[layer], layer_bytes[layer])
            _atomic_write(final_path, final_bytes)
            width, height = image.size
        else:
            with Image.open(final_path) as image:
                width, height = image.size

        digest = hashlib.sha256()
        for layer in SDVX_LAYER_ORDER:
            digest.update(layer_bytes[layer])
        meta = {
            "validators": {
                layer: {
                    "etag": fetched[layer].etag,
                    "last_modified": fetched[layer].last_modified,
                }
                for layer in SDVX_LAYER_ORDER
            },
            "digest": digest.hexdigest(),
            "width": width,
            "height": height,
        }
        _atomic_write(
            meta_path,
            json.dumps(meta, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        )
        _touch_group(directory)
        _sweep_cache(plugin_config.awmc_chart_preview_cache_mb, protect=ref.cache_key)
        return SdvxPreview(final_path, width, height, cached=not changed)
