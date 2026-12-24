"""中二 UVC 动画资源与逐帧 UV 采样。

逐函数对应落雪 ``assets/uvAnimation.ts``。Notes 使用 bounded layout；shared Stage
layout 仅保留在解析器中供同一格式诊断，不进入当前无 Stage 渲染路径。
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

MAGIC = 0x00555643
VERSION = 20130903
LAYOUTS = frozenset((frozenset((0, 2, 6, 9, 10)), frozenset((0, 3, 5, 6, 9, 10))))


class UvAnimationError(ValueError):
    """UVC 资源或采样参数不符合落雪格式。"""


def _f32(value: float) -> float:
    return float(np.float32(value))


def _normal(value: float, what: str) -> float:
    result = _f32(value)
    if not math.isfinite(result) or (result != 0 and abs(result) < 2.0**-126):
        raise UvAnimationError(f"UV animation: unsupported {what}")
    return result


@dataclass(frozen=True, slots=True)
class UvKey:
    frame: int
    value: float
    tangent: float
    mode: int


@dataclass(frozen=True, slots=True)
class UvCurve:
    kind: int
    keys: tuple[UvKey, ...]


@dataclass(frozen=True, slots=True)
class UvTrack:
    texture_name: str
    channel: str
    material_name: str
    frame_count: int
    static_values: tuple[float, float, float, float]
    curves: tuple[UvCurve | None, ...]


@dataclass(frozen=True, slots=True)
class UvAnimation:
    frame_count: int
    tracks: tuple[UvTrack, ...]


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.position = 0

    def take(self, length: int) -> bytes:
        end = self.position + length
        if type(length) is not int or length < 0 or end > len(self.data):
            raise UvAnimationError("UV animation: byte range outside resource")
        result = self.data[self.position : end]
        self.position = end
        return result

    def u8(self) -> int:
        return self.take(1)[0]

    def u16(self) -> int:
        return struct.unpack("<H", self.take(2))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def string(self, *, wide: bool = False) -> str | None:
        length = self.u16() if wide else self.u8()
        if length == 0:
            return None
        return _terminated(self.take(length))


def _terminated(data: bytes) -> str:
    if not data or data[-1] != 0:
        raise UvAnimationError("UV animation: string has no terminator")
    value = data[:-1]
    if 0 in value:
        raise UvAnimationError("UV animation: string has an interior terminator")
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UvAnimationError("UV animation: invalid UTF-8 string") from exc


@dataclass(frozen=True, slots=True)
class _Field:
    name: str
    size: int


@dataclass(frozen=True, slots=True)
class _Schema:
    name: str
    base: int
    fields: tuple[_Field, ...]


def _scene_properties(data: bytes) -> tuple[int, int]:
    reader = _Reader(data)
    if reader.u32() != 0x58424159 or reader.u32() != 1:
        raise UvAnimationError("UV animation: unsupported scene metadata")
    if reader.u32() != len(data) - 16:
        raise UvAnimationError("UV animation: scene payload size mismatch")
    reader.u32()
    while reader.position < len(reader.data) and reader.data[reader.position] in {4, 7}:
        reader.u8()
        if reader.string(wide=True) is None:
            raise UvAnimationError("UV animation: empty scene header")
    if reader.u8() != 0 or reader.string() is None:
        raise UvAnimationError("UV animation: invalid scene name")
    while reader.string() is not None:
        reader.u32()

    schemas: list[_Schema] = []
    while (name := reader.string()) is not None:
        if any(schema.name == name for schema in schemas):
            raise UvAnimationError("UV animation: duplicate scene schema")
        flag = reader.u8()
        base = reader.u8()
        if flag != 1 or base > len(schemas) or reader.u8() != 0:
            raise UvAnimationError("UV animation: invalid scene schema inheritance")
        fields: list[_Field] = []
        while (field_name := reader.string()) is not None:
            if any(field.name == field_name for field in fields) or reader.u8() != 1:
                raise UvAnimationError("UV animation: invalid scene field")
            fields.append(_Field(field_name, reader.u16()))
        schemas.append(_Schema(name, base, tuple(fields)))
    if reader.u16() != 0:
        raise UvAnimationError("UV animation: invalid scene object table")
    count = reader.u16()
    properties: tuple[int, int] | None = None
    for _index in range(count):
        tag = reader.u16()
        body = _Reader(reader.take(reader.u32()))
        if tag == 0 or tag > len(schemas):
            raise UvAnimationError("UV animation: invalid scene object type")
        type_schema = schemas[tag - 1]
        values: dict[str, int] = {}
        schema: _Schema | None = type_schema
        while schema is not None:
            for field in schema.fields:
                value = body.take(field.size or body.u32())
                if field.name in values:
                    raise UvAnimationError(
                        "UV animation: duplicate inherited scene field"
                    )
                if type_schema.name == "uva::SceneProperty" and field.name in {
                    "_magicWord",
                    "_frameNumber",
                    "_uvOffsetAnimationNumber",
                }:
                    if field.size != 4:
                        raise UvAnimationError(
                            "UV animation: invalid scene property width"
                        )
                    values[field.name] = struct.unpack("<I", value)[0]
            schema = None if schema.base == 0 else schemas[schema.base - 1]
        if body.position != len(body.data):
            raise UvAnimationError("UV animation: scene object size mismatch")
        if type_schema.name == "uva::SceneProperty":
            frame_count = values.get("_frameNumber")
            track_count = values.get("_uvOffsetAnimationNumber")
            if (
                properties is not None
                or values.get("_magicWord") != 0x30414D48
                or frame_count is None
                or not 1 <= frame_count <= 65536
                or track_count is None
            ):
                raise UvAnimationError(
                    "UV animation: invalid scene animation properties"
                )
            properties = (frame_count, track_count)
    if any(reader.take(len(reader.data) - reader.position)):
        raise UvAnimationError("UV animation: nonzero scene trailing bytes")
    if properties is None:
        raise UvAnimationError("UV animation: missing scene animation properties")
    return properties


def _directory(data: bytes, *, shared: bool) -> dict[int, bytes]:
    reader = _Reader(data)
    if reader.u32() != MAGIC:
        raise UvAnimationError("UV animation: invalid resource magic")
    count = reader.u32()
    header_end = 0x80 + count * 0x100
    if (not shared and count not in {5, 6}) or count > 9 or header_end > len(data):
        raise UvAnimationError("UV animation: unsupported chunk directory")
    allowed = {0, 2, 3, 5, 6, 9, 10} | ({1, 4, 8} if shared else set())
    chunks: dict[int, bytes] = {}
    ranges: list[tuple[int, int]] = []
    for index in range(count):
        reader.position = 0x80 + index * 0x100
        kind = reader.u32()
        if kind not in allowed or kind in chunks or reader.u32() != index:
            raise UvAnimationError("UV animation: invalid chunk identity")
        length = reader.u32()
        offset = reader.u32()
        if length == 0 or offset < header_end or offset + length > len(data):
            raise UvAnimationError("UV animation: chunk byte range outside resource")
        ranges.append((offset, length))
        chunks[kind] = data[offset : offset + length]
    ranges.sort()
    if any(
        start < prior_start + prior_length
        for (start, _), (prior_start, prior_length) in zip(ranges[1:], ranges)
    ):
        raise UvAnimationError("UV animation: overlapping chunks")
    if shared:
        if not {0, 6, 9, 10}.issubset(chunks):
            raise UvAnimationError("UV animation: unsupported chunk directory")
    elif frozenset(chunks) not in LAYOUTS:
        raise UvAnimationError("UV animation: unsupported chunk directory")
    return chunks


def _pool(data: bytes | None, record_size: int, name: str) -> tuple[int, bytes] | None:
    if data is None:
        return None
    if len(data) < 4:
        raise UvAnimationError(f"UV animation: {name} pool size mismatch")
    count = struct.unpack_from("<I", data)[0]
    if len(data) != 4 + count * record_size:
        raise UvAnimationError(f"UV animation: {name} pool size mismatch")
    return count, data


def _string_table(data: bytes) -> tuple[str, ...]:
    result: list[str] = []
    start = 0
    for index, value in enumerate(data):
        if value != 0:
            continue
        text = _terminated(data[start : index + 1])
        if not text:
            raise UvAnimationError("UV animation: empty track name")
        result.append(text)
        start = index + 1
    if start != len(data):
        raise UvAnimationError("UV animation: unterminated track name")
    return tuple(result)


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise UvAnimationError("UV animation: non-finite component")
    return value


def read_uv_animation(data: bytes, *, shared: bool = False) -> UvAnimation:
    """解码一个 bounded Notes UVC；``shared`` 只用于 Stage 格式诊断。"""
    chunks = _directory(data, shared=shared)
    version = _Reader(chunks[10])
    if len(version.data) != 4 or version.u32() != VERSION:
        raise UvAnimationError("UV animation: unsupported format version")
    frame_count, track_count = _scene_properties(chunks[0])
    names = _string_table(chunks[6])
    strings = names[-track_count * 3 :] if shared else names
    records = chunks[9]
    count = struct.unpack_from("<I", records)[0]
    if (
        count != track_count
        or len(records) != 4 + count * 68
        or len(strings) != count * 3
    ):
        raise UvAnimationError("UV animation: track count or byte size mismatch")
    floats = _pool(chunks.get(2), 12, "key")
    compact = _pool(chunks.get(3), 8, "compact key")
    sampled = _pool(chunks.get(5), 2, "sample")
    tracks: list[UvTrack] = []
    for track_index in range(count):
        at = 4 + track_index * 68
        flags = struct.unpack_from("<I", records, at + 48)[0]
        if flags & ~0x1E000:
            raise UvAnimationError("UV animation: unsupported track flags")
        curves: list[UvCurve | None] = []
        for channel in range(4):
            if not flags & (0x2000 << channel):
                curves.append(None)
                continue
            curve_type, start, length = struct.unpack_from(
                "<III", records, at + channel * 12
            )
            source = {0: floats, 1: compact, 3: sampled}.get(curve_type)
            if source is None or length == 0 or start + length > source[0]:
                raise UvAnimationError("UV animation: unsupported curve or key range")
            source_count, source_data = source
            del source_count
            if curve_type == 3:
                if length != frame_count:
                    raise UvAnimationError(
                        "UV animation: sampled curves need one sample per frame"
                    )
                sampled_keys = tuple(
                    UvKey(
                        frame=index,
                        mode=2 if index == length - 1 else 3,
                        value=_f32(
                            struct.unpack_from(
                                "<h", source_data, 4 + (start + index) * 2
                            )[0]
                            / 32767
                        ),
                        tangent=0.0,
                    )
                    for index in range(length)
                )
                curves.append(UvCurve(3, sampled_keys))
                continue
            keys: list[UvKey] = []
            for key_index in range(length):
                if curve_type == 0:
                    position = 4 + (start + key_index) * 12
                    frame, mode = struct.unpack_from("<HH", source_data, position + 8)
                    value = _finite(struct.unpack_from("<f", source_data, position)[0])
                    tangent = _finite(
                        struct.unpack_from("<f", source_data, position + 4)[0]
                    )
                else:
                    position = 4 + (start + key_index) * 8
                    tangent = _finite(
                        struct.unpack_from("<f", source_data, position)[0]
                    )
                    value = _f32(
                        struct.unpack_from("<h", source_data, position + 4)[0] / 32767
                    )
                    word = struct.unpack_from("<H", source_data, position + 6)[0]
                    frame, mode = word & 0x3FFF, word >> 14
                if (
                    mode not in {0, 2}
                    or frame >= frame_count
                    or (keys and frame <= keys[-1].frame)
                ):
                    raise UvAnimationError("UV animation: invalid curve key")
                keys.append(UvKey(frame, value, tangent, mode))
            terminal = keys[-1]
            if (
                keys[0].frame != 0
                or terminal.frame != frame_count - 1
                or (
                    terminal.mode != 2
                    and not (shared and length > 1 and terminal.mode == 0)
                )
            ):
                raise UvAnimationError(
                    "UV animation: curve keys must span the animation"
                )
            curves.append(UvCurve(0, tuple(keys)))
        channel_name = strings[track_index * 3 + 1]
        if channel_name not in {"UV0", "Others"} and not (
            shared and channel_name in {"UV1", "Specular", "Normal", "Incandescence"}
        ):
            raise UvAnimationError("UV animation: unsupported track channel")
        tracks.append(
            UvTrack(
                texture_name=strings[track_index * 3],
                channel=channel_name,
                material_name=strings[track_index * 3 + 2],
                frame_count=frame_count,
                static_values=(
                    _finite(struct.unpack_from("<f", records, at + 52)[0]),
                    _finite(struct.unpack_from("<f", records, at + 56)[0]),
                    1.0,
                    1.0,
                ),
                curves=tuple(curves),
            )
        )
    return UvAnimation(frame_count=frame_count, tracks=tuple(tracks))


def _sample_curve(curve: UvCurve, frame: float) -> float:
    keys = curve.keys
    low = math.floor(frame) if curve.kind == 3 else 0
    high = len(keys) - 1
    while curve.kind != 3 and low < high:
        middle = math.ceil((low + high) / 2)
        if keys[middle].frame <= frame:
            low = middle
        else:
            high = middle - 1
    first = keys[low]
    if first.mode == 2:
        return first.value
    second = keys[low + 1] if low + 1 < len(keys) else keys[0]
    dt = _f32(frame - first.frame)
    if curve.kind == 3:
        return (
            first.value
            if dt == 0
            else _f32(_f32(first.value * _f32(1 - dt)) + _f32(second.value * dt))
        )
    next_frame = _f32(first.frame + 1) if second.frame < first.frame else second.frame
    t = _f32(dt / _f32(next_frame - first.frame))
    m = _f32(t - 1)
    term_a = _f32(
        _f32(_f32(_f32(m + m) - 1) * _f32(t * t)) * _f32(first.value - second.value)
    )
    term_b = _f32(
        _f32(_f32(_f32(second.tangent * t) + _f32(first.tangent * m)) * m) * dt
    )
    return _f32(_f32(term_a + term_b) + first.value)


def sample_uv_track(
    track: UvTrack,
    frame: float,
    output: Sequence[float] | None = None,
) -> tuple[float, float, float, float]:
    """采样一条 track，返回 shader 的 ``[offsetU, offsetV, scaleU, scaleV]``。"""
    if not math.isfinite(frame) or frame < 0 or frame > track.frame_count - 1:
        raise UvAnimationError("UV animation: sample frame outside animation")
    if output is not None and len(output) < 4:
        raise UvAnimationError("UV animation: sample output needs four elements")
    rounded = _f32(frame)
    values: list[float] = []
    for channel in range(4):
        curve = track.curves[channel]
        values.append(
            track.static_values[channel]
            if curve is None
            else _sample_curve(curve, rounded)
        )
    if output is not None:
        for index, value in enumerate(values):
            try:
                output[index] = value  # type: ignore[index]
            except TypeError as exc:
                raise UvAnimationError(
                    "UV animation: sample output is not writable"
                ) from exc
    return (values[0], values[1], values[2], values[3])


__all__ = [
    "UvAnimation",
    "UvAnimationError",
    "UvCurve",
    "UvKey",
    "UvTrack",
    "read_uv_animation",
    "sample_uv_track",
]
