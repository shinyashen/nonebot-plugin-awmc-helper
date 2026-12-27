"""落雪 ``effects/publish.ts`` 的公开 packet publisher 合同。

工作队列中的 packet 继续使用 :mod:`effects_runtime` 的
``PrimitivePacket``/``ParticlePacket``；publisher 只复用这些实例作为槽位，
补齐共享 particle ring、birth 切片与 player 排序，不另造模拟或 packet 类型。
"""

from __future__ import annotations

from typing import Any
from dataclasses import fields, replace, dataclass
from collections.abc import Mapping, MutableSequence

import numpy as np

from .effects_runtime import (
    EffectPacket,
    ParticlePacket,
    PrimitivePacket,
    effect_player_rank,
)


class ParticleRings:
    """一个 session 内共享、惰性展开的确定性 particle tangent rings。"""

    def __init__(self, maximum_particles: int) -> None:
        self.maximum_particles = maximum_particles
        self._rings: tuple[np.ndarray, ...] | None = None
        self._expanded: dict[int, np.ndarray] = {}

    def get(self, index: int) -> np.ndarray:
        if type(index) is not int or index < 0:
            raise IndexError(f"particle ring index {index} is invalid")
        if self._rings is None:
            from .effects_gl import particle_tangent_rings

            self._rings = particle_tangent_rings(self.maximum_particles)
        if index >= len(self._rings):
            raise IndexError(f"particle ring index {index} is out of range")
        known = self._expanded.get(index)
        if known is not None:
            return known
        ring = np.asarray(self._rings[index], dtype=np.float32).reshape(-1, 4)
        expanded = np.zeros((len(ring), 16), dtype=np.float32)
        expanded[:, :4] = ring
        values = expanded.reshape(-1)
        self._expanded[index] = values
        return values


def create_particle_rings(maximum_particles: int) -> ParticleRings:
    """创建可跨 publisher 共享的粒子切线 ring 集合。"""
    return ParticleRings(maximum_particles)


@dataclass(slots=True)
class EffectPublisherOptions:
    """publisher 最大粒子容量及可选共享 ring。"""

    maximum_particles: int
    particle_rings: ParticleRings | None = None


@dataclass(slots=True)
class EffectPublisherSink:
    """scheduler 写入 publisher 的两类 sink 入口。"""

    _publisher: "EffectPublisher"

    def primitive(self, packet: PrimitivePacket) -> None:
        self._publisher._publish_primitive(packet)

    def particle(self, packet: ParticlePacket) -> None:
        self._publisher._publish_particle(packet)


def _copy_packet(target: Any, source: Any) -> None:
    for item in fields(source):
        setattr(target, item.name, getattr(source, item.name))


@dataclass(slots=True)
class EffectPublisher:
    """复用 slot 的 effect packet publisher。"""

    maximum_particles: int
    particle_rings: ParticleRings
    _packets: list[EffectPacket]
    _primitive_slots: MutableSequence[PrimitivePacket]
    _particle_slots: MutableSequence[ParticlePacket]
    _primitives_used: int = 0
    _particles_used: int = 0

    @property
    def sink(self) -> EffectPublisherSink:
        return EffectPublisherSink(self)

    @property
    def packets(self) -> list[EffectPacket]:
        return self._packets

    def _primitive_slot(self, source: PrimitivePacket) -> PrimitivePacket:
        if self._primitives_used < len(self._primitive_slots):
            slot = self._primitive_slots[self._primitives_used]
        else:
            slot = replace(source)
            self._primitive_slots.append(slot)
        _copy_packet(slot, source)
        self._primitives_used += 1
        return slot

    def _particle_slot(self, source: ParticlePacket) -> ParticlePacket:
        if self._particles_used < len(self._particle_slots):
            slot = self._particle_slots[self._particles_used]
        else:
            slot = replace(source)
            self._particle_slots.append(slot)
        _copy_packet(slot, source)
        self._particles_used += 1
        return slot

    def _publish_primitive(self, source: PrimitivePacket) -> None:
        slot = self._primitive_slot(source)
        self._packets.append(slot)

    def _publish_particle(self, source: ParticlePacket) -> None:
        if source.start < 0 or source.count < 0:
            raise ValueError("particle range must be nonnegative")
        slot = self._particle_slot(source)
        slot.tangents = self.particle_rings.get(source.ring_index)
        births = source.births
        if births is None:
            slot.births = None
        else:
            values = tuple(float(value) for value in births)
            start = source.start * 7
            end = (source.start + source.count) * 7
            if len(values) == source.count * 7 and end > len(values):
                slot.births = values
            elif len(values) >= end:
                slot.births = values[start:end]
            else:
                raise ValueError("particle births do not cover the draw range")
        slot.material_fog = (source.draw.feature_word144 & 0x4000) == 0
        self._packets.append(slot)

    def particle(self, packet: ParticlePacket) -> None:
        self._publish_particle(packet)

    def sort(self) -> None:
        self._packets.sort(
            key=lambda packet: (
                effect_player_rank(packet.resource_id),
                packet.instance_id,
            )
        )

    def reset(self) -> None:
        self._packets.clear()
        self._primitives_used = 0
        self._particles_used = 0


def create_effect_publisher(
    options: EffectPublisherOptions | Mapping[str, Any],
) -> EffectPublisher:
    """创建复用 runtime packet 槽位的公开 publisher。"""
    if isinstance(options, Mapping):
        maximum = options.get(
            "maximum_particles",
            options.get("maximumParticles"),
        )
        rings = options.get("particle_rings", options.get("particleRings"))
    else:
        maximum = options.maximum_particles
        rings = options.particle_rings
    if type(maximum) is not int:
        raise TypeError("maximumParticles must be an integer")
    if rings is not None and not isinstance(rings, ParticleRings):
        raise TypeError("particleRings 必须由 create_particle_rings 创建")
    return EffectPublisher(
        maximum_particles=maximum,
        particle_rings=rings or create_particle_rings(maximum),
        _packets=[],
        _primitive_slots=[],
        _particle_slots=[],
    )


__all__ = [
    "EffectPublisher",
    "EffectPublisherOptions",
    "EffectPublisherSink",
    "ParticleRings",
    "create_effect_publisher",
    "create_particle_rings",
]
