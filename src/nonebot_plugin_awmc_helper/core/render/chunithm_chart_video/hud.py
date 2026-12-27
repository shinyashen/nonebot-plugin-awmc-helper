"""中二 HUD pack 的 CPU 语义合成。

HUD pack 使用 1920×1080 界面坐标。固定 slot 缓存为裁剪图层，动态 zero/clear/
gauge/stock/number/text 按 pack slot 顺序逐帧合成；位图字体、secondary texture、
混合状态和 gauge 规则均对应参考引擎的 ``hudScene`` / ``hudRenderer``。
"""

from __future__ import annotations

import io
import math
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np
from PIL import Image, ImageFont

from .pack import Pack
from .hud_identity import apply_hud_identity

HUD_VIEW_WIDTH = 1920
HUD_VIEW_HEIGHT = 1080
HUD_VERTICES = 6
_QUAD = (0, 1, 2, 2, 1, 3)
_MSAA_SAMPLE_OFFSETS = ((0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75))


@dataclass(frozen=True, slots=True)
class HudChartInfo:
    """HUD 固定区域所需的歌曲元数据。"""

    title: str
    artist: str
    difficulty: str
    level: str
    speed_row: int = 28
    raw_level: int | None = None
    level_decimal: int = 0
    ex_type: int = 0
    star_dif_type: int | None = None
    worlds_end_tag: str | None = None
    mirror: bool = False


@dataclass(frozen=True, slots=True)
class _Material:
    texture: int
    blend: int
    min_nearest: bool
    mag_nearest: bool
    wrap_u: bool
    wrap_v: bool
    secondary_texture: int = -1
    secondary_blend_mode: int = 0
    secondary_min_nearest: bool = False
    secondary_mag_nearest: bool = False
    secondary_wrap_u: bool = True
    secondary_wrap_v: bool = True


@dataclass(frozen=True, slots=True)
class _HudTexture:
    """HUD texture pixels and sampler defaults."""

    pixels: np.ndarray
    luminance_alpha: bool = False

    @property
    def width(self) -> int:
        return int(self.pixels.shape[1])

    @property
    def height(self) -> int:
        return int(self.pixels.shape[0])


@dataclass(frozen=True, slots=True)
class _NumberRun:
    value: int
    measured_width: int
    references: tuple[int, ...]
    vertices: np.ndarray


@dataclass(frozen=True, slots=True)
class _TextGlyph:
    page: int
    vertices: np.ndarray
    uvs: np.ndarray


@dataclass(frozen=True, slots=True)
class _TextLayout:
    glyphs: tuple[_TextGlyph, ...]
    registered: bool
    scroll_period: float | None = None


@dataclass(frozen=True, slots=True)
class _HudFont:
    """HUD pack 的位图字体列；每 glyph 固定占 19 字节。"""

    pixel_size: int
    ascent: int
    descent: int
    pages: tuple[tuple[int, int], ...]
    codepoints: np.ndarray
    origin_x: np.ndarray
    origin_y: np.ndarray
    advance: np.ndarray
    source_x: np.ndarray
    source_y: np.ndarray
    source_w: np.ndarray
    source_h: np.ndarray
    page: np.ndarray

    def glyph_index(self, codepoint: int) -> int:
        index = int(np.searchsorted(self.codepoints, codepoint))
        if index < len(self.codepoints) and int(self.codepoints[index]) == codepoint:
            return index
        return -1


def _primitive_columns(count: int) -> Mapping[str, tuple[int, int]]:
    positions = (0, count * 18 * 4)
    uvs = (positions[1], positions[1] + count * 12 * 4)
    secondary = (uvs[1], uvs[1] + count * 12 * 4)
    multiply = (secondary[1], secondary[1] + count * 24)
    add = (multiply[1], multiply[1] + count * 24)
    materials = (add[1], add[1] + count * 2)
    return {
        "positions": positions,
        "uvs": uvs,
        "secondary": secondary,
        "multiply": multiply,
        "add": add,
        "materials": materials,
    }


def _load_texture_image(
    source: Mapping[str, Any],
    scene_bytes: bytes,
    texture_files: Mapping[str, bytes],
    *,
    width: int,
    height: int,
    owner: str,
) -> _HudTexture:
    """按上游 ``loadHudTextureImages`` 读取 file、encoded 或 packed 纹理。"""
    kind = source.get("kind")
    if kind == "packed":
        offset = source.get("offset")
        length = source.get("length")
        if type(offset) is not int or type(length) is not int:
            raise ValueError(f"HUD 纹理 {owner} 缺少 offset/length")
        if offset < 0 or length <= 0 or offset + length > len(scene_bytes):
            raise ValueError(f"HUD 纹理 {owner} 越界")
        raw = scene_bytes[offset : offset + length]
        expected = width * height * 4
        if length != expected:
            raise ValueError(
                f"HUD packed 纹理 {owner} 大小不匹配：{length} != {expected}"
            )
        return _HudTexture(np.frombuffer(raw, dtype="u1").reshape(height, width, 4))
    if kind == "encoded":
        offset = source.get("offset")
        length = source.get("length")
        if type(offset) is not int or type(length) is not int:
            raise ValueError(f"HUD 纹理 {owner} 缺少 offset/length")
        if offset < 0 or length <= 0 or offset + length > len(scene_bytes):
            raise ValueError(f"HUD 纹理 {owner} 越界")
        raw = scene_bytes[offset : offset + length]
    elif kind == "file":
        url = source.get("url")
        if not isinstance(url, str) or not url:
            raise ValueError(f"HUD 纹理 {owner} 缺少文件 URL")
        raw = texture_files.get(url)
        if raw is None:
            raise ValueError(f"HUD 纹理 {owner} 的发布文件未加载：{url}")
        if not raw:
            raise ValueError(f"HUD 纹理 {owner} 的发布文件为空：{url}")
    else:
        raise ValueError(f"HUD 纹理 {owner} 使用不支持的来源")
    try:
        image = Image.open(io.BytesIO(raw)).convert("RGBA")
    except (OSError, ValueError) as exc:
        raise ValueError(f"HUD 纹理 {owner} 不是可解码图片") from exc
    if image.size != (width, height):
        raise ValueError(
            f"HUD 纹理 {owner} 尺寸不匹配：{image.size} != {(width, height)}"
        )
    return _HudTexture(np.asarray(image, dtype="u1"))


def _choice_variant(slot: Mapping[str, Any], value: str) -> tuple[int, int]:
    variants = slot.get("variants")
    selected = variants.get(value) if isinstance(variants, Mapping) else None
    if (
        not isinstance(selected, list)
        or len(selected) != 2
        or type(selected[0]) is not int
        or type(selected[1]) is not int
    ):
        raise ValueError(f"HUD choice {slot.get('key')}={value} 缺少变体")
    return selected[0], selected[1]


def _f32(value: Any) -> np.float32:
    return np.float32(float(value))


def _prepare_text(font: _HudFont, text: str) -> list[int] | None:
    """Port of the upstream font preparation and glyph-atlas bounds checks."""
    if "\r" in text or "\n" in text or len(text) >= 2048:
        return None
    reserved = "$<>[]{}"
    source: list[int] = []
    for char in text:
        codepoint = ord(char)
        if codepoint < 32 or codepoint == 127 or char in reserved:
            return None
        index = font.glyph_index(codepoint) if codepoint <= 0xFFFF else -1
        if index < 0:
            return None
        page = int(font.page[index])
        if page != 0xFF:
            if page >= len(font.pages):
                return None
            width, height = font.pages[page]
            if (
                int(font.source_x[index]) + int(font.source_w[index]) > width
                or int(font.source_y[index]) + int(font.source_h[index]) > height
            ):
                return None
        source.append(index)
    return source


def _finish_layout(
    glyphs: list[_TextGlyph],
    registered: bool,
) -> _TextLayout:
    if registered:
        pages: list[int] = []
        for glyph in glyphs:
            if glyph.page not in pages:
                pages.insert(0, glyph.page)
        glyphs = [glyph for page in pages for glyph in glyphs if glyph.page == page]
    return _TextLayout(tuple(glyphs), registered)


def _layout_text_line(
    profile: Mapping[str, Any],
    font: _HudFont,
    source: list[int],
    uv_bias: float,
    registered: bool,
    natural_width: bool = False,
) -> tuple[float, _TextLayout] | None:
    scale_x = _f32(float(profile.get("scaleX", 1.0)))
    scale_y = _f32(float(profile.get("scaleY", 1.0)))
    box_width = _f32(float(profile.get("width", 0.0)))
    box_height = _f32(float(profile.get("height", 0.0)))
    flags = int(profile.get("flags", 0))

    def edge(index: int) -> int:
        page = int(font.page[index])
        return (
            0 if page == 0xFF else int(font.origin_x[index]) + int(font.source_w[index])
        )

    advance = _f32(0)
    measured = _f32(0)
    for index in source:
        measured = _f32(advance + _f32(edge(index) * scale_x))
        advance = _f32(advance + _f32(font.advance[index] * scale_x))
    if measured > box_width and not natural_width:
        if flags & 1:
            return None
        scale_x = _f32(_f32(_f32(scale_x * box_width) / measured) * _f32(0.999))
    height = _f32(font.pixel_size * scale_y)
    if height > box_height:
        return None
    right = _f32(0)
    advance = _f32(0)
    for index in source:
        right = _f32(advance + _f32(edge(index) * scale_x))
        if right > box_width and not natural_width:
            return None
        advance = _f32(advance + _f32(font.advance[index] * scale_x))
    horizontal = (flags & 12) >> 2
    if horizontal == 1:
        x = _f32(int(_f32((box_width - right) * _f32(0.5))))
    elif horizontal == 2:
        x = _f32(box_width - right)
    else:
        x = _f32(0)
    vertical = (flags & 48) >> 4
    if vertical == 1:
        baseline = _f32(int(_f32((box_height - height) * _f32(0.5))))
    elif vertical == 2:
        baseline = _f32(box_height - height)
    else:
        baseline = _f32(0)
    pivot_x = _f32(float(profile.get("pivotX", 0.0)))
    pivot_y = _f32(float(profile.get("pivotY", 0.0)))
    original_scale_x = _f32(float(profile.get("scaleX", 1.0)))
    effective_x = _f32(_f32(scale_x / original_scale_x) * original_scale_x)
    glyphs: list[_TextGlyph] = []
    y = height
    for index in source:
        page = int(font.page[index])
        if page != 0xFF:
            atlas_width, atlas_height = font.pages[page]
            origin_x = int(font.origin_x[index])
            origin_y = int(font.origin_y[index])
            source_x = int(font.source_x[index])
            source_y = int(font.source_y[index])
            source_w = int(font.source_w[index])
            source_h = int(font.source_h[index])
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
            inv_w = _f32(1 / atlas_width)
            inv_h = _f32(1 / atlas_height)
            bias = _f32(uv_bias)
            u0 = _f32(_f32((source_x - 1) * inv_w) + bias)
            v0 = _f32(_f32((source_y - 1) * inv_h) + bias)
            u1 = _f32(_f32((source_x + source_w + 1) * inv_w) + bias)
            v1 = _f32(_f32((source_y + source_h + 1) * inv_h) + bias)
            glyphs.append(
                _TextGlyph(
                    page=page,
                    vertices=np.array(
                        [
                            [right_edge, top, 0],
                            [left, top, 0],
                            [left, bottom, 0],
                            [right_edge, bottom, 0],
                            [right_edge, top, 0],
                            [left, bottom, 0],
                        ],
                        dtype="f4",
                    ),
                    uvs=np.array(
                        [
                            [u1, v0],
                            [u0, v0],
                            [u0, v1],
                            [u1, v1],
                            [u1, v0],
                            [u0, v1],
                        ],
                        dtype="f4",
                    ),
                )
            )
        x = _f32(x + _f32(font.advance[index] * scale_x))
    return float(measured), _finish_layout(glyphs, registered)


def _layout_hud_text_line(
    profile: Mapping[str, Any],
    font: _HudFont,
    text: str,
    registered: bool,
) -> _TextLayout | None:
    source = _prepare_text(font, text)
    if source is None:
        return None
    if not registered:
        result = _layout_text_line(
            profile,
            font,
            source,
            float(_f32(0.00001)),
            False,
        )
        return result[1] if result is not None else None
    if int(profile.get("flags", 0)) not in {32, 34}:
        return None
    line = _layout_text_line(profile, font, source, 0.0, True, True)
    if line is None:
        return None
    measured, layout = line
    if measured <= float(profile.get("width", 0.0)):
        return layout
    space = font.glyph_index(0x3000)
    if space < 0:
        return None
    repeated = _layout_text_line(
        profile,
        font,
        [*source, space, space, space, space, *source],
        0.0,
        True,
        True,
    )
    if repeated is None:
        return None
    repeated_width, repeated_layout = repeated
    return _TextLayout(
        repeated_layout.glyphs,
        True,
        float(_f32(repeated_width - measured)),
    )


def _layout_hud_tag_line(
    profile: Mapping[str, Any],
    font: _HudFont,
    text: str,
    cell: float,
) -> _TextLayout | None:
    source = _prepare_text(font, text)
    if source is None:
        return None
    scale_x = _f32(float(profile.get("scaleX", 1.0)))
    scale_y = _f32(float(profile.get("scaleY", 1.0)))
    box_width = _f32(float(profile.get("width", 0.0)))
    box_height = _f32(float(profile.get("height", 0.0)))
    advance = _f32(0)
    for _index in source:
        advance = _f32(advance + _f32(_f32(cell) * scale_x))
    if advance > box_width:
        return None
    height = _f32(font.pixel_size * scale_y)
    if height > box_height:
        return None
    flags = int(profile.get("flags", 0))
    horizontal = (flags & 12) >> 2
    if horizontal == 1:
        x = _f32(int(_f32((box_width - advance) * _f32(0.5))))
    elif horizontal == 2:
        x = _f32(box_width - advance)
    else:
        x = _f32(0)
    vertical = (flags & 48) >> 4
    if vertical == 1:
        baseline = _f32(int(_f32((box_height - height) * _f32(0.5))))
    elif vertical == 2:
        baseline = _f32(box_height - height)
    else:
        baseline = _f32(0)
    pivot_x = _f32(float(profile.get("pivotX", 0.0)))
    pivot_y = _f32(float(profile.get("pivotY", 0.0)))
    uv_bias = _f32(0.00001)
    glyphs: list[_TextGlyph] = []
    for index in source:
        page = int(font.page[index])
        if page != 0xFF:
            atlas_width, atlas_height = font.pages[page]
            origin_x = _f32(
                x + _f32(_f32(_f32(cell) - font.advance[index]) * _f32(0.5)) * scale_x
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
            inv_w = _f32(1 / atlas_width)
            inv_h = _f32(1 / atlas_height)
            u0 = _f32(_f32((font.source_x[index] - 1) * inv_w) + uv_bias)
            v0 = _f32(_f32((font.source_y[index] - 1) * inv_h) + uv_bias)
            u1 = _f32(
                _f32((font.source_x[index] + font.source_w[index] + 1) * inv_w)
                + uv_bias
            )
            v1 = _f32(
                _f32((font.source_y[index] + font.source_h[index] + 1) * inv_h)
                + uv_bias
            )
            glyphs.append(
                _TextGlyph(
                    page,
                    np.array(
                        [
                            [right_edge, top, 0],
                            [left, top, 0],
                            [left, bottom, 0],
                            [right_edge, bottom, 0],
                            [right_edge, top, 0],
                            [left, bottom, 0],
                        ],
                        dtype="f4",
                    ),
                    np.array(
                        [
                            [u1, v0],
                            [u0, v0],
                            [u0, v1],
                            [u1, v1],
                            [u1, v0],
                            [u0, v1],
                        ],
                        dtype="f4",
                    ),
                )
            )
        x = _f32(x + _f32(_f32(cell) * scale_x))
    return _finish_layout(glyphs, True)


def _layout_hud_digits(
    profile: Mapping[str, Any],
    value: int,
) -> _NumberRun:
    digits = profile.get("digits")
    flags = profile.get("flags")
    group_size = profile.get("groupSize")
    reference_count = profile.get("referenceCount")
    if (
        type(digits) is not int
        or not 1 <= digits <= 9
        or type(flags) is not int
        or type(group_size) is not int
        or type(reference_count) is not int
    ):
        raise ValueError("HUD number profile 不合法")
    if not isinstance(value, int) or value < 0 or value > 0x7FFFFFFF:
        raise ValueError("HUD number 必须是 nonnegative int32")
    shown = min(value, 10**digits - 1)
    digit_count = 1 if shown == 0 else len(str(shown))
    width_count = digits if flags & 4 else digit_count
    chars: list[int] = []
    if flags & 2 and group_size > 0:
        text = f"{shown:,}"
        chars = [ord(char) - 48 if char.isdigit() else 10 for char in text]
    else:
        text = str(shown).rjust(width_count, "0")
        chars = [ord(char) - 48 for char in text]
    digit_width = float(profile.get("digitWidth", 0.0))
    punctuation_width = float(profile.get("punctuationWidth", 0.0))
    spacing = float(profile.get("spacing", 0.0))
    measured = _f32(0)
    for index, char in enumerate(chars):
        if char == 10:
            measured = _f32(measured + punctuation_width)
        else:
            measured = _f32(measured + digit_width)
            if index < len(chars) - 1:
                measured = _f32(measured + spacing)
    measured_width = math.ceil(float(measured))
    pivot_x = float(profile.get("pivotX", 0.0))
    pivot_y = float(profile.get("pivotY", 0.0))
    x = _f32(-pivot_x)
    available = _f32(float(profile.get("width", 0.0)) - _f32(measured_width))
    layout_flags = int(profile.get("layoutFlags", 0))
    if (layout_flags & 12) == 4:
        x = _f32(_f32(available * _f32(0.5)) + x)
    elif (layout_flags & 12) == 8:
        x = _f32(x + available)
    digit_height = float(profile.get("digitHeight", 0.0))
    punctuation_height = float(profile.get("punctuationHeight", 0.0))
    digit_y = pivot_y
    comma_y = float(
        _f32(
            -_f32(
                _f32(_f32(digit_height - punctuation_height) + _f32(-pivot_y))
                - float(profile.get("commaOffsetY", 0.0))
            )
        )
    )
    references = [0] * len(chars)
    vertices = np.empty((len(chars), 4, 3), dtype="f4")
    comma_reference = int(profile.get("commaReference", 10))
    for text_index, char in enumerate(chars):
        comma = char == 10
        reference = comma_reference if comma else char
        if reference < 0 or reference >= reference_count:
            raise ValueError(f"HUD number profile 缺少 glyph {char}")
        width = punctuation_width if comma else digit_width
        height = punctuation_height if comma else digit_height
        y = comma_y if comma else digit_y
        bottom = _f32(y - height)
        right = _f32(x + width)
        slot = len(chars) - 1 - text_index
        references[slot] = reference
        vertices[slot] = np.array(
            [
                [x, y, 0],
                [x, bottom, 0],
                [right, y, 0],
                [right, bottom, 0],
            ],
            dtype="f4",
        )
        x = right
        if text_index < len(chars) - 1 and chars[text_index + 1] != 10:
            x = _f32(x + spacing)
    return _NumberRun(value, measured_width, tuple(references), vertices)


@dataclass(frozen=True, slots=True)
class _GaugeState:
    value: float
    animation_frame: float
    stock_count: int
    clear: bool


def _resolve_hud_gauge(value: float, limit: float) -> _GaugeState:
    capacities = (12000,) * 20
    fixed_scale = 100
    if not math.isfinite(value) or value < 0 or value > limit:
        raise ValueError("HUD gauge 越界")
    if not math.isfinite(limit) or limit <= 0:
        raise ValueError("HUD gaugeLimit 不合法")
    fixed_value = math.trunc(value * fixed_scale)
    maximum_fixed = capacities[0] * fixed_scale
    if limit * fixed_scale != maximum_fixed:
        raise ValueError("HUD gaugeLimit 与容量规则不一致")
    remainder = fixed_value
    stock_count = 0
    for capacity in capacities:
        capacity_fixed = capacity * fixed_scale
        if remainder < capacity_fixed:
            break
        remainder -= capacity_fixed
        stock_count += 1
    full = stock_count > 0
    remainder_whole = math.trunc(remainder / fixed_scale)
    scale = _f32(1000 / capacities[min(stock_count, 0)])
    animation_frame = (
        1000.0
        if full
        else float(_f32(max(0, min(1000, remainder_whole * float(scale)))))
    )
    return _GaugeState(
        value=value,
        animation_frame=animation_frame,
        stock_count=stock_count,
        clear=fixed_value >= 1_200_000,
    )


class HudOverlay:
    """把 HUD pack 合成为 RGBA 图层。"""

    def __init__(
        self,
        pack: Pack,
        chart: HudChartInfo,
        *,
        jacket: bytes | None = None,
        width: int = 1280,
        height: int = 720,
        identity_player_name: str = "",
        identity_avatar_png: bytes | None = None,
        identity_font_path: str | None = None,
        texture_files: Mapping[str, bytes] | None = None,
    ) -> None:
        entry = pack.entries.get("hud/scene")
        if entry is None:
            raise ValueError("HUD pack 缺少 hud/scene")
        self._scene = pack.read("hud/scene")
        self._meta = entry.meta
        self._texture_files = dict(texture_files or {})
        self.chart = chart
        self.width = width
        self.height = height
        self._identity_player_name = identity_player_name
        self._identity_avatar_png = identity_avatar_png
        self._identity_font: ImageFont.FreeTypeFont | None = None
        if identity_player_name:
            if identity_font_path is None:
                raise ValueError("覆盖 HUD 玩家名需要字体文件")
            try:
                self._identity_font = ImageFont.truetype(
                    identity_font_path,
                    max(12, round(32 * height / 1080)),
                )
            except OSError as exc:
                raise ValueError("无法加载 HUD 玩家名字体") from exc
        self._textures = self._decode_textures(jacket)
        self._materials = self._decode_materials()
        self._primitive = self._decode_primitives()
        self._fonts = self._decode_fonts()
        self._level_mode, self._level_value = self._resolve_level()
        self._choices = {
            "difficulty": self.chart.difficulty.upper(),
            # HudChartInfo 总会提供镜像开关；上游 String(false) 选择 "false"
            # 并绘制 OFF，只有未提供开关时才选择 "none"。
            "mirror": "true" if self.chart.mirror else "false",
            "speed": str(self.chart.speed_row),
            "level": self._level_mode,
            "jacket": "jacket" if jacket is not None else "none",
            "stock": "0",
        }
        self._validate_choices()
        self._static_ranges = self._build_static_ranges()
        self._text_layouts = self._prepare_text_layouts()

    def _decode_textures(self, jacket: bytes | None) -> tuple[_HudTexture | None, ...]:
        textures = self._meta.get("textures")
        if not isinstance(textures, list):
            raise ValueError("HUD scene 缺少 textures")
        result: list[_HudTexture | None] = []
        for index, raw in enumerate(textures):
            if not isinstance(raw, Mapping):
                raise ValueError(f"HUD 纹理 {index} 不是对象")
            width = raw.get("width")
            height = raw.get("height")
            if type(width) is not int or type(height) is not int:
                raise ValueError(f"HUD 纹理 {index} 尺寸不合法")
            luminance_alpha = raw.get("channels") == "luminance-alpha"
            source = raw.get("source")
            if isinstance(source, Mapping) and source.get("kind") == "jacket":
                texture = None
                if jacket:
                    try:
                        image = Image.open(io.BytesIO(jacket)).convert("RGBA")
                    except (OSError, ValueError) as exc:
                        raise ValueError("HUD 曲绘不是可解码图片") from exc
                    if image.size != (width, height):
                        raise ValueError(
                            f"HUD 曲绘尺寸不匹配：{image.size} != {(width, height)}"
                        )
                    texture = _HudTexture(np.asarray(image, dtype="u1"))
                result.append(texture)
            elif isinstance(source, Mapping):
                texture = _load_texture_image(
                    source,
                    self._scene,
                    self._texture_files,
                    width=width,
                    height=height,
                    owner=str(raw.get("id", index)),
                )
                pixels = texture.pixels
                if luminance_alpha:
                    # RG8 上传后由 shader 展开为 RRRG；在 CPU 合成里等价于保留
                    # R 通道为灰度、A 通道为透明度，并把 G/B 也写成该灰度。
                    pixels = pixels.copy()
                    pixels[..., 1] = pixels[..., 0]
                    pixels[..., 2] = pixels[..., 0]
                result.append(_HudTexture(pixels, luminance_alpha=luminance_alpha))
            else:
                raise ValueError(f"HUD 纹理 {index} 缺少来源")
        return tuple(result)

    def _decode_materials(self) -> list[_Material]:
        raw = self._meta.get("materials")
        if not isinstance(raw, list):
            raise ValueError("HUD scene 缺少 materials")
        result: list[_Material] = []
        for index, item in enumerate(raw):
            if not isinstance(item, Mapping):
                raise ValueError(f"HUD material {index} 不是对象")
            texture = item.get("texture", -1)
            blend = item.get("blend", 3)
            secondary = item.get("secondary")
            if type(texture) is not int or blend not in {0, 3, 4}:
                raise ValueError(f"HUD material {index} 主状态不合法")
            if secondary is not None and not isinstance(secondary, Mapping):
                raise ValueError(f"HUD material {index} secondary 不合法")
            sampling = item.get("sampling")
            if sampling is not None and not isinstance(sampling, Mapping):
                raise ValueError(f"HUD material {index} sampling 不合法")
            if sampling is None:
                min_nearest = False
                mag_nearest = False
                wrap_u = False
                wrap_v = False
            else:
                min_nearest = sampling.get("minFilter") == "nearest"
                mag_nearest = sampling.get("magFilter") == "nearest"
                wrap_u = sampling.get("wrapS") == "repeat"
                wrap_v = sampling.get("wrapT") == "repeat"
            secondary_texture = -1
            secondary_blend_mode = 0
            secondary_min_nearest = False
            secondary_mag_nearest = False
            secondary_wrap_u = False
            secondary_wrap_v = False
            if isinstance(secondary, Mapping):
                raw_texture = secondary.get("texture")
                raw_mode = secondary.get("blendMode")
                if type(raw_texture) is not int or raw_mode not in {9, 10, 11, 12}:
                    raise ValueError(f"HUD material {index} secondary 状态不合法")
                secondary_texture = raw_texture
                secondary_blend_mode = raw_mode
                secondary_sampling = secondary.get("sampling")
                if secondary_sampling is not None and not isinstance(
                    secondary_sampling, Mapping
                ):
                    raise ValueError(f"HUD material {index} secondary sampling 不合法")
                if secondary_sampling is not None:
                    secondary_min_nearest = (
                        secondary_sampling.get("minFilter") == "nearest"
                    )
                    secondary_mag_nearest = (
                        secondary_sampling.get("magFilter") == "nearest"
                    )
                    secondary_wrap_u = secondary_sampling.get("wrapS") == "repeat"
                    secondary_wrap_v = secondary_sampling.get("wrapT") == "repeat"
            result.append(
                _Material(
                    texture=texture,
                    blend=blend,
                    min_nearest=min_nearest,
                    mag_nearest=mag_nearest,
                    wrap_u=wrap_u,
                    wrap_v=wrap_v,
                    secondary_texture=secondary_texture,
                    secondary_blend_mode=secondary_blend_mode,
                    secondary_min_nearest=secondary_min_nearest,
                    secondary_mag_nearest=secondary_mag_nearest,
                    secondary_wrap_u=secondary_wrap_u,
                    secondary_wrap_v=secondary_wrap_v,
                )
            )
        return result

    def _decode_primitives(self) -> dict[str, np.ndarray]:
        primitives = self._meta.get("primitives")
        if not isinstance(primitives, Mapping):
            raise ValueError("HUD scene 缺少 primitives")
        count = primitives.get("count")
        offset = primitives.get("offset")
        if type(count) is not int or type(offset) is not int:
            raise ValueError("HUD primitive 布局不合法")
        columns = _primitive_columns(count)
        data = self._scene[offset:]
        arrays: dict[str, np.ndarray] = {}
        specs = {
            "positions": ("<f4", (count, 18)),
            "uvs": ("<f4", (count, 12)),
            "secondary": ("<f4", (count, 12)),
            "multiply": ("u1", (count, 24)),
            "add": ("u1", (count, 24)),
            "materials": ("<u2", (count,)),
        }
        for name, (dtype, shape) in specs.items():
            start, end = columns[name]
            itemsize = np.dtype(dtype).itemsize
            expected = math.prod(shape) * itemsize
            if end - start != expected:
                raise ValueError(f"HUD {name} 列大小不合法")
            arrays[name] = np.frombuffer(data[start:end], dtype=dtype).reshape(shape)
        return arrays

    def _decode_fonts(self) -> tuple[_HudFont, ...]:
        raw = self._meta.get("fonts")
        if not isinstance(raw, list):
            return ()
        fonts: list[_HudFont] = []
        for item in raw:
            if not isinstance(item, Mapping):
                continue
            count = item.get("count")
            offset = item.get("offset")
            pixel_size = item.get("pixelSize")
            ascent = item.get("ascent")
            descent = item.get("descent")
            pages = item.get("pages")
            if (
                type(count) is not int
                or type(offset) is not int
                or type(pixel_size) is not int
                or type(ascent) is not int
                or type(descent) is not int
                or not isinstance(pages, list)
            ):
                continue
            columns: list[np.ndarray] = []
            column_sizes = (4, 2, 2, 2, 2, 2, 2, 2, 1)
            cursor = offset
            for size in column_sizes:
                end = cursor + size * count
                if end > len(self._scene):
                    raise ValueError("HUD 字体列越界")
                dtype = {
                    4: "<u4",
                    2: "<i2",
                    1: "u1",
                }[size]
                columns.append(np.frombuffer(self._scene[cursor:end], dtype=dtype))
                cursor = end
            source_columns = columns[4:]
            # sx/sy/sw/sh 是无符号 16 位；origin/advance 是有符号 16 位。
            columns[4] = source_columns[0].view("<u2")
            columns[5] = source_columns[1].view("<u2")
            columns[6] = source_columns[2].view("<u2")
            columns[7] = source_columns[3].view("<u2")
            page_sizes: list[tuple[int, int]] = []
            for page in pages:
                if not isinstance(page, Mapping):
                    continue
                width = page.get("width")
                height = page.get("height")
                if type(width) is int and type(height) is int:
                    page_sizes.append((width, height))
            fonts.append(
                _HudFont(
                    pixel_size=pixel_size,
                    ascent=ascent,
                    descent=descent,
                    pages=tuple(page_sizes),
                    codepoints=columns[0],
                    origin_x=columns[1],
                    origin_y=columns[2],
                    advance=columns[3],
                    source_x=columns[4],
                    source_y=columns[5],
                    source_w=columns[6],
                    source_h=columns[7],
                    page=columns[8],
                )
            )
        return tuple(fonts)

    def _resolve_level(self) -> tuple[str, int]:
        if self.chart.ex_type == 2:
            star = (
                f"worlds-end:{self.chart.star_dif_type}"
                if self.chart.star_dif_type is not None
                else None
            )
            slots = self._meta.get("slots")
            if star is not None and isinstance(slots, list):
                known = any(
                    isinstance(slot, Mapping)
                    and slot.get("type") == "choice"
                    and slot.get("key") == "level"
                    and isinstance(slot.get("variants"), Mapping)
                    and star in slot["variants"]
                    for slot in slots
                )
                if known:
                    return star, -1
            return "worlds-end", -1
        raw_level = self.chart.raw_level
        if raw_level is None:
            text = self.chart.level.strip()
            plus = text.endswith("+")
            integer_text = text[:-1] if plus else text
            digits = ""
            for char in integer_text:
                if not char.isdigit():
                    break
                digits += char
            raw_level = int(digits) if digits else 0
            level_decimal = 50 if plus else 0
        else:
            level_decimal = self.chart.level_decimal % 100
        encoded = (raw_level * 100 + level_decimal) & 0xFFFFFFFF
        return ("plus" if encoded % 100 >= 50 else "normal", raw_level or 0)

    def _validate_choices(self) -> None:
        slots = self._meta.get("slots")
        if not isinstance(slots, list):
            raise ValueError("HUD scene 缺少 slots")
        for slot in slots:
            if not isinstance(slot, Mapping) or slot.get("type") != "choice":
                continue
            key = slot.get("key")
            if not isinstance(key, str) or key == "stock":
                continue
            variants = slot.get("variants")
            if not isinstance(variants, Mapping) or self._choices[key] not in variants:
                raise ValueError(f"HUD 缺少 {key}={self._choices[key]} 变体")

    def _primitive_triangles(self, index: int) -> list[tuple[np.ndarray, ...]]:
        positions = self._primitive["positions"][index].reshape(6, 3)
        uvs = self._primitive["uvs"][index].reshape(6, 2)
        secondary = self._primitive["secondary"][index].reshape(6, 2)
        colors = self._primitive["multiply"][index].reshape(6, 4)
        adds = self._primitive["add"][index].reshape(6, 4)
        material = int(self._primitive["materials"][index])
        return [
            (
                positions[a : a + 3, :2],
                uvs[a : a + 3],
                secondary[a : a + 3],
                colors[a : a + 3],
                adds[a : a + 3],
                np.array([material]),
            )
            for a in (0, 3)
        ]

    def _build_static_ranges(self) -> dict[int, tuple[int, int]]:
        """缓存静态 slot 的 primitive 范围，绘制时仍按 slot 原顺序直接合成。

        不能预先把一个 slot 合成为透明图层再叠回主 HUD：``blend=4`` 的加色
        目标因子为 ``ONE``，先分图层会错误地把已有 HUD 颜色也乘上
        ``1 - 当前 slot alpha``，与落雪逐 primitive 写入同一 RGBA8 MSAA
        目标的语义不一致。
        """
        ranges: dict[int, tuple[int, int]] = {}
        slots = self._meta.get("slots")
        if not isinstance(slots, list):
            return ranges
        for slot_index, slot in enumerate(slots):
            if not isinstance(slot, Mapping):
                continue
            kind = slot.get("type")
            first: int | None = None
            count: int | None = None
            if kind == "fixed":
                raw_first = slot.get("first")
                raw_count = slot.get("count")
                if type(raw_first) is int and type(raw_count) is int:
                    first, count = raw_first, raw_count
            elif kind == "choice" and slot.get("key") != "stock":
                key = slot.get("key")
                if isinstance(key, str):
                    first, count = _choice_variant(slot, self._choices[key])
            if first is None or count is None or count == 0:
                continue
            ranges[slot_index] = (first, count)
        return ranges

    def _prepare_text_layouts(self) -> dict[int, _TextLayout]:
        layouts: dict[int, _TextLayout] = {}
        slots = self._meta.get("slots")
        if not isinstance(slots, list):
            return layouts
        texts = {
            "title": self.chart.title,
            "artist": self.chart.artist,
            "worldsEndTag": self.chart.worlds_end_tag,
        }
        for slot_index, slot in enumerate(slots):
            if not isinstance(slot, Mapping) or slot.get("type") != "text":
                continue
            levels = slot.get("levels")
            if isinstance(levels, list) and self._level_mode not in levels:
                continue
            value = slot.get("value")
            text = texts.get(value) if isinstance(value, str) else None
            if not isinstance(text, str):
                layouts[slot_index] = _TextLayout((), False)
                continue
            font_index = slot.get("font")
            profile = slot.get("profile")
            if (
                type(font_index) is not int
                or not 0 <= font_index < len(self._fonts)
                or not isinstance(profile, Mapping)
            ):
                layouts[slot_index] = _TextLayout((), False)
                continue
            font = self._fonts[font_index]
            cell = slot.get("cell")
            layout = (
                _layout_hud_tag_line(profile, font, text, float(cell))
                if type(cell) is int or type(cell) is float
                else _layout_hud_text_line(
                    profile,
                    font,
                    text,
                    bool(slot.get("registered")),
                )
            )
            layouts[slot_index] = layout or _TextLayout((), False)
        return layouts

    def render(
        self,
        *,
        score: int,
        combo: int,
        counts: tuple[int, int, int, int] | None = None,
        gauge: float = 0.0,
        text_seconds: float = 0.0,
    ) -> Image.Image:
        """按落雪槽位顺序写入预乘 RGBA8 HUD 目标。"""
        result = Image.new("RGBA", (self.width, self.height))
        slots = self._meta.get("slots")
        if not isinstance(slots, list):
            raise ValueError("HUD scene 缺少 slots")
        counts = counts or (0, 0, 0, 0)
        gauge_limit = self._meta.get("gaugeLimit", 12000)
        if not isinstance(gauge_limit, (int, float)):
            raise ValueError("HUD gaugeLimit 不合法")
        gauge_state = _resolve_hud_gauge(float(gauge), float(gauge_limit))
        values = {
            "score": score,
            "combo": combo,
            "level": self._level_value,
            "justiceCritical": counts[0],
            "justice": counts[1],
            "attack": counts[2],
            "miss": counts[3],
        }
        for slot_index, slot in enumerate(slots):
            if not isinstance(slot, Mapping):
                continue
            kind = slot.get("type")
            static_range = self._static_ranges.get(slot_index)
            if static_range is not None:
                self._draw_primitive_range(result, *static_range)
            if kind == "choice":
                if slot.get("key") == "stock":
                    variant = _choice_variant(
                        slot,
                        str(gauge_state.stock_count),
                    )
                    self._draw_primitive_range(result, *variant)
                continue
            if kind == "zero":
                value = slot.get("value")
                if (
                    isinstance(value, str)
                    and values.get(value) == 0
                    and type(slot.get("first")) is int
                    and type(slot.get("count")) is int
                ):
                    self._draw_primitive_range(
                        result,
                        int(slot["first"]),
                        int(slot["count"]),
                    )
            elif kind == "clear":
                if (
                    gauge_state.clear
                    and type(slot.get("first")) is int
                    and type(slot.get("count")) is int
                ):
                    self._draw_primitive_range(
                        result,
                        int(slot["first"]),
                        int(slot["count"]),
                    )
            elif kind == "gauge":
                self._draw_gauge(result, slot, gauge_state)
            elif kind == "number":
                levels = slot.get("levels")
                if isinstance(levels, list) and self._level_mode not in levels:
                    continue
                value = slot.get("value")
                if isinstance(value, str) and value in values:
                    self._draw_number(result, slot, values[value])
            elif kind == "text":
                layout = self._text_layouts.get(slot_index)
                if layout is not None:
                    self._draw_text(result, slot, layout, text_seconds)
        if self._identity_font is not None:
            result = apply_hud_identity(
                result,
                player_name=self._identity_player_name,
                font=self._identity_font,
                avatar_png=self._identity_avatar_png,
            )
        return result

    def _draw_primitive_range(
        self,
        target: Image.Image,
        first: int,
        count: int,
    ) -> None:
        for index in range(first, first + count):
            positions = self._primitive["positions"][index].reshape(6, 3)[:, :2]
            uvs = self._primitive["uvs"][index].reshape(6, 2)
            secondary = self._primitive["secondary"][index].reshape(6, 2)
            colors = self._primitive["multiply"][index].reshape(6, 4)
            adds = self._primitive["add"][index].reshape(6, 4)
            material = int(self._primitive["materials"][index])
            for start in (0, 3):
                _draw_hud_triangle(
                    target,
                    _scale_positions(positions[start : start + 3], target.size),
                    uvs[start : start + 3],
                    secondary[start : start + 3],
                    colors[start : start + 3],
                    adds[start : start + 3],
                    material,
                    self._materials,
                    self._textures,
                )

    def _draw_gauge(
        self,
        target: Image.Image,
        slot: Mapping[str, Any],
        gauge: _GaugeState,
    ) -> None:
        first = slot.get("first")
        if type(first) is not int:
            return
        positions = self._primitive["positions"][first].reshape(6, 3)[:, :2].copy()
        uvs = self._primitive["uvs"][first].reshape(6, 2).copy()
        secondary = self._primitive["secondary"][first].reshape(6, 2).copy()
        colors = self._primitive["multiply"][first].reshape(6, 4)
        adds = self._primitive["add"][first].reshape(6, 4)
        material = int(self._primitive["materials"][first])
        uncleared = slot.get("unclearedUvs")
        if not gauge.clear and isinstance(uncleared, list) and len(uncleared) == 8:
            source = np.asarray(uncleared, dtype="f4").reshape(4, 2)
            uvs = source[np.asarray(_QUAD)]
        rectangle = self._fill_rectangle(slot, gauge.animation_frame)
        corners = slot.get("corners")
        if rectangle is not None and isinstance(corners, list) and len(corners) == 8:
            for vertex, corner in enumerate(_QUAD):
                secondary[vertex, 0] = rectangle[int(corners[corner * 2])]
                secondary[vertex, 1] = rectangle[int(corners[corner * 2 + 1])]
        for start in (0, 3):
            _draw_hud_triangle(
                target,
                _scale_positions(positions[start : start + 3], target.size),
                uvs[start : start + 3],
                secondary[start : start + 3],
                colors[start : start + 3],
                adds[start : start + 3],
                material,
                self._materials,
                self._textures,
            )
        head = slot.get("head")
        if not isinstance(head, Mapping):
            return
        head_first = head.get("first")
        parent = head.get("parent")
        local = head.get("vertices")
        y = head.get("y")
        scale_y = head.get("scaleY")
        x_keys = head.get("x")
        scale_x_keys = head.get("scaleX")
        if (
            type(head_first) is not int
            or not isinstance(parent, list)
            or len(parent) != 12
            or not isinstance(local, list)
            or len(local) != 12
            or not isinstance(y, (int, float))
            or not isinstance(scale_y, (int, float))
            or not isinstance(x_keys, list)
            or not isinstance(scale_x_keys, list)
        ):
            return
        head_local = np.array(
            [
                _key_value(scale_x_keys, gauge.animation_frame),
                0,
                0,
                _key_value(x_keys, gauge.animation_frame),
                0,
                _f32(scale_y),
                0,
                _f32(y),
                0,
                0,
                1,
                0,
            ],
            dtype="f4",
        ).reshape(3, 4)
        head_matrix = _multiply_affine_3x4(parent, head_local.reshape(-1))
        vertices = np.asarray(local, dtype="f4").reshape(4, 3)[np.asarray(_QUAD)]
        transformed = _transform_hud_vertices(
            head_matrix,
            vertices,
        )
        head_uvs = self._primitive["uvs"][head_first].reshape(6, 2)
        head_secondary = self._primitive["secondary"][head_first].reshape(6, 2)
        head_colors = self._primitive["multiply"][head_first].reshape(6, 4)
        head_adds = self._primitive["add"][head_first].reshape(6, 4)
        head_material = int(self._primitive["materials"][head_first])
        for start in (0, 3):
            _draw_hud_triangle(
                target,
                _scale_positions(transformed[start : start + 3, :2], target.size),
                head_uvs[start : start + 3],
                head_secondary[start : start + 3],
                head_colors[start : start + 3],
                head_adds[start : start + 3],
                head_material,
                self._materials,
                self._textures,
            )

    @staticmethod
    def _fill_rectangle(
        slot: Mapping[str, Any],
        time: float,
    ) -> np.ndarray | None:
        keys = slot.get("keys")
        rectangles = slot.get("rectangles")
        if not isinstance(keys, list) or not keys or not isinstance(rectangles, list):
            return None
        frame = _f32(time)

        def set_reference(reference: int) -> np.ndarray:
            return np.asarray(rectangles[reference], dtype="f4")

        if frame <= _f32(keys[0][0]):
            return set_reference(int(keys[0][1]))
        if frame >= _f32(keys[-1][0]):
            return set_reference(int(keys[-1][1]))
        next_index = 1
        while _f32(keys[next_index][0]) <= frame:
            next_index += 1
        previous_time, previous_reference, interpolation = keys[next_index - 1]
        if interpolation == 0:
            return set_reference(int(previous_reference))
        start = np.asarray(rectangles[previous_reference], dtype="f4")
        end = np.asarray(rectangles[keys[next_index][1]], dtype="f4")
        amount = _f32(
            _f32(frame - _f32(float(previous_time)))
            / _f32(float(keys[next_index][0]) - float(previous_time))
        )
        return start * np.float32(1 - float(amount)) + end * np.float32(float(amount))

    def _draw_text(
        self,
        target: Image.Image,
        slot: Mapping[str, Any],
        layout: _TextLayout,
        text_seconds: float,
    ) -> None:
        profile = slot.get("profile")
        matrix = slot.get("matrix")
        materials = slot.get("materials")
        if (
            not isinstance(profile, Mapping)
            or not isinstance(matrix, list)
            or len(matrix) != 12
            or not isinstance(materials, list)
        ):
            return
        color_source: Mapping[str, Any] = slot
        if not layout.registered and isinstance(slot.get("fallback"), Mapping):
            fallback = slot["fallback"]
            color_source = fallback
        multiply = np.asarray(color_source.get("multiply"), dtype="f4")
        add = np.asarray(color_source.get("add"), dtype="f4")
        if multiply.shape != (6, 4) or add.shape != (6, 4):
            return
        offset = (
            float(
                _f32(
                    max(
                        0.0,
                        float(_f32(_f32(text_seconds - 1) * _f32(40))),
                    )
                )
            )
            % layout.scroll_period
            if layout.scroll_period
            else 0.0
        )
        profile_width = float(profile.get("width", 0.0))
        profile_pivot = float(profile.get("pivotX", 0.0))
        for glyph in layout.glyphs:
            if layout.scroll_period:
                left = float(glyph.vertices[1, 0] - offset)
                right = float(glyph.vertices[0, 0] - offset)
                clipped_left = max(left, -profile_pivot)
                clipped_right = min(right, profile_width - profile_pivot)
                if clipped_left >= clipped_right:
                    continue
                local = glyph.vertices.copy()
                uvs = glyph.uvs.copy()
                for vertex in range(6):
                    x = clipped_right if vertex in {0, 3, 4} else clipped_left
                    local[vertex, 0] = x
                    ratio = (x - left) / (right - left) if right != left else 0.0
                    uvs[vertex, 0] = (
                        glyph.uvs[1, 0] + (glyph.uvs[0, 0] - glyph.uvs[1, 0]) * ratio
                    )
            else:
                local = glyph.vertices
                uvs = glyph.uvs
            transformed = _transform_hud_vertices(matrix, local)
            material = materials[glyph.page]
            if type(material) is not int:
                raise ValueError(f"HUD text page {glyph.page} 没有 material")
            for start in (0, 3):
                _draw_hud_triangle(
                    target,
                    _scale_positions(transformed[start : start + 3, :2], target.size),
                    uvs[start : start + 3],
                    np.zeros((3, 2), dtype="f4"),
                    multiply[start : start + 3],
                    add[start : start + 3],
                    material,
                    self._materials,
                    self._textures,
                )

    def _draw_number(
        self,
        target: Image.Image,
        slot: Mapping[str, Any],
        value: int,
    ) -> None:
        profile = slot.get("profile")
        matrix = slot.get("matrix")
        references = slot.get("references")
        if (
            not isinstance(profile, Mapping)
            or not isinstance(matrix, list)
            or len(matrix) != 12
            or not isinstance(references, list)
        ):
            return
        run = _layout_hud_digits(profile, max(0, int(value)))
        y_down = bool(slot.get("yDown"))
        multiply = slot.get("multiply", [[255, 255, 255, 255]] * HUD_VERTICES)
        add = slot.get("add", [[0, 0, 0, 255]] * HUD_VERTICES)
        if not isinstance(multiply, list) or not isinstance(add, list):
            return
        color_vertices = np.asarray(multiply, dtype="f4")
        add_vertices = np.asarray(add, dtype="f4")
        quad = np.asarray(_QUAD)
        for glyph_index, reference_index in enumerate(run.references):
            if reference_index >= len(references):
                return
            reference = references[reference_index]
            if not isinstance(reference, Mapping):
                return
            material = reference.get("material")
            uvs = reference.get("uvs")
            if type(material) is not int or not isinstance(uvs, list) or len(uvs) != 8:
                raise ValueError(f"HUD number reference {reference_index} 不合法")
            local = run.vertices[glyph_index].copy()
            if y_down:
                local[:, 1] *= -1
            transformed = _transform_hud_vertices(matrix, local)
            positions = transformed[quad]
            quad_uvs = np.asarray(uvs, dtype="f4").reshape(4, 2)[quad]
            colors = color_vertices[quad]
            adds = add_vertices[quad]
            for first in (0, 3):
                _draw_hud_triangle(
                    target,
                    _scale_positions(positions[first : first + 3, :2], target.size),
                    quad_uvs[first : first + 3],
                    np.zeros((3, 2), dtype="f4"),
                    colors[first : first + 3],
                    adds[first : first + 3],
                    material,
                    self._materials,
                    self._textures,
                )


def _transform_hud_vertices(
    matrix: list[Any],
    local: np.ndarray,
) -> np.ndarray:
    """Apply a pack 3×4 cast matrix with float32 rounding at each reference operand."""
    transformed = np.empty_like(local, dtype="f4")
    for vertex, (x, y, z) in enumerate(local):
        for row in range(3):
            offset = row * 4
            transformed[vertex, row] = np.float32(
                np.float32(
                    np.float32(
                        np.float32(y * np.float32(matrix[offset + 1]))
                        + np.float32(x * np.float32(matrix[offset]))
                    )
                    + np.float32(z * np.float32(matrix[offset + 2]))
                )
                + np.float32(matrix[offset + 3])
            )
    return transformed


def _scale_positions(
    positions: np.ndarray,
    target_size: tuple[int, int],
) -> np.ndarray:
    """Map the pack's fixed 1920×1080 interface space to output pixel space."""
    return np.asarray(
        positions
        * np.array(
            [
                target_size[0] / HUD_VIEW_WIDTH,
                target_size[1] / HUD_VIEW_HEIGHT,
            ],
            dtype="f4",
        ),
        dtype="f4",
    )


def _multiply_affine_3x4(
    left: list[Any],
    right: np.ndarray,
) -> list[float]:
    """Multiply two row-major 3×4 affine matrices with the reference f32 grouping."""
    output: list[float] = []
    for row in range(3):
        for column in range(4):
            offset = row * 4
            output.append(
                float(
                    _f32(
                        _f32(
                            _f32(
                                _f32(left[offset + 3])
                                * _f32(1.0 if column == 3 else 0.0)
                            )
                            + _f32(_f32(left[offset + 2]) * _f32(right[8 + column]))
                        )
                        + _f32(
                            _f32(_f32(left[offset + 1]) * _f32(right[4 + column]))
                            + _f32(_f32(left[offset]) * _f32(right[column]))
                        )
                    )
                )
            )
    return output


def _key_value(keys: list[Any], time: float) -> float:
    frame = _f32(time)
    if frame <= _f32(keys[0][0]):
        return float(_f32(keys[0][1]))
    if frame >= _f32(keys[-1][0]):
        return float(_f32(keys[-1][1]))
    next_index = 1
    while _f32(keys[next_index][0]) <= frame:
        next_index += 1
    previous_time, previous, interpolation = keys[next_index - 1]
    if interpolation == 0:
        return float(_f32(previous))
    amount = _f32(
        _f32(frame - _f32(previous_time)) / _f32(keys[next_index][0] - previous_time)
    )
    return float(
        _f32(_f32(previous * _f32(1 - amount)) + _f32(keys[next_index][1] * amount))
    )


def _texture_coordinate(
    value: np.ndarray,
    size: int,
    repeat: bool,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    coordinate = value.astype("f4") * np.float32(size) - np.float32(0.5)
    base = np.floor(coordinate)
    if repeat:
        lower = np.mod(base.astype(np.int64), size)
        upper = np.mod(lower + 1, size)
    else:
        lower = np.clip(base.astype(np.int64), 0, size - 1)
        upper = np.clip(lower + 1, 0, size - 1)
    fraction = (coordinate - base).astype("f4")
    return lower, upper, fraction


def _texture_footprint(
    texture: _HudTexture,
    du_dx: float,
    dv_dx: float,
    du_dy: float,
    dv_dy: float,
) -> float:
    """返回一个三角形在屏幕空间覆盖的最大 texel 投影像。"""
    width = float(texture.width)
    height = float(texture.height)
    return max(
        math.hypot(du_dx * width, dv_dx * height),
        math.hypot(du_dy * width, dv_dy * height),
    )


def _sample_texture(
    texture: _HudTexture,
    u: np.ndarray,
    v: np.ndarray,
    *,
    nearest: bool | None = None,
    min_nearest: bool = False,
    mag_nearest: bool = False,
    footprint: float | np.ndarray | None = None,
    wrap_u: bool,
    wrap_v: bool,
) -> np.ndarray:
    """按 WebGL min/mag 分离状态采样；``footprint`` 大于 1 texel 时选 minFilter。"""
    if nearest is not None:
        min_nearest = nearest
        mag_nearest = nearest

    def nearest_sample() -> np.ndarray:
        if wrap_u:
            x = np.mod((u * texture.width).astype(np.int64), texture.width)
        else:
            x = np.clip(
                (u * texture.width).astype(np.int64),
                0,
                texture.width - 1,
            )
        if wrap_v:
            y = np.mod((v * texture.height).astype(np.int64), texture.height)
        else:
            y = np.clip(
                (v * texture.height).astype(np.int64),
                0,
                texture.height - 1,
            )
        return texture.pixels[y, x].astype("f4") / 255.0

    def linear_sample() -> np.ndarray:
        x0, x1, fx = _texture_coordinate(u, texture.width, wrap_u)
        y0, y1, fy = _texture_coordinate(v, texture.height, wrap_v)
        fx = fx[..., None]
        fy = fy[..., None]
        top = (
            texture.pixels[y0, x0].astype("f4") * (1 - fx)
            + texture.pixels[y0, x1].astype("f4") * fx
        )
        bottom = (
            texture.pixels[y1, x0].astype("f4") * (1 - fx)
            + texture.pixels[y1, x1].astype("f4") * fx
        )
        return (top * (1 - fy) + bottom * fy) / 255.0

    if min_nearest == mag_nearest:
        return nearest_sample() if min_nearest else linear_sample()
    minified = (
        np.zeros(u.shape, dtype=bool)
        if footprint is None
        else np.asarray(footprint, dtype="f4") > np.float32(1.0)
    )
    minified = minified[..., None]
    use_nearest = np.where(minified, min_nearest, mag_nearest)
    return np.where(use_nearest, nearest_sample(), linear_sample())


def _draw_hud_triangle(
    target: Image.Image,
    positions: np.ndarray,
    uvs: np.ndarray,
    secondary_uvs: np.ndarray,
    colors: np.ndarray,
    adds: np.ndarray,
    material_index: int,
    materials: list[_Material],
    textures: tuple[_HudTexture | None, ...],
) -> None:
    if material_index < 0 or material_index >= len(materials):
        raise ValueError(f"HUD material index {material_index} 越界")
    material = materials[material_index]
    texture = None
    if material.texture >= 0:
        if material.texture >= len(textures) or textures[material.texture] is None:
            raise ValueError(f"HUD material {material_index} 主纹理缺失")
        texture = textures[material.texture]
    x_min, y_min = np.floor(positions.min(axis=0)).astype(int)
    x_max, y_max = np.ceil(positions.max(axis=0)).astype(int) + 1
    x_min = max(0, x_min)
    y_min = max(0, y_min)
    x_max = min(target.width, x_max)
    y_max = min(target.height, y_max)
    if x_min >= x_max or y_min >= y_max:
        return
    x0, y0 = positions[0]
    x1, y1 = positions[1]
    x2, y2 = positions[2]
    denominator = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
    if abs(float(denominator)) < 1e-8:
        return
    yy, xx = np.mgrid[y_min:y_max, x_min:x_max]
    px = xx + 0.5
    py = yy + 0.5
    a = ((y1 - y2) * (px - x2) + (x2 - x1) * (py - y2)) / denominator
    b = ((y2 - y0) * (px - x2) + (x0 - x2) * (py - y2)) / denominator
    c = 1.0 - a - b
    coverage = np.zeros((*xx.shape, 1), dtype="f4")
    for offset_x, offset_y in _MSAA_SAMPLE_OFFSETS:
        sample_x = xx + offset_x
        sample_y = yy + offset_y
        sample_a = (
            (y1 - y2) * (sample_x - x2) + (x2 - x1) * (sample_y - y2)
        ) / denominator
        sample_b = (
            (y2 - y0) * (sample_x - x2) + (x0 - x2) * (sample_y - y2)
        ) / denominator
        sample_c = 1.0 - sample_a - sample_b
        covered = (sample_a >= -1e-6) & (sample_b >= -1e-6) & (sample_c >= -1e-6)
        coverage += covered.astype("f4")[..., None]
    coverage *= np.float32(1.0 / len(_MSAA_SAMPLE_OFFSETS))
    inside = coverage[..., 0] > 0
    if not inside.any():
        return
    u = a * uvs[0, 0] + b * uvs[1, 0] + c * uvs[2, 0]
    v = a * uvs[0, 1] + b * uvs[1, 1] + c * uvs[2, 1]
    secondary_u = (
        a * secondary_uvs[0, 0] + b * secondary_uvs[1, 0] + c * secondary_uvs[2, 0]
    )
    secondary_v = (
        a * secondary_uvs[0, 1] + b * secondary_uvs[1, 1] + c * secondary_uvs[2, 1]
    )
    u0, u1, u2 = uvs[:, 0]
    v0, v1, v2 = uvs[:, 1]
    da_dx = (y1 - y2) / denominator
    db_dx = (y2 - y0) / denominator
    da_dy = (x2 - x1) / denominator
    db_dy = (x0 - x2) / denominator
    du_dx = da_dx * (u0 - u2) + db_dx * (u1 - u2)
    dv_dx = da_dx * (v0 - v2) + db_dx * (v1 - v2)
    du_dy = da_dy * (u0 - u2) + db_dy * (u1 - u2)
    dv_dy = da_dy * (v0 - v2) + db_dy * (v1 - v2)
    color = (
        a[..., None] * colors[0] + b[..., None] * colors[1] + c[..., None] * colors[2]
    ) / 255.0
    add = (
        a[..., None] * adds[0] + b[..., None] * adds[1] + c[..., None] * adds[2]
    ) / 255.0
    if texture is not None:
        source = _sample_texture(
            texture,
            u,
            v,
            min_nearest=material.min_nearest,
            mag_nearest=material.mag_nearest,
            footprint=_texture_footprint(
                texture,
                du_dx,
                dv_dx,
                du_dy,
                dv_dy,
            ),
            wrap_u=material.wrap_u,
            wrap_v=material.wrap_v,
        )
    else:
        source = np.ones((*u.shape, 4), dtype="f4")
    if material.secondary_blend_mode:
        if (
            material.secondary_texture < 0
            or material.secondary_texture >= len(textures)
            or textures[material.secondary_texture] is None
        ):
            raise ValueError(f"HUD material {material_index} secondary 纹理缺失")
        secondary_texture = textures[material.secondary_texture]
        if secondary_texture is None:
            raise ValueError(f"HUD material {material_index} secondary 纹理缺失")
        secondary = _sample_texture(
            secondary_texture,
            secondary_u,
            secondary_v,
            min_nearest=material.secondary_min_nearest,
            mag_nearest=material.secondary_mag_nearest,
            footprint=_texture_footprint(
                secondary_texture,
                du_dx,
                dv_dx,
                du_dy,
                dv_dy,
            ),
            wrap_u=material.secondary_wrap_u,
            wrap_v=material.secondary_wrap_v,
        )
        if material.secondary_blend_mode == 9:
            source[..., :3] = secondary[..., :3]
            source[..., 3] = secondary[..., 3] + source[..., 3] * np.float32(0.00001)
        elif material.secondary_blend_mode == 10:
            amount = secondary[..., 3:4]
            source[..., :3] = (
                source[..., :3] * (1 - amount) + secondary[..., :3] * amount
            )
        elif material.secondary_blend_mode == 11:
            source[..., 3] = secondary[..., 0]
        elif material.secondary_blend_mode == 12:
            source[..., 3] *= secondary[..., 0]
    source[..., :3] = np.clip(source[..., :3] * color[..., :3] + add[..., :3], 0, 1)
    source[..., 3] = np.clip(source[..., 3] * color[..., 3], 0, 1)
    source[..., 3:4] *= coverage
    destination = (
        np.asarray(target.crop((x_min, y_min, x_max, y_max)), dtype="f4") / 255.0
    )
    source_alpha = source[..., 3:4]
    source_rgb = source[..., :3] * source_alpha
    destination_factor = (
        np.ones_like(source_alpha)
        if material.blend == 4
        else np.float32(1.0) - source_alpha
    )
    result = np.empty_like(destination, dtype="f4")
    result[..., :3] = np.clip(
        source_rgb + destination[..., :3] * destination_factor,
        0,
        1,
    )
    result[..., 3:4] = np.clip(
        source_alpha + destination[..., 3:4] * (1 - source_alpha),
        0,
        1,
    )
    target.paste(
        Image.fromarray(_unorm8(result), "RGBA"),
        (x_min, y_min),
    )


def _unorm8(value: np.ndarray) -> np.ndarray:
    """按 UNORM8 写入规则量化，避免逐次截断造成累计偏差。"""
    return np.floor(
        np.clip(value, np.float32(0.0), np.float32(1.0)) * np.float32(255.0)
        + np.float32(0.5)
    ).astype("u1")


def composite_hud_over(
    background: np.ndarray,
    hud: Image.Image,
) -> np.ndarray:
    """把预乘 RGBA8 HUD 目标按落雪 ``composite()`` 的 ONE 混合叠到 RGB8 场景。"""
    if background.ndim != 3 or background.shape[2] != 3:
        raise ValueError("场景背景必须是 RGB 数组")
    if background.shape[:2] != (hud.height, hud.width):
        raise ValueError("HUD 与场景背景尺寸不一致")
    overlay = np.asarray(hud, dtype="f4") / np.float32(255.0)
    scene = background.astype("f4") / np.float32(255.0)
    result = overlay[..., :3] + scene * (np.float32(1.0) - overlay[..., 3:4])
    return _unorm8(result)


__all__ = [
    "HUD_VIEW_HEIGHT",
    "HUD_VIEW_WIDTH",
    "HudChartInfo",
    "HudOverlay",
    "composite_hud_over",
]
