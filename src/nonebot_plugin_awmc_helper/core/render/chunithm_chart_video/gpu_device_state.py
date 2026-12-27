"""固定功能 GL 状态的编译与增量提交。

逐项移植落雪 ``gpu/deviceState.ts``。状态输入保持上游 256 槽 packed command
合同；目标对象采用 WebGL 风格的结构化协议，便于用无 GL 单元测试和 ModernGL
适配器验证。
"""

from __future__ import annotations

import math
import struct
from typing import Any, Protocol, TypeAlias
from dataclasses import dataclass
from collections.abc import Mapping, Iterable

PackedStateCommand: TypeAlias = tuple[int, int]

STATE_COUNT = 256
DEPTH_TEST = 7
FILL = 8
DEPTH_WRITE = 14
ALPHA_TEST = 15
SRC_BLEND = 19
DST_BLEND = 20
CULL = 22
DEPTH_FUNC = 23
ALPHA_REF = 24
ALPHA_FUNC = 25
BLEND = 27
STENCIL = 52
COLOR_MASK = 168
SCISSOR = 174
BLEND_OP = 171
SLOPE_BIAS = 175
MULTISAMPLE = 181
BLEND_COLOR = 193
DEPTH_BIAS = 195
SEPARATE_ALPHA = 206
SRC_BLEND_ALPHA = 207
DST_BLEND_ALPHA = 208
BLEND_OP_ALPHA = 209
SOLID = 3
SIGN_BIT = 0x80000000

DEVICE_UNIFORMS: tuple[str, ...] = (
    "uDepthBias",
    "uAlphaTestEnabled",
    "uAlphaFunc",
    "uAlphaRef",
)

_REQUIRED: tuple[int, ...] = (
    DEPTH_TEST,
    FILL,
    DEPTH_WRITE,
    ALPHA_TEST,
    SRC_BLEND,
    DST_BLEND,
    CULL,
    DEPTH_FUNC,
    ALPHA_REF,
    ALPHA_FUNC,
    BLEND,
    STENCIL,
    COLOR_MASK,
    SCISSOR,
    BLEND_OP,
    SLOPE_BIAS,
    BLEND_COLOR,
    DEPTH_BIAS,
    SEPARATE_ALPHA,
    SRC_BLEND_ALPHA,
    DST_BLEND_ALPHA,
    BLEND_OP_ALPHA,
)
_STENCIL_PARAMETERS = (53, 54, 55, 56, 57, 58, 59)
_KNOWN = frozenset((*_REQUIRED, *_STENCIL_PARAMETERS, MULTISAMPLE))
_TRACKED = (
    DEPTH_TEST,
    DEPTH_WRITE,
    DEPTH_FUNC,
    BLEND,
    SRC_BLEND,
    DST_BLEND,
    SEPARATE_ALPHA,
    SRC_BLEND_ALPHA,
    DST_BLEND_ALPHA,
    BLEND_OP,
    BLEND_OP_ALPHA,
    BLEND_COLOR,
    CULL,
    COLOR_MASK,
)


class DeviceStateError(ValueError):
    """状态命令或 shader device uniform 不满足上游合同。"""


@dataclass(frozen=True, slots=True)
class DeviceStateSet:
    """索引值为 256 个 fixed-function/value 槽的不可变状态集合。"""

    values: tuple[int | float, ...]


class DeviceStateTarget(Protocol):
    """上游 ``DeviceStateTarget`` 的 Python 结构协议。"""

    DEPTH_TEST: int
    BLEND: int
    CULL_FACE: int
    CCW: int
    BACK: int
    FRONT: int
    NEVER: int
    LESS: int
    EQUAL: int
    LEQUAL: int
    GREATER: int
    NOTEQUAL: int
    GEQUAL: int
    ALWAYS: int
    ZERO: int
    ONE: int
    SRC_COLOR: int
    ONE_MINUS_SRC_COLOR: int
    SRC_ALPHA: int
    ONE_MINUS_SRC_ALPHA: int
    DST_ALPHA: int
    ONE_MINUS_DST_ALPHA: int
    DST_COLOR: int
    ONE_MINUS_DST_COLOR: int
    SRC_ALPHA_SATURATE: int
    FUNC_ADD: int
    FUNC_SUBTRACT: int
    FUNC_REVERSE_SUBTRACT: int
    MIN: int
    MAX: int

    def enable(self, capability: int) -> None: ...

    def disable(self, capability: int) -> None: ...

    def depth_mask(self, flag: bool) -> None: ...

    def depth_func(self, function: int) -> None: ...

    def blend_func_separate(
        self,
        source_rgb: int,
        destination_rgb: int,
        source_alpha: int,
        destination_alpha: int,
    ) -> None: ...

    def blend_equation_separate(self, mode_rgb: int, mode_alpha: int) -> None: ...

    def blend_color(
        self,
        red: float,
        green: float,
        blue: float,
        alpha: float,
    ) -> None: ...

    def front_face(self, mode: int) -> None: ...

    def cull_face(self, mode: int) -> None: ...

    def color_mask(
        self,
        red: bool,
        green: bool,
        blue: bool,
        alpha: bool,
    ) -> None: ...

    def uniform1f(self, location: Any, value: float) -> None: ...

    def uniform1i(self, location: Any, value: int) -> None: ...


_interned: dict[tuple[int | str, ...], DeviceStateSet] = {}
_mirrored: dict[DeviceStateSet, DeviceStateSet] = {}


def compile_device_state(
    commands: Iterable[PackedStateCommand],
    label: str,
) -> DeviceStateSet:
    """检查 packed command 并返回 intern 后的状态集合。"""
    values: list[int | float] = [math.nan] * STATE_COUNT
    for command in commands:
        if not isinstance(command, (tuple, list)) or len(command) != 2:
            raise DeviceStateError(f"{label}: render state command 必须是二元组")
        state, value = command
        if type(state) is not int or state not in _KNOWN:
            raise DeviceStateError(f"{label}: render state {state} is not supported")
        if type(value) is not int or value < 0 or value > 0xFFFFFFFF:
            raise DeviceStateError(
                f"{label}: render state {state} has invalid value {value}"
            )
        values[state] = value
    for state in _REQUIRED:
        if isinstance(values[state], float) and math.isnan(values[state]):
            raise DeviceStateError(f"{label}: render state {state} is missing")
    for state in (DEPTH_TEST, DEPTH_WRITE, ALPHA_TEST, BLEND, SEPARATE_ALPHA):
        if values[state] not in (0, 1):
            raise DeviceStateError(f"{label}: render state {state} must be 0 or 1")
    if values[FILL] != SOLID:
        raise DeviceStateError(f"{label}: only solid fill is supported")
    if values[STENCIL] != 0:
        raise DeviceStateError(f"{label}: stencil is not supported")
    if values[SCISSOR] != 0:
        raise DeviceStateError(f"{label}: scissor is not supported")
    if values[SLOPE_BIAS] % SIGN_BIT != 0:  # type: ignore[operator]
        raise DeviceStateError(f"{label}: slope depth bias is not supported")
    if not math.isnan(values[MULTISAMPLE]) and values[MULTISAMPLE] != 0:  # type: ignore[arg-type]
        raise DeviceStateError(f"{label}: multisample coverage is not supported")
    for state in (DEPTH_FUNC, ALPHA_FUNC):
        if not 1 <= values[state] <= 8:  # type: ignore[operator]
            raise DeviceStateError(f"{label}: comparison function out of range")
    for state in (SRC_BLEND, DST_BLEND, SRC_BLEND_ALPHA, DST_BLEND_ALPHA):
        if not 1 <= values[state] <= 11:  # type: ignore[operator]
            raise DeviceStateError(f"{label}: blend factor out of range")
    for state in (BLEND_OP, BLEND_OP_ALPHA):
        if not 1 <= values[state] <= 5:  # type: ignore[operator]
            raise DeviceStateError(f"{label}: blend operation out of range")
    if not 1 <= values[CULL] <= 3:  # type: ignore[operator]
        raise DeviceStateError(f"{label}: cull mode out of range")
    if not 0 <= values[COLOR_MASK] <= 15:  # type: ignore[operator]
        raise DeviceStateError(f"{label}: colour mask out of range")
    if not 0 <= values[ALPHA_REF] <= 255:  # type: ignore[operator]
        raise DeviceStateError(f"{label}: alpha reference out of range")
    key = tuple(
        "NaN" if isinstance(value, float) and math.isnan(value) else int(value)
        for value in values
    )
    shared = _interned.get(key)
    if shared is None:
        shared = DeviceStateSet(tuple(values))
        _interned[key] = shared
    return shared


def mirror_device_state(base: DeviceStateSet) -> DeviceStateSet:
    """镜像场景把启用的 cull mode 改为 FRONT；禁用的 cull 保持不变。"""
    known = _mirrored.get(base)
    if known is not None:
        return known
    values = list(base.values)
    if values[CULL] != 1:
        values[CULL] = 3
    result = DeviceStateSet(tuple(values))
    _mirrored[base] = result
    return result


def _depth_bias_float(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def assert_device_uniforms(
    state: DeviceStateSet,
    locations: Mapping[str, Any | None],
    label: str,
) -> None:
    """确保 shader 未优化掉非默认 depth-bias / alpha-test 所需 uniform。"""
    values = state.values

    def present(name: str) -> bool:
        return locations.get(name) is not None

    bias = _depth_bias_float(int(values[DEPTH_BIAS]))
    if not math.isfinite(bias):
        raise DeviceStateError(f"{label}: depth bias is not finite")
    if bias != 0 and not present("uDepthBias"):
        raise DeviceStateError(f"{label}: the shader has no depth bias uniform")
    if values[ALPHA_TEST] != 0 and not (
        present("uAlphaTestEnabled") and present("uAlphaFunc") and present("uAlphaRef")
    ):
        raise DeviceStateError(f"{label}: the shader has no alpha test uniforms")


@dataclass(frozen=True, slots=True)
class DeviceState:
    """增量提交器；对外暴露 ``apply/invalidate``。"""

    _target: DeviceStateTarget
    _owner: object
    _current: list[int | float]
    _uniform_cache: dict[int, list[int | float]]
    _last_set: list[DeviceStateSet | None]
    _last_program: list[Any]

    def invalidate(self) -> None:
        self._current[:] = [math.nan] * STATE_COUNT
        self._uniform_cache.clear()
        self._last_set[0] = None
        self._last_program[0] = None
        owners = _device_owners
        if owners.get(id(self._target)) is self._owner:
            owners.pop(id(self._target), None)

    def apply(
        self,
        state: DeviceStateSet,
        program: Any,
        locations: Mapping[str, Any | None],
    ) -> None:
        gl = self._target
        owner_key = id(gl)
        if _device_owners.get(owner_key) is not self._owner:
            _device_owners[owner_key] = self._owner
            self._current[:] = [math.nan] * STATE_COUNT
            self._last_set[0] = None
        if self._last_set[0] is state and self._last_program[0] is program:
            return
        self._last_set[0] = state
        self._last_program[0] = program
        values = state.values
        current = self._current

        def toggle(capability: int, enabled: float) -> None:
            if enabled != 0:
                gl.enable(capability)
            else:
                gl.disable(capability)

        if values[DEPTH_TEST] != current[DEPTH_TEST]:
            toggle(gl.DEPTH_TEST, values[DEPTH_TEST])
        if values[DEPTH_WRITE] != current[DEPTH_WRITE]:
            gl.depth_mask(values[DEPTH_WRITE] != 0)
        if values[DEPTH_FUNC] != current[DEPTH_FUNC]:
            comparisons = [
                gl.NEVER,
                gl.LESS,
                gl.EQUAL,
                gl.LEQUAL,
                gl.GREATER,
                gl.NOTEQUAL,
                gl.GEQUAL,
                gl.ALWAYS,
            ]
            gl.depth_func(comparisons[int(values[DEPTH_FUNC]) - 1])
        if values[BLEND] != current[BLEND]:
            toggle(gl.BLEND, values[BLEND])
        if any(
            values[index] != current[index]
            for index in (
                SRC_BLEND,
                DST_BLEND,
                SEPARATE_ALPHA,
                SRC_BLEND_ALPHA,
                DST_BLEND_ALPHA,
            )
        ):
            factors = [
                gl.ZERO,
                gl.ONE,
                gl.SRC_COLOR,
                gl.ONE_MINUS_SRC_COLOR,
                gl.SRC_ALPHA,
                gl.ONE_MINUS_SRC_ALPHA,
                gl.DST_ALPHA,
                gl.ONE_MINUS_DST_ALPHA,
                gl.DST_COLOR,
                gl.ONE_MINUS_DST_COLOR,
                gl.SRC_ALPHA_SATURATE,
            ]
            separate = values[SEPARATE_ALPHA] != 0
            gl.blend_func_separate(
                factors[int(values[SRC_BLEND]) - 1],
                factors[int(values[DST_BLEND]) - 1],
                factors[int(values[SRC_BLEND_ALPHA if separate else SRC_BLEND]) - 1],
                factors[int(values[DST_BLEND_ALPHA if separate else DST_BLEND]) - 1],
            )
        if (
            values[BLEND_OP] != current[BLEND_OP]
            or values[SEPARATE_ALPHA] != current[SEPARATE_ALPHA]
            or values[BLEND_OP_ALPHA] != current[BLEND_OP_ALPHA]
        ):
            equations = [
                gl.FUNC_ADD,
                gl.FUNC_SUBTRACT,
                gl.FUNC_REVERSE_SUBTRACT,
                gl.MIN,
                gl.MAX,
            ]
            separate = values[SEPARATE_ALPHA] != 0
            gl.blend_equation_separate(
                equations[int(values[BLEND_OP]) - 1],
                equations[int(values[BLEND_OP_ALPHA if separate else BLEND_OP]) - 1],
            )
        if values[BLEND_COLOR] != current[BLEND_COLOR]:
            colour = int(values[BLEND_COLOR])
            gl.blend_color(
                ((colour >> 16) & 255) / 255,
                ((colour >> 8) & 255) / 255,
                (colour & 255) / 255,
                ((colour >> 24) & 255) / 255,
            )
        if values[CULL] != current[CULL]:
            cull = int(values[CULL])
            toggle(gl.CULL_FACE, 0 if cull == 1 else 1)
            gl.front_face(gl.CCW)
            if cull != 1:
                gl.cull_face(gl.BACK if cull == 2 else gl.FRONT)
        if values[COLOR_MASK] != current[COLOR_MASK]:
            mask = int(values[COLOR_MASK])
            gl.color_mask(
                (mask & 1) != 0,
                (mask & 2) != 0,
                (mask & 4) != 0,
                (mask & 8) != 0,
            )
        for index in _TRACKED:
            current[index] = values[index]

        cache = self._uniform_cache.get(id(program))
        if cache is None:
            cache = [math.nan, math.nan, math.nan, math.nan]
            self._uniform_cache[id(program)] = cache
        if cache[0] != values[DEPTH_BIAS]:
            gl.uniform1f(
                locations.get("uDepthBias"),
                _depth_bias_float(int(values[DEPTH_BIAS])),
            )
            cache[0] = values[DEPTH_BIAS]
        if cache[1] != values[ALPHA_TEST]:
            gl.uniform1i(
                locations.get("uAlphaTestEnabled"),
                int(values[ALPHA_TEST]),
            )
            cache[1] = values[ALPHA_TEST]
        if cache[2] != values[ALPHA_FUNC]:
            gl.uniform1i(locations.get("uAlphaFunc"), int(values[ALPHA_FUNC]))
            cache[2] = values[ALPHA_FUNC]
        if cache[3] != values[ALPHA_REF]:
            gl.uniform1f(
                locations.get("uAlphaRef"),
                int(values[ALPHA_REF]) / 255,
            )
            cache[3] = values[ALPHA_REF]


_device_owners: dict[int, object] = {}


def create_device_state(target: DeviceStateTarget) -> DeviceState:
    """创建同一目标上感知其他 tracker 覆盖的增量状态提交器。"""
    return DeviceState(
        _target=target,
        _owner=object(),
        _current=[math.nan] * STATE_COUNT,
        _uniform_cache={},
        _last_set=[None],
        _last_program=[None],
    )


__all__ = [
    "DEVICE_UNIFORMS",
    "DeviceState",
    "DeviceStateError",
    "DeviceStateSet",
    "DeviceStateTarget",
    "PackedStateCommand",
    "assert_device_uniforms",
    "compile_device_state",
    "create_device_state",
    "mirror_device_state",
]
