"""落雪 ``effects/publish.ts`` 的公开 packet publisher 合同。

工作队列中的 packet 继续使用 :mod:`effects_runtime` 的
``PrimitivePacket``/``ParticlePacket``；publisher 只复用这些实例作为槽位，
补齐共享 particle ring、birth 切片与 player 排序，不另造模拟或 packet 类型。
"""

from __future__ import annotations

from typing import Any
from dataclasses import field, fields, replace, dataclass
from collections.abc import Mapping, MutableSequence

import numpy as np

from .effects_runtime import (
    EffectPacket,
    EffectBinding,
    ParticlePacket,
    PrimitivePacket,
    EffectSamplerState,
    effect_player_rank,
)

_ADDRESS = (1, 2, 3, 4)
_FILTER = (1, 2, 3, 0)


def _value(record: Any, snake: str, camel: str) -> Any:
    if isinstance(record, Mapping):
        return record.get(snake, record.get(camel))
    return getattr(record, snake, getattr(record, camel, None))


def _sampler_state(sampler: Any) -> EffectSamplerState:
    """复刻 ``publish.ts::samplerState`` 的 live texture 参数规范化。"""

    def filter_index(value: Any) -> int:
        if type(value) is not int:
            raise TypeError("effect sampler filter must be an integer")
        return 1 if value == 1 else 2 if value == 2 else 0

    wrap_u = int(_value(sampler, "wrap_u", "wrapU"))
    wrap_v = int(_value(sampler, "wrap_v", "wrapV"))
    min_index = filter_index(_value(sampler, "min_filter", "minFilter"))
    mag_index = filter_index(_value(sampler, "mag_filter", "magFilter"))
    mip_index = filter_index(_value(sampler, "mip_filter", "mipFilter"))
    if mag_index == 2:
        raise ValueError("A magnification filter that repeats the previous one")
    return EffectSamplerState(
        address_u=_ADDRESS[wrap_u if 0 <= wrap_u <= 3 else 2],
        address_v=_ADDRESS[wrap_v if 0 <= wrap_v <= 3 else 2],
        min_filter=_FILTER[min_index],
        mag_filter=_FILTER[mag_index],
        mip_filter=_FILTER[1 if mip_index == 2 else mip_index],
        max_mip_level=0,
        max_anisotropy=int(_value(sampler, "aniso_number", "anisoNumber")),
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
    _binding_cache: dict[int, tuple[object, EffectBinding]] = field(
        default_factory=dict
    )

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
        slot.bindings = tuple(self._binding_of(binding) for binding in source.bindings)
        self._packets.append(slot)

    def _publish_particle(self, source: ParticlePacket) -> None:
        if source.start < 0 or source.count < 0:
            raise ValueError("particle range must be nonnegative")
        slot = self._particle_slot(source)
        slot.tangents = self.particle_rings.get(source.ring_index)
        slot.bindings = (self._binding_of(source.draw.binding),)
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

    def _binding_of(self, binding: Any) -> EffectBinding:
        if isinstance(binding, EffectBinding):
            return binding
        key = id(binding)
        cached = self._binding_cache.get(key)
        if cached is not None and cached[0] is binding:
            return cached[1]
        result = EffectBinding(
            resource_index=int(_value(binding, "resource_index", "resourceIndex")),
            sampler=_sampler_state(_value(binding, "sampler", "sampler")),
        )
        self._binding_cache[key] = (binding, result)
        return result

    def particle(self, packet: ParticlePacket) -> None:
        self._publish_particle(packet)

    def primitive(self, packet: PrimitivePacket) -> None:
        self._publish_primitive(packet)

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
