"""落雪 ``notes/airSlideParts.ts`` 的 AIR SLIDE 头、节点与 band 计划。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import dataclass
from collections.abc import Callable

import numpy as np

from .stage_x87 import multiply, subtract, to_float32, from_number
from .band_frame import region_key_at
from .note_space import lane_position
from .note_matrix import NOTE_WIDTHS, width_index, write_matrix
from .note_timing import to_ms, effective_time, timeline_integral
from .record_fields import int_field, float_field, uint8_field
from .note_placement import placement_scale

FRAMES_PER_MS = 0.05999999865889549
HEIGHT_STEP = 0.10000000149011612
NODE_TAIL_SCALE = 0.06359704583883286
HEAD_HEIGHT_SCALE = 0.06420958042144775
HEIGHT_BASE = 1.0
HEIGHT_SCALE = 3.8934998512268066
HEIGHT_OFFSET = 0.14999961853027344
AIR_SLIDE_HEAD_PART = 0xFFFF

HEAD = (
    161,
    225,
    161,
    160,
    224,
    160,
    159,
    223,
    159,
    158,
    222,
    158,
    157,
    221,
    157,
    156,
    220,
    156,
    155,
    219,
    155,
    154,
    218,
    154,
    153,
    217,
    153,
    152,
    216,
    152,
    151,
    215,
    151,
    150,
    214,
    150,
    149,
    213,
    149,
    148,
    212,
    148,
    147,
    211,
    147,
    146,
    210,
    146,
)
NODE_FIRST = tuple(357 - index for index in range(16))
NODE_SECOND = tuple(373 - index for index in range(16))
BAND_RESOURCES = (7, 9, 11, 4, 4, 4, 8, 10, 12)
BAND_PRIMITIVES = (3, 3, 2)
AIR_PARENT_KIND = (0, 1, 2, 3, 0, 3, 0, 3, 3, 3, 3, 0)
AIR_SLIDE_MODEL_TABLES = {
    "head": HEAD,
    "node_first": NODE_FIRST,
    "node_second": NODE_SECOND,
    "band_resources": BAND_RESOURCES,
}


def _f32(value: float) -> float:
    return float(np.float32(value))


def width_of(index: int) -> int:
    return NOTE_WIDTHS[index] if 0 <= index < len(NOTE_WIDTHS) else 0


def _frames(milliseconds: float) -> float:
    return _f32(_f32(milliseconds) * FRAMES_PER_MS)


def _colour_of(width: float) -> int:
    return 0 if width <= 1 else int(min(width, 16)) - 1


def _height_y(height: float) -> float:
    return _f32(_f32(_f32(height - HEIGHT_BASE) * HEIGHT_SCALE) + HEIGHT_OFFSET)


def _head_height(height: float) -> float:
    values = [
        from_number(height),
        from_number(-HEIGHT_BASE),
    ]
    delta = subtract(values[0], values[1], 64)
    scaled = multiply(delta, from_number(HEIGHT_SCALE), 64)
    result = multiply(scaled, from_number(HEAD_HEIGHT_SCALE), 64)
    return to_float32(result)


def effective_minus_now(
    state: Any,
    score: Any,
    key: int,
    time_frames: float,
) -> float:
    """按参考的扩展精度路径求有效时间减当前帧。"""
    now = _f32(state.now_frames)
    integral = timeline_integral(score, key, to_ms(now), to_ms(_f32(time_frames)))
    product = integral * FRAMES_PER_MS
    magnitude = abs(now)
    same_scale = (product > 0 and now > 0) or (product < 0 and now < 0)
    if math.isfinite(now) and (
        product == 0
        or now == 0
        or (
            same_scale
            and abs(product) >= magnitude * 0.5
            and abs(product) <= magnitude * 2
        )
    ):
        difference = product - now
        value = _f32(difference)
        if not math.isfinite(value) or (
            difference != 0 and (value == 0 or abs(value) < 2.0**-126)
        ):
            raise ValueError(
                "f32 subnormal/overflow result outside the supported domain"
            )
        return 0.0 if value == 0 else value
    exact = multiply(from_number(integral), from_number(FRAMES_PER_MS), 64)
    return to_float32(subtract(exact, from_number(now), 64))


@dataclass(frozen=True, slots=True)
class AirPoint:
    width: float
    lane: float
    height: float
    flag: int


@dataclass(frozen=True, slots=True)
class AirSlideHeadPlan:
    model: Any
    x: float
    sx: float
    sy: float
    width: float
    timeline_key: int
    time_frames: float


@dataclass(frozen=True, slots=True)
class AirSlideNodePlan:
    k: int
    models: tuple[Any, Any]
    x: float
    y: float
    sx: float
    sy_tail: float
    width: float
    timeline_key: int
    time_frames: float


@dataclass(frozen=True, slots=True)
class AirSlideBandPlan:
    points: tuple[AirPoint, ...]
    times: tuple[float, ...]
    keys: tuple[int, ...]
    resources: tuple[int, int, int]
    width: float


@dataclass(frozen=True, slots=True)
class AirSlidePlan:
    head: AirSlideHeadPlan
    nodes: tuple[AirSlideNodePlan, ...]
    band: AirSlideBandPlan


def _model_factory(context: Any) -> Callable[[int], Any]:
    if callable(context):
        return context
    method = getattr(context, "model")
    return method


def _parent(
    record: Any,
    index: int,
    score: Any,
) -> tuple[int, Any, int, int]:
    primary = int_field(record, 0x10, ("primary_type", "type"))
    kind = AIR_PARENT_KIND[primary] if 0 <= primary < len(AIR_PARENT_KIND) else 3
    lane = int_field(record, 0x28, ("lane",))
    width = width_of(int_field(record, 0x2C, ("width_index",)))
    if kind == 0:
        return kind, record, lane, width
    if kind == 1:
        return kind, record, lane, width
    if kind == 2:
        chain = score.slide_joints.get(index)
        if not chain:
            raise ValueError(f"AIR slide record {index} has no parent joints")
        position = chain[-1]
        lane = int_field(position, 0x10, ("lane", "end_lane"))
        width = width_of(int_field(position, 0x20, ("width_index", "end_width_index")))
        return kind, position, lane, width
    raise ValueError(
        f"AIR slide record {index} sits on unsupported parent type {primary}"
    )


def _walk_air_slide(
    record: Any,
    index: int,
    score: Any,
    regions: Any,
) -> tuple[dict[str, Any], list[dict[str, Any]], AirSlideBandPlan]:
    kind, position, lane, width = _parent(record, index, score)
    joints = score.air_slides.get(index)
    if not joints:
        raise ValueError(f"AIR slide record {index} has no joints")
    if kind == 0:
        head_time = float_field(record, 0x08, ("time_ms", "time"))
        key90 = int_field(record, 0x70, ("head_key", "timeline_key", "key"))
    elif kind == 1:
        head_time = float_field(
            record, 0x38, ("hold_tail_time_ms", "tail_time_ms", "head_time_ms")
        )
        key90 = int_field(record, 0x74, ("tail_key", "head_key", "timeline_key", "key"))
    else:
        head_time = float_field(position, 0x08, ("time_ms", "time", "end_time_ms"))
        key90 = int_field(record, 0x74, ("tail_key", "head_key", "timeline_key", "key"))
    head_time_frames = _frames(head_time)
    colour_raw = int_field(record, 0x94, ("air_colour", "air_color", "colour", "color"))
    if colour_raw == 2:
        raise ValueError(f"AIR slide record {index} colour PNK is not supported")
    variant = 2 if colour_raw == 0 else 0
    height_raw = int_field(record, 0x9C, ("air_height_tenths", "height_tenths"))
    head_height = _f32(_f32(height_raw) * HEIGHT_STEP)
    head = {
        "variant": variant,
        "x": lane_position(lane, _f32(width)),
        "sy": _head_height(head_height),
        "width": width,
        "timeline_key": key90,
        "time_frames": head_time_frames,
    }

    nodes: list[dict[str, Any]] = []
    points: list[AirPoint] = []
    times = [head_time_frames]
    keys = [key90]
    lane_prev = lane
    width_prev = _colour_of(width)
    height_prev = head_height

    def point(
        lane_value: float,
        point_width: float,
        height: float,
        flag: int,
    ) -> AirPoint:
        return AirPoint(
            width=_f32(point_width),
            lane=_f32(_f32(lane_value) + _f32(point_width * 0.5)),
            height=height,
            flag=flag,
        )

    for k, joint in enumerate(joints):
        width_idx = int_field(joint, 0x20, ("width_index",))
        lane_next = int_field(joint, 0x10, ("lane", "end_lane"))
        width_next = width_of(width_idx)
        height_next = _f32(
            _f32(int_field(joint, 0x18, ("height_tenths", "end_height_tenths")))
            * HEIGHT_STEP
        )
        time_next = _frames(
            float_field(joint, 0x08, ("time_ms", "time", "end_time_ms"))
        )
        key_next = region_key_at(regions, joint, lane_next, float(width_next))
        points.append(
            point(
                lane_prev,
                width_of(width_prev),
                height_prev,
                0,
            )
        )
        times.append(time_next)
        keys.append(key_next)
        if uint8_field(
            joint,
            0x14,
            ("closes_chain", "shown", "closes"),
            default=0,
        ):
            y = _height_y(height_next)
            nodes.append(
                {
                    "k": k,
                    "width_index": width_index(width_next),
                    "x": lane_position(lane_next, _f32(width_next)),
                    "y": y,
                    "sy_tail": _f32(y * NODE_TAIL_SCALE),
                    "width": width_next,
                    "timeline_key": key_next,
                    "time_frames": time_next,
                }
            )
        lane_prev = lane_next
        width_prev = width_idx
        height_prev = height_next
    points.append(
        point(
            lane_prev,
            width_of(width_prev),
            height_prev,
            1,
        )
    )
    resources = (
        BAND_RESOURCES[variant],
        BAND_RESOURCES[variant + 3],
        BAND_RESOURCES[variant + 6],
    )
    band = AirSlideBandPlan(
        points=tuple(points),
        times=tuple(times),
        keys=tuple(keys),
        resources=resources,
        width=float(width),
    )
    return head, nodes, band


def plan_air_slide(
    record: Any,
    index: int,
    score: Any,
    regions: Any,
    context: Any,
) -> AirSlidePlan:
    """冻结一条 AIR SLIDE 的头、节点与 band 几何。"""
    model = _model_factory(context)
    head_walk, node_walk, band = _walk_air_slide(record, index, score, regions)
    head_model = model(HEAD[3 * width_index(head_walk["width"]) + head_walk["variant"]])
    head = AirSlideHeadPlan(
        model=head_model,
        x=head_walk["x"],
        sx=placement_scale(head_walk["width"], head_model.units),
        sy=head_walk["sy"],
        width=head_walk["width"],
        timeline_key=head_walk["timeline_key"],
        time_frames=head_walk["time_frames"],
    )
    nodes = []
    for node in node_walk:
        first = model(NODE_FIRST[node["width_index"]])
        nodes.append(
            AirSlideNodePlan(
                k=node["k"],
                models=(first, model(NODE_SECOND[node["width_index"]])),
                x=node["x"],
                y=node["y"],
                sx=placement_scale(node["width"], first.units),
                sy_tail=node["sy_tail"],
                width=node["width"],
                timeline_key=node["timeline_key"],
                time_frames=node["time_frames"],
            )
        )
    return AirSlidePlan(head=head, nodes=tuple(nodes), band=band)


def air_slide_head_matrix(
    head: AirSlideHeadPlan,
    state: Any,
    score: Any,
    out: np.ndarray,
) -> float:
    z = _depth_at(
        state,
        effective_minus_now(
            state,
            score,
            head.timeline_key,
            head.time_frames,
        ),
        score,
    )
    write_matrix(out, 0, head.x, 0, z, head.sx, head.sy, 1)
    return z


def air_slide_node_matrix(
    node: AirSlideNodePlan,
    part: int,
    state: Any,
    score: Any,
    now_frames: float,
    out: np.ndarray,
) -> float:
    te = effective_time(state, score, node.timeline_key, node.time_frames)
    z = _depth_at(
        state,
        _f32(te - now_frames),
        score,
    )
    write_matrix(
        out,
        0,
        node.x,
        node.y,
        z,
        node.sx,
        1 if part == 0 else node.sy_tail,
        1,
    )
    return z


def _depth_at(state: Any, argument: float, score: Any) -> float:
    from .note_space import depth_at

    return depth_at(state, argument, 1, 1, score.scroll)


def air_slide_band_plans(
    score: Any,
    pack: Any,
) -> dict[int, dict[str, Any]]:
    """为所有 AIR SLIDE 构造三层 band 计划。"""
    plans: dict[int, dict[str, Any]] = {}
    regions = __import__(
        "nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.band_frame",
        fromlist=["region_records"],
    ).region_records(score)

    def dummy_model(model_id: int) -> Any:
        return type(
            "_Model",
            (),
            {"id": model_id, "units": 16},
        )()

    for index in score.air_slides:
        plan = plan_air_slide(
            score.records[index],
            index,
            score,
            regions,
            dummy_model,
        )
        band = plan.band
        profiles = tuple(
            f"note/band/slide/{BAND_PRIMITIVES[layer]}/{band.resources[layer]}"
            for layer in range(3)
        )
        orders = []
        for profile in profiles:
            entry = pack.entries.get(profile)
            if entry is None:
                raise ValueError(f"缺少 AIR slide band profile {profile}")
            layer = entry.meta.get("layer")
            initial_key = entry.meta.get("initialKey")
            if type(layer) is not int or type(initial_key) is not int:
                raise ValueError(f"band profile {profile} 缺少 initial sort key")
            orders.append((layer, initial_key))
        plans[index] = {
            "times": list(band.times),
            "keys": list(band.keys),
            "elements": [
                {
                    "lane": point.lane,
                    "width": point.width,
                    "height": point.height,
                    "flag": point.flag,
                }
                for point in band.points
            ],
            "narrow": 0,
            "generator": {
                "i10": band.resources[0],
                "i1c": band.resources[1],
                "i28": band.resources[2],
                "vMin": 0.0,
                "vMax": 1.0,
                "head": 1,
            },
            "profiles": profiles,
            "layers": tuple(value[0] for value in orders),
            "initial_keys": tuple(value[1] for value in orders),
            "priority": (16 - int(band.width)) & 255,
        }
    return plans


__all__ = [
    "AIR_PARENT_KIND",
    "AIR_SLIDE_HEAD_PART",
    "AIR_SLIDE_MODEL_TABLES",
    "AirPoint",
    "AirSlideBandPlan",
    "AirSlideHeadPlan",
    "AirSlideNodePlan",
    "AirSlidePlan",
    "air_slide_band_plans",
    "air_slide_head_matrix",
    "air_slide_node_matrix",
    "effective_minus_now",
    "plan_air_slide",
]
