# ruff: noqa: E501
"""Stage render 层不依赖 shader/GPU 执行的小型合同。

包含落雪 ``stageViewport.ts``、``stageRimMask.ts`` 的权重与像素规则、
``stageShadowFrame.ts``/``stageReflectionFrame.ts`` 的分组选择，以及
``stageParticles.ts::particleCameraError``。
"""

from __future__ import annotations

import math
from typing import Any
from collections.abc import Mapping, Callable, Sequence

from .stage_motion_math import f32
from .stage_nodes_light import light_reaches_group

RIM_DEPTH_EDGE_SHADER = """
uniform vec2 systemParam;
uniform bool monochrome;
float depthAt(vec2 p){return sampleImage(texture1,p).r;}
void main(){
  vec2 p=pixelUv();
  vec2 d=textureSize0.zw;
  vec4 axial=vec4(depthAt(p+vec2(d.x,0.0)),depthAt(p-vec2(d.x,0.0)),depthAt(p+vec2(0.0,d.y)),depthAt(p-vec2(0.0,d.y)));
  vec4 diagonal=vec4(depthAt(p+vec2(d.x,-d.y)),depthAt(p+vec2(-d.x,d.y)),depthAt(p+d),depthAt(p-d));
  vec4 nearest=min(axial,diagonal);
  float neighbor=min(nearest.x,max(nearest.y,max(nearest.z,nearest.w)));
  float currentDistance=systemParam.y/(depthAt(p)+systemParam.x);
  float neighborDistance=systemParam.y/(neighbor+systemParam.x);
  outputColor=vec4(min(max((currentDistance-neighborDistance)/16.0-shaderParam0.x,0.0),1.0));
  if(!monochrome)outputColor*=sampleImage(texture0,p);
}"""

RIM_MASK_GAUSS_SHADER = """
uniform vec2 direction;
uniform float weights[6];
void main(){
  vec2 p=pixelUv();
  vec2 offset=textureSize0.zw*direction;
  vec4 color=vec4(0.0);
  for(int i=5;i>=1;i--)color+=sampleImage(texture0,p+offset*float(i))*weights[i];
  color+=sampleImage(texture0,p)*weights[0];
  for(int i=1;i<=5;i++)color+=sampleImage(texture0,p-offset*float(i))*weights[i];
  outputColor=color;
}"""


def _field(value: object, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def rim_mask_weights() -> tuple[float, float, float, float, float, float]:
    """默认 FilterGauss 六权重及原生有限核亮度修正。"""
    variance = f32(f32(3.0 * 3.0) * f32(6.2831855))
    root = f32(math.sqrt(variance))
    weights = [0.0] * 6
    total = 0.0
    denominator = f32(f32(3.0 * -2.0) * 3.0)
    for index in range(6):
        exponent = f32(f32(index * index) * f32(1.0 / denominator))
        weights[index] = f32(f32(math.exp(exponent)) * f32(1.0 / root))
        total = f32(f32(weights[index] + weights[index]) + total)
    correction = f32(f32(1.0 - f32(total - weights[0])) * f32(1.0 / 12.0))
    for index in range(6):
        weights[index] = f32(weights[index] + correction)
    weights[0] = f32(weights[0] + correction)
    return (
        weights[0],
        weights[1],
        weights[2],
        weights[3],
        weights[4],
        weights[5],
    )


def rim_depth_edge_value(
    depth: float,
    axial: Sequence[float],
    diagonal: Sequence[float],
    system_param: Sequence[float],
    min_diff: float,
) -> float:
    """对应 ``RIM_DEPTH_EDGE_SHADER`` 的非对称 neighbours 像素规则。

    ``axial`` 顺序为 ``(+x, -x, +y, -y)``，``diagonal`` 顺序为
    ``(+x-y, -x+y, +x+y, -x-y)``。
    """
    if len(axial) != 4 or len(diagonal) != 4 or len(system_param) != 2:
        raise ValueError("Stage rim depth edge 输入维度不合法")
    nearest = [min(axial[index], diagonal[index]) for index in range(4)]
    neighbor = min(nearest[0], max(nearest[1], nearest[2], nearest[3]))
    current_distance = system_param[1] / (depth + system_param[0])
    neighbor_distance = system_param[1] / (neighbor + system_param[0])
    return min(
        1.0,
        max(0.0, (current_distance - neighbor_distance) / 16.0 - min_diff),
    )


def stage_viewport_region(
    rectangle: Any | None,
    display: Sequence[int] | None,
    width: int,
    height: int,
) -> tuple[int, int, int, int]:
    """将 top-left display 相机视口换算到实际 render target 像素区。"""
    if rectangle is None:
        return (0, 0, int(width), int(height))
    if display is None or len(display) != 2:
        raise ValueError("Stage camera: screen viewport requires display dimensions")
    left = float(_field(rectangle, "left"))
    right = float(_field(rectangle, "right"))
    top = float(_field(rectangle, "top"))
    bottom = float(_field(rectangle, "bottom"))
    region_width = right - left
    region_height = bottom - top
    if region_width < 0.0 or region_height < 0.0:
        raise ValueError("Stage camera: inverted screen viewport")
    display_width, display_height = int(display[0]), int(display[1])
    if display_width <= 0 or display_height <= 0:
        raise ValueError("Stage camera: invalid display dimensions")
    return (
        math.trunc(left * width / display_width),
        math.trunc((display_height - bottom) * height / display_height),
        math.trunc(region_width * width / display_width),
        math.trunc(region_height * height / display_height),
    )


def with_stage_viewport(
    gl: Any,
    rectangle: Any | None,
    display: Sequence[int] | None,
    draw: Callable[[], Any],
) -> Any:
    """执行一个 camera scope，并在成功或异常时恢复外层 GL viewport。"""
    if rectangle is None:
        return draw()
    previous = tuple(int(value) for value in gl.get_parameter(gl.VIEWPORT))
    if len(previous) != 4:
        raise ValueError("Stage viewport: GL VIEWPORT 参数长度不合法")
    x, y, width, height = stage_viewport_region(
        rectangle,
        display,
        previous[2],
        previous[3],
    )
    gl.viewport(previous[0] + x, previous[1] + y, width, height)
    try:
        return draw()
    finally:
        gl.viewport(*previous)


def particle_camera_error(camera: Any) -> str | None:
    """粒子相机三个 row-vector 矩阵必须全部有限。"""
    for name in ("view", "projection", "view_projection", "viewProjection"):
        if name == "viewProjection" and _field(camera, name) is None:
            continue
        matrix = _field(camera, name)
        if matrix is None or len(matrix) < 16:
            return "camera matrices are not finite"
        for index in range(16):
            try:
                if not math.isfinite(float(matrix[index])):
                    return "camera matrices are not finite"
            except (TypeError, ValueError):
                return "camera matrices are not finite"
    return None


def stage_group_shadow(
    shadows: Sequence[Any] | None,
    group: int,
) -> Any | None:
    """首个接收当前 light group 的 shadow frame。"""
    if shadows is None:
        return None
    for shadow in shadows:
        light = _field(shadow, "light")
        mask = _field(light, "mask")
        if type(mask) is int and light_reaches_group(mask, group):
            return shadow
    return None


def stage_group_reflection(
    reflections: Sequence[Any] | None,
    group: int,
) -> Any | None:
    """按注册逆序返回最后写入当前 light group 的 reflection。"""
    if reflections is None:
        return None
    for reflection in reversed(reflections):
        light = _field(reflection, "light")
        mask = _field(light, "mask")
        if type(mask) is int and light_reaches_group(mask, group):
            return reflection
    return None


__all__ = [
    "RIM_DEPTH_EDGE_SHADER",
    "RIM_MASK_GAUSS_SHADER",
    "particle_camera_error",
    "rim_depth_edge_value",
    "rim_mask_weights",
    "stage_group_reflection",
    "stage_group_shadow",
    "stage_viewport_region",
    "with_stage_viewport",
]
