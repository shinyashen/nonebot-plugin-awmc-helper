"""落雪 ``hud/hudScene.ts`` 的公开场景读取与几何装配语义。

本模块只负责 pack 原始顶点列、chart 准备与逐帧 geometry 组装。字体排版与
number/gauge 规则分别复用 :mod:`hud_text_layout` 与 :mod:`hud_values`。
"""

from __future__ import annotations

from typing import Any, Literal, ClassVar, TypeAlias
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

import numpy as np
from numpy.typing import ArrayLike

from .pack import Pack
from .hud_font import decode_hud_font
from .hud_values import (
    HudDigitRun,
    layout_hud_digits,
    resolve_hud_gauge,
    create_hud_digit_run,
)
from .effects_math import f32
from .hud_text_layout import (
    HudFont,
    HudTextGlyph,
    HudTextLayout,
    HudTextProfile,
    layout_hud_tag_line,
    layout_hud_text_line,
)

HUD_SCENE_ENTRY = "hud/scene"
HUD_VERTICES = 6
_QUAD = (0, 1, 2, 2, 1, 3)
_NUMBER_GLYPHS = 17
_TEXT_GLYPHS = 2048
_MISSING = object()
_COUNT_VALUES = ("justiceCritical", "justice", "attack", "miss")


@dataclass(frozen=True, slots=True)
class HudScene:
    """一个 HUD pack entry 展开后的固定顶点列与字体。"""

    meta: Mapping[str, Any] | "HudSceneMeta"
    positions: np.ndarray
    uvs: np.ndarray
    secondary_uvs: np.ndarray
    multiply: np.ndarray
    add: np.ndarray
    materials: np.ndarray
    fonts: tuple[HudFont, ...]
    capacity: int
    bytes: bytes


@dataclass(frozen=True, slots=True)
class HudSampling:
    """纹理采样器状态；字段名对应 pack 的 snake_case 记录。"""

    min_filter: Literal["nearest", "linear"]
    mag_filter: Literal["nearest", "linear"]
    wrap_s: Literal["repeat", "clamp"]
    wrap_t: Literal["repeat", "clamp"]


@dataclass(frozen=True, slots=True)
class HudTexture:
    """HUD 引用的一张发布图、曲绘或 scene 内嵌纹理。"""

    id: str
    width: int
    height: int
    source: Any
    channels: str | None = None


@dataclass(frozen=True, slots=True)
class HudSecondaryMaterial:
    """HUD 的第二纹理与混合状态。"""

    texture: int
    blend_mode: Literal[9, 10, 11, 12]
    sampling: HudSampling | None = None


@dataclass(frozen=True, slots=True)
class HudMaterial:
    """一项 HUD material 主/次纹理、采样与 blend。"""

    texture: int = -1
    sampling: HudSampling | None = None
    blend: Literal[0, 3, 4] = 0
    secondary: HudSecondaryMaterial | None = None


@dataclass(frozen=True, slots=True)
class HudView:
    """HUD 固定的逻辑界面尺寸。"""

    width: int
    height: int


@dataclass(frozen=True, slots=True)
class HudVertexColors:
    """六个顶点的 multiply/add RGBA byte。"""

    multiply: Sequence[Sequence[int]] | np.ndarray
    add: Sequence[Sequence[int]] | np.ndarray


@dataclass(frozen=True, slots=True)
class HudGaugeHead:
    """gauge fill 末端的动态指针。"""

    first: int
    parent: Sequence[float] | np.ndarray
    vertices: Sequence[float] | np.ndarray
    y: float
    scale_y: float
    x: Sequence[Sequence[float]] | np.ndarray
    scale_x: Sequence[Sequence[float]] | np.ndarray


@dataclass(frozen=True, slots=True, kw_only=True)
class HudFixedSlot:
    type: Literal["fixed"] = "fixed"
    first: int
    count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class HudChoiceSlot:
    type: Literal["choice"] = "choice"
    key: str
    variants: Mapping[str, tuple[int, int]]


@dataclass(frozen=True, slots=True, kw_only=True)
class HudZeroSlot:
    type: Literal["zero"] = "zero"
    value: str
    first: int
    count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class HudClearSlot:
    type: Literal["clear"] = "clear"
    first: int
    count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class HudGaugeSlot:
    type: Literal["gauge"] = "gauge"
    first: int
    uncleared_uvs: Sequence[float] | None = None
    keys: Sequence[Sequence[float]]
    rectangles: Sequence[Sequence[float]]
    corners: Sequence[int]
    head: HudGaugeHead | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class HudNumberSlot(HudVertexColors):
    type: Literal["number"] = "number"
    value: str
    profile: Any
    matrix: Sequence[float]
    y_down: bool
    references: Sequence[Any]
    levels: Sequence[str] | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class HudTextSlot(HudVertexColors):
    type: Literal["text"] = "text"
    value: str
    registered: bool
    font: int
    profile: Any
    matrix: Sequence[float]
    materials: Sequence[int]
    fallback: HudVertexColors | Mapping[str, Any]
    levels: Sequence[str] | None = None
    cell: float | None = None


HudSlot: TypeAlias = (
    HudFixedSlot
    | HudChoiceSlot
    | HudZeroSlot
    | HudClearSlot
    | HudGaugeSlot
    | HudNumberSlot
    | HudTextSlot
)


@dataclass(frozen=True, slots=True)
class HudSceneMeta(Mapping[str, Any]):
    """类型化 HUD scene metadata，同时保留上游 camelCase 键读取。"""

    view: HudView
    textures: Sequence[HudTexture]
    materials: Sequence[HudMaterial]
    fonts: Sequence[Mapping[str, Any]]
    primitives: Mapping[str, int]
    gauge_limit: float
    slots: Sequence[HudSlot]
    missing: Sequence[Mapping[str, Any]] = ()

    _KEYS: ClassVar[tuple[str, ...]] = (
        "view",
        "textures",
        "materials",
        "fonts",
        "primitives",
        "gaugeLimit",
        "slots",
        "missing",
    )
    _ALIASES: ClassVar[dict[str, str]] = {
        "view": "view",
        "textures": "textures",
        "materials": "materials",
        "fonts": "fonts",
        "primitives": "primitives",
        "gaugeLimit": "gauge_limit",
        "gauge_limit": "gauge_limit",
        "slots": "slots",
        "missing": "missing",
    }

    def __getitem__(self, key: str) -> Any:
        name = self._ALIASES.get(key)
        if name is None:
            raise KeyError(key)
        return getattr(self, name)

    def __iter__(self):
        return iter(self._KEYS)

    def __len__(self) -> int:
        return len(self._KEYS)


@dataclass(frozen=True, slots=True)
class HudChart:
    """谱面生命周期内固定的 HUD 元数据。"""

    title: str
    artist: str
    difficulty: str
    raw_level: int
    level_decimal: int
    ex_type: int
    jacket: bool
    speed_row: int
    star_dif_type: int | None = None
    worlds_end_tag: str | None = None
    mirror: bool | None = None


@dataclass(frozen=True, slots=True)
class HudValues:
    """一帧 HUD 所需的累计判定值。"""

    score: int
    combo: int
    gauge: float
    counts: Sequence[int]


@dataclass(slots=True)
class HudGeometry:
    """一帧按 draw 顺序写入的顶点流。"""

    count: int
    positions: np.ndarray
    uvs: np.ndarray
    secondary_uvs: np.ndarray
    multiply: np.ndarray
    add: np.ndarray
    materials: np.ndarray


@dataclass(frozen=True, slots=True)
class HudPreparedText:
    glyphs: tuple[HudTextGlyph, ...] = ()
    registered: bool = False
    scroll_period: float | None = None


@dataclass(slots=True)
class HudChartState:
    """谱面固定的 choice、level 与已排版文本。"""

    choices: dict[str, str]
    level: int
    texts: dict[int, HudPreparedText]
    missing: list[str]


def _field(record: Any, snake: str, camel: str, default: Any = None) -> Any:
    if isinstance(record, Mapping):
        return record.get(snake, record.get(camel, default))
    return getattr(record, snake, getattr(record, camel, default))


def primitive_columns(count: int) -> dict[str, int]:
    """返回固定 primitive 各列在场景 entry 内的起止字节。"""
    if type(count) is not int or count < 0:
        raise ValueError("HUD primitive count must be a nonnegative integer")
    positions = 0
    uvs = positions + count * 18 * 4
    secondary_uvs = uvs + count * 12 * 4
    multiply = secondary_uvs + count * 12 * 4
    add = multiply + count * 24
    materials = add + count * 24
    return {
        "positions": positions,
        "uvs": uvs,
        "secondary_uvs": secondary_uvs,
        "multiply": multiply,
        "add": add,
        "materials": materials,
        "end": materials + count * 2,
    }


def read_hud_scene(pack: Pack) -> HudScene:
    """读取 ``hud/scene``，展开固定顶点列并解码全部字体。"""
    entry = pack.entries.get(HUD_SCENE_ENTRY)
    if entry is None or entry.kind != "hud":
        raise ValueError("The pack holds no interface scene")
    meta = entry.meta
    if not isinstance(meta, Mapping):
        raise ValueError("HUD scene metadata must be an object")
    raw = pack.read(HUD_SCENE_ENTRY)
    primitives = meta.get("primitives")
    if not isinstance(primitives, Mapping):
        raise ValueError("HUD scene primitives are missing")
    count = primitives.get("count")
    offset = primitives.get("offset")
    if type(count) is not int or count < 0 or type(offset) is not int or offset < 0:
        raise ValueError("HUD primitive layout is invalid")
    columns = primitive_columns(count)
    if offset + columns["end"] > len(raw):
        raise ValueError("HUD primitive columns are outside the scene")
    data = raw[offset:]

    # 各列各自截取，避免把后续列误读为当前列。
    material_end = columns["end"]
    positions = np.frombuffer(
        data[columns["positions"] : columns["uvs"]],
        dtype="<f4",
    ).copy()
    uvs = np.frombuffer(
        data[columns["uvs"] : columns["secondary_uvs"]],
        dtype="<f4",
    ).copy()
    secondary_uvs = np.frombuffer(
        data[columns["secondary_uvs"] : columns["multiply"]],
        dtype="<f4",
    ).copy()
    multiply = np.frombuffer(
        data[columns["multiply"] : columns["add"]],
        dtype="u1",
    ).copy()
    adds = np.frombuffer(
        data[columns["add"] : columns["materials"]],
        dtype="u1",
    ).copy()
    materials = np.frombuffer(
        data[columns["materials"] : material_end],
        dtype="<u2",
    ).copy()

    raw_slots = meta.get("slots")
    if not isinstance(raw_slots, Sequence) or isinstance(
        raw_slots,
        (str, bytes),
    ):
        raise ValueError("HUD scene slots are missing")
    capacity = 0
    for slot in raw_slots:
        kind = _field(slot, "type", "type")
        if kind == "fixed":
            capacity += int(_field(slot, "count", "count", 0))
        elif kind == "choice":
            variants = _field(slot, "variants", "variants", {})
            if isinstance(variants, Mapping) and variants:
                capacity += max(int(variant[1]) for variant in variants.values())
        elif kind == "gauge":
            capacity += 2 if _field(slot, "head", "head", None) else 1
        elif kind in {"zero", "clear"}:
            capacity += int(_field(slot, "count", "count", 0))
        elif kind == "number":
            capacity += _NUMBER_GLYPHS
        else:
            capacity += _TEXT_GLYPHS
    raw_fonts = meta.get("fonts", ())
    if not isinstance(raw_fonts, (list, tuple)):
        raise ValueError("HUD scene fonts are invalid")
    fonts = tuple(decode_hud_font(font, raw) for font in raw_fonts)
    return HudScene(
        meta=meta,
        positions=positions,
        uvs=uvs,
        secondary_uvs=secondary_uvs,
        multiply=multiply,
        add=adds,
        materials=materials,
        fonts=fonts,
        capacity=capacity,
        bytes=raw,
    )


def create_hud_geometry(scene: HudScene) -> HudGeometry:
    """按场景最大 draw 数分配一帧可复用 geometry。"""
    capacity = scene.capacity
    return HudGeometry(
        count=0,
        positions=np.zeros(capacity * 18, dtype=np.float32),
        uvs=np.zeros(capacity * 12, dtype=np.float32),
        secondary_uvs=np.zeros(capacity * 12, dtype=np.float32),
        multiply=np.zeros(capacity * 24, dtype=np.uint8),
        add=np.zeros(capacity * 24, dtype=np.uint8),
        materials=np.zeros(capacity, dtype=np.uint16),
    )


def _text_profile(value: Any) -> HudTextProfile:
    if isinstance(value, HudTextProfile):
        return value
    return HudTextProfile(
        flags=int(_field(value, "flags", "flags", 0)),
        width=float(_field(value, "width", "width", 0.0)),
        height=float(_field(value, "height", "height", 0.0)),
        pivot_x=float(_field(value, "pivot_x", "pivotX", 0.0)),
        pivot_y=float(_field(value, "pivot_y", "pivotY", 0.0)),
        scale_x=float(_field(value, "scale_x", "scaleX", 1.0)),
        scale_y=float(_field(value, "scale_y", "scaleY", 1.0)),
    )


def _level_choice(scene: HudScene, chart: HudChart) -> tuple[str, int]:
    if chart.ex_type == 2:
        star = f"worlds-end:{chart.star_dif_type}"
        slots = scene.meta.get("slots", ())
        known = any(
            _field(slot, "type", "type") == "choice"
            and _field(slot, "key", "key") == "level"
            and star in _field(slot, "variants", "variants", {})
            for slot in slots
        )
        return (star if known else "worlds-end"), -1
    encoded = (chart.raw_level * 100 + (chart.level_decimal % 100)) & 0xFFFFFFFF
    if encoded >= 0x80000000:
        encoded -= 0x100000000
    return (
        "plus" if (encoded & 0xFFFFFFFF) % 100 >= 50 else "normal",
        int(encoded / 100) or 0,
    )


def prepare_hud_chart(scene: HudScene, chart: HudChart) -> HudChartState:
    """固化 chart choice，并一次性排版所有可见 text slot。"""
    level_mode, level_integer = _level_choice(scene, chart)
    choices = {
        "difficulty": chart.difficulty.upper(),
        "mirror": (
            "none"
            if _field(chart, "mirror", "mirror", _MISSING) is _MISSING
            or chart.mirror is None
            else "true"
            if chart.mirror
            else "false"
        ),
        "speed": str(chart.speed_row),
        "level": level_mode,
        "jacket": "jacket" if chart.jacket else "none",
        "stock": "0",
    }
    picked = {f"{key}:{value}" for key, value in choices.items()}
    missing: list[str] = []
    raw_missing = scene.meta.get("missing", ())
    if isinstance(raw_missing, (list, tuple)):
        for item in raw_missing:
            item_choices = _field(item, "choices", "choices", ())
            if any(choice in picked for choice in item_choices):
                missing.append(str(_field(item, "reason", "reason", "")))
    texts: dict[int, HudPreparedText] = {}
    raw_slots = scene.meta.get("slots")
    if not isinstance(raw_slots, Sequence) or isinstance(
        raw_slots,
        (str, bytes),
    ):
        raise ValueError("HUD scene slots are missing")
    for slot_index, slot in enumerate(raw_slots):
        kind = _field(slot, "type", "type")
        key = _field(slot, "key", "key")
        variants = _field(slot, "variants", "variants", {})
        if kind == "choice" and key != "stock":
            if not isinstance(variants, Mapping) or choices[str(key)] not in variants:
                raise ValueError(f"The interface has no {key} {choices[str(key)]}")
        if kind != "text":
            continue
        levels = _field(slot, "levels", "levels", None)
        if levels is not None and level_mode not in levels:
            continue
        value_name = str(_field(slot, "value", "value"))
        text_value = getattr(chart, value_name, None)
        if text_value is None:
            missing.append("WORLD'S END tag: the chart names no tag")
            continue
        font_index = int(_field(slot, "font", "font"))
        font = scene.fonts[font_index]
        profile = _text_profile(_field(slot, "profile", "profile"))
        cell = _field(slot, "cell", "cell", _MISSING)
        if cell is _MISSING or cell is None:
            layout: HudTextLayout = layout_hud_text_line(
                profile,
                font,
                str(text_value),
                bool(_field(slot, "registered", "registered", False)),
            )
        else:
            layout = layout_hud_tag_line(
                profile,
                font,
                str(text_value),
                float(cell),
            )
        if layout.status != "ready":
            prefix = "WORLD'S END tag" if value_name == "worldsEndTag" else value_name
            missing.append(f"{prefix}: {layout.reason}")
        texts[slot_index] = (
            HudPreparedText(
                tuple(layout.glyphs),
                layout.registered,
                layout.scroll_period,
            )
            if layout.status == "ready"
            else HudPreparedText()
        )
    return HudChartState(choices, level_integer, texts, missing)


def _key_value(keys: Sequence[Sequence[float]], time: float) -> float:
    frame = f32(time)
    first_time = f32(float(keys[0][0]))
    if frame <= first_time:
        return f32(float(keys[0][1]))
    last_time = f32(float(keys[-1][0]))
    if frame >= last_time:
        return f32(float(keys[-1][1]))
    next_index = 1
    while f32(float(keys[next_index][0])) <= frame:
        next_index += 1
    previous_time, previous, interpolation = keys[next_index - 1]
    if interpolation == 0:
        return f32(float(previous))
    amount = f32(
        f32(frame - f32(float(previous_time)))
        / f32(float(keys[next_index][0]) - float(previous_time))
    )
    return f32(
        f32(f32(float(previous)) * f32(1.0 - amount))
        + f32(f32(float(keys[next_index][1])) * amount)
    )


def _place_head(head: Any, time: float) -> np.ndarray:
    scale_x = _key_value(_field(head, "scale_x", "scaleX"), time)
    x = _key_value(_field(head, "x", "x"), time)
    local = np.zeros(12, dtype=np.float32)
    local[0] = scale_x
    local[3] = x
    local[5] = f32(float(_field(head, "scale_y", "scaleY")))
    local[7] = f32(float(_field(head, "y", "y")))
    local[10] = 1.0
    parent = _field(head, "parent", "parent")
    output = np.zeros(12, dtype=np.float32)
    for index in range(12):
        row = index - index % 4
        column = index % 4
        output[index] = f32(
            f32(
                f32(f32(float(parent[row + 3])) * (1.0 if column == 3 else 0.0))
                + f32(f32(float(parent[row + 2])) * float(local[8 + column]))
            )
            + f32(
                f32(f32(float(parent[row + 1])) * float(local[4 + column]))
                + f32(f32(float(parent[row])) * float(local[column]))
            )
        )
    return output


def _fill_rectangle(slot: Any, time: float) -> np.ndarray:
    keys = _field(slot, "keys", "keys")
    rectangles = _field(slot, "rectangles", "rectangles")
    frame = f32(time)
    first_time = f32(float(keys[0][0]))
    if frame <= first_time:
        return np.asarray(rectangles[int(keys[0][1])], dtype=np.float32)
    last_time = f32(float(keys[-1][0]))
    if frame >= last_time:
        return np.asarray(rectangles[int(keys[-1][1])], dtype=np.float32)
    next_index = 1
    while f32(float(keys[next_index][0])) <= frame:
        next_index += 1
    previous_time, previous_reference, interpolation = keys[next_index - 1]
    if interpolation == 0:
        return np.asarray(rectangles[int(previous_reference)], dtype=np.float32)
    start = np.asarray(rectangles[int(previous_reference)], dtype=np.float32)
    end = np.asarray(rectangles[int(keys[next_index][1])], dtype=np.float32)
    amount = f32(
        f32(frame - f32(float(previous_time)))
        / f32(float(keys[next_index][0]) - float(previous_time))
    )
    complement = f32(1.0 - amount)
    return np.asarray(
        [f32(f32(start[i] * complement) + f32(end[i] * amount)) for i in range(4)],
        dtype=np.float32,
    )


def _number_value(name: str, chart: HudChartState, values: HudValues) -> int:
    if name == "level":
        return chart.level
    if name == "score":
        return values.score
    if name == "combo":
        return values.combo
    return int(values.counts[_COUNT_VALUES.index(name)])


def _transform(
    matrix: ArrayLike,
    local: ArrayLike,
    output: np.ndarray,
    at: int,
) -> None:
    flat = np.asarray(local, dtype="f4").reshape(-1)
    matrix_values = np.asarray(matrix, dtype="f4").reshape(-1)
    for index in range(0, len(flat), 3):
        x = f32(float(flat[index]))
        y = f32(float(flat[index + 1]))
        z = f32(float(flat[index + 2]))
        for row in range(3):
            offset = row * 4
            output[at + index + row] = f32(
                f32(
                    f32(
                        f32(y * f32(matrix_values[offset + 1]))
                        + f32(x * f32(matrix_values[offset]))
                    )
                    + f32(z * f32(matrix_values[offset + 2]))
                )
                + f32(matrix_values[offset + 3])
            )


def _copy_primitives(
    scene: HudScene,
    output: HudGeometry,
    first: int,
    count: int,
    at: int,
) -> None:
    output.positions[at * 18 : (at + count) * 18] = scene.positions[
        first * 18 : (first + count) * 18
    ]
    output.uvs[at * 12 : (at + count) * 12] = scene.uvs[
        first * 12 : (first + count) * 12
    ]
    output.secondary_uvs[at * 12 : (at + count) * 12] = scene.secondary_uvs[
        first * 12 : (first + count) * 12
    ]
    output.multiply[at * 24 : (at + count) * 24] = scene.multiply[
        first * 24 : (first + count) * 24
    ]
    output.add[at * 24 : (at + count) * 24] = scene.add[
        first * 24 : (first + count) * 24
    ]
    output.materials[at : at + count] = scene.materials[first : first + count]


def _write_colors(
    output: HudGeometry,
    at: int,
    slot: Any,
    corners: Sequence[int] | None,
) -> None:
    multiply = _field(slot, "multiply", "multiply")
    add = _field(slot, "add", "add")
    for vertex in range(HUD_VERTICES):
        corner = corners[vertex] if corners is not None else vertex
        for channel in range(4):
            offset = at * 24 + vertex * 4 + channel
            output.multiply[offset] = int(multiply[corner][channel])
            output.add[offset] = int(add[corner][channel])


def assemble_hud(
    scene: HudScene,
    chart: HudChartState,
    values: HudValues,
    output: HudGeometry,
    text_seconds: float = 0.0,
) -> None:
    """把所有 slot 按 draw 顺序写入调用方的可复用 geometry。"""
    count = 0
    gauge = resolve_hud_gauge(
        float(values.gauge),
        float(scene.meta["gaugeLimit"]),
    )
    stock = str(gauge.stock_count)
    digit_run: HudDigitRun = create_hud_digit_run()
    raw_slots = scene.meta.get("slots")
    if not isinstance(raw_slots, Sequence) or isinstance(
        raw_slots,
        (str, bytes),
    ):
        raise ValueError("HUD scene slots are missing")
    for slot_index, slot in enumerate(raw_slots):
        kind = str(_field(slot, "type", "type"))
        if kind == "fixed":
            first = int(_field(slot, "first", "first"))
            length = int(_field(slot, "count", "count"))
            _copy_primitives(scene, output, first, length, count)
            count += length
        elif kind == "zero":
            value_name = str(_field(slot, "value", "value"))
            if _number_value(value_name, chart, values) == 0:
                first = int(_field(slot, "first", "first"))
                length = int(_field(slot, "count", "count"))
                _copy_primitives(scene, output, first, length, count)
                count += length
        elif kind == "clear":
            if gauge.clear:
                first = int(_field(slot, "first", "first"))
                length = int(_field(slot, "count", "count"))
                _copy_primitives(scene, output, first, length, count)
                count += length
        elif kind == "gauge":
            first = int(_field(slot, "first", "first"))
            _copy_primitives(scene, output, first, 1, count)
            count += 1
            uncleared = _field(slot, "uncleared_uvs", "unclearedUvs", None)
            if not gauge.clear and uncleared is not None:
                for vertex in range(HUD_VERTICES):
                    output.uvs[(count - 1) * 12 + vertex * 2] = float(
                        uncleared[_QUAD[vertex] * 2]
                    )
                    output.uvs[(count - 1) * 12 + vertex * 2 + 1] = float(
                        uncleared[_QUAD[vertex] * 2 + 1]
                    )
            rectangle = _fill_rectangle(slot, gauge.animation_frame)
            corners = _field(slot, "corners", "corners")
            for vertex in range(HUD_VERTICES):
                output.secondary_uvs[(count - 1) * 12 + vertex * 2] = rectangle[
                    int(corners[_QUAD[vertex] * 2])
                ]
                output.secondary_uvs[(count - 1) * 12 + vertex * 2 + 1] = rectangle[
                    int(corners[_QUAD[vertex] * 2 + 1])
                ]
            head = _field(slot, "head", "head", None)
            if head is not None:
                head_first = int(_field(head, "first", "first"))
                _copy_primitives(scene, output, head_first, 1, count)
                count += 1
                head_vertices = _field(head, "vertices", "vertices")
                expanded = np.empty(18, dtype=np.float32)
                for vertex in range(HUD_VERTICES):
                    for axis in range(3):
                        expanded[vertex * 3 + axis] = float(
                            head_vertices[_QUAD[vertex] * 3 + axis]
                        )
                _transform(
                    _place_head(head, gauge.animation_frame),
                    expanded,
                    output.positions,
                    (count - 1) * 18,
                )
        elif kind == "choice":
            key = str(_field(slot, "key", "key"))
            variant_name = stock if key == "stock" else chart.choices[key]
            variants = _field(slot, "variants", "variants")
            variant = variants.get(variant_name)
            if not variant:
                raise ValueError(f"The interface has no {key} variant")
            _copy_primitives(scene, output, int(variant[0]), int(variant[1]), count)
            count += int(variant[1])
        elif kind == "number":
            levels = _field(slot, "levels", "levels", None)
            if levels is not None and chart.choices["level"] not in levels:
                continue
            value_name = str(_field(slot, "value", "value"))
            layout_hud_digits(
                _field(slot, "profile", "profile"),
                _number_value(value_name, chart, values),
                digit_run,
            )
            assert digit_run.vertices is not None
            assert digit_run.references is not None
            y_down = bool(_field(slot, "y_down", "yDown", False))
            matrix = _field(slot, "matrix", "matrix")
            references = _field(slot, "references", "references")
            for glyph in range(digit_run.count):
                local = digit_run.vertices[glyph * 12 : glyph * 12 + 12].copy()
                if y_down:
                    local[1::3] *= -1
                expanded = np.asarray(
                    [
                        local[_QUAD[vertex] * 3 + axis]
                        for vertex in range(6)
                        for axis in range(3)
                    ],
                    dtype=np.float32,
                )
                _transform(matrix, expanded, output.positions, count * 18)
                reference = references[int(digit_run.references[glyph])]
                reference_uvs = _field(reference, "uvs", "uvs")
                for vertex in range(HUD_VERTICES):
                    output.uvs[count * 12 + vertex * 2] = float(
                        reference_uvs[_QUAD[vertex] * 2]
                    )
                    output.uvs[count * 12 + vertex * 2 + 1] = float(
                        reference_uvs[_QUAD[vertex] * 2 + 1]
                    )
                output.secondary_uvs[count * 12 : count * 12 + 12] = 0
                _write_colors(output, count, slot, _QUAD)
                output.materials[count] = int(_field(reference, "material", "material"))
                count += 1
        else:
            levels = _field(slot, "levels", "levels", None)
            if levels is not None and chart.choices["level"] not in levels:
                continue
            text = chart.texts.get(slot_index)
            if text is None:
                continue
            scroll_period = text.scroll_period
            offset = (
                f32(
                    max(
                        0.0,
                        f32(f32(text_seconds - 1.0) * f32(40.0)),
                    )
                )
                % scroll_period
                if scroll_period
                else 0.0
            )
            profile = _text_profile(_field(slot, "profile", "profile"))
            matrix = _field(slot, "matrix", "matrix")
            materials = _field(slot, "materials", "materials")
            for glyph in text.glyphs:
                if scroll_period:
                    left = float(glyph.vertices[1, 0] - offset)
                    right = float(glyph.vertices[0, 0] - offset)
                    clipped_left = max(left, -profile.pivot_x)
                    clipped_right = min(right, profile.width - profile.pivot_x)
                    if clipped_left >= clipped_right:
                        continue
                    expanded = np.empty(18, dtype=np.float32)
                    for vertex in range(HUD_VERTICES):
                        x = clipped_right if vertex in {0, 3, 4} else clipped_left
                        expanded[vertex * 3] = f32(x)
                        expanded[vertex * 3 + 1] = glyph.vertices[vertex, 1]
                        expanded[vertex * 3 + 2] = glyph.vertices[vertex, 2]
                        output.uvs[count * 12 + vertex * 2] = f32(
                            float(glyph.uvs[1, 0])
                            + float(glyph.uvs[0, 0] - glyph.uvs[1, 0])
                            * ((x - left) / (right - left))
                        )
                        output.uvs[count * 12 + vertex * 2 + 1] = glyph.uvs[
                            vertex,
                            1,
                        ]
                    _transform(matrix, expanded, output.positions, count * 18)
                else:
                    _transform(matrix, glyph.vertices, output.positions, count * 18)
                    output.uvs[count * 12 : count * 12 + 12] = glyph.uvs.reshape(-1)
                output.secondary_uvs[count * 12 : count * 12 + 12] = 0
                colors = (
                    slot if text.registered else _field(slot, "fallback", "fallback")
                )
                _write_colors(output, count, colors, None)
                output.materials[count] = int(materials[glyph.page])
                count += 1
    output.count = count


__all__ = [
    "HUD_SCENE_ENTRY",
    "HUD_VERTICES",
    "HudChart",
    "HudChartState",
    "HudChoiceSlot",
    "HudClearSlot",
    "HudFixedSlot",
    "HudGaugeHead",
    "HudGaugeSlot",
    "HudGeometry",
    "HudMaterial",
    "HudNumberSlot",
    "HudPreparedText",
    "HudSampling",
    "HudScene",
    "HudSceneMeta",
    "HudSlot",
    "HudTextSlot",
    "HudTexture",
    "HudValues",
    "HudVertexColors",
    "HudView",
    "HudZeroSlot",
    "assemble_hud",
    "create_hud_geometry",
    "prepare_hud_chart",
    "primitive_columns",
    "read_hud_scene",
]
