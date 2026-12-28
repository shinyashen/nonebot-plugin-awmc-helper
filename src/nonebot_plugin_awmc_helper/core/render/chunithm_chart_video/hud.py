"""中二 HUD pack 的 CPU 语义合成。

HUD pack 使用 1920×1080 界面坐标。固定 slot 缓存为裁剪图层，动态 zero/clear/
gauge/stock/number/text 按 pack slot 顺序逐帧合成；位图字体、secondary texture、
混合状态和 gauge 规则均对应参考引擎的 ``hudScene`` / ``hudRenderer``。
"""

from __future__ import annotations

import io
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np
from PIL import Image, ImageFont

from .pack import Pack
from .hud_scene import (
    HudScene,
    HudValues,
    HudGeometry,
    HudChartState,
    HudPreparedText,
    assemble_hud,
    read_hud_scene,
    primitive_columns,
    create_hud_geometry,
)
from .hud_values import (
    layout_hud_digits,
    resolve_hud_gauge,
    create_hud_digit_run,
)
from .hud_identity import apply_hud_identity
from .hud_text_layout import (
    HudFont,
    HudTextGlyph,
    HudTextProfile,
    layout_hud_tag_line,
    layout_hud_text_line,
)

HUD_VIEW_WIDTH = 1920
HUD_VIEW_HEIGHT = 1080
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


_TextGlyph = HudTextGlyph


@dataclass(frozen=True, slots=True)
class _TextLayout:
    glyphs: tuple[_TextGlyph, ...]
    registered: bool
    scroll_period: float | None = None


_HudFont = HudFont


def _primitive_columns(count: int) -> Mapping[str, tuple[int, int]]:
    columns = primitive_columns(count)
    return {
        "positions": (columns["positions"], columns["uvs"]),
        "uvs": (columns["uvs"], columns["secondary_uvs"]),
        "secondary": (columns["secondary_uvs"], columns["multiply"]),
        "multiply": (columns["multiply"], columns["add"]),
        "add": (columns["add"], columns["materials"]),
        "materials": (columns["materials"], columns["end"]),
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


def _f32(value: Any) -> np.float32:
    return np.float32(float(value))


def _text_profile(profile: Mapping[str, Any]) -> HudTextProfile:
    return HudTextProfile(
        flags=int(profile.get("flags", 0)),
        width=float(profile.get("width", 0.0)),
        height=float(profile.get("height", 0.0)),
        pivot_x=float(profile.get("pivotX", 0.0)),
        pivot_y=float(profile.get("pivotY", 0.0)),
        scale_x=float(profile.get("scaleX", 1.0)),
        scale_y=float(profile.get("scaleY", 1.0)),
    )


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
    result = layout_hud_text_line(
        _text_profile(profile),
        font,
        text,
        registered,
    )
    if result.status != "ready":
        return None
    return _TextLayout(
        result.glyphs,
        result.registered,
        result.scroll_period,
    )


def _layout_hud_tag_line(
    profile: Mapping[str, Any],
    font: _HudFont,
    text: str,
    cell: float,
) -> _TextLayout | None:
    result = layout_hud_tag_line(
        _text_profile(profile),
        font,
        text,
        cell,
    )
    if result.status != "ready":
        return None
    return _TextLayout(
        result.glyphs,
        result.registered,
        result.scroll_period,
    )


def _layout_hud_digits(
    profile: Mapping[str, Any],
    value: int,
) -> _NumberRun:
    run = create_hud_digit_run()
    layout_hud_digits(profile, value, run)
    assert run.references is not None
    assert run.vertices is not None
    references = tuple(int(run.references[index]) for index in range(run.count))
    vertices = run.vertices[: run.count * 12].reshape(run.count, 4, 3).copy()
    return _NumberRun(value, run.measured_width, references, vertices)


@dataclass(frozen=True, slots=True)
class _GaugeState:
    value: float
    animation_frame: float
    stock_count: int
    clear: bool


def _resolve_hud_gauge(value: float, limit: float) -> _GaugeState:
    gauge = resolve_hud_gauge(value, limit)
    return _GaugeState(
        value=value,
        animation_frame=float(gauge.animation_frame),
        stock_count=gauge.stock_count,
        clear=gauge.clear,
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
        scene = read_hud_scene(pack)
        self._hud_scene = scene
        self._scene = scene.bytes
        self._meta = scene.meta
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
        self._fonts = scene.fonts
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
        self._text_layouts = self._prepare_text_layouts()
        self._geometry = create_hud_geometry(scene)
        self._chart_state = HudChartState(
            choices=dict(self._choices),
            level=self._level_value,
            texts={
                index: HudPreparedText(
                    layout.glyphs,
                    layout.registered,
                    layout.scroll_period,
                )
                for index, layout in self._text_layouts.items()
            },
            missing=[],
        )

    @property
    def scene(self) -> HudScene:
        """供生产 GL renderer 使用的 HUD 场景与绑定资源。"""
        return self._hud_scene

    @property
    def textures(self) -> tuple[_HudTexture | None, ...]:
        """按 ``scene.meta.textures`` 顺序解码的纹理图像。"""
        return self._textures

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
        geometry = self.assemble_geometry(
            score=score,
            combo=combo,
            counts=counts,
            gauge=gauge,
            text_seconds=text_seconds,
        )
        for index in range(geometry.count):
            positions = geometry.positions[index * 18 : (index + 1) * 18]
            uvs = geometry.uvs[index * 12 : (index + 1) * 12]
            secondary = geometry.secondary_uvs[index * 12 : (index + 1) * 12]
            multiply = geometry.multiply[index * 24 : (index + 1) * 24]
            add = geometry.add[index * 24 : (index + 1) * 24]
            material = int(geometry.materials[index])
            xy = positions.reshape(6, 3)[:, :2]
            uv_pairs = uvs.reshape(6, 2)
            secondary_pairs = secondary.reshape(6, 2)
            color_pairs = multiply.reshape(6, 4)
            add_pairs = add.reshape(6, 4)
            _draw_hud_quad(
                result,
                _scale_positions(xy, result.size),
                uv_pairs,
                secondary_pairs,
                color_pairs,
                add_pairs,
                material,
                self._materials,
                self._textures,
            )
        return self.apply_identity(result)

    def assemble_geometry(
        self,
        *,
        score: int,
        combo: int,
        counts: tuple[int, int, int, int] | None = None,
        gauge: float = 0.0,
        text_seconds: float = 0.0,
    ) -> HudGeometry:
        """把当前分数状态写入可复用的 HUD 顶点缓冲。"""
        assemble_hud(
            self._hud_scene,
            self._chart_state,
            HudValues(
                score=score,
                combo=combo,
                gauge=float(gauge),
                counts=counts or (0, 0, 0, 0),
            ),
            self._geometry,
            float(text_seconds),
        )
        return self._geometry

    def apply_identity(self, image: Image.Image) -> Image.Image:
        """在 HUD 图层上应用产品要求的 bot 名称与头像覆盖。"""
        if self._identity_font is None:
            return image
        return apply_hud_identity(
            image,
            player_name=self._identity_player_name,
            font=self._identity_font,
            avatar_png=self._identity_avatar_png,
        )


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
    du_dx: float | np.ndarray,
    dv_dx: float | np.ndarray,
    du_dy: float | np.ndarray,
    dv_dy: float | np.ndarray,
) -> float | np.ndarray:
    """返回一个三角形在屏幕空间覆盖的最大 texel 投影像。"""
    width = float(texture.width)
    height = float(texture.height)
    return np.maximum(
        np.hypot(du_dx * width, dv_dx * height),
        np.hypot(du_dy * width, dv_dy * height),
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


def _hud_bounds(
    target: Image.Image,
    positions: np.ndarray,
) -> tuple[int, int, int, int] | None:
    x_min, y_min = np.floor(positions.min(axis=0)).astype(int)
    x_max, y_max = np.ceil(positions.max(axis=0)).astype(int) + 1
    x_min = max(0, int(x_min))
    y_min = max(0, int(y_min))
    x_max = min(target.width, int(x_max))
    y_max = min(target.height, int(y_max))
    if x_min >= x_max or y_min >= y_max:
        return None
    return x_min, y_min, x_max, y_max


def _hud_barycentric(
    positions: np.ndarray,
    px: np.ndarray,
    py: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float, float, float] | None:
    x0, y0 = positions[0]
    x1, y1 = positions[1]
    x2, y2 = positions[2]
    denominator = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
    if abs(float(denominator)) < 1e-8:
        return None
    a = ((y1 - y2) * (px - x2) + (x2 - x1) * (py - y2)) / denominator
    b = ((y2 - y0) * (px - x2) + (x0 - x2) * (py - y2)) / denominator
    c = 1.0 - a - b
    da_dx = (y1 - y2) / denominator
    db_dx = (y2 - y0) / denominator
    da_dy = (x2 - x1) / denominator
    db_dy = (x0 - x2) / denominator
    return a, b, c, da_dx, db_dx, da_dy, db_dy


def _hud_inside_samples(
    positions: np.ndarray,
    xx: np.ndarray,
    yy: np.ndarray,
) -> np.ndarray:
    mask = np.zeros((len(_MSAA_SAMPLE_OFFSETS), *xx.shape), dtype=bool)
    for sample, (offset_x, offset_y) in enumerate(_MSAA_SAMPLE_OFFSETS):
        terms = _hud_barycentric(
            positions,
            xx + offset_x,
            yy + offset_y,
        )
        if terms is None:
            continue
        a, b, c, *_rest = terms
        mask[sample] = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6)
    return mask


def _hud_derivatives(
    terms: tuple[np.ndarray, np.ndarray, np.ndarray, float, float, float, float],
    uvs: np.ndarray,
) -> tuple[
    np.ndarray | float, np.ndarray | float, np.ndarray | float, np.ndarray | float
]:
    _a, _b, _c, da_dx, db_dx, da_dy, db_dy = terms
    u0, u1, u2 = uvs[:, 0]
    v0, v1, v2 = uvs[:, 1]
    return (
        da_dx * (u0 - u2) + db_dx * (u1 - u2),
        da_dx * (v0 - v2) + db_dx * (v1 - v2),
        da_dy * (u0 - u2) + db_dy * (u1 - u2),
        da_dy * (v0 - v2) + db_dy * (v1 - v2),
    )


def _hud_interpolate(
    terms: tuple[np.ndarray, np.ndarray, np.ndarray, float, float, float, float],
    uvs: np.ndarray,
    secondary_uvs: np.ndarray,
    colors: np.ndarray,
    adds: np.ndarray,
) -> tuple[
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
]:
    a, b, c, *_rest = terms
    u = a * uvs[0, 0] + b * uvs[1, 0] + c * uvs[2, 0]
    v = a * uvs[0, 1] + b * uvs[1, 1] + c * uvs[2, 1]
    secondary_u = (
        a * secondary_uvs[0, 0] + b * secondary_uvs[1, 0] + c * secondary_uvs[2, 0]
    )
    secondary_v = (
        a * secondary_uvs[0, 1] + b * secondary_uvs[1, 1] + c * secondary_uvs[2, 1]
    )
    color = (
        a[..., None] * colors[0] + b[..., None] * colors[1] + c[..., None] * colors[2]
    ) / 255.0
    add = (
        a[..., None] * adds[0] + b[..., None] * adds[1] + c[..., None] * adds[2]
    ) / 255.0
    return u, v, secondary_u, secondary_v, color, add


def _draw_hud_surface(
    target: Image.Image,
    bounds: tuple[int, int, int, int],
    coverage: np.ndarray,
    attributes: tuple[
        np.ndarray,
        np.ndarray,
        np.ndarray,
        np.ndarray,
        np.ndarray,
        np.ndarray,
    ],
    derivatives: tuple[
        np.ndarray | float,
        np.ndarray | float,
        np.ndarray | float,
        np.ndarray | float,
    ],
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
    x_min, y_min, x_max, y_max = bounds
    inside = coverage > 0
    if not inside.any():
        return
    u, v, secondary_u, secondary_v, color, add = attributes
    du_dx, dv_dx, du_dy, dv_dy = derivatives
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
    source[..., 3:4] *= coverage[..., None]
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
    bounds = _hud_bounds(target, positions)
    if bounds is None:
        return
    x_min, y_min, x_max, y_max = bounds
    yy, xx = np.mgrid[y_min:y_max, x_min:x_max]
    terms = _hud_barycentric(positions, xx + 0.5, yy + 0.5)
    if terms is None:
        return
    coverage = (
        _hud_inside_samples(positions, xx, yy).sum(axis=0) / len(_MSAA_SAMPLE_OFFSETS)
    ).astype("f4")
    attributes = _hud_interpolate(terms, uvs, secondary_uvs, colors, adds)
    _draw_hud_surface(
        target,
        bounds,
        coverage,
        attributes,
        _hud_derivatives(terms, uvs),
        material_index,
        materials,
        textures,
    )


def _draw_hud_quad(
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
    """把一对共享对角线的三角形作为同一 quad 解析 MSAA 覆盖。

    GPU 的 top-left fill rule 让每个采样点只归属一个三角形，随后在采样缓冲里
    一次性 resolve。逐三角形做整像素 alpha 混合会把共享对角线上的两次半覆盖
    错误叠成 3/4 覆盖，形成一条 ``／`` 方向接缝。这里直接求两个三角形采样
    覆盖的并集，再统一采样与混合，和 GPU 的单个四边形效果一致。
    """

    bounds = _hud_bounds(target, positions)
    if bounds is None:
        return
    x_min, y_min, x_max, y_max = bounds
    yy, xx = np.mgrid[y_min:y_max, x_min:x_max]
    px = xx + 0.5
    py = yy + 0.5
    first = positions[:3]
    second = positions[3:6]
    first_terms = _hud_barycentric(first, px, py)
    second_terms = _hud_barycentric(second, px, py)
    first_mask = _hud_inside_samples(first, xx, yy)
    second_mask = _hud_inside_samples(second, xx, yy)
    covered = first_mask | second_mask
    coverage = (covered.sum(axis=0) / len(_MSAA_SAMPLE_OFFSETS)).astype("f4")
    if not (coverage > 0).any():
        return
    if first_terms is None and second_terms is None:
        return
    first_attrs = (
        _hud_interpolate(
            first_terms,
            uvs[:3],
            secondary_uvs[:3],
            colors[:3],
            adds[:3],
        )
        if first_terms is not None
        else None
    )
    second_attrs = (
        _hud_interpolate(
            second_terms,
            uvs[3:6],
            secondary_uvs[3:6],
            colors[3:6],
            adds[3:6],
        )
        if second_terms is not None
        else None
    )
    if first_terms is None:
        assert second_terms is not None
        assert second_attrs is not None
        attributes = second_attrs
        derivatives = _hud_derivatives(second_terms, uvs[3:6])
    elif second_terms is None:
        assert first_attrs is not None
        attributes = first_attrs
        derivatives = _hud_derivatives(first_terms, uvs[:3])
    else:
        assert first_attrs is not None
        assert second_attrs is not None
        first_inside = (
            (first_terms[0] >= -1e-6)
            & (first_terms[1] >= -1e-6)
            & (first_terms[2] >= -1e-6)
        )
        second_inside = (
            (second_terms[0] >= -1e-6)
            & (second_terms[1] >= -1e-6)
            & (second_terms[2] >= -1e-6)
        )
        first_count = first_mask.sum(axis=0)
        second_count = second_mask.sum(axis=0)
        use_second = second_inside & ~first_inside
        use_second |= ~first_inside & ~second_inside & (second_count > first_count)
        color_mask = use_second[..., None]
        attributes = (
            np.where(use_second, second_attrs[0], first_attrs[0]),
            np.where(use_second, second_attrs[1], first_attrs[1]),
            np.where(use_second, second_attrs[2], first_attrs[2]),
            np.where(use_second, second_attrs[3], first_attrs[3]),
            np.where(color_mask, second_attrs[4], first_attrs[4]),
            np.where(color_mask, second_attrs[5], first_attrs[5]),
        )
        first_derivatives = _hud_derivatives(first_terms, uvs[:3])
        second_derivatives = _hud_derivatives(second_terms, uvs[3:6])
        derivatives = (
            np.where(use_second, second_derivatives[0], first_derivatives[0]),
            np.where(use_second, second_derivatives[1], first_derivatives[1]),
            np.where(use_second, second_derivatives[2], first_derivatives[2]),
            np.where(use_second, second_derivatives[3], first_derivatives[3]),
        )
    _draw_hud_surface(
        target,
        bounds,
        coverage,
        attributes,
        derivatives,
        material_index,
        materials,
        textures,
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
