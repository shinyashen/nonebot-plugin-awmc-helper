"""从 Stage/Field 动画容器读取 play camera resource。

逐函数对应落雪 ``field/cameraSample.ts::readCameraSample``。当前只接受每个状态
一条恒定位置 motion 与一条恒定注视点 motion；带 clip 或 reference node 的资源
会明确失败。
"""

from __future__ import annotations

import struct

from .stage_camera_math import Vec3, _bits_to_float
from .stage_play_camera import PlayCameraError, PlayCameraState, PlayCameraResource

CAMERA_NODE_TYPE = 0x5B8D81
PAYLOAD_SIGNATURE = 0x77ED9BB9
MATRIX_MOTION = 100
POSITION_ELEMENT = 1
TARGET_ELEMENT = 2
SETTINGS_WORDS = 0x17
NO_MOTION_PARENT = -1


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _i32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<i", data, offset)[0]


def read_camera_sample(data: bytes, node_id: int) -> PlayCameraResource:
    """读取指定 id 的恒定状态 play camera 节点。"""
    node_chunk: int | None = None
    clip_chunk: int | None = None

    def walk(offset: int, end: int) -> None:
        nonlocal node_chunk, clip_chunk
        while offset < end:
            if offset + 12 > end:
                raise PlayCameraError(f"区块头越界（{offset}）")
            tag = data[offset : offset + 4]
            size = _u32(data, offset + 4)
            header = _u32(data, offset + 8)
            if header < 32 or offset + header + size > end:
                raise PlayCameraError(f"区块 {tag.decode('latin1')}（{offset}）越界")
            if tag == b"AFNC" and node_chunk is None:
                node_chunk = offset
            if tag == b"AFRC" and clip_chunk is None:
                clip_chunk = offset
            if tag in {b"FILS", b"FILE"}:
                walk(offset + header, offset + header + size)
            offset += header + size

    walk(0, len(data))
    if node_chunk is None:
        raise PlayCameraError("缺少节点区块")
    base = node_chunk
    payload = base + _u32(data, base + 8)
    if _u32(data, payload) != PAYLOAD_SIGNATURE:
        raise PlayCameraError("未知的节点区块内容")
    if clip_chunk is not None:
        clips = clip_chunk + _u32(data, clip_chunk + 8)
        if _u32(data, clips) == PAYLOAD_SIGNATURE and _u32(data, clips + 8) != 0:
            raise PlayCameraError("相机含动画剪辑，暂不支持")

    def pointer(offset: int) -> int | None:
        value = _u32(data, offset)
        return None if value == 0 else base + value

    nodes: list[int] = []
    pending: list[int] = []
    roots = pointer(payload + 4)
    if roots is None:
        raise PlayCameraError("缺少根节点")
    for index in range(_u32(data, payload + 0xC)):
        pending.append(roots + 0x60 * index)
    while pending:
        node = pending.pop(0)
        nodes.append(node)
        for offset in (0x50, 0x54):
            child = pointer(node + offset)
            if child is not None:
                pending.append(child)
    node = next(
        (
            item
            for item in nodes
            if _u32(data, item) == CAMERA_NODE_TYPE and _i32(data, item + 4) == node_id
        ),
        None,
    )
    if node is None:
        raise PlayCameraError(f"找不到相机节点 {node_id}")
    settings_at = pointer(node + 0x5C)
    if settings_at is None:
        raise PlayCameraError("相机节点缺少设置")
    settings = tuple(
        _u32(data, settings_at + 4 * index) for index in range(SETTINGS_WORDS)
    )
    states: list[PlayCameraState] = []
    state_table = pointer(node + 0x40)
    for index in range(_u32(data, node + 0x44)):
        if state_table is None:
            raise PlayCameraError("缺少状态表")
        state = state_table + 0x20 * index
        state_id = _i32(data, state)
        local: dict[int, Vec3] = {}
        motion = pointer(state + 0x14)
        for _ in range(_u32(data, state + 0x18)):
            if motion is None:
                raise PlayCameraError("动作链短于其计数")
            if (
                _u32(data, motion) != MATRIX_MOTION
                or _i32(data, motion + 0x1C) != NO_MOTION_PARENT
            ):
                raise PlayCameraError(f"状态 {state_id}：不支持的动作")
            header = pointer(motion + 0x24)
            if header is None:
                raise PlayCameraError(f"状态 {state_id}：动作缺少数据")
            element = _u32(data, header)
            record = pointer(header + 8)
            if (
                _u32(data, header + 4) != 1
                or record is None
                or element not in {POSITION_ELEMENT, TARGET_ELEMENT}
                or element in local
            ):
                raise PlayCameraError(f"状态 {state_id}：不支持的动作布局")
            constant = (
                all(
                    _u32(data, record + offset) == 0
                    for offset in (0, 4, 8, 0xC, 0x10, 0x14, 0x18)
                )
                and _u32(data, record + 0x1C) == 0xBF800000
                and _u32(data, record + 0x20) == 1
            )
            if not constant:
                raise PlayCameraError(f"状态 {state_id}：动作不是恒定平移")
            local[element] = (
                _bits_to_float(_u32(data, record + 0x34)),
                _bits_to_float(_u32(data, record + 0x38)),
                _bits_to_float(_u32(data, record + 0x3C)),
            )
            motion = pointer(motion + 0x20)
        position = local.get(POSITION_ELEMENT)
        target = local.get(TARGET_ELEMENT)
        if position is None or target is None:
            raise PlayCameraError(f"状态 {state_id}：缺少位置或注视点动作")
        states.append(PlayCameraState(state_id, position, target))
    return PlayCameraResource(settings, tuple(states))


__all__ = [
    "CAMERA_NODE_TYPE",
    "MATRIX_MOTION",
    "NO_MOTION_PARENT",
    "PAYLOAD_SIGNATURE",
    "POSITION_ELEMENT",
    "SETTINGS_WORDS",
    "TARGET_ELEMENT",
    "read_camera_sample",
]
