"""Field cameraA/cameraB/environment 的通用 pack 求值入口。

输入来自 ``field/camera/inputs``：初始 display-camera 快照、state/world、浮点
环境和 ``readCameraSample`` 动画资源。逐项执行落雪 ``evaluatePlayCamera``，
因此视口、state、world 或 pack 版本变化不再依赖固定 oracle 哈希。
"""

from __future__ import annotations

import json
import hashlib
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

from .pack import Pack
from .sort_depth import (
    SortDepthCamera,
    SortDepthEnvironment,
    create_sort_depth_camera,
)
from .stage_camera_math import Vec3, FloatEnv
from .stage_play_camera import (
    PlayCameraError,
    PlayCameraInput,
    PlayCameraTable,
    PlayCameraResource,
    PlayCameraSnapshot,
    StageCameraEnvironment,
    evaluate_play_camera,
)
from .stage_camera_sample import read_camera_sample

CAMERA_NODE = 1000

# 既有调用方仍把下列值作为当前发行版数据的兼容常量读取；通用求值路径不再用它们
# 拒绝其他 state/world/视口。替换 pack 后应用实际求值结果，不能再硬编码矩阵。
FIELD_CAMERA_FPCW = 0x037F
FIELD_CAMERA_MXCSR = 0x1F80
FIELD_CAMERA_STATE = 0
FIELD_CAMERA_WORLD = (0, 0, 0)
FIELD_CAMERA_EYE: Vec3 = (0.0, 57.0, 44.0)
FIELD_CAMERA_UP: Vec3 = (0.0, 0.9620952606201172, -0.27271363139152527)
FIELD_CAMERA_A: tuple[float, ...] = (
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.9620936512947083,
    -0.27271944284439087,
    -42.83967971801758,
    0.0,
    0.27271944284439087,
    0.9620936512947083,
    -57.87712860107422,
    0.0,
    0.0,
    0.0,
    1.0,
)
FIELD_CAMERA_B: tuple[float, ...] = (
    2.298853635787964,
    0.0,
    0.0,
    0.0,
    0.0,
    4.086851119995117,
    0.0,
    0.0,
    0.0,
    0.0,
    -1.0006670951843262,
    -1.0006670951843262,
    0.0,
    0.0,
    -1.0,
    0.0,
)
FIELD_VIEW_PROJECTION: tuple[float, ...] = (
    2.298853635787964,
    0.0,
    0.0,
    0.0,
    0.0,
    3.9319334030151367,
    -1.1145637035369873,
    -175.0793914794922,
    0.0,
    -0.27290138602256775,
    -0.9627354741096497,
    56.915069580078125,
    0.0,
    -0.27271944284439087,
    -0.9620936512947083,
    57.87712860107422,
)


class FieldCameraSourceError(ValueError):
    """Field pack 的 play camera 输入不合法。"""


@dataclass(frozen=True, slots=True)
class FieldCameraFrame:
    camera_a: tuple[float, ...]
    camera_b: tuple[float, ...]
    view_projection: tuple[float, ...]
    eye: Vec3
    up: Vec3
    environment: SortDepthEnvironment
    sample_sha256: str
    initial_sha256: str
    stage_environment: StageCameraEnvironment | None = None

    @property
    def view(self) -> tuple[float, ...]:
        """兼容 FrameHost/common play-camera 的 ``view`` 字段名。"""
        return self.camera_a

    @property
    def projection(self) -> tuple[float, ...]:
        """兼容 FrameHost/common play-camera 的 ``projection`` 字段名。"""
        return self.camera_b

    @property
    def row_major_view_projection(self) -> tuple[float, ...]:
        """上游 ``evaluatePlayCamera`` 返回的扁平行主序 viewProjection。"""
        return self.view_projection

    @property
    def row_major_projection(self) -> tuple[float, ...]:
        """上游 effect frame 用来计算视图距离的投影矩阵。"""
        return self.camera_b

    def sort_depth_camera(self) -> SortDepthCamera:
        return create_sort_depth_camera(
            self.camera_a,
            self.camera_b,
            self.environment,
        )


def _meta(pack: Pack) -> Mapping[str, Any]:
    entry = pack.entries.get("field/camera/inputs")
    if entry is None or not isinstance(entry.meta, Mapping):
        raise FieldCameraSourceError("Field pack 缺少 camera inputs")
    return entry.meta


def _matrix(value: object, label: str) -> tuple[float, ...]:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes))
        or len(value) != 16
    ):
        raise FieldCameraSourceError(f"Field camera initial {label} 长度不合法")
    try:
        result = tuple(float(item) for item in value)
    except (TypeError, ValueError) as exc:
        raise FieldCameraSourceError(f"Field camera initial {label} 不是数值") from exc
    return result


def _snapshot(raw: Mapping[str, Any]) -> PlayCameraSnapshot:
    table_raw = raw.get("table")
    if not isinstance(table_raw, Mapping):
        raise FieldCameraSourceError("Field camera initial table 缺失")
    words_raw = table_raw.get("words")
    dirty_raw = table_raw.get("dirty")
    if (
        not isinstance(words_raw, Sequence)
        or isinstance(words_raw, (str, bytes))
        or len(words_raw) != 13
    ):
        raise FieldCameraSourceError("Field camera initial table 行数不合法")
    words: list[list[int]] = []
    for row in words_raw:
        if (
            not isinstance(row, Sequence)
            or isinstance(row, (str, bytes))
            or len(row) != 3
        ):
            raise FieldCameraSourceError("Field camera initial table 行不合法")
        if any(type(value) is not int for value in row):
            raise FieldCameraSourceError("Field camera initial table word 不是整数")
        words.append([int(value) & 0xFFFFFFFF for value in row])
    if (
        not isinstance(dirty_raw, Sequence)
        or isinstance(dirty_raw, (str, bytes))
        or len(dirty_raw) != 13
        or any(type(value) is not int for value in dirty_raw)
    ):
        raise FieldCameraSourceError("Field camera initial dirty flags 不合法")
    changed = table_raw.get("changed", 0)
    if type(changed) not in {int, bool}:
        raise FieldCameraSourceError("Field camera initial changed flag 不合法")
    return PlayCameraSnapshot(
        table=PlayCameraTable(words, [int(value) for value in dirty_raw], int(changed)),
        view=_matrix(raw.get("view"), "view"),
        projection=_matrix(raw.get("projection"), "projection"),
        view_projection=_matrix(
            raw.get("viewProjection", raw.get("view_projection")),
            "viewProjection",
        ),
    )


def _world(value: object) -> Vec3:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, (str, bytes))
        or len(value) != 3
    ):
        raise FieldCameraSourceError("Field camera world 长度不合法")
    try:
        return float(value[0]), float(value[1]), float(value[2])
    except (TypeError, ValueError) as exc:
        raise FieldCameraSourceError("Field camera world 不是数值") from exc


def read_field_camera_frame(pack: Pack, width: int, height: int) -> FieldCameraFrame:
    """从 pack 的 camera 输入与动画 sample 求指定画布尺寸的 play camera。"""
    meta = _meta(pack)
    environment = meta.get("environment")
    camera = meta.get("camera")
    sample = meta.get("sample")
    if (
        not isinstance(environment, Mapping)
        or not isinstance(camera, Mapping)
        or not isinstance(sample, Mapping)
    ):
        raise FieldCameraSourceError("Field camera inputs 字段不完整")
    fpcw = environment.get("fpcw")
    mxcsr = environment.get("mxcsr")
    if type(fpcw) is not int or type(mxcsr) is not int:
        raise FieldCameraSourceError("Field camera environment 不合法")
    float_environment = FloatEnv(fpcw=fpcw, mxcsr=mxcsr)
    depth_environment = SortDepthEnvironment(fpcw=fpcw, mxcsr=mxcsr)
    state = camera.get("state")
    if type(state) is not int:
        raise FieldCameraSourceError("Field camera state 不合法")
    initial_raw = camera.get("initial")
    if not isinstance(initial_raw, Mapping):
        raise FieldCameraSourceError("Field camera initial snapshot 缺失")
    initial = _snapshot(initial_raw)
    world = _world(camera.get("world"))
    sample_name = sample.get("name")
    expected_sha = sample.get("sha256")
    if not isinstance(sample_name, str) or not isinstance(expected_sha, str):
        raise FieldCameraSourceError("Field camera sample 元数据不完整")
    sample_bytes = pack.read(sample_name)
    actual_sha = hashlib.sha256(sample_bytes).hexdigest()
    if actual_sha != expected_sha:
        raise FieldCameraSourceError("Field camera sample 哈希不匹配")
    initial_bytes = json.dumps(
        initial_raw,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    initial_sha = hashlib.sha256(initial_bytes).hexdigest()
    try:
        resource: PlayCameraResource = read_camera_sample(sample_bytes, CAMERA_NODE)
        view = evaluate_play_camera(
            PlayCameraInput(
                resource=resource,
                initial=initial,
                state=state,
                world=world,
                environment=float_environment,
            ),
            width,
            height,
        )
    except PlayCameraError as exc:
        raise FieldCameraSourceError(str(exc)) from exc
    return FieldCameraFrame(
        camera_a=tuple(float(value) for value in view.view),
        camera_b=tuple(float(value) for value in view.projection),
        view_projection=tuple(float(value) for value in view.view_projection),
        eye=view.eye,
        up=view.up,
        environment=depth_environment,
        sample_sha256=actual_sha,
        initial_sha256=initial_sha,
        stage_environment=view.stage_environment,
    )


__all__ = [
    "CAMERA_NODE",
    "FIELD_CAMERA_A",
    "FIELD_CAMERA_B",
    "FIELD_CAMERA_EYE",
    "FIELD_CAMERA_FPCW",
    "FIELD_CAMERA_MXCSR",
    "FIELD_CAMERA_STATE",
    "FIELD_CAMERA_UP",
    "FIELD_CAMERA_WORLD",
    "FIELD_VIEW_PROJECTION",
    "FieldCameraFrame",
    "FieldCameraSourceError",
    "read_field_camera_frame",
]
