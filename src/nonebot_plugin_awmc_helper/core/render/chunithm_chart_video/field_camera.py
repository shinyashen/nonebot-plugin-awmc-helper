"""Field cameraA/cameraB/environment 的受校验来源。

当前 CP1 只支持引擎 pack 中的固定 play camera state 0、16:9 视口。矩阵来自对
同一 ``field/camera/sample`` 运行上游 ``evaluatePlayCamera`` 的 oracle；sample、
initial snapshot、浮点环境或 state/world 变化时拒绝使用，避免把最终
viewProjection 猜拆成 cameraA/B。
"""

from __future__ import annotations

import json
import hashlib
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping

from .pack import Pack
from .sort_depth import (
    SortDepthError,
    SortDepthCamera,
    SortDepthEnvironment,
    create_sort_depth_camera,
)

# 上游 `scene/camera.ts` 对下列精确输入在 16:9 视口下的 binary32 oracle。矩阵
# 不是 pack 的现成字段；指纹一旦变化就必须重新跑上游 evaluator，不能沿用旧值。
FIELD_CAMERA_SAMPLE_SHA256 = (
    "9374fec02fbf97d1421626b29427c515c82aa5640777abbd70323e0f1b3c7f5c"
)
FIELD_CAMERA_INITIAL_SHA256 = (
    "ee1fa0aeac19d641706c6dbceb40a2bfcd6c4252f5b41114314651072d25a037"
)
FIELD_CAMERA_FPCW = 0x037F
FIELD_CAMERA_MXCSR = 0x1F80
FIELD_CAMERA_STATE = 0
FIELD_CAMERA_WORLD = (0, 0, 0)
FIELD_CAMERA_EYE = (0.0, 57.0, 44.0)
FIELD_CAMERA_UP = (0.0, 0.9620952606201172, -0.27271363139152527)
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
    """当前 pack 不是已验证的固定 play camera。"""


@dataclass(frozen=True, slots=True)
class FieldCameraFrame:
    camera_a: tuple[float, ...]
    camera_b: tuple[float, ...]
    view_projection: tuple[float, ...]
    eye: tuple[float, float, float]
    up: tuple[float, float, float]
    environment: SortDepthEnvironment
    sample_sha256: str
    initial_sha256: str

    @property
    def row_major_view_projection(self) -> tuple[float, ...]:
        """上游 `evaluatePlayCamera` 返回的扁平行主序 viewProjection。"""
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


def read_field_camera_frame(pack: Pack, width: int, height: int) -> FieldCameraFrame:
    """读取并校验固定 play camera；不支持的视口/相机状态明确拒绝。

    pack 只保存 camera sample、初始 display-camera 快照和选中的 state/world。
    `cameraA/cameraB` 是上游 evaluator 的输出，因此本实现只接受已跑过 oracle 的
    精确输入组合，不尝试从 pack 猜测矩阵。
    """
    if width <= 0 or height <= 0 or width * 9 != height * 16:
        raise FieldCameraSourceError("固定 Field camera oracle 仅支持 16:9 视口")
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
    depth_environment = SortDepthEnvironment(fpcw=fpcw, mxcsr=mxcsr)
    if fpcw != FIELD_CAMERA_FPCW or mxcsr != FIELD_CAMERA_MXCSR:
        raise FieldCameraSourceError("Field camera oracle 的浮点环境指纹不匹配")
    try:
        create_sort_depth_camera(
            FIELD_CAMERA_A,
            FIELD_CAMERA_B,
            depth_environment,
        )
    except SortDepthError as exc:
        raise FieldCameraSourceError("Field camera environment 未经验证") from exc
    state = camera.get("state")
    world = camera.get("world")
    if state != FIELD_CAMERA_STATE or world != list(FIELD_CAMERA_WORLD):
        raise FieldCameraSourceError("只验证过 play camera state=0 / world=(0,0,0)")
    initial = camera.get("initial")
    if not isinstance(initial, Mapping):
        raise FieldCameraSourceError("Field camera initial snapshot 缺失")
    initial_bytes = json.dumps(
        initial,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    initial_sha = hashlib.sha256(initial_bytes).hexdigest()
    if initial_sha != FIELD_CAMERA_INITIAL_SHA256:
        raise FieldCameraSourceError("Field camera initial snapshot 指纹不匹配")
    sample_name = sample.get("name")
    expected_sha = sample.get("sha256")
    if not isinstance(sample_name, str) or not isinstance(expected_sha, str):
        raise FieldCameraSourceError("Field camera sample 元数据不完整")
    sample_bytes = pack.read(sample_name)
    actual_sha = hashlib.sha256(sample_bytes).hexdigest()
    if (
        expected_sha != FIELD_CAMERA_SAMPLE_SHA256
        or actual_sha != FIELD_CAMERA_SAMPLE_SHA256
    ):
        raise FieldCameraSourceError("Field camera sample 哈希不匹配")
    return FieldCameraFrame(
        camera_a=FIELD_CAMERA_A,
        camera_b=FIELD_CAMERA_B,
        view_projection=FIELD_VIEW_PROJECTION,
        eye=FIELD_CAMERA_EYE,
        up=FIELD_CAMERA_UP,
        environment=depth_environment,
        sample_sha256=actual_sha,
        initial_sha256=initial_sha,
    )


__all__ = [
    "FIELD_CAMERA_A",
    "FIELD_CAMERA_B",
    "FIELD_CAMERA_EYE",
    "FIELD_CAMERA_FPCW",
    "FIELD_CAMERA_INITIAL_SHA256",
    "FIELD_CAMERA_MXCSR",
    "FIELD_CAMERA_SAMPLE_SHA256",
    "FIELD_CAMERA_STATE",
    "FIELD_CAMERA_UP",
    "FIELD_VIEW_PROJECTION",
    "FieldCameraFrame",
    "FieldCameraSourceError",
    "read_field_camera_frame",
]
