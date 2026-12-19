"""Effect packet 的 120 Hz step 间插值。

逐函数移植落雪 ``rendering/effects.ts::EffectInterpolation``。current packet 决定
当前 step 的 births、粒子 ring slice、removal 和纹理选择；next packet 只提供参与
插值的数值。没有相同 ``interpolation_key``、类型和 resource 的 packet 保持原样。
"""

from __future__ import annotations

import math
import struct
from dataclasses import replace, dataclass
from collections.abc import Sequence

import numpy as np

from .effects_runtime import EffectPacket, ParticlePacket, PrimitivePacket

# 上游 effects.ts::PARTICLE_INTERPOLATION_INDICES。
PARTICLE_INTERPOLATION_INDICES = (16, 17, 18, 19, 20, 21, 22, 23, 223)
_MATERIAL_OFFSET_START = 60
_MATERIAL_OFFSET_COUNT = 6


def _f32(value: float) -> float:
    return float(np.float32(value))


EFFECT_COLOR = tuple(_f32(byte * _f32(1.0 / 255.0)) for byte in range(256))


def _mix(start: float, end: float, fraction: float) -> float:
    return _f32(start + (end - start) * fraction)


def _interpolate_array(
    start: Sequence[float],
    end: Sequence[float],
    fraction: float,
) -> tuple[float, ...]:
    return tuple(
        _mix(left, right, fraction) for left, right in zip(start, end, strict=True)
    )


def _decode_primitive_attributes(
    packet: PrimitivePacket,
) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...] | None]:
    """从 runtime packed vertex 恢复上游 publisher 的 position/color/normal 流。"""
    draw = packet.draw
    stride = 9 if draw.layout == 10 else 6
    if draw.layout not in {4, 5, 10}:
        raise ValueError(f"effect primitive layout {draw.layout} 不能插值")
    if draw.vertex_count <= 0 or len(packet.vertices) != draw.vertex_count * stride:
        raise ValueError("effect primitive 顶点流长度不匹配")
    positions: list[float] = []
    colors: list[float] = []
    normals: list[float] | None = [] if draw.layout == 10 else None
    for index in range(draw.vertex_count):
        at = index * stride
        positions.extend(packet.vertices[at : at + 3])
        color_at = at + (6 if draw.layout == 10 else 3)
        if normals is not None:
            normals.extend(packet.vertices[at + 3 : at + 6])
        packed = packet.vertices[color_at]
        word = (
            packed
            if isinstance(packed, int)
            else struct.unpack("<I", struct.pack("<f", packed))[0]
        )
        colors.extend(
            (
                EFFECT_COLOR[(word >> 16) & 255],
                EFFECT_COLOR[(word >> 8) & 255],
                EFFECT_COLOR[word & 255],
                EFFECT_COLOR[word >> 24],
            )
        )
    return tuple(positions), tuple(colors), None if normals is None else tuple(normals)


def _material_context(packet: PrimitivePacket) -> bytearray:
    context = bytearray(packet.draw.material.context)
    if len(context) < _MATERIAL_OFFSET_START + _MATERIAL_OFFSET_COUNT * 4:
        raise ValueError("effect material context 短于 texture offset 区")
    if len(packet.texture_offsets) != _MATERIAL_OFFSET_COUNT:
        raise ValueError("effect texture offsets 必须有 6 项")
    struct.pack_into(
        "<6f",
        context,
        _MATERIAL_OFFSET_START,
        *packet.texture_offsets,
    )
    return context


@dataclass(slots=True)
class _PrimitiveInterpolation:
    current: PrimitivePacket
    next: PrimitivePacket
    positions: tuple[tuple[float, ...], tuple[float, ...]] | None
    colors: tuple[tuple[float, ...], tuple[float, ...]] | None
    normals: tuple[tuple[float, ...], tuple[float, ...]] | None
    current_context: bytes
    next_context: bytes


@dataclass(slots=True)
class _ParticleInterpolation:
    current: ParticlePacket
    next: ParticlePacket
    start: tuple[float, ...]
    end: tuple[float, ...]
    time: float


class EffectInterpolation:
    """上游 ``EffectInterpolation`` 的 Python 等价实现。

    ``prepare`` 按 interpolation key 配对 current/next；``apply`` 返回 current
    packet 的插值副本，因此不会用 next step 的 births、纹理选择或 ring slice
    覆盖当前帧。
    """

    def __init__(self) -> None:
        self._current: tuple[EffectPacket, ...] = ()
        self._primitives: list[_PrimitiveInterpolation] = []
        self._particles: list[_ParticleInterpolation] = []

    def reset(self) -> None:
        self._current = ()
        self._primitives.clear()
        self._particles.clear()

    def prepare(
        self,
        current: Sequence[EffectPacket],
        next: Sequence[EffectPacket],
    ) -> None:
        self._current = tuple(current)
        self._primitives.clear()
        self._particles.clear()
        targets: dict[str, EffectPacket] = {
            packet.interpolation_key: packet for packet in next
        }
        for packet in current:
            other = targets.get(packet.interpolation_key)
            if (
                other is None
                or type(other) is not type(packet)
                or other.resource_id != packet.resource_id
            ):
                continue
            if isinstance(packet, PrimitivePacket) and isinstance(
                other,
                PrimitivePacket,
            ):
                current_attrs = _decode_primitive_attributes(packet)
                next_attrs = _decode_primitive_attributes(other)
                self._primitives.append(
                    _PrimitiveInterpolation(
                        current=packet,
                        next=other,
                        positions=(
                            (current_attrs[0], next_attrs[0])
                            if len(current_attrs[0]) == len(next_attrs[0])
                            else None
                        ),
                        colors=(
                            (current_attrs[1], next_attrs[1])
                            if len(current_attrs[1]) == len(next_attrs[1])
                            else None
                        ),
                        normals=(
                            (current_attrs[2], next_attrs[2])
                            if current_attrs[2] is not None
                            and next_attrs[2] is not None
                            and len(current_attrs[2]) == len(next_attrs[2])
                            else None
                        ),
                        current_context=bytes(_material_context(packet)),
                        next_context=bytes(_material_context(other)),
                    )
                )
            elif isinstance(packet, ParticlePacket) and isinstance(
                other,
                ParticlePacket,
            ):
                if len(packet.parameters) <= max(PARTICLE_INTERPOLATION_INDICES):
                    raise ValueError("particle parameters 缺少插值索引")
                if len(other.parameters) <= max(PARTICLE_INTERPOLATION_INDICES):
                    raise ValueError("next particle parameters 缺少插值索引")
                self._particles.append(
                    _ParticleInterpolation(
                        current=packet,
                        next=other,
                        start=tuple(
                            packet.parameters[index]
                            for index in PARTICLE_INTERPOLATION_INDICES
                        ),
                        end=tuple(
                            other.parameters[index]
                            for index in PARTICLE_INTERPOLATION_INDICES
                        ),
                        time=packet.parameters[0],
                    )
                )

    def apply(self, fraction: float) -> tuple[EffectPacket, ...]:
        if not math.isfinite(fraction):
            raise ValueError("effect interpolation fraction 必须有限")
        primitives = {id(item.current): item for item in self._primitives}
        particles = {id(item.current): item for item in self._particles}
        result: list[EffectPacket] = []
        for packet in self._current:
            primitive = primitives.get(id(packet))
            if primitive is not None:
                context = _interpolate_context(
                    primitive.current_context,
                    primitive.next_context,
                    fraction,
                )
                result.append(
                    replace(
                        primitive.current,
                        world_matrix=_interpolate_array(
                            primitive.current.world_matrix,
                            primitive.next.world_matrix,
                            fraction,
                        ),
                        sort_position=(
                            _interpolate_array(
                                primitive.current.sort_position,
                                primitive.next.sort_position,
                                fraction,
                            )
                            if len(primitive.current.sort_position)
                            == len(primitive.next.sort_position)
                            else primitive.current.sort_position
                        ),
                        interpolated_positions=(
                            _interpolate_array(
                                primitive.positions[0],
                                primitive.positions[1],
                                fraction,
                            )
                            if primitive.positions is not None
                            else None
                        ),
                        interpolated_colors=(
                            _interpolate_array(
                                primitive.colors[0],
                                primitive.colors[1],
                                fraction,
                            )
                            if primitive.colors is not None
                            else None
                        ),
                        interpolated_normals=(
                            _interpolate_array(
                                primitive.normals[0],
                                primitive.normals[1],
                                fraction,
                            )
                            if primitive.normals is not None
                            else None
                        ),
                        interpolated_material_context=context,
                        texture_offsets=_context_offsets(context),
                    )
                )
                continue
            particle = particles.get(id(packet))
            if particle is None:
                result.append(packet)
                continue
            parameters = list(particle.current.parameters)
            parameters[0] = _f32(particle.time + fraction * 0.5)
            for offset, (start, end) in enumerate(
                zip(
                    particle.start,
                    particle.end,
                    strict=True,
                )
            ):
                parameters[PARTICLE_INTERPOLATION_INDICES[offset]] = _mix(
                    start,
                    end,
                    fraction,
                )
            result.append(
                replace(
                    particle.current,
                    world_matrix=_interpolate_array(
                        particle.current.world_matrix,
                        particle.next.world_matrix,
                        fraction,
                    ),
                    parameters=tuple(parameters),
                )
            )
        return tuple(result)


def _interpolate_context(current: bytes, next: bytes, fraction: float) -> bytes:
    if len(current) != len(next):
        return current
    result = bytearray(current)
    for index in range(_MATERIAL_OFFSET_COUNT):
        offset = _MATERIAL_OFFSET_START + index * 4
        current_value = struct.unpack_from("<f", current, offset)[0]
        next_value = struct.unpack_from("<f", next, offset)[0]
        struct.pack_into(
            "<f",
            result,
            offset,
            _mix(current_value, next_value, fraction),
        )
    return bytes(result)


def _context_offsets(context: bytes) -> tuple[float, ...]:
    return tuple(
        struct.unpack_from(
            "<f",
            context,
            _MATERIAL_OFFSET_START + index * 4,
        )[0]
        for index in range(_MATERIAL_OFFSET_COUNT)
    )


__all__ = [
    "EFFECT_COLOR",
    "PARTICLE_INTERPOLATION_INDICES",
    "EffectInterpolation",
]
