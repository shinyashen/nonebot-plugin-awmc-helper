"""落雪 ``notes/ladderAssembler.ts`` 的 AIR ladder band 计划。"""

from __future__ import annotations

from typing import Any

from .band_frame import region_key_at, region_records
from .note_matrix import NOTE_WIDTHS
from .record_fields import int_field, float_field
from .air_band_assembler import create_air_band_assembler

FRAMES_PER_MS = 0.05999999865889549
LADDER_TYPE = 9
PROFILE = "note/band/slide/2/13"
NO_TINT = 15
UV_ROWS = (
    1042281188,
    1064829767,
    1063779513,
    1062730937,
    1061682361,
    1060633785,
    1059585209,
    1058538311,
    1057488057,
    1055917710,
    1053817202,
    1051723406,
    1049622898,
    1036026640,
    1023275968,
    0,
)


def _f32(value: float) -> float:
    import numpy as np

    return float(np.float32(value))


def _bits(value: float) -> float:

    return value


def _from_bits(bits: int) -> float:
    from .note_matrix import from_bits

    return from_bits(bits)


def _order(pack: Any, profile: str) -> tuple[int, int]:
    entry = pack.entries.get(profile)
    if entry is None:
        raise ValueError(f"缺少 AIR ladder band profile {profile}")
    layer = entry.meta.get("layer")
    initial_key = entry.meta.get("initialKey")
    if type(layer) is not int or type(initial_key) is not int:
        raise ValueError(f"band profile {profile} 缺少 initial sort key")
    return layer, initial_key


def ladder_band_plans(
    score: Any,
    pack: Any,
) -> dict[int, dict[str, Any]]:
    """为每条可见 tint 的 AIR ladder 生成一层 edge band 计划。"""
    plans: dict[int, dict[str, Any]] = {}
    regions = region_records(score)
    for index, record in enumerate(score.records):
        if int_field(record, 0x10, ("primary_type", "type")) != LADDER_TYPE:
            continue
        ladder = score.ladders.get(index)
        if ladder is None or not getattr(ladder, "joints", ()):
            raise ValueError(f"AIR ladder record {index} has no joints")
        raw_colour = int_field(
            record,
            0x94,
            ("air_colour", "air_color", "colour", "color"),
        )
        colour = raw_colour if 0 <= raw_colour <= 15 else 0
        if colour == NO_TINT:
            continue
        layer, initial_key = _order(pack, PROFILE)

        def point(
            lane: float,
            width: float,
            height: float,
            flag: int,
        ) -> dict[str, float | int]:
            return {
                "lane": _f32(_f32(lane) + _f32(width * 0.5)),
                "width": _f32(width),
                "height": _f32(_f32(height) * 0.1),
                "flag": flag,
            }

        width = (
            NOTE_WIDTHS[int_field(record, 0x2C, ("width_index",))]
            if 0 <= int_field(record, 0x2C, ("width_index",)) < len(NOTE_WIDTHS)
            else 0
        )
        elements = [
            point(
                int_field(record, 0x28, ("lane",)),
                width,
                int_field(
                    record,
                    0x9C,
                    ("air_height_tenths", "height_tenths"),
                ),
                0,
            )
        ]
        times = [
            _f32(_f32(float_field(record, 0x08, ("time_ms", "time"))) * FRAMES_PER_MS)
        ]
        keys = [
            int_field(
                record,
                0x70,
                ("head_key", "timeline_key", "key"),
            )
        ]
        joints = ladder.joints
        for joint_index, joint in enumerate(joints):
            lane = int_field(joint, 0x10, ("lane", "end_lane"))
            raw_width = int_field(
                joint,
                0x20,
                ("width_index", "end_width_index"),
            )
            joint_width = (
                NOTE_WIDTHS[raw_width] if 0 <= raw_width < len(NOTE_WIDTHS) else 0
            )
            elements.append(
                point(
                    lane,
                    joint_width,
                    int_field(
                        joint,
                        0x18,
                        ("height_tenths", "end_height_tenths"),
                    ),
                    1 if joint_index == len(joints) - 1 else 0,
                )
            )
            times.append(
                _f32(
                    _f32(
                        float_field(
                            joint,
                            0x08,
                            ("time_ms", "time", "end_time_ms"),
                        )
                    )
                    * FRAMES_PER_MS
                )
            )
            keys.append(
                region_key_at(
                    regions,
                    joint,
                    lane,
                    float(joint_width),
                )
            )
        plans[index] = {
            "times": times,
            "keys": keys,
            "elements": elements,
            "narrow": 1 if raw_colour != 0 else 0,
            "generator": {
                "i10": -1,
                "i1c": -1,
                "i28": 13,
                "vMin": _from_bits(UV_ROWS[colour]),
                "vMax": _from_bits(UV_ROWS[colour]),
                "head": 0,
            },
            "profiles": (None, None, PROFILE),
            "layers": (0, 0, layer),
            "initial_keys": (0, 0, initial_key),
            "priority": (16 - width) & 255,
        }
    return plans


def create_ladder_band_assembler(
    input: Any = None,
    *,
    score: Any = None,
    manager: Any = None,
    pack: Any = None,
    timeline: Any = None,
) -> Any:
    if score is not None:
        return create_air_band_assembler(
            score=score,
            manager=manager,
            timeline=timeline,
            plans=ladder_band_plans(score, pack),
        )
    if isinstance(input, dict):
        score = input["score"]
        manager = input["manager"]
        pack = input["pack"]
        timeline = input["timeline"]
    else:
        score = input.score
        manager = input.manager
        pack = input.pack
        timeline = input.timeline
    return create_air_band_assembler(
        score=score,
        manager=manager,
        timeline=timeline,
        plans=ladder_band_plans(score, pack),
    )


__all__ = [
    "NO_TINT",
    "PROFILE",
    "UV_ROWS",
    "create_ladder_band_assembler",
    "ladder_band_plans",
]
