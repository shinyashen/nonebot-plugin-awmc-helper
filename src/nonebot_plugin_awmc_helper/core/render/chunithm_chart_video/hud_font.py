"""落雪 ``hud/hudFont.ts`` 的 HUD 位图字体解码合同。"""

from __future__ import annotations

from typing import Any
from collections.abc import Mapping

import numpy as np

from .hud_text_layout import HudFont

HUD_FONT_GLYPH_BYTES = 19


def _field(record: Any, snake: str, camel: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        return record.get(snake, record.get(camel, default))
    return getattr(record, snake, getattr(record, camel, default))


def decode_hud_font(meta: Any, scene_bytes: bytes) -> HudFont:
    """按固定 19 字节列布局解码字体并返回排序后的 codepoint 数组。"""
    count = _field(meta, "count", "count")
    offset = _field(meta, "offset", "offset")
    pixel_size = _field(meta, "pixel_size", "pixelSize")
    ascent = _field(meta, "ascent", "ascent")
    descent = _field(meta, "descent", "descent")
    pages_raw = _field(meta, "pages", "pages")
    if (
        type(count) is not int
        or count < 0
        or type(offset) is not int
        or offset < 0
        or type(pixel_size) is not int
        or type(ascent) is not int
        or type(descent) is not int
        or not isinstance(pages_raw, (list, tuple))
    ):
        raise ValueError("HUD font metadata is invalid")
    end = offset + count * HUD_FONT_GLYPH_BYTES
    if end > len(scene_bytes):
        raise ValueError("HUD font columns are outside the scene")

    def column(at: int, width: int) -> bytes:
        start = offset + at * count
        return scene_bytes[start : start + width * count]

    codepoints = np.frombuffer(column(0, 4), dtype="<u4").copy()
    origin_x = np.frombuffer(column(4, 2), dtype="<i2").copy()
    origin_y = np.frombuffer(column(6, 2), dtype="<i2").copy()
    advance = np.frombuffer(column(8, 2), dtype="<i2").copy()
    source_x = np.frombuffer(column(10, 2), dtype="<u2").copy()
    source_y = np.frombuffer(column(12, 2), dtype="<u2").copy()
    source_w = np.frombuffer(column(14, 2), dtype="<u2").copy()
    source_h = np.frombuffer(column(16, 2), dtype="<u2").copy()
    page = np.frombuffer(column(18, 1), dtype="u1").copy()
    pages: list[tuple[int, int]] = []
    for raw in pages_raw:
        width = _field(raw, "width", "width")
        height = _field(raw, "height", "height")
        if type(width) is not int or type(height) is not int:
            raise ValueError("HUD font page dimensions are invalid")
        pages.append((width, height))
    return HudFont(
        pixel_size=pixel_size,
        ascent=ascent,
        descent=descent,
        pages=tuple(pages),
        codepoints=codepoints,
        origin_x=origin_x,
        origin_y=origin_y,
        advance=advance,
        source_x=source_x,
        source_y=source_y,
        source_w=source_w,
        source_h=source_h,
        page=page,
    )


__all__ = ["HUD_FONT_GLYPH_BYTES", "decode_hud_font"]
