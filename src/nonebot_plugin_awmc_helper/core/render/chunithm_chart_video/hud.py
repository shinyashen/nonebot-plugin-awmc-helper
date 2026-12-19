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
        title_font = self._font(24)
        artist_font = self._font(14)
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
                if not isinstance(slot, Mapping) or slot.get("type") != "number":
                    continue
                name = slot.get("value")
                if isinstance(name, str) and name in values:
                    self._draw_number(result, slot, values[name])
        draw.text(
            (1502, 125),
            self.chart.title,
            font=title_font,
            fill=(40, 50, 50, 255),
        )
        draw.text(
            (1502, 153),
            self.chart.artist,
            font=artist_font,
            fill=(70, 72, 68, 255),
        )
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
