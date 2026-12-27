"""把 Notes 生产 frame 输入接入落雪同构的 ``NoteRenderer``。

该模块不绘制像素：它只负责生产 renderer 选项、把 ``BandDraw`` 写入共享的
24-byte band buffer，并把 prepared entry 映射回 ``SceneDraw`` 队列。
"""

from __future__ import annotations

import struct
from typing import Any
from collections.abc import Mapping, Callable, Sequence

import numpy as np

from .draw_queue import SceneDraw, scene_draw
from .note_layer import (
    PASS_SORT_MODES,
    INSTANCE_CAPACITY,
    BAND_VERTEX_CAPACITY,
    FrameInput,
)
from .note_renderer import create_note_renderer
from .render_buffers import HOLD_VERTEX_BYTES


def create_production_note_renderer(
    gl: Any,
    pack: Any,
    *,
    view_projection: np.ndarray,
    textures_by_name: Mapping[str, Any],
) -> Any:
    """以落雪默认容量/pass 排序构建生产 Notes renderer。"""
    return create_note_renderer(
        gl,
        pack,
        {
            "instance_capacity": INSTANCE_CAPACITY,
            "band_vertex_capacity": BAND_VERTEX_CAPACITY,
            "pass_sort_modes": dict(PASS_SORT_MODES),
            "view_projection": np.asarray(view_projection, dtype="f4"),
            "textures_by_name": textures_by_name,
            "time_draws": False,
        },
    )


def write_band_draws(
    renderer: Any,
    bands: Sequence[Any],
) -> tuple[dict[str, Any], ...]:
    """把本帧 band 顶点连续写入 buffer，并返回 renderer 的 band 输入。"""
    buffer = renderer.bands()
    buffer.reset()
    raw = buffer.bytes()
    output: list[dict[str, Any]] = []
    for band in bands:
        vertices = tuple(getattr(band, "vertices"))
        first = buffer.commit(len(vertices))
        for index, vertex in enumerate(vertices):
            struct.pack_into(
                "<fffIff",
                raw,
                (first + index) * HOLD_VERTEX_BYTES,
                float(np.float32(vertex.x)),
                float(np.float32(vertex.y)),
                float(np.float32(vertex.z)),
                int(vertex.color) & 0xFFFFFFFF,
                float(np.float32(vertex.u)),
                float(np.float32(vertex.v)),
            )
        output.append(
            {
                "profile": str(band.profile),
                "first": first,
                "vertices": len(vertices),
                "key": int(band.key),
                "scalar": float(band.scalar),
            }
        )
    return tuple(output)


def build_note_frame_input(
    renderer: Any,
    *,
    instances: Sequence[Any],
    bands: Sequence[Any],
) -> FrameInput:
    """组合 canonical note instances 与已写 buffer 的 band 输入。"""
    return FrameInput(
        instances=tuple(instances),
        bands=write_band_draws(renderer, bands),
    )


def prepared_scene_draws(
    entries: Sequence[Any],
    *,
    scene_pass_of: Callable[[int, int], int],
) -> tuple[SceneDraw, ...]:
    """把 prepared entries 映射到统一 SceneDraw 队列。"""
    return tuple(
        scene_draw(
            pass_index=scene_pass_of(int(entry.pass_index), int(entry.key)),
            key=int(entry.key),
            depth=float(entry.depth),
            action=entry.draw,
        )
        for entry in entries
    )


__all__ = [
    "build_note_frame_input",
    "create_production_note_renderer",
    "prepared_scene_draws",
    "write_band_draws",
]
