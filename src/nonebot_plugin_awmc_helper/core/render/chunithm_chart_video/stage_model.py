"""Stage CVU 动画容器、曲线与 camera animation 纯数据求值。"""

from __future__ import annotations

import math
import struct
from typing import Any, NoReturn
from dataclasses import dataclass

import numpy as np

from .stage_motion_math import f32

CVU_MAGIC = 0x00555643
CVU_VERSION = 0x01332C57
CVU_PACKED_CAMERA_VERSION = 0x0132B5A6
_CHUNK_TABLE = 0x80
_CHUNK_STRIDE = 0x100
_CHUNK_SCENE = 0
_CHUNK_TRACKS = 1
_CHUNK_NAMES = 6
_CHUNK_CAMERA_TRACKS = 7
_CHUNK_VERSION = 10
_RADIANS_TO_ANGLE_CODE = f32(10430.3779296875)
_EPSILON = f32(1.1920928955078125e-7)
_TRACK_BYTES = 172
_DESCRIPTORS = 11
_FLAG_POSITION = 1
_FLAG_QUATERNION = 2
_FLAG_SCALE = 4
_FLAG_ACTIVE = 0x20000


class StageModelError(ValueError):
    """Stage 动画资源格式或范围不合法。"""


def _fail(message: str) -> NoReturn:
    raise StageModelError(f"Stage animation: {message}")


def _u32(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(data):
        _fail("read outside the resource")
    return struct.unpack_from("<I", data, offset)[0]


def _chunks_of(
    data: bytes, packed_camera: bool = False
) -> tuple[dict[int, bytes], int]:
    if _u32(data, 0) != CVU_MAGIC:
        _fail("signature")
    count = _u32(data, 4)
    chunks: dict[int, bytes] = {}
    for index in range(count):
        at = _CHUNK_TABLE + index * _CHUNK_STRIDE
        kind = _u32(data, at)
        size = _u32(data, at + 8)
        offset = _u32(data, at + 12)
        if offset + size > len(data) or kind in chunks:
            _fail("chunk table")
        chunks[kind] = data[offset : offset + size]
    version = chunks.get(_CHUNK_VERSION)
    if not version:
        _fail("version")
    code = _u32(version, 0)
    if code != CVU_VERSION and not (
        packed_camera and code == CVU_PACKED_CAMERA_VERSION
    ):
        _fail("version")
    return chunks, code


def _read_frame_count(data: bytes) -> int:
    cursor = 0

    def take(length: int) -> int:
        nonlocal cursor
        if length < 0 or cursor + length > len(data):
            _fail("object table outside its chunk")
        at = cursor
        cursor += length
        return at

    def u8() -> int:
        return data[take(1)]

    def u16() -> int:
        return struct.unpack_from("<H", data, take(2))[0]

    def u32() -> int:
        return struct.unpack_from("<I", data, take(4))[0]

    def text(wide: bool = False) -> str | None:
        length = u16() if wide else u8()
        if length == 0:
            return None
        at = take(length)
        return data[at : at + length - 1].decode("latin1")

    if u32() != 0x58424159:
        _fail("object table signature")
    u32()
    payload = u32()
    u32()
    if payload + 16 != len(data):
        _fail("object table length")
    while cursor < len(data) and data[cursor] in {4, 7}:
        u8()
        text(True)
    if u8() != 0:
        _fail("object table header")
    text()
    while text() is not None:
        u32()
    schemas: list[tuple[str, int, list[tuple[str, int]]]] = []
    name = text()
    while name is not None:
        flag = u8()
        base = u8()
        reserved = u8()
        if flag != 1 or reserved != 0 or base > len(schemas):
            _fail("object schema")
        fields: list[tuple[str, int]] = []
        field = text()
        while field is not None:
            u8()
            size = u16()
            fields.append((field, size))
            field = text()
        schemas.append((name, base, fields))
        name = text()
    if u16() != 0:
        _fail("object marker")
    objects = u16()
    frames: int | None = None
    for _ in range(objects):
        tag = u16()
        size = u32()
        end = cursor + size
        if tag == 0 or tag > len(schemas) or end > len(data):
            _fail("object outside its chunk")
        type_name, base, fields = schemas[tag - 1]
        schema_index: int | None = tag - 1
        while schema_index is not None:
            _, current_base, current_fields = schemas[schema_index]
            for field_name, field_size in current_fields:
                length = field_size if field_size else u32()
                at = take(length)
                if type_name == "uva::SceneProperty" and field_name == "_frameNumber":
                    if length != 4 or frames is not None:
                        _fail("frame count field")
                    frames = struct.unpack_from("<I", data, at)[0]
            schema_index = current_base - 1 if current_base else None
        if cursor != end:
            _fail("object length")
    if frames is None or frames < 1:
        _fail("no frame count")
    return frames


@dataclass(frozen=True, slots=True)
class CvuPools:
    frame_count: int
    chunks: dict[int, bytes]
    version: int
    float_keys: np.ndarray
    packed_keys: np.ndarray
    float_samples: np.ndarray
    packed_samples: np.ndarray


def read_cvu_pools(data: bytes, packed_camera: bool = False) -> CvuPools:
    chunks, version = _chunks_of(data, packed_camera)

    def chunk(kind: int) -> bytes:
        value = chunks.get(kind)
        if value is None:
            _fail(f"chunk {kind} missing")
        return value

    frame_count = _read_frame_count(chunk(_CHUNK_SCENE))

    def pool(kind: int, stride: int) -> np.ndarray:
        value = chunk(kind)
        if len(value) < 4:
            _fail("key pool length")
        keys = _u32(value, 0)
        if len(value) != 4 + keys * stride:
            _fail("key pool length")
        raw = np.frombuffer(value, dtype="<u4", count=keys * stride // 4, offset=4)
        return raw.astype(np.uint32, copy=True)

    def sampled(kind: int, dtype: Any) -> np.ndarray:
        value = chunk(kind)
        if len(value) < 4:
            _fail("sample pool length")
        count = _u32(value, 0)
        stride = np.dtype(dtype).itemsize
        if len(value) != 4 + count * stride:
            _fail("sample pool length")
        return np.frombuffer(value, dtype=dtype, count=count, offset=4).astype(
            dtype, copy=True
        )

    float_keys = pool(2, 12) if 2 in chunks else np.zeros(0, dtype=np.uint32)
    packed_keys = pool(3, 8) if 3 in chunks else np.zeros(0, dtype=np.uint32)
    float_samples = sampled(4, "<f4") if 4 in chunks else np.zeros(0, dtype=np.float32)
    packed_samples = sampled(5, "<i2") if 5 in chunks else np.zeros(0, dtype=np.int16)
    return CvuPools(
        frame_count=frame_count,
        chunks=chunks,
        version=version,
        float_keys=float_keys,
        packed_keys=packed_keys,
        float_samples=float_samples,
        packed_samples=packed_samples,
    )


def cvu_frame_count(data: bytes) -> int:
    chunks, _ = _chunks_of(data)
    scene = chunks.get(_CHUNK_SCENE)
    if scene is None:
        _fail("chunk 0 missing")
    return _read_frame_count(scene)


@dataclass(frozen=True, slots=True)
class CvuDescriptor:
    kind: int
    start: int
    count: int
    active: bool


@dataclass(frozen=True, slots=True)
class CvuTrack:
    name: str | None
    flags: int
    descriptors: tuple[CvuDescriptor, ...]
    position: tuple[float, float, float]
    scale: tuple[float, float, float]
    quaternion: tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class Cvu:
    frame_count: int
    tracks: tuple[CvuTrack, ...]
    float_keys: np.ndarray
    packed_keys: np.ndarray
    float_samples: np.ndarray
    packed_samples: np.ndarray


def read_cvu(data: bytes) -> Cvu:
    pools = read_cvu_pools(data)
    name_chunk = pools.chunks.get(_CHUNK_NAMES)
    if name_chunk is None:
        _fail("chunk 6 missing")
    names = name_chunk.decode("latin1").split("\0")
    if not names or names.pop() != "":
        _fail("name pool")
    record_chunk = pools.chunks.get(_CHUNK_TRACKS)
    if record_chunk is None:
        _fail("chunk 1 missing")
    track_count = _u32(record_chunk, 0)
    if len(record_chunk) != 4 + track_count * _TRACK_BYTES:
        _fail("track table length")
    tracks: list[CvuTrack] = []
    for index in range(track_count):
        at = 4 + index * _TRACK_BYTES
        flags = _u32(record_chunk, at + 132)
        descriptors: list[CvuDescriptor] = []
        for descriptor_index in range(_DESCRIPTORS):
            position = at + descriptor_index * 12
            kind = _u32(record_chunk, position)
            start = _u32(record_chunk, position + 4)
            length = _u32(record_chunk, position + 8)
            mask = (
                _FLAG_POSITION
                if descriptor_index < 3
                else _FLAG_SCALE
                if descriptor_index < 6
                else _FLAG_QUATERNION
                if descriptor_index < 10
                else _FLAG_ACTIVE
            )
            active = (flags & mask) != 0
            if active and (length == 0 or kind > 3):
                _fail("animated curve without keys")
            descriptors.append(CvuDescriptor(kind, start, length, active))

        def floats(offset: int, count: int) -> tuple[float, ...]:
            return tuple(
                float(struct.unpack_from("<f", record_chunk, at + offset + item * 4)[0])
                for item in range(count)
            )

        position = floats(0x94, 3)
        scale = floats(0xA0, 3)
        quaternion = tuple(
            f32(
                struct.unpack_from("<h", record_chunk, at + 0x88 + item * 2)[0]
                / 32767.0
            )
            for item in range(4)
        )
        tracks.append(
            CvuTrack(
                name=names[index] if index < len(names) else None,
                flags=flags,
                descriptors=tuple(descriptors),
                position=(position[0], position[1], position[2]),
                scale=(scale[0], scale[1], scale[2]),
                quaternion=(
                    quaternion[0],
                    quaternion[1],
                    quaternion[2],
                    quaternion[3],
                ),
            )
        )
    return Cvu(
        frame_count=pools.frame_count,
        tracks=tuple(tracks),
        float_keys=pools.float_keys,
        packed_keys=pools.packed_keys,
        float_samples=pools.float_samples,
        packed_samples=pools.packed_samples,
    )


def _float_from_word(word: int) -> float:
    return struct.unpack("<f", struct.pack("<I", word & 0xFFFFFFFF))[0]


@dataclass(frozen=True, slots=True)
class KeyedCurve:
    kind: int
    frames: np.ndarray
    modes: np.ndarray
    values: np.ndarray
    tangents: np.ndarray


@dataclass(frozen=True, slots=True)
class SampledCurve:
    kind: int
    values: np.ndarray


Curve = KeyedCurve | SampledCurve


def read_curve(pools: CvuPools, kind: int, start: int, count: int) -> Curve:
    if kind in {2, 3}:
        source = pools.float_samples if kind == 2 else pools.packed_samples
        if start + count > len(source):
            _fail("curve outside its sample pool")
        values = (
            source[start : start + count].astype(np.float32)
            if kind == 2
            else np.asarray(
                [
                    f32(float(value) / 32767.0)
                    for value in source[start : start + count]
                ],
                dtype=np.float32,
            )
        )
        if not np.isfinite(values).all():
            _fail("curve sample")
        return SampledCurve(kind, values)
    if kind not in {0, 1}:
        _fail(f"curve of kind {kind}")
    stride = 3 if kind == 0 else 2
    pool = pools.float_keys if kind == 0 else pools.packed_keys
    if (start + count) * stride > len(pool):
        _fail("curve outside its key pool")
    frames = np.zeros(count, dtype=np.int32)
    modes = np.zeros(count, dtype=np.uint8)
    values = np.zeros(count, dtype=np.float32)
    tangents = np.zeros(count, dtype=np.float32)
    for index in range(count):
        at = (start + index) * stride
        if kind == 0:
            packed = int(pool[at + 2])
            values[index] = _float_from_word(int(pool[at]))
            tangents[index] = _float_from_word(int(pool[at + 1]))
            frames[index] = packed & 0xFFFF
            mode = packed >> 16
        else:
            packed = int(pool[at + 1])
            raw = packed & 0xFFFF
            signed = raw - 0x10000 if raw & 0x8000 else raw
            values[index] = f32(signed / 32767.0)
            tangents[index] = _float_from_word(int(pool[at]))
            frames[index] = (packed >> 16) & 0x3FFF
            mode = packed >> 30
        if (
            not math.isfinite(float(values[index]))
            or not math.isfinite(float(tangents[index]))
            or mode > 3
        ):
            _fail("curve key")
        modes[index] = mode
        if index > 0 and frames[index] <= frames[index - 1]:
            _fail("curve frames do not increase")
    return KeyedCurve(kind, frames, modes, values, tangents)


def sample_curve(curve: Curve, frame: float) -> float:
    time = f32(frame)
    if isinstance(curve, SampledCurve):
        values = curve.values
        if (
            len(values) == 0
            or not math.isfinite(time)
            or time < 0.0
            or time > len(values)
        ):
            _fail("sample outside its curve")
        index = math.trunc(time)
        if index == len(values):
            return float(values[0])
        fraction = f32(time - index)
        if fraction == 0.0:
            return float(values[index])
        following = 0 if index + 1 == len(values) else index + 1
        return f32(
            f32(float(values[index]) * f32(1.0 - fraction))
            + f32(float(values[following]) * fraction)
        )
    frames = curve.frames
    modes = curve.modes
    values = curve.values
    tangents = curve.tangents
    if not (time >= frames[0]):
        _fail("sample before the first key")
    low = 0
    high = len(frames) - 1
    while low < high:
        middle = math.ceil((low + high) / 2)
        if frames[middle] <= time:
            low = middle
        else:
            high = middle - 1
    first = low
    second = low + 1
    if second >= len(frames) or modes[first] == 2:
        return float(values[first])
    if modes[first] == 3:
        left = f32(float(frames[second]) - time)
        return f32(
            f32(left * float(values[first]))
            + f32(f32(1.0 - left) * float(values[second]))
        )
    delta = f32(time - float(frames[first]))
    amount = f32(delta / f32(float(frames[second] - frames[first])))
    m = f32(amount - 1.0)
    tangent = (
        f32(-float(tangents[first])) if modes[first] == 1 else float(tangents[first])
    )
    term_a = f32(
        f32(
            f32(f32(f32(m + m) - 1.0) * f32(amount * amount))
            * f32(float(values[first]) - float(values[second]))
        )
    )
    term_b = f32(
        f32(f32(f32(float(tangents[second]) * amount) + f32(tangent * m)) * m) * delta
    )
    return f32(f32(term_a + term_b) + float(values[first]))


@dataclass(frozen=True, slots=True)
class StageCameraSample:
    eye: tuple[float, float, float]
    target: tuple[float, float, float]
    up: tuple[float, float, float]
    fov_code: int


@dataclass(frozen=True, slots=True)
class StageCameraAnimation:
    last_frame: int
    values: tuple[float, ...]
    curves: tuple[Curve | None, ...]

    def sample(self, frame: float, matrix: np.ndarray) -> StageCameraSample:
        sampled = [
            sample_curve(curve, frame) if curve is not None else self.values[index]
            for index, curve in enumerate(self.curves)
        ]

        def vector(start: int, position: bool) -> tuple[float, float, float]:
            result = []
            for row in range(3):
                value = f32(
                    f32(
                        f32(matrix[row] * sampled[start])
                        + f32(matrix[4 + row] * sampled[start + 1])
                    )
                    + f32(matrix[8 + row] * sampled[start + 2])
                )
                result.append(f32(value + matrix[12 + row]) if position else value)
            return (result[0], result[1], result[2])

        return StageCameraSample(
            eye=vector(0, True),
            target=vector(6, True),
            up=vector(3, False),
            fov_code=math.trunc(f32(sampled[9] * _RADIANS_TO_ANGLE_CODE)),
        )


_CAMERA_CACHE: dict[bytes, StageCameraAnimation] = {}


def stage_camera_animation(data: bytes) -> StageCameraAnimation:
    cached = _CAMERA_CACHE.get(data)
    if cached is not None:
        return cached
    pools = read_cvu_pools(data, True)
    chunk = pools.chunks.get(_CHUNK_CAMERA_TRACKS)
    if chunk is None or len(chunk) < 4:
        _fail("no camera track table")
    packed = pools.version == CVU_PACKED_CAMERA_VERSION
    stride = 104 if packed else 164
    count = _u32(chunk, 0)
    if count == 0 or len(chunk) != 4 + count * stride:
        _fail("camera track table length")
    base = 4
    flag_offset = 60 if packed else 120
    value_offset = 64 if packed else 124
    flags = struct.unpack_from("<H", chunk, base + flag_offset)[0]
    curves: list[Curve | None] = []
    for index in range(10):
        mask = (
            0x200
            if index < 3
            else 0x400
            if index < 6
            else 0x800
            if index < 9
            else 0x1000
        )
        if not (flags & mask):
            curves.append(None)
            continue
        at = base + index * (6 if packed else 12)
        kind = (
            struct.unpack_from("<h", chunk, at)[0]
            if packed
            else struct.unpack_from("<i", chunk, at)[0]
        )
        start = (
            struct.unpack_from("<H", chunk, at + 2)[0]
            if packed
            else struct.unpack_from("<I", chunk, at + 4)[0]
        )
        length = (
            struct.unpack_from("<H", chunk, at + 4)[0]
            if packed
            else struct.unpack_from("<I", chunk, at + 8)[0]
        )
        if not length:
            _fail("animated curve without keys")
        curves.append(read_curve(pools, kind, start, length))
    values = tuple(
        float(struct.unpack_from("<f", chunk, base + value_offset + index * 4)[0])
        for index in range(10)
    )
    if not all(math.isfinite(value) for value in values):
        _fail("nonfinite camera value")
    animation = StageCameraAnimation(
        last_frame=max(pools.frame_count - 1, 0),
        values=values,
        curves=tuple(curves),
    )
    _CAMERA_CACHE[data] = animation
    return animation


@dataclass(slots=True)
class StageProviderPose:
    position: np.ndarray
    quaternion: np.ndarray
    scale: np.ndarray
    active: bool = True


@dataclass(slots=True)
class _StageAnimationTrack:
    source: CvuTrack
    position: tuple[Curve | None, Curve | None, Curve | None]
    scale: tuple[Curve | None, Curve | None, Curve | None]
    quaternion: tuple[Curve | None, Curve | None, Curve | None, Curve | None]
    active: Curve | None


def _quaternion_sine(value: float) -> float:
    input_value = f32(value)
    angle = 3.141592653589793 - input_value if input_value < 0.0 else input_value
    turns = angle * 0.15915494309189535 + 0.125
    reduced = turns - math.trunc(turns) - 0.125

    def sine(value: float) -> float:
        square = value * value
        return (
            (
                (
                    (square * 0.0000027557319223985893 - 0.0001984126984126984) * square
                    + 0.008333333333333333
                )
                * square
                - 0.16666666666666666
            )
            * square
            + 1.0
        ) * value

    def cosine(value: float) -> float:
        square = value * value
        return (
            (
                (square * 0.0000248015873015873 - 0.001388888888888889) * square
                + 0.041666666666666664
            )
            * square
            - 0.5
        ) * square + 1.0

    if reduced < 0.125:
        return f32(sine(reduced * 6.283185307179586))
    if reduced < 0.375:
        return f32(cosine((reduced - 0.25) * 6.283185307179586))
    if reduced < 0.625:
        return -sine((reduced - 0.5) * 6.283185307179586)
    return -cosine((reduced - 0.75) * 6.283185307179586)


def slerp(
    first: np.ndarray,
    second: np.ndarray,
    weight: float,
    output: np.ndarray | None = None,
) -> np.ndarray:
    result = np.empty(4, dtype=np.float32) if output is None else output
    float_weight = f32(weight)
    dot = f32(
        f32(
            f32(f32(second[1] * first[1]) + f32(second[0] * first[0]))
            + f32(second[2] * first[2])
        )
        + f32(second[3] * first[3])
    )
    sign = -1.0 if dot < 0.0 else 1.0
    dot *= sign
    left = float_weight
    right = f32(1.0 - float_weight)
    operand = first
    if _EPSILON >= f32(dot + 1.0):
        operand = np.asarray(
            (-second[1], second[0], -second[3], second[2]),
            dtype=np.float32,
        )
        right = f32(_quaternion_sine(f32(0.5 - float_weight) * 3.1415927410125732))
        left = f32(_quaternion_sine(float_weight * 3.1415927410125732))
    elif _EPSILON <= f32(1.0 - dot):
        theta = f32(math.acos(dot))
        denominator = f32(_quaternion_sine(theta))
        right = f32(
            f32(_quaternion_sine(f32(1.0 - float_weight) * theta)) / denominator
        )
        left = f32(f32(_quaternion_sine(f32(theta * float_weight))) / denominator)
    left = f32(left * sign)
    for index in range(4):
        value = second[index]
        result[index] = (
            f32(f32(left * operand[index]) + f32(right * value))
            if index == 3
            else f32(f32(value * right) + f32(left * operand[index]))
        )
    return result


@dataclass(slots=True)
class StageAnimation:
    cvu: Cvu
    pools: CvuPools
    _tracks: list[_StageAnimationTrack] | None = None

    def tracks(self) -> list[_StageAnimationTrack]:
        if self._tracks is None:
            result: list[_StageAnimationTrack] = []
            for source in self.cvu.tracks:
                descriptors = source.descriptors

                def curves(first: int, count: int) -> list[Curve | None]:
                    values: list[Curve | None] = []
                    for descriptor in descriptors[first : first + count]:
                        values.append(
                            read_curve(
                                self.pools,
                                descriptor.kind,
                                descriptor.start,
                                descriptor.count,
                            )
                            if descriptor.active
                            else None
                        )
                    return values

                position = curves(0, 3)
                scale = curves(3, 3)
                quaternion = curves(6, 4)
                active = curves(10, 1)[0]
                result.append(
                    _StageAnimationTrack(
                        source,
                        (position[0], position[1], position[2]),
                        (scale[0], scale[1], scale[2]),
                        (quaternion[0], quaternion[1], quaternion[2], quaternion[3]),
                        active,
                    )
                )
            self._tracks = result
        return self._tracks

    def sample(
        self,
        index: int,
        frame: float,
        output: StageProviderPose | None = None,
    ) -> StageProviderPose:
        if output is None:
            output = StageProviderPose(
                np.zeros(3, dtype=np.float32),
                np.zeros(4, dtype=np.float32),
                np.zeros(3, dtype=np.float32),
            )
        track = self.tracks()[index]

        def vector(
            curves: tuple[Curve | None, ...],
            rest: tuple[float, ...],
            time: float,
            destination: np.ndarray,
        ) -> None:
            for axis in range(len(rest)):
                curve = curves[axis]
                destination[axis] = (
                    sample_curve(curve, time) if curve is not None else rest[axis]
                )

        vector(track.position, track.source.position, frame, output.position)
        vector(track.scale, track.source.scale, frame, output.scale)
        quaternion = output.quaternion
        if track.source.flags & 2:
            left = math.trunc(frame)
            right = 0 if f32(frame + 1.0) >= self.cvu.frame_count else left + 1
            fraction = f32(frame - left)
            vector(track.quaternion, track.source.quaternion, left, quaternion)
            if fraction > _EPSILON:
                sampled = StageProviderPose(
                    np.zeros(3, dtype=np.float32),
                    np.empty(4, dtype=np.float32),
                    np.zeros(3, dtype=np.float32),
                )
                vector(
                    track.quaternion,
                    track.source.quaternion,
                    right,
                    sampled.quaternion,
                )
                slerp(
                    quaternion,
                    sampled.quaternion,
                    f32(1.0 - fraction),
                    quaternion,
                )
        else:
            quaternion[:] = track.source.quaternion
        if quaternion[3] < 0.0:
            for index in range(4):
                quaternion[index] = -quaternion[index]
        output.active = (
            sample_curve(track.active, math.floor(frame)) > 0.5
            if track.active is not None
            else True
        )
        return output


_ANIMATION_CACHE: dict[bytes, StageAnimation] = {}


def stage_animation(data: bytes) -> StageAnimation:
    cached = _ANIMATION_CACHE.get(data)
    if cached is not None:
        return cached
    animation = StageAnimation(read_cvu(data), read_cvu_pools(data))
    _ANIMATION_CACHE[data] = animation
    return animation


def _provider_lerp(
    next_values: np.ndarray,
    previous: np.ndarray,
    weight: float,
    output: np.ndarray,
) -> None:
    for index in range(len(next_values)):
        output[index] = f32(
            f32(f32(next_values[index] - previous[index]) * f32(weight))
            + previous[index]
        )


def blend_stage_provider_pose(
    previous: StageProviderPose,
    sample: StageProviderPose,
    weight: float,
) -> StageProviderPose:
    _provider_lerp(sample.position, previous.position, weight, sample.position)
    slerp(sample.quaternion, previous.quaternion, weight, sample.quaternion)
    _provider_lerp(sample.scale, previous.scale, weight, sample.scale)
    return sample


def _blend_provider_into(
    previous: StageProviderPose,
    sample: StageProviderPose,
    weight: float,
    output: StageProviderPose,
) -> None:
    _provider_lerp(sample.position, previous.position, weight, output.position)
    slerp(sample.quaternion, previous.quaternion, weight, output.quaternion)
    _provider_lerp(sample.scale, previous.scale, weight, output.scale)
    output.active = sample.active


@dataclass(slots=True)
class _ModelNodeRest:
    position: np.ndarray
    quaternion: np.ndarray
    scale: np.ndarray
    parent: int
    provider: int


def _field_words(fields: Any, key: str, length: int) -> np.ndarray:
    value = fields.get(key)
    words = value.get("words") if isinstance(value, dict) else None
    if not isinstance(words, list) or len(words) != length:
        _fail(f"model node {key}")
    return np.asarray(
        [
            struct.unpack("<f", struct.pack("<I", int(word) & 0xFFFFFFFF))[0]
            for word in words
        ],
        dtype=np.float32,
    )


def _rest_of(model: Any) -> list[_ModelNodeRest]:
    from .stage_model_skin import stage_provider_nodes

    providers = stage_provider_nodes(model)
    names = {model.nodes[index].fields["_name"]: index for index in providers}
    by_ref = {node.ref: node for node in model.nodes}
    result: list[_ModelNodeRest] = []
    for node in model.nodes:
        parent_ref = node.fields.get("_parent")
        reference = parent_ref.get("ref") if isinstance(parent_ref, dict) else None
        if type(reference) is not int:
            _fail("model node _parent")
        parent_node = by_ref.get(reference)
        parent = (
            -1
            if reference == 0
            else names.get(
                parent_node.fields.get("_name") if parent_node is not None else None,
                -2,
            )
        )
        if parent == -2:
            _fail("model node parent order")
        result.append(
            _ModelNodeRest(
                position=_field_words(node.fields, "_translation", 3),
                quaternion=_field_words(node.fields, "_quaternion", 4),
                scale=_field_words(node.fields, "_scale", 3),
                parent=parent,
                provider=int(names[node.fields["_name"]]),
            )
        )
    return result


def _binding_of(
    model: Any, data: bytes, animation: StageAnimation
) -> tuple[tuple[int, int], ...]:
    from .stage_model_skin import stage_provider_nodes

    by_name = {
        model.nodes[index].fields["_name"]: index
        for index in stage_provider_nodes(model)
    }
    result: list[tuple[int, int]] = []
    for track_index, track in enumerate(animation.cvu.tracks):
        node = by_name.get(track.name) if track.name is not None else None
        if node is not None:
            result.append((node, track_index))
    return tuple(result)


def _provider_worlds(
    model: Any,
    rest: list[_ModelNodeRest],
    poses: list[StageProviderPose],
    retained: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from .stage_model_skin import compose_affine, provider_local, stage_provider_nodes

    providers = stage_provider_nodes(model)
    worlds: list[np.ndarray] = (
        retained["worlds"]
        if retained is not None
        else [np.empty(12, dtype=np.float32) for _ in range(len(rest))]
    )
    active: list[bool] = (
        retained["active"] if retained is not None else [True for _ in range(len(rest))]
    )
    local = np.empty(12, dtype=np.float32)
    for index in providers:
        node = rest[index]
        pose = poses[index]
        active[index] = pose.active
        world = worlds[index]
        if node.parent < 0:
            provider_local(pose.position, pose.quaternion, pose.scale, world)
        else:
            provider_local(pose.position, pose.quaternion, pose.scale, local)
            compose_affine(worlds[node.parent], local, world)
    for index, node in enumerate(rest):
        first = node.provider
        worlds[index] = worlds[first]
        active[index] = active[first]
    return {"worlds": worlds, "active": active}


def create_stage_model_provider(model: Any) -> dict[str, Any]:
    rest = _rest_of(model)
    poses = [
        StageProviderPose(
            node.position.copy(),
            node.quaternion.copy(),
            node.scale.copy(),
            True,
        )
        for node in rest
    ]
    return {
        "poses": poses,
        "pose": _provider_worlds(model, rest, poses),
        "playback": None,
    }


def update_stage_model_provider(
    model: Any,
    data: bytes,
    frame: float,
    provider: dict[str, Any],
    blend_weight: float = 1.0,
) -> None:
    if not math.isfinite(frame):
        _fail("non-finite frame")
    animation = stage_animation(data)
    rest = _rest_of(model)
    binding = _binding_of(model, data, animation)
    frame_count = animation.cvu.frame_count
    end = frame_count - 1
    time = max(frame, 0.0) if frame <= end else end
    playback = provider["playback"]
    if playback is None or playback["bytes"] is not data:
        last: dict[int, StageProviderPose] = {}
        if playback is not None:
            for index, (node, _) in enumerate(playback["binding"]):
                last[node] = playback["samples"][index]
        previous: list[StageProviderPose] = []
        for node, _ in binding:
            fallback: StageProviderPose = provider["poses"][node]
            pose = last.get(node, fallback)
            previous.append(
                StageProviderPose(
                    pose.position.copy(),
                    pose.quaternion.copy(),
                    pose.scale.copy(),
                    pose.active,
                )
            )
        samples = [
            StageProviderPose(
                np.zeros(3, dtype=np.float32),
                np.zeros(4, dtype=np.float32),
                np.zeros(3, dtype=np.float32),
            )
            for _ in binding
        ]
        if playback is None:
            for index, pose in enumerate(previous):
                samples[index].position[:] = pose.position
                samples[index].quaternion[:] = pose.quaternion
                samples[index].scale[:] = pose.scale
                samples[index].active = pose.active
        playback = {
            "bytes": data,
            "binding": binding,
            "previous": previous if playback is not None else samples,
            "samples": samples,
        }
    samples = playback["samples"]
    blend = blend_weight < 1.0 and playback["previous"] is not playback["samples"]
    for index, (_, track_index) in enumerate(binding):
        sample = samples[index]
        animation.sample(track_index, time, sample)
        if blend:
            _blend_provider_into(
                playback["previous"][index],
                sample,
                blend_weight,
                sample,
            )
    poses = provider["poses"]
    for index, (node, _) in enumerate(binding):
        previous_pose = poses[node]
        sample = samples[index]
        _blend_provider_into(previous_pose, sample, 1.0, previous_pose)
    provider["pose"] = _provider_worlds(model, rest, poses, provider["pose"])
    provider["poses"] = poses
    playback["samples"] = samples
    if not blend:
        playback["previous"] = samples
    provider["playback"] = playback


def animated_pose(model: Any, data: bytes, frame: float) -> dict[str, Any]:
    provider = create_stage_model_provider(model)
    update_stage_model_provider(model, data, frame, provider)
    return provider["pose"]


__all__ = [
    "CVU_MAGIC",
    "CVU_PACKED_CAMERA_VERSION",
    "CVU_VERSION",
    "Curve",
    "Cvu",
    "CvuDescriptor",
    "CvuPools",
    "CvuTrack",
    "KeyedCurve",
    "SampledCurve",
    "StageAnimation",
    "StageCameraAnimation",
    "StageCameraSample",
    "StageModelError",
    "StageProviderPose",
    "animated_pose",
    "blend_stage_provider_pose",
    "create_stage_model_provider",
    "cvu_frame_count",
    "read_curve",
    "read_cvu",
    "read_cvu_pools",
    "sample_curve",
    "slerp",
    "stage_animation",
    "stage_camera_animation",
]
