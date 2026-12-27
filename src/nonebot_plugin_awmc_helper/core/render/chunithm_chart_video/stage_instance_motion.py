"""Stage 实例边界、骨骼布局与半浮点 motion 样本纯求值。"""

from __future__ import annotations

import math
import struct
from typing import Any
from dataclasses import dataclass

import numpy as np

from .stage_model import (
    StageProviderPose,
    blend_stage_provider_pose,
    create_stage_model_provider,
    update_stage_model_provider,
)
from .stage_model_skin import (
    StageShapeSkin,
    rest_pose,
    invert_affine,
    compose_affine,
    provider_local,
    skin_mesh_world,
    stage_shape_skin,
)
from .stage_motion_math import f32

STAGE_INSTANCE_CAPACITY = 2048
_EPSILON = f32(1.1920928955078125e-7)
_IDENTITY = np.asarray((1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0), dtype=np.float32)


def _float_word(word: int) -> float:
    return struct.unpack("<f", struct.pack("<I", int(word) & 0xFFFFFFFF))[0]


def _field_floats(shape: Any, name: str, expected: int) -> np.ndarray:
    value = shape.fields.get(name)
    words = value.get("words") if isinstance(value, dict) else None
    if not isinstance(words, list) or len(words) != expected:
        raise ValueError(f"Stage model shape: {name}")
    return np.asarray(
        [_float_word(int(word)) for word in words],
        dtype=np.float32,
    )


def skin_bounds(
    skin: StageShapeSkin,
    worlds: list[np.ndarray],
    mesh_world: np.ndarray,
    source_center: Any,
    source_size: Any,
) -> dict[str, np.ndarray] | None:
    if not skin.bones:
        return None
    inverse = invert_affine(mesh_world)
    scratch = [3.4028234663852886e38] * 3 + [1.1754943508222875e-38] * 3 + [0.0] * 3
    relative = np.zeros(12, dtype=np.float32)
    for bone in skin.bones:
        compose_affine(inverse, worlds[bone], relative)
        for axis in range(3):
            value = float(relative[axis * 4 + 3])
            scratch[axis] = min(value, scratch[axis])
            scratch[axis + 3] = max(value, scratch[axis + 3])
    center = np.zeros(3, dtype=np.float32)
    size = np.zeros(3, dtype=np.float32)
    for axis in range(3):
        extent = f32(source_size[axis] * 0.5)
        low = min(f32(source_center[axis] - extent), scratch[axis])
        high = max(f32(extent + source_center[axis]), scratch[axis + 3])
        half_extent = f32(f32(high - low) * 0.5)
        scratch[axis + 6] = half_extent
        center[axis] = f32(f32(high + low) * 0.5)
        size[axis] = f32(half_extent * 2.0)
    radius = f32(
        math.sqrt(
            f32(
                f32(f32(scratch[6] * scratch[6]) + f32(scratch[7] * scratch[7]))
                + f32(scratch[8] * scratch[8])
            )
        )
    )
    return {
        "center": center,
        "size": size,
        "sphere": np.asarray(
            (center[0], center[1], center[2], radius), dtype=np.float32
        ),
    }


def skin_world_sphere(sphere: Any, world: Any) -> np.ndarray:
    result = np.zeros(4, dtype=np.float32)
    for axis in range(3):
        row = axis * 4
        result[axis] = f32(
            f32(
                f32(f32(world[row + 1] * sphere[1]) + f32(world[row] * sphere[0]))
                + f32(world[row + 2] * sphere[2])
            )
            + world[row + 3]
        )
    result[3] = sphere[3]
    return result


def initial_instance_bounds(model: Any, shape: Any) -> dict[str, Any]:
    worlds = rest_pose(model)
    at = next(
        (
            index
            for index, node in enumerate(model.nodes)
            if node.ref == shape.node_refs[0]
        ),
        -1,
    )
    skin = stage_shape_skin(model, shape)
    world = (
        skin_mesh_world(skin, worlds, worlds[at]) if skin is not None else worlds[at]
    )
    center = _field_floats(shape, "_boundingBoxCenter", 3)
    size = _field_floats(shape, "_boundingBoxSize", 3)
    bounds = (
        skin_bounds(skin, worlds, world, center, size) if skin is not None else None
    )
    sphere = (
        bounds["sphere"]
        if bounds is not None
        else _field_floats(shape, "_boundingSphere", 4)
    )
    return {
        "center": bounds["center"] if bounds is not None else center,
        "size": bounds["size"] if bounds is not None else size,
        "sphere": skin_world_sphere(sphere, world),
        "world": world,
    }


def instance_group_sphere(draws: list[dict[str, Any]]) -> np.ndarray:
    result = np.zeros(4, dtype=np.float32)
    for draw in draws:
        sphere, world = draw["sphere"], draw["world"]
        center: list[float] = []
        transformed: list[float] = []
        for axis in range(3):
            row = axis * 4
            center.append(
                f32(
                    f32(
                        f32(
                            f32(world[row] * sphere[0])
                            + f32(world[row + 1] * sphere[1])
                        )
                        + f32(world[row + 2] * sphere[2])
                    )
                    + world[row + 3]
                )
            )
            transformed.append(
                f32(
                    f32(
                        f32(
                            f32(f32(world[row] + world[row + 1]) + world[row + 2])
                            * sphere[3]
                        )
                        + world[row + 3]
                    )
                )
            )
        radius = f32(
            math.sqrt(
                f32(
                    f32(
                        f32(transformed[0] * transformed[0])
                        + f32(transformed[1] * transformed[1])
                    )
                    + f32(transformed[2] * transformed[2])
                )
            )
        )
        if radius > result[3]:
            result[:] = (center[0], center[1], center[2], radius)
    return result


def instance_cull_sphere(group: Any, world: Any, scale: float) -> np.ndarray:
    center = np.zeros(3, dtype=np.float32)
    edge = np.zeros(3, dtype=np.float32)
    corner = [f32(group[axis] + 0.70721358) for axis in range(3)]
    for axis in range(3):
        row = axis * 4
        center[axis] = f32(
            f32(
                f32(f32(world[row] * group[0]) + f32(world[row + 1] * group[1]))
                + f32(world[row + 2] * group[2])
            )
            + world[row + 3]
        )
        edge[axis] = f32(
            f32(
                f32(f32(world[row] * corner[0]) + f32(world[row + 1] * corner[1]))
                + f32(world[row + 2] * corner[2])
            )
            + world[row + 3]
        )
    delta = [f32(center[axis] - edge[axis]) for axis in range(3)]
    radius = f32(
        f32(
            f32(
                math.sqrt(
                    f32(
                        f32(f32(delta[0] * delta[0]) + f32(delta[1] * delta[1]))
                        + f32(delta[2] * delta[2])
                    )
                )
            )
            * group[3]
        )
        * scale
    )
    return np.asarray((center[0], center[1], center[2], radius), dtype=np.float32)


def instance_sphere_visible(sphere: Any, planes: Any) -> bool:
    if len(planes) == 0:
        return False
    for a, b, c, d in planes:
        dot = f32(f32(f32(sphere[1] * b) + f32(sphere[0] * a)) + f32(sphere[2] * c))
        if not (f32(f32(sphere[3] + d) + dot) > -_EPSILON):
            return False
    return True


def instance_batch_bounds(
    positions: list[Any], group_radius: float, scale: float
) -> dict[str, Any] | None:
    low = [math.inf, math.inf, math.inf]
    high = [-math.inf, -math.inf, -math.inf]
    for position in positions:
        for axis in range(3):
            low[axis] = min(low[axis], position[axis])
            high[axis] = max(high[axis], position[axis])
    center = [f32(f32(high[axis] - low[axis]) * 0.5 + low[axis]) for axis in range(3)]
    half = [f32(high[axis] - center[axis]) for axis in range(3)]
    diagonal = f32(
        math.sqrt(
            f32(
                f32(f32(half[0] * half[0]) + f32(half[1] * half[1]))
                + f32(half[2] * half[2])
            )
        )
    )
    if not (diagonal > _EPSILON):
        return None
    radius = f32(f32(group_radius + diagonal) * scale)
    inverse = f32(1.0 / diagonal)
    size = np.asarray(
        [f32(f32(f32(value * inverse) * 2.0) * radius) for value in half],
        dtype=np.float32,
    )
    return {
        "center": np.asarray(center, dtype=np.float32),
        "size": size,
        "sphere": np.asarray(
            (center[0], center[1], center[2], radius), dtype=np.float32
        ),
    }


def encode_half(value: float) -> int:
    word = struct.unpack("<I", struct.pack("<f", f32(value)))[0]
    sign = (word >> 16) & 0x8000
    magnitude = word & 0x7FFFFFFF
    if magnitude > 0x47FFEFFF:
        return (sign | 0x7FFF) & 0xFFFF
    if magnitude >= 0x38800000:
        return (
            sign | ((magnitude + ((magnitude >> 13) & 1) - 0x37FFF001) >> 13)
        ) & 0xFFFF
    shift = 113 - (magnitude >> 23)
    significand = 0 if shift > 31 else ((magnitude & 0x7FFFFF) | 0x800000) >> shift
    return (sign | ((significand + 0xFFF + ((significand >> 13) & 1)) >> 13)) & 0xFFFF


def decode_half(value: int) -> float:
    sign = -1.0 if value & 0x8000 else 1.0
    exponent = (value >> 10) & 0x1F
    fraction = value & 0x3FF
    if exponent == 0:
        return sign * fraction * 2.0**-24
    if exponent == 0x1F:
        return math.nan if fraction else sign * math.inf
    return sign * (1024 + fraction) * 2.0 ** (exponent - 25)


def decode_instance_motion(records: Any, offset: int, output: np.ndarray) -> None:
    scale = f32(decode_half(int(records[offset + 3])))
    x = f32(decode_half(int(records[offset + 4])))
    y = f32(decode_half(int(records[offset + 5])))
    z = f32(decode_half(int(records[offset + 6])))
    w = f32(decode_half(int(records[offset + 7])))
    xx = f32(f32(x * 2.0) * x)
    yy = f32(f32(y * 2.0) * y)
    zz = f32(f32(z * 2.0) * z)
    xy = f32(f32(x * 2.0) * y)
    xz = f32(f32(x * 2.0) * z)
    yz = f32(f32(y * 2.0) * z)
    wx = f32(f32(w * 2.0) * x)
    wy = f32(f32(w * 2.0) * y)
    wz = f32(f32(w * 2.0) * z)
    output[0] = f32(f32(f32(1.0 - yy) - zz) * scale)
    output[1] = f32(f32(xy - wz) * scale)
    output[2] = f32(f32(xz + wy) * scale)
    output[3] = decode_half(int(records[offset]))
    output[4] = f32(f32(wz + xy) * scale)
    output[5] = f32(f32(f32(1.0 - xx) - zz) * scale)
    output[6] = f32(f32(yz - wx) * scale)
    output[7] = decode_half(int(records[offset + 1]))
    output[8] = f32(f32(xz - wy) * scale)
    output[9] = f32(f32(wx + yz) * scale)
    output[10] = f32(f32(f32(1.0 - xx) - yy) * scale)
    output[11] = decode_half(int(records[offset + 2]))


@dataclass(frozen=True, slots=True)
class InstanceMotionSamples:
    frames: int
    bones: int
    records: np.ndarray


def sample_instance_motion(
    motion: InstanceMotionSamples,
    bone: int,
    frame: float,
    output: np.ndarray,
) -> None:
    selected = max(0, min(math.trunc(frame), motion.frames - 1))
    decode_instance_motion(
        motion.records,
        (selected * motion.bones + bone) * 8,
        output,
    )


def _instance_quaternion(matrix: Any) -> np.ndarray:
    m00, m01, m02 = matrix[0], matrix[1], matrix[2]
    m10, m11, m12 = matrix[4], matrix[5], matrix[6]
    m20, m21, m22 = matrix[8], matrix[9], matrix[10]
    trace = f32(f32(m00 + m11) + m22)
    if trace >= 0.0:
        root = f32(math.sqrt(f32(trace + 1.0)))
        factor = f32(-0.5 / root)
        return np.asarray(
            (
                f32(f32(m12 - m21) * factor),
                f32(f32(m20 - m02) * factor),
                f32(f32(m01 - m10) * factor),
                f32(root * 0.5),
            ),
            dtype=np.float32,
        )
    if m00 >= m11 and m00 >= m22:
        root = f32(math.sqrt(f32(f32(f32(m00 - m11) - m22) + 1.0)))
        factor = f32(0.5 / root)
        return np.asarray(
            (
                f32(root * 0.5),
                f32(f32(m10 + m01) * factor),
                f32(f32(m20 + m02) * factor),
                -f32(f32(m12 - m21) * factor),
            ),
            dtype=np.float32,
        )
    if m11 >= m22:
        root = f32(math.sqrt(f32(f32(f32(m11 - m00) - m22) + 1.0)))
        factor = f32(0.5 / root)
        return np.asarray(
            (
                f32(f32(m10 + m01) * factor),
                f32(root * 0.5),
                f32(f32(m21 + m12) * factor),
                -f32(f32(m20 - m02) * factor),
            ),
            dtype=np.float32,
        )
    root = f32(math.sqrt(f32(f32(m22 - f32(m00 + m11)) + 1.0)))
    factor = f32(0.5 / root)
    return np.asarray(
        (
            f32(f32(m20 + m02) * factor),
            f32(f32(m21 + m12) * factor),
            f32(root * 0.5),
            -f32(f32(m01 - m10) * factor),
        ),
        dtype=np.float32,
    )


def _pose_from_matrix(matrix: np.ndarray) -> StageProviderPose:
    return StageProviderPose(
        np.asarray((matrix[3], matrix[7], matrix[11]), dtype=np.float32),
        _instance_quaternion(matrix),
        np.ones(3, dtype=np.float32),
    )


def blend_instance_motion(
    current: np.ndarray,
    previous: np.ndarray,
    weight: float,
    output: np.ndarray,
) -> None:
    blended = blend_stage_provider_pose(
        _pose_from_matrix(previous), _pose_from_matrix(current), f32(weight)
    )
    output[:] = provider_local(blended.position, blended.quaternion, blended.scale)


def encode_instance_motion(matrix: Any, output: np.ndarray, offset: int) -> None:
    output[offset] = encode_half(matrix[3])
    output[offset + 1] = encode_half(matrix[7])
    output[offset + 2] = encode_half(matrix[11])
    quaternion = _instance_quaternion(matrix)
    length = f32(
        math.sqrt(
            f32(
                f32(
                    f32(
                        f32(quaternion[0] * quaternion[0])
                        + f32(quaternion[1] * quaternion[1])
                    )
                    + f32(quaternion[2] * quaternion[2])
                )
                + f32(quaternion[3] * quaternion[3])
            )
        )
    )
    if abs(length) > _EPSILON:
        inverse = f32(1.0 / length)
        quaternion = np.asarray(
            [f32(inverse * value) for value in quaternion],
            dtype=np.float32,
        )
    for index in range(4):
        output[offset + 4 + index] = encode_half(float(quaternion[index]))
    sx = f32(f32(matrix[0] + matrix[1]) + matrix[2])
    sy = f32(f32(matrix[4] + matrix[5]) + matrix[6])
    sz = f32(f32(matrix[8] + matrix[9]) + matrix[10])
    magnitude = f32(math.sqrt(f32(f32(f32(sx * sx) + f32(sy * sy)) + f32(sz * sz))))
    output[offset + 3] = encode_half(f32(magnitude / f32(math.sqrt(3.0))))


@dataclass(frozen=True, slots=True)
class InstanceBoneLayout:
    bones: tuple[int, ...]
    binds: tuple[np.ndarray, ...]
    mappings: tuple[tuple[tuple[int, ...], tuple[int, ...]], ...]

    def mapping_for(self, shape: Any) -> tuple[int, ...] | None:
        for candidate, mapping in self.mappings:
            if candidate is shape:
                return mapping
        return None


def instance_bone_layout(model: Any) -> InstanceBoneLayout:
    names: dict[str, int] = {}
    bones: list[int] = []
    mappings: list[tuple[Any, tuple[int, ...]]] = []
    for shape in model.shapes:
        skin = stage_shape_skin(model, shape)
        if skin is None:
            continue
        mapping: list[int] = []
        for bone in skin.bones:
            name = str(model.nodes[bone].fields["_name"])
            index = names.get(name)
            if index is None:
                index = len(bones)
                names[name] = index
                bones.append(bone)
            mapping.append(index)
        mappings.append((shape, tuple(mapping)))
    initial = rest_pose(model)
    binds = tuple(
        _IDENTITY.copy() if bone < 0 else invert_affine(initial[bone]) for bone in bones
    )
    return InstanceBoneLayout(tuple(bones), binds, tuple(mappings))


def write_instance_motion_frame(
    bones: tuple[int, ...],
    owner_binds: tuple[np.ndarray, ...],
    worlds: list[np.ndarray],
    records: np.ndarray,
    offset: int,
    matrix: np.ndarray | None = None,
) -> None:
    work = np.empty(12, dtype=np.float32) if matrix is None else matrix
    for bone in range(len(bones)):
        compose_affine(
            _IDENTITY if bones[bone] < 0 else worlds[bones[bone]],
            owner_binds[bone],
            work,
        )
        encode_instance_motion(work, records, offset + bone * 8)


def build_instance_motion_samples(
    model: Any,
    animation: bytes,
    layout: InstanceBoneLayout,
    frames: int,
    provider: dict[str, Any] | None = None,
) -> InstanceMotionSamples:
    owner_provider = (
        create_stage_model_provider(model) if provider is None else provider
    )
    records = np.zeros(frames * len(layout.bones) * 8, dtype=np.uint16)
    matrix = np.empty(12, dtype=np.float32)
    for frame in range(frames):
        update_stage_model_provider(model, animation, frame, owner_provider)
        write_instance_motion_frame(
            layout.bones,
            layout.binds,
            owner_provider["pose"]["worlds"],
            records,
            frame * len(layout.bones) * 8,
            matrix,
        )
    return InstanceMotionSamples(frames, len(layout.bones), records)


def pack_instance_motion(
    clips: list[InstanceMotionSamples],
) -> dict[str, Any]:
    if not clips:
        raise ValueError("Stage instance motion: no clips")
    bones = clips[0].bones
    frames = sum(clip.frames for clip in clips)
    width = int(2 ** min(10, math.floor(math.log2(frames)) + 1)) if frames else 1
    height = 2 * bones * (frames // width + 1)
    pixels = np.zeros(width * height * 4, dtype=np.uint16)
    offsets: list[int] = []
    start = 0
    for clip in clips:
        if clip.bones != bones:
            raise ValueError("Stage instance motion: inconsistent bone count")
        offsets.append(start)
        for frame in range(clip.frames):
            absolute = start + frame
            x = absolute % width
            for bone in range(bones):
                y = 2 * (bone + (absolute // width) * bones)
                source = (frame * bones + bone) * 8
                target = (y * width + x) * 4
                pixels[target : target + 4] = clip.records[source : source + 4]
                pixels[target + width * 4 : target + width * 4 + 4] = clip.records[
                    source + 4 : source + 8
                ]
        start += clip.frames
    return {
        "width": width,
        "height": height,
        "offsets": offsets,
        "pixels": pixels,
    }


__all__ = [
    "STAGE_INSTANCE_CAPACITY",
    "InstanceBoneLayout",
    "InstanceMotionSamples",
    "blend_instance_motion",
    "build_instance_motion_samples",
    "decode_half",
    "decode_instance_motion",
    "encode_half",
    "encode_instance_motion",
    "initial_instance_bounds",
    "instance_batch_bounds",
    "instance_bone_layout",
    "instance_cull_sphere",
    "instance_group_sphere",
    "instance_sphere_visible",
    "pack_instance_motion",
    "sample_instance_motion",
    "skin_bounds",
    "skin_world_sphere",
    "write_instance_motion_frame",
]
