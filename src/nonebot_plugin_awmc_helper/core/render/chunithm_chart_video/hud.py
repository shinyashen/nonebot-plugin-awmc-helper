"""中二 HUD pack 的基础界面与动态数字合成。

HUD pack 的 452 个 primitive 使用 1920×1080 界面坐标。固定控件和难度/流速选项
只合成一次；每帧仅更新标题、分数与连击。该实现不加载游玩模式控件。
"""

from __future__ import annotations

import io
import math
from typing import Any
from pathlib import Path
from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .pack import Pack

HUD_VIEW_WIDTH = 1920
HUD_VIEW_HEIGHT = 1080
HUD_VERTICES = 6
_QUAD = (0, 1, 2, 2, 1, 3)


@dataclass(frozen=True, slots=True)
class HudChartInfo:
    """HUD 固定区域所需的歌曲元数据。"""

    title: str
    artist: str
    difficulty: str
    level: str
    speed_row: int = 28


@dataclass(frozen=True, slots=True)
class _Material:
    texture: int
    blend: int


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


def _load_image(source: Mapping[str, Any], scene_bytes: bytes) -> Image.Image | None:
    if source.get("kind") != "encoded":
        return None
    offset = source.get("offset")
    length = source.get("length")
    if type(offset) is not int or type(length) is not int:
        return None
    raw = scene_bytes[offset : offset + length]
    try:
        return Image.open(io.BytesIO(raw)).convert("RGBA")
    except (OSError, ValueError):
        return None


def _choice(
    slots: list[Mapping[str, Any]],
    key: str,
    value: str,
) -> list[tuple[int, int]]:
    for slot in slots:
        if slot.get("type") != "choice" or slot.get("key") != key:
            continue
        variants = slot.get("variants")
        if not isinstance(variants, Mapping):
            return []
        selected = variants.get(value)
        if (
            isinstance(selected, list)
            and len(selected) == 2
            and all(type(item) is int for item in selected)
        ):
            return [(selected[0], selected[1])]
    return []


class HudOverlay:
    """把 HUD pack 合成为 RGBA 图层。"""

    def __init__(
        self,
        pack: Pack,
        chart: HudChartInfo,
        *,
        jacket: bytes | None = None,
        font_path: Path | None = None,
        width: int = 1280,
        height: int = 720,
    ) -> None:
        entry = pack.entries.get("hud/scene")
        if entry is None:
            raise ValueError("HUD pack 缺少 hud/scene")
        self._scene = pack.read("hud/scene")
        self._meta = entry.meta
        self.chart = chart
        self.width = width
        self.height = height
        self._textures = self._decode_textures(jacket)
        self._materials = self._decode_materials()
        self._primitive = self._decode_primitives()
        self._fonts = self._decode_fonts()
        self._font_path = font_path
        self._base = self._build_base()

    def _decode_textures(self, jacket: bytes | None) -> list[Image.Image | None]:
        textures = self._meta.get("textures")
        if not isinstance(textures, list):
            raise ValueError("HUD scene 缺少 textures")
        result: list[Image.Image | None] = []
        for raw in textures:
            if not isinstance(raw, Mapping):
                result.append(None)
                continue
            source = raw.get("source")
            if isinstance(source, Mapping) and source.get("kind") == "jacket":
                image = None
                if jacket:
                    try:
                        image = Image.open(io.BytesIO(jacket)).convert("RGBA")
                    except (OSError, ValueError):
                        image = None
                result.append(image)
            elif isinstance(source, Mapping):
                result.append(_load_image(source, self._scene))
            else:
                result.append(None)
        return result

    def _decode_materials(self) -> list[_Material]:
        raw = self._meta.get("materials")
        if not isinstance(raw, list):
            raise ValueError("HUD scene 缺少 materials")
        result: list[_Material] = []
        for item in raw:
            if not isinstance(item, Mapping):
                result.append(_Material(-1, 3))
                continue
            texture = item.get("texture", -1)
            blend = item.get("blend", 3)
            result.append(
                _Material(
                    texture if type(texture) is int else -1,
                    blend if type(blend) is int else 3,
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

    def _selected_primitives(self) -> list[int]:
        slots = self._meta.get("slots")
        if not isinstance(slots, list):
            return []
        difficulty = self.chart.difficulty.upper()
        speed = str(self.chart.speed_row)
        result: list[int] = []
        for slot in slots:
            if not isinstance(slot, Mapping):
                continue
            kind = slot.get("type")
            if kind == "fixed":
                first = slot.get("first")
                count = slot.get("count")
                if type(first) is int and type(count) is int:
                    result.extend(range(first, first + count))
            elif kind == "zero":
                first = slot.get("first")
                count = slot.get("count")
                if type(first) is int and type(count) is int:
                    result.extend(range(first, first + count))
            elif kind == "choice":
                key = str(slot.get("key"))
                value = {
                    "difficulty": difficulty,
                    "speed": speed,
                    "mirror": "none",
                    "jacket": "jacket",
                    "stock": "0",
                    "level": "normal",
                }.get(key)
                if value is not None:
                    for first, count in _choice(slots, key, value):
                        result.extend(range(first, first + count))
            elif kind == "gauge":
                first = slot.get("first")
                if type(first) is int:
                    result.append(first)
        return result

    def _primitive_triangles(self, index: int) -> list[tuple[np.ndarray, ...]]:
        positions = self._primitive["positions"][index].reshape(6, 3)
        uvs = self._primitive["uvs"][index].reshape(6, 2)
        colors = self._primitive["multiply"][index].reshape(6, 4)
        adds = self._primitive["add"][index].reshape(6, 4)
        material = int(self._primitive["materials"][index])
        return [
            (
                positions[a : a + 3, :2],
                uvs[a : a + 3],
                colors[a : a + 3],
                adds[a : a + 3],
                np.array([material]),
            )
            for a in (0, 3)
        ]

    def _build_base(self) -> Image.Image:
        base = Image.new("RGBA", (HUD_VIEW_WIDTH, HUD_VIEW_HEIGHT))
        for index in self._selected_primitives():
            for triangle in self._primitive_triangles(index):
                _draw_hud_triangle(
                    base,
                    triangle[0],
                    triangle[1],
                    triangle[2],
                    triangle[3],
                    int(triangle[4][0]),
                    self._materials,
                    self._textures,
                )
        return base

    def _font(self, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        if self._font_path is not None and self._font_path.exists():
            try:
                return ImageFont.truetype(str(self._font_path), size)
            except OSError:
                pass
        return ImageFont.load_default()

    def _cjk_font(self, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        if self._font_path is not None:
            candidate = self._font_path.with_name("ResourceHanRoundedCN-Bold.ttf")
            if candidate.exists():
                try:
                    return ImageFont.truetype(str(candidate), size)
                except OSError:
                    pass
        return self._font(size)

    def render(
        self,
        *,
        score: int,
        combo: int,
        counts: tuple[int, int, int, int] | None = None,
        total: int = 0,
    ) -> Image.Image:
        result = self._base.copy()
        layer = Image.new("RGBA", result.size)
        draw = ImageDraw.Draw(layer)
        slots = self._meta.get("slots")
        if isinstance(slots, list):
            counts = counts or (0, 0, 0, 0)
            values = {
                "score": score,
                "combo": combo,
                "level": int(self.chart.level) if self.chart.level.isdigit() else 0,
                "justiceCritical": counts[0],
                "justice": counts[1],
                "attack": counts[2],
                "miss": counts[3],
            }
            for slot in slots:
                if not isinstance(slot, Mapping):
                    continue
                kind = slot.get("type")
                if kind == "number":
                    name = slot.get("value")
                    if isinstance(name, str) and name in values:
                        self._draw_number(result, slot, values[name])
                elif kind == "text":
                    name = slot.get("value")
                    text = (
                        {
                            "title": self.chart.title,
                            "artist": self.chart.artist,
                            "worldsEndTag": "",
                        }.get(name)
                        if isinstance(name, str)
                        else None
                    )
                    if text is not None:
                        self._draw_text(result, slot, text)
        # 页面未绑定玩家时使用固定游客卡；盖住 HUD pack 中不可解析的头像占位。
        draw.rounded_rectangle((226, 70, 458, 146), radius=3, fill=(250, 250, 250, 255))
        draw.text(
            (150, 104),
            "Lv.**",
            font=self._cjk_font(22),
            fill=(25, 25, 25, 255),
        )
        draw.text(
            (224, 104),
            "落雪查分器",
            font=self._cjk_font(20),
            fill=(25, 25, 25, 255),
        )
        if total > 0:
            width = round(548 * min(1.0, combo / total))
            if width > 0:
                draw.rectangle(
                    (685, 77, 685 + width, 102),
                    fill=(69, 182, 255, 190),
                )
        result.alpha_composite(layer)
        if self.width != HUD_VIEW_WIDTH or self.height != HUD_VIEW_HEIGHT:
            result = result.resize(
                (self.width, self.height),
                Image.Resampling.LANCZOS,
            )
        return result

    def _draw_text(
        self,
        target: Image.Image,
        slot: Mapping[str, Any],
        text: str,
    ) -> None:
        """按 HUD pack 的位图字体和 registered cast 规则排版一行文字。"""
        font_index = slot.get("font")
        profile = slot.get("profile")
        matrix = slot.get("matrix")
        materials = slot.get("materials")
        if (
            type(font_index) is not int
            or font_index < 0
            or font_index >= len(self._fonts)
            or not isinstance(profile, Mapping)
            or not isinstance(matrix, list)
            or len(matrix) != 12
            or not isinstance(materials, list)
        ):
            return
        font = self._fonts[font_index]
        source: list[int] = []
        for char in text:
            codepoint = ord(char)
            glyph = font.glyph_index(codepoint) if codepoint <= 0xFFFF else -1
            if glyph < 0:
                self._draw_unregistered_text(target, slot, text)
                return
            source.append(glyph)
        scale_x = np.float32(float(profile.get("scaleX", 1.0)))
        scale_y = np.float32(float(profile.get("scaleY", 1.0)))
        width = float(profile.get("width", 0.0))
        height_limit = float(profile.get("height", 0.0))
        flags = int(profile.get("flags", 0))
        no_page = 0xFF

        def edge(index: int) -> int:
            if int(font.page[index]) == no_page:
                return 0
            return int(font.origin_x[index]) + int(font.source_w[index])

        advance = np.float32(0.0)
        measured = np.float32(0.0)
        for index in source:
            measured = np.float32(advance + np.float32(edge(index) * scale_x))
            advance = np.float32(advance + np.float32(font.advance[index] * scale_x))
        registered = bool(slot.get("registered"))
        if measured > width and not registered:
            if flags & 1:
                self._draw_unregistered_text(target, slot, text)
                return
            scale_x = np.float32(
                np.float32(scale_x * np.float32(width)) / measured * np.float32(0.999)
            )
        height = np.float32(font.pixel_size * scale_y)
        if height > height_limit:
            self._draw_unregistered_text(target, slot, text)
            return
        horizontal = (flags & 12) >> 2
        right = np.float32(0.0)
        advance = np.float32(0.0)
        for index in source:
            right = np.float32(advance + np.float32(edge(index) * scale_x))
            advance = np.float32(advance + np.float32(font.advance[index] * scale_x))
        x = np.float32(0.0)
        if horizontal == 1:
            x = np.float32(int(np.float32((width - right) * 0.5)))
        elif horizontal == 2:
            x = np.float32(width - right)
        vertical = (flags & 48) >> 4
        baseline = np.float32(0.0)
        if vertical == 1:
            baseline = np.float32(int(np.float32((height_limit - height) * 0.5)))
        elif vertical == 2:
            baseline = np.float32(height_limit - height)
        pivot_x = np.float32(float(profile.get("pivotX", 0.0)))
        pivot_y = np.float32(float(profile.get("pivotY", 0.0)))
        colors = (
            slot.get("multiply", [[255, 255, 255, 255]] * HUD_VERTICES),
            slot.get("add", [[0, 0, 0, 255]] * HUD_VERTICES),
        )
        if not registered and isinstance(slot.get("fallback"), Mapping):
            fallback = slot["fallback"]
            colors = (
                fallback.get("multiply", colors[0]),
                fallback.get("add", colors[1]),
            )
        multiply = np.asarray(colors[0], dtype="f4")
        add = np.asarray(colors[1], dtype="f4")

        for index in source:
            page = int(font.page[index])
            if page != no_page and page < len(font.pages):
                atlas_width, atlas_height = font.pages[page]
                origin_x = np.float32(float(font.origin_x[index]))
                origin_y = np.float32(float(font.origin_y[index]))
                source_x = np.float32(float(font.source_x[index]))
                source_y = np.float32(float(font.source_y[index]))
                source_w = np.float32(float(font.source_w[index]))
                source_h = np.float32(float(font.source_h[index]))
                left = np.float32(x + np.float32((origin_x - 1) * scale_x) - pivot_x)
                glyph_top = np.float32(
                    height
                    + np.float32((-origin_y - np.float32(font.descent) + 2) * scale_y)
                )
                top = np.float32(glyph_top + np.float32(baseline - pivot_y))
                right_edge = np.float32(
                    np.float32((source_w + 2) * scale_x)
                    + np.float32(x + np.float32((origin_x - 1) * scale_x))
                    - pivot_x
                )
                bottom = np.float32(
                    np.float32((source_h + 2) * scale_y)
                    + glyph_top
                    + np.float32(baseline - pivot_y)
                )
                inv_w = np.float32(1.0 / atlas_width)
                inv_h = np.float32(1.0 / atlas_height)
                uv_bias = np.float32(0.00001)
                u0 = np.float32(np.float32((source_x - 1) * inv_w) + uv_bias)
                v0 = np.float32(np.float32((source_y - 1) * inv_h) + uv_bias)
                u1 = np.float32(np.float32((source_x + source_w + 1) * inv_w) + uv_bias)
                v1 = np.float32(np.float32((source_y + source_h + 1) * inv_h) + uv_bias)
                local = np.array(
                    [
                        [right_edge, top, 0.0],
                        [left, top, 0.0],
                        [left, bottom, 0.0],
                        [right_edge, bottom, 0.0],
                    ],
                    dtype="f4",
                )
                transformed = _transform_hud_vertices(matrix, local)
                quad_uvs = np.array(
                    [[u1, v0], [u0, v0], [u0, v1], [u1, v1]],
                    dtype="f4",
                )
                quad = np.asarray(_QUAD)
                positions = transformed[quad]
                quad_uvs = quad_uvs[quad]
                triangle_colors = multiply[quad]
                triangle_adds = add[quad]
                material = materials[page]
                if type(material) is int:
                    for first in (0, 3):
                        _draw_hud_triangle(
                            target,
                            positions[first : first + 3, :2],
                            quad_uvs[first : first + 3],
                            triangle_colors[first : first + 3],
                            triangle_adds[first : first + 3],
                            material,
                            self._materials,
                            self._textures,
                        )
            x = np.float32(x + np.float32(font.advance[index] * scale_x))

    def _draw_unregistered_text(
        self,
        target: Image.Image,
        slot: Mapping[str, Any],
        text: str,
    ) -> None:
        """字体缺字或布局越界时保留可读回退，不影响其他 HUD 图元。"""
        matrix = slot.get("matrix")
        profile = slot.get("profile")
        if (
            not isinstance(matrix, list)
            or len(matrix) != 12
            or not isinstance(profile, Mapping)
        ):
            return
        draw = ImageDraw.Draw(target)
        draw.text(
            (float(matrix[3]), float(matrix[7]) - float(profile.get("pivotY", 0))),
            text,
            font=self._cjk_font(max(8, round(float(profile.get("scaleY", 1)) * 16))),
            fill=(40, 50, 50, 255),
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
        digits = profile.get("digits", 1)
        flags = profile.get("flags", 0)
        group_size = profile.get("groupSize", 0)
        if (
            type(digits) is not int
            or type(flags) is not int
            or not isinstance(group_size, int)
        ):
            return
        shown = min(max(0, value), 10**digits - 1)
        width_count = digits if flags & 4 else len(str(shown))
        chars: list[int] = []
        if flags & 2 and group_size > 0:
            text = f"{shown:,}"
            chars = [ord(char) - ord("0") if char.isdigit() else 10 for char in text]
        else:
            text = str(shown).rjust(width_count, "0" if flags & 4 else " ")
            chars = [ord(char) - ord("0") if char.isdigit() else -1 for char in text]
        digit_width = float(profile.get("digitWidth", 0))
        punct_width = float(profile.get("punctuationWidth", 0))
        spacing = float(profile.get("spacing", 0))
        measured = 0.0
        for char in chars:
            measured += punct_width if char == 10 else digit_width
            measured += spacing
        measured = max(0.0, measured - spacing)
        available = float(profile.get("width", 0)) - measured
        layout_flags = int(profile.get("layoutFlags", 0))
        x = -float(profile.get("pivotX", 0))
        if (layout_flags & 12) == 4:
            x += available * 0.5
        elif (layout_flags & 12) == 8:
            x += available
        y = float(profile.get("pivotY", 0))
        digit_height = float(profile.get("digitHeight", 0))
        punct_height = float(profile.get("punctuationHeight", 0))
        y_down = bool(slot.get("yDown"))
        multiply = slot.get("multiply", [[255, 255, 255, 255]] * HUD_VERTICES)
        add = slot.get("add", [[0, 0, 0, 255]] * HUD_VERTICES)
        if not isinstance(multiply, list) or not isinstance(add, list):
            return
        for char in chars:
            if char < 0 or char >= len(references):
                x += digit_width + spacing
                continue
            reference = references[char]
            if not isinstance(reference, Mapping):
                continue
            material = reference.get("material")
            uvs = reference.get("uvs")
            if type(material) is not int or not isinstance(uvs, list) or len(uvs) != 8:
                continue
            width = punct_width if char == 10 else digit_width
            height = punct_height if char == 10 else digit_height
            y_top = -y if y_down else y
            y_bottom = y_top + height if y_down else y_top - height
            local = np.array(
                [
                    x,
                    y_top,
                    0,
                    x,
                    y_bottom,
                    0,
                    x + width,
                    y_top,
                    0,
                    x + width,
                    y_bottom,
                    0,
                ],
                dtype="f4",
            )
            transformed = np.empty((4, 3), dtype="f4")
            for vertex in range(4):
                lx, ly, lz = local[vertex * 3 : vertex * 3 + 3]
                for row in range(3):
                    offset = row * 4
                    transformed[vertex, row] = np.float32(
                        np.float32(
                            np.float32(np.float32(ly) * np.float32(matrix[offset + 1]))
                            + np.float32(np.float32(lx) * np.float32(matrix[offset]))
                        )
                        + np.float32(
                            np.float32(np.float32(lz) * np.float32(matrix[offset + 2]))
                            + np.float32(matrix[offset + 3])
                        )
                    )
            transformed[:, 1] += 20.0
            quad = np.array([0, 1, 2, 2, 1, 3])
            positions = transformed[quad]
            quad_uvs = np.asarray(uvs, dtype="f4").reshape(4, 2)[quad]
            colors = np.asarray(multiply, dtype="f4")[quad]
            adds = np.asarray(add, dtype="f4")[quad]
            for first in (0, 3):
                _draw_hud_triangle(
                    target,
                    positions[first : first + 3, :2],
                    quad_uvs[first : first + 3],
                    colors[first : first + 3],
                    adds[first : first + 3],
                    material,
                    self._materials,
                    self._textures,
                )
            x += width + spacing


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


def _draw_hud_triangle(
    target: Image.Image,
    positions: np.ndarray,
    uvs: np.ndarray,
    colors: np.ndarray,
    adds: np.ndarray,
    material_index: int,
    materials: list[_Material],
    textures: list[Image.Image | None],
) -> None:
    if material_index < 0 or material_index >= len(materials):
        return
    material = materials[material_index]
    texture = (
        textures[material.texture] if 0 <= material.texture < len(textures) else None
    )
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
    inside = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6)
    if not inside.any():
        return
    u = a * uvs[0, 0] + b * uvs[1, 0] + c * uvs[2, 0]
    v = a * uvs[0, 1] + b * uvs[1, 1] + c * uvs[2, 1]
    color = (
        a[..., None] * colors[0] + b[..., None] * colors[1] + c[..., None] * colors[2]
    ) / 255.0
    add = (
        a[..., None] * adds[0] + b[..., None] * adds[1] + c[..., None] * adds[2]
    ) / 255.0
    if texture is not None:
        image = np.asarray(texture, dtype="f4") / 255.0
        tx = np.clip((u * texture.width).astype(int), 0, texture.width - 1)
        ty = np.clip((v * texture.height).astype(int), 0, texture.height - 1)
        source = image[ty, tx]
    else:
        source = np.ones((*u.shape, 4), dtype="f4")
    source[..., :3] = np.clip(source[..., :3] * color[..., :3] + add[..., :3], 0, 1)
    source[..., 3] = np.clip(source[..., 3] * color[..., 3], 0, 1)
    patch = np.zeros((y_max - y_min, x_max - x_min, 4), dtype="f4")
    patch[inside] = source[inside]
    rgba = (np.clip(patch, 0, 1) * 255).astype("u1")
    layer = Image.fromarray(rgba, "RGBA")
    target.alpha_composite(layer, (x_min, y_min))


__all__ = ["HUD_VIEW_HEIGHT", "HUD_VIEW_WIDTH", "HudChartInfo", "HudOverlay"]
