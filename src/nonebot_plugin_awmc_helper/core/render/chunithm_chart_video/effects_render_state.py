"""落雪 ``effects/renderState.ts`` 的公开状态编译合同。"""

from __future__ import annotations

from typing import Any

from .effects_program import BLEND_ROWS
from .gpu_device_state import (
    DeviceStateSet,
    PackedStateCommand,
    compile_device_state,
)

ADDITIVE_DESTINATION = 2
ALPHA_DESTINATION = 6
BLEND_FACTORS = (1, 2, 3, 4, 5, 6, 9, 10, 7, 8, 11, 14)

PRIMITIVE_CLASSES = (
    (0x2DE004, 0x4020, ADDITIVE_DESTINATION),
    (0x2DE004, 0x4420, ADDITIVE_DESTINATION),
    (0x2DE184, 0x4020, ADDITIVE_DESTINATION),
    (0x2DE003, 0x4020, ALPHA_DESTINATION),
)
PARTICLE_CLASSES = ((0x2DE004, ADDITIVE_DESTINATION),)


def _blended(
    destination: int,
    alpha_reference: int,
    depth_test: int = 1,
    depth_write: int = 0,
    enabled: int = 1,
) -> list[PackedStateCommand]:
    return [
        (27, enabled),
        (206, 0),
        (171, 1),
        (19, 5),
        (20, destination),
        (209, 1),
        (207, 1),
        (208, 1),
        (193, 4_278_321_666),
        (15, 0),
        (24, alpha_reference),
        (25, 5),
        (7, depth_test),
        (14, depth_write),
        (23, 4),
        (195, 0x80000000),
        (175, 0x80000000),
        (52, 0),
        (53, 1),
        (54, 1),
        (55, 1),
        (56, 8),
        (57, 0),
        (58, 0),
        (59, 0),
        (22, 1),
        (174, 0),
        (168, 15),
        (8, 3),
    ]


_primitives: dict[tuple[int, int], DeviceStateSet] = {}
for _flags, _features, _destination in PRIMITIVE_CLASSES:
    _primitives[(_flags, _features)] = compile_device_state(
        _blended(_destination, 1),
        f"Effect primitive {_flags:x}",
    )

_particles: dict[int, DeviceStateSet] = {}
for _flags, _destination in PARTICLE_CLASSES:
    _particles[_flags] = compile_device_state(
        _blended(_destination, 0),
        f"Effect particle {_flags:x}",
    )

_depth_particles: dict[int, DeviceStateSet] = {}
_depth_primitives: dict[int, DeviceStateSet] = {}


def primitive_effect_state(flags: int, features: int) -> DeviceStateSet:
    """返回 primitive 材质 class 对应的完整设备状态。"""
    state = _primitives.get((flags, features))
    if state is None:
        raise ValueError(
            f"Effect primitive material {flags:x}/{features:x} is not supported"
        )
    return state


def particle_effect_state(flags: int) -> DeviceStateSet:
    """返回 particle 材质 class 对应的完整设备状态。"""
    state = _particles.get(flags)
    if state is None:
        raise ValueError(f"Effect particle material {flags:x} is not supported")
    return state


def _override_commands(
    flags: int,
    *,
    alpha_reference: int,
    reject_inherited: bool,
) -> tuple[list[PackedStateCommand], str]:
    blend = flags & 63
    if (reject_inherited and blend == 0) or blend > 7:
        raise ValueError(f"blend mode {blend} is not supported")
    row = BLEND_ROWS[blend]
    source = BLEND_FACTORS[row[4]]
    destination = BLEND_FACTORS[row[8]]
    if not 1 <= source <= 11 or not 1 <= destination <= 11:
        raise ValueError("effect blend factor is outside the supported set")
    commands = _blended(
        ADDITIVE_DESTINATION if blend == 4 else ALPHA_DESTINATION,
        alpha_reference,
        1 if flags & 0x40000 else 0,
        1 if flags & 0x20000 else 0,
        row[0],
    )
    overrides = {
        15: row[16],
        19: source,
        20: destination,
        171: row[12] + 1,
        168: (flags >> 13) & 15,
    }
    return (
        [(number, overrides.get(number, value)) for number, value in commands],
        f"{flags:x}",
    )


def depth_particle_effect_state(flags: int) -> DeviceStateSet:
    """返回 particle blend row、depth gate 与 color mask 编译后的状态。"""
    known = _depth_particles.get(flags)
    if known is not None:
        return known
    commands, label = _override_commands(
        flags,
        alpha_reference=0,
        reject_inherited=True,
    )
    state = compile_device_state(commands, f"Particle {label}")
    _depth_particles[flags] = state
    return state


def depth_primitive_effect_state(flags: int) -> DeviceStateSet:
    """返回 primitive blend row、depth gate 与 color mask 编译后的状态。"""
    known = _depth_primitives.get(flags)
    if known is not None:
        return known
    commands, label = _override_commands(
        flags,
        alpha_reference=1,
        reject_inherited=False,
    )
    state = compile_device_state(commands, f"Primitive {label}")
    _depth_primitives[flags] = state
    return state


def effect_state_commands() -> dict[str, Any]:
    """返回全部 class 的原始 packed command 列表，便于独立核对。"""
    return {
        "primitives": [
            {
                "flags": flags,
                "features": features,
                "commands": _blended(destination, 1),
            }
            for flags, features, destination in PRIMITIVE_CLASSES
        ],
        "particles": [
            {
                "flags": flags,
                "commands": _blended(destination, 0),
            }
            for flags, destination in PARTICLE_CLASSES
        ],
    }


__all__ = [
    "ADDITIVE_DESTINATION",
    "ALPHA_DESTINATION",
    "BLEND_FACTORS",
    "PARTICLE_CLASSES",
    "PRIMITIVE_CLASSES",
    "depth_particle_effect_state",
    "depth_primitive_effect_state",
    "effect_state_commands",
    "particle_effect_state",
    "primitive_effect_state",
]
