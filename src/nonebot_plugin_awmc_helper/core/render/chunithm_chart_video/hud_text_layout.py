"""落雪 ``hud/textLayout.ts`` 的公开字体布局语义。"""

from __future__ import annotations

from typing import Literal
from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

HUD_NO_PAGE = 0xFF
NATIVE_TEXT_CAPACITY = 2048
_RESERVED = "$<>[]{}"
_REGISTERED_FLAGS = (32, 34)


@dataclass(frozen=True, slots=True)
class HudFont:
    pixel_size: int
    ascent: int
    descent: int
    pages: Sequence[tuple[int, int]]
    codepoints: Sequence[int] | np.ndarray
    origin_x: Sequence[int] | np.ndarray
    origin_y: Sequence[int] | np.ndarray
    advance: Sequence[int] | np.ndarray
    source_x: Sequence[int] | np.ndarray
    source_y: Sequence[int] | np.ndarray
    source_w: Sequence[int] | np.ndarray
    source_h: Sequence[int] | np.ndarray
    page: Sequence[int] | np.ndarray

    def glyph_index(self, codepoint: int) -> int:
        low = 0
        high = len(self.codepoints)
        while low < high:
            middle = (low + high) // 2
            if self.codepoints[middle] < codepoint:
                low = middle + 1
            else:
                high = middle
        if low < len(self.codepoints) and self.codepoints[low] == codepoint:
            return low
        return -1


@dataclass(frozen=True, slots=True)
class HudTextProfile:
    flags: int
    width: float
    height: float
    pivot_x: float
    pivot_y: float
    scale_x: float
    scale_y: float


@dataclass(frozen=True, slots=True)
class HudTextGlyph:
    page: int
    vertices: np.ndarray
    uvs: np.ndarray


@dataclass(frozen=True, slots=True)
class HudTextLayout:
    status: Literal["ready", "unsupported"]
    glyphs: tuple[HudTextGlyph, ...] = ()
    registered: bool = False
    scroll_period: float | None = None
    reason: str | None = None


def _f32(value: float) -> np.float32:
    return np.float32(value)


def _prepare(font: HudFont, text: str) -> list[int] | str:
    if "\r" in text or "\n" in text:
        return "multiline text"
    for char in text:
        code = ord(char)
        if code < 32 or code == 127 or char in _RESERVED:
            return "control, substitution or rich-text token"
    if len(text) >= NATIVE_TEXT_CAPACITY:
        return "native text buffer capacity"
    source: list[int] = []
    for char in text:
        codepoint = ord(char)
        index = font.glyph_index(codepoint) if codepoint <= 0xFFFF else -1
        if index < 0:
            return f"missing glyph U+{codepoint:X}"
        glyph_page = font.page[index]
        if glyph_page != HUD_NO_PAGE:
            if glyph_page >= len(font.pages):
                return "glyph crop outside its atlas"
            width, height = font.pages[glyph_page]
            if (
                font.source_x[index] + font.source_w[index] > width
                or font.source_y[index] + font.source_h[index] > height
            ):
                return "glyph crop outside its atlas"
        source.append(index)
    return source


def _finish_layout(
    glyphs: list[HudTextGlyph],
    registered: bool,
) -> HudTextLayout:
    if registered:
        pages: list[int] = []
        for glyph in glyphs:
            if glyph.page not in pages:
                pages.insert(0, glyph.page)
        glyphs = [glyph for page in pages for glyph in glyphs if glyph.page == page]
    return HudTextLayout("ready", tuple(glyphs), registered)


def _unsupported(reason: str) -> tuple[float, HudTextLayout]:
    return 0.0, HudTextLayout("unsupported", reason=reason)


def _layout_line(
    profile: HudTextProfile,
    font: HudFont,
    source: Sequence[int],
    uv_bias: float,
    registered: bool,
    natural_width: bool = False,
) -> tuple[float, HudTextLayout]:
    scale_x = _f32(profile.scale_x)
    scale_y = _f32(profile.scale_y)

    def edge(index: int) -> float:
        if font.page[index] == HUD_NO_PAGE:
            return 0.0
        return float(font.origin_x[index] + font.source_w[index])

    advance = _f32(0)
    measured = _f32(0)
    for index in source:
        measured = _f32(advance + _f32(edge(index) * scale_x))
        advance = _f32(advance + _f32(font.advance[index] * scale_x))
    if measured > profile.width and not natural_width:
        if profile.flags & 1:
            return _unsupported("unscaled overflow/wrapping")
        scale_x = _f32(
            _f32(_f32(scale_x * _f32(profile.width)) / measured) * _f32(0.999)
        )
    height = _f32(font.pixel_size * scale_y)
    if height > profile.height:
        return _unsupported("line exceeds source height")
    right = _f32(0)
    advance = _f32(0)
    for index in source:
        right = _f32(advance + _f32(edge(index) * scale_x))
        if right > profile.width and not natural_width:
            return _unsupported("glyph overflow/wrapping")
        advance = _f32(advance + _f32(font.advance[index] * scale_x))
    horizontal = (profile.flags & 12) >> 2
    if horizontal == 1:
        x = _f32(int(_f32(_f32(profile.width - right) * _f32(0.5))))
    elif horizontal == 2:
        x = _f32(profile.width - right)
    else:
        x = _f32(0)
    vertical = (profile.flags & 48) >> 4
    if vertical == 1:
        baseline = _f32(int(_f32(_f32(profile.height - height) * _f32(0.5))))
    elif vertical == 2:
        baseline = _f32(profile.height - height)
    else:
        baseline = _f32(0)
    glyphs: list[HudTextGlyph] = []
    y = height
    pivot_x = _f32(profile.pivot_x)
    pivot_y = _f32(profile.pivot_y)
    effective_x = _f32(_f32(scale_x / _f32(profile.scale_x)) * _f32(profile.scale_x))
    for index in source:
        page = font.page[index]
        if page != HUD_NO_PAGE:
            atlas_width, atlas_height = font.pages[page]
            origin_x = font.origin_x[index]
            origin_y = font.origin_y[index]
            source_x = font.source_x[index]
            source_y = font.source_y[index]
            source_w = font.source_w[index]
            source_h = font.source_h[index]
            left = _f32(_f32(x + _f32((origin_x - 1) * effective_x)) - pivot_x)
            glyph_top = _f32(y + _f32((-origin_y - font.descent + 2) * scale_y))
            top = _f32(glyph_top + _f32(baseline - pivot_y))
            right_edge = _f32(
                _f32(
                    _f32((source_w + 2) * effective_x)
                    + _f32(x + _f32((origin_x - 1) * effective_x))
                )
                - pivot_x
            )
            bottom = _f32(
                _f32(_f32((source_h + 2) * scale_y) + glyph_top)
                + _f32(baseline - pivot_y)
            )
            inverse_w = _f32(1 / atlas_width)
            inverse_h = _f32(1 / atlas_height)
            bias = _f32(uv_bias)
            u0 = _f32(_f32((source_x - 1) * inverse_w) + bias)
            v0 = _f32(_f32((source_y - 1) * inverse_h) + bias)
            u1 = _f32(_f32((source_x + source_w + 1) * inverse_w) + bias)
            v1 = _f32(_f32((source_y + source_h + 1) * inverse_h) + bias)
            glyphs.append(
                HudTextGlyph(
                    page=page,
                    vertices=np.asarray(
                        [
                            [right_edge, top, 0],
                            [left, top, 0],
                            [left, bottom, 0],
                            [right_edge, bottom, 0],
                            [right_edge, top, 0],
                            [left, bottom, 0],
                        ],
                        dtype=np.float32,
                    ),
                    uvs=np.asarray(
                        [
                            [u1, v0],
                            [u0, v0],
                            [u0, v1],
                            [u1, v1],
                            [u1, v0],
                            [u0, v1],
                        ],
                        dtype=np.float32,
                    ),
                )
            )
        x = _f32(x + _f32(font.advance[index] * scale_x))
    return float(measured), _finish_layout(glyphs, registered)


def layout_hud_text_line(
    profile: HudTextProfile,
    font: HudFont,
    text: str,
    registered: bool,
) -> HudTextLayout:
    """布局普通文本槽或带四全角空格周期的 registered 标题。"""
    source = _prepare(font, text)
    if isinstance(source, str):
        return HudTextLayout("unsupported", reason=source)
    if not registered:
        return _layout_line(
            profile,
            font,
            source,
            float(_f32(0.00001)),
            False,
        )[1]
    if profile.flags not in _REGISTERED_FLAGS:
        return HudTextLayout(
            "unsupported",
            reason="registered title/artist alignment profile",
        )
    measured, line = _layout_line(
        profile,
        font,
        source,
        0.0,
        True,
        True,
    )
    if line.status != "ready" or measured <= profile.width:
        return line
    space = font.glyph_index(0x3000)
    if space < 0:
        return HudTextLayout(
            "unsupported",
            reason="missing full-width scroll separator",
        )
    repeated_width, repeated = _layout_line(
        profile,
        font,
        [*source, space, space, space, space, *source],
        0.0,
        True,
        True,
    )
    if repeated.status == "ready":
        repeated = HudTextLayout(
            "ready",
            repeated.glyphs,
            repeated.registered,
            float(_f32(repeated_width - measured)),
        )
    return repeated


def layout_hud_tag_line(
    profile: HudTextProfile,
    font: HudFont,
    text: str,
    cell: float,
) -> HudTextLayout:
    """按等宽 cell 布局 tag 文本，不做自动缩放。"""
    source = _prepare(font, text)
    if isinstance(source, str):
        return HudTextLayout("unsupported", reason=source)
    scale_x = _f32(profile.scale_x)
    scale_y = _f32(profile.scale_y)
    advance = _f32(0)
    for _index in source:
        advance = _f32(advance + _f32(cell * scale_x))
    if advance > profile.width:
        return HudTextLayout("unsupported", reason="wrapped monospaced line")
    height = _f32(font.pixel_size * scale_y)
    if height > profile.height:
        return HudTextLayout(
            "unsupported",
            reason="line exceeds source height",
        )
    horizontal = (profile.flags & 12) >> 2
    if horizontal == 1:
        x = _f32(int(_f32(_f32(profile.width - advance) * _f32(0.5))))
    elif horizontal == 2:
        x = _f32(profile.width - advance)
    else:
        x = _f32(0)
    vertical = (profile.flags & 48) >> 4
    if vertical == 1:
        baseline = _f32(int(_f32(_f32(profile.height - height) * _f32(0.5))))
    elif vertical == 2:
        baseline = _f32(profile.height - height)
    else:
        baseline = _f32(0)
    uv_bias = _f32(0.00001)
    pivot_x = _f32(profile.pivot_x)
    pivot_y = _f32(profile.pivot_y)
    glyphs: list[HudTextGlyph] = []
    for index in source:
        page = font.page[index]
        if page != HUD_NO_PAGE:
            atlas_width, atlas_height = font.pages[page]
            origin_x = _f32(
                x + _f32(_f32(cell - font.advance[index]) * _f32(0.5)) * scale_x
            )
            glyph_top = _f32(
                height + _f32((-font.origin_y[index] - font.descent + 2) * scale_y)
            )
            top = _f32(glyph_top + _f32(baseline - pivot_y))
            left = _f32(
                _f32(origin_x + _f32((font.origin_x[index] - 1) * scale_x)) - pivot_x
            )
            right_edge = _f32(
                _f32(
                    _f32((font.source_w[index] + 2) * scale_x)
                    + _f32(origin_x + _f32((font.origin_x[index] - 1) * scale_x))
                )
                - pivot_x
            )
            bottom = _f32(
                _f32(_f32((font.source_h[index] + 2) * scale_y) + glyph_top)
                + _f32(baseline - pivot_y)
            )
            inverse_w = _f32(1 / atlas_width)
            inverse_h = _f32(1 / atlas_height)
            u0 = _f32(_f32((font.source_x[index] - 1) * inverse_w) + uv_bias)
            v0 = _f32(_f32((font.source_y[index] - 1) * inverse_h) + uv_bias)
            u1 = _f32(
                _f32((font.source_x[index] + font.source_w[index] + 1) * inverse_w)
                + uv_bias
            )
            v1 = _f32(
                _f32((font.source_y[index] + font.source_h[index] + 1) * inverse_h)
                + uv_bias
            )
            glyphs.append(
                HudTextGlyph(
                    page=page,
                    vertices=np.asarray(
                        [
                            [right_edge, top, 0],
                            [left, top, 0],
                            [left, bottom, 0],
                            [right_edge, bottom, 0],
                            [right_edge, top, 0],
                            [left, bottom, 0],
                        ],
                        dtype=np.float32,
                    ),
                    uvs=np.asarray(
                        [
                            [u1, v0],
                            [u0, v0],
                            [u0, v1],
                            [u1, v1],
                            [u1, v0],
                            [u0, v1],
                        ],
                        dtype=np.float32,
                    ),
                )
            )
        x = _f32(x + _f32(cell * scale_x))
    return _finish_layout(glyphs, True)


__all__ = [
    "HUD_NO_PAGE",
    "NATIVE_TEXT_CAPACITY",
    "HudFont",
    "HudTextGlyph",
    "HudTextLayout",
    "HudTextProfile",
    "layout_hud_tag_line",
    "layout_hud_text_line",
]
