"""AFB effect 节点的确定动画、材质和 particle 状态。

对应上游 ``effects/eval/animation.ts``、``eval/particle.ts`` 与 ``eval/random.ts``。
CP1 只实现 2862/当前 release 实际出现的 motion type：
``100/106/202/300/401/402/403/700/751/1003``。若资源以后引入其它 motion，
解码阶段会抛 ``UnsupportedEffectProgram``。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .effects_math import (
    DEGREES_TO_ANGLE_CODE,
    f32,
    rotate_codes,
    multiply_affine,
    sin_cos_angle_code,
)
from .effects_math import (
    scale as _math_scale,
)
from .effects_math import (
    identity as _math_identity,
)
from .effects_math import (
    billboard as _matrix_billboard,
)
from .effects_math import (
    translate as _math_translate,
)
from .effects_math import (
    camera_facing as _matrix_camera_facing,
)
from .effects_math import (
    rotate_degrees as _math_rotate_degrees,
)
from .effects_decoder import EffectResource
from .effects_program import (
    Curve,
    GoalRecord,
    MaterialKey,
    MatrixRecord,
    MotionProgram,
    PatternProgram,
    AnimationProgram,
    PrimitiveProgram,
    UnsupportedEffectProgram,
)

EPSILON = f32(1e-7)
RANDOM_SCALE = f32(4.6566129e-10)


@dataclass(slots=True)
class EffectStreams:
    low: int = 1
    high: int = 0
    crt: int = 1


@dataclass(slots=True)
class MotionState:
    elapsed: float = 0.0
    index: int = 0
    previous: int = 0
    finished: bool = False
    goal_times: list[float] | None = None
    goal_states: list[int] | None = None
    goal_value: list[float] | None = None
    phase_time: float = 0.0
    pattern_index: int = 0
    pattern_elapsed: float = 0.0
    matrix_values: list[float] | None = None
    matrix_integrated: list[float] | None = None
    waves: list[float] | None = None
    instance_selected: int = -1
    instance_matrix: list[float] | None = None
    selection: int = 0
    key_elapsed: float = 0.0
    key_duration: float = 0.0
    key_phase: float = 0.0
    key_period: float = 0.0
    key_index: int = 0
    key_previous_index: int = 0xFFFFFFFF
    key_cached: int = 0xFFFFFFFF
    key_previous: int = 0xFFFFFFFF
    key_finished: bool = False


@dataclass(slots=True)
class AnimationState:
    color: int
    motions: list[MotionState]
    texture_offsets: list[float] | None = None
    texture_uvs: list[float] | None = None
    has_birth: bool = False
    center: tuple[float, float, float] = (0.0, 0.0, 0.0)
    angle_code: int = 0
    has_angle: bool = False
    random_before_low: int = 0
    random_before_high: int = 0
    positions: tuple[float, ...] | None = None


@dataclass(frozen=True, slots=True)
class EffectCamera:
    """effect billboard 所需相机位置与 up；由主渲染器按最终相机传入。"""

    position: tuple[float, float, float] = (0.0, 0.0, 1000.0)
    up: tuple[float, float, float] = (0.0, 1.0, 0.0)


def advance_effect_random(streams: EffectStreams) -> None:
    low = (streams.low ^ ((-1400276635 << (streams.low & 3)) & 0xFFFFFFFF)) & 0xFFFFFFFF
    high = streams.high & 0xFFFFFFFF
    a_low = (low ^ ((low << 1) & 0xFFFFFFFF)) & 0xFFFFFFFF
    a_high = (high ^ (((high << 1) & 0xFFFFFFFF) | (low >> 31))) & 0xFFFFFFFF
    b_low = (low ^ ((low >> 1) | ((high << 31) & 0xFFFFFFFF))) & 0xFFFFFFFF
    b_high = (high ^ (high >> 1)) & 0xFFFFFFFF
    streams.low = (
        low
        ^ ((a_low << 2) & 0xFFFFFFFF)
        ^ ((b_low >> 2) | ((b_high << 30) & 0xFFFFFFFF))
    ) & 0xFFFFFFFF
    streams.high = (
        high ^ (((a_high << 2) & 0xFFFFFFFF) | (a_low >> 30)) ^ (b_high >> 2)
    ) & 0xFFFFFFFF


def next31(streams: EffectStreams) -> int:
    advance_effect_random(streams)
    return streams.low & 0x7FFFFFFF


def random_scalar(streams: EffectStreams, start: float, span: float) -> float:
    return f32(f32(f32(next31(streams) * span) * RANDOM_SCALE) + start)


def next_particle_random(state: int) -> int:
    return ((((state * 0x343FD) + 0x269EC3) & 0xFFFFFFFF) >> 16) & 0x7FFF


def next_particle_state(state: int) -> int:
    return ((state * 0x343FD) + 0x269EC3) & 0xFFFFFFFF


def packed_channels(previous: int, target: int, fraction: float) -> int:
    result = 0
    for shift in range(0, 32, 8):
        channel = f32(
            f32(f32(1 - fraction) * ((previous >> shift) & 255))
            + f32(((target >> shift) & 255) * fraction)
        )
        result |= (int(channel) & 255) << shift
    return result & 0xFFFFFFFF


def _material_target(
    state: MotionState,
    key: MaterialKey,
    delta: float,
    streams: EffectStreams | None,
) -> None:
    if key.mode == 0:
        state.key_cached = key.color
    elif key.mode == 3 and state.index != state.key_previous_index:
        if streams is None:
            raise UnsupportedEffectProgram("material random stream 缺失")
        color = 0
        for shift in (16, 8, 0, 24):
            first = (key.color >> shift) & 255
            last = (key.second_color >> shift) & 255
            channel = first
            if first != last:
                channel = min(first, last) + next31(streams) % (abs(first - last) + 1)
            color |= channel << shift
        state.key_cached = color & 0xFFFFFFFF
        state.key_previous_index = state.index
    elif key.mode == 5:
        degrees = (
            f32(f32(state.key_phase / state.key_period) * 360)
            if abs(state.key_period) > EPSILON
            else 0.0
        )
        if degrees > 360:
            degrees = f32(degrees - f32(math.trunc(math.trunc(degrees) / 360) * 360))
        sine, _cosine = sin_cos_angle_code(int(f32(degrees * DEGREES_TO_ANGLE_CODE)))
        color = 0
        for shift in (0, 8, 16, 24):
            first = (key.second_color >> shift) & 255
            last = (key.color >> shift) & 255
            color |= (
                int(
                    f32(
                        f32(f32(f32(last - first) * 0.5) * sine)
                        + f32(f32(first + last) * 0.5)
                    )
                )
                & 255
            ) << shift
        state.key_cached = color & 0xFFFFFFFF
        state.key_phase = f32(state.key_phase + delta)
        if abs(state.key_period) > EPSILON:
            state.key_phase = f32(state.key_phase % state.key_period)


def _create_material_keys(
    keys: tuple[MaterialKey, ...],
    delta: float,
    streams: EffectStreams | None,
) -> None:
    # 初始化信息直接写回 MotionState 的 key_* 字段。
    if not keys:
        raise UnsupportedEffectProgram("空 material keys")
    state = MotionState()
    state.key_index = 0
    state.key_previous_index = 0xFFFFFFFF
    state.key_cached = 0xFFFFFFFF
    state.key_previous = 0xFFFFFFFF
    if keys[0].mode == 3:
        _material_target(state, keys[0], delta, streams)
    _material_target(
        state, keys[-1 if keys[0].duration >= EPSILON else 0], delta, streams
    )
    state.key_previous = state.key_cached
    state.key_duration = keys[0].duration
    state.key_period = keys[0].period
    # Return via attributes expected by caller.
    return None


def create_animation(
    program: AnimationProgram,
    streams: EffectStreams | None,
    delta: float,
) -> AnimationState:
    motions: list[MotionState] = []
    for motion in program.motions:
        state = MotionState()
        data = motion.data
        if motion.type == 300:
            keys = tuple(data.get("keys", ()))
            state.previous = (
                keys[-1 if keys[0].duration >= EPSILON else 0].color if keys else 0
            )
            if bool(data.get("has_oscillation")):
                state.phase_time = delta
            keyed = data.get("keyed", False)
            if keyed:
                if not keys:
                    raise UnsupportedEffectProgram("material keys 缺失")
                if streams is None:
                    raise UnsupportedEffectProgram("material random stream 缺失")
                state.key_index = 0
                state.key_previous_index = 0xFFFFFFFF
                state.key_cached = 0xFFFFFFFF
                state.key_previous = 0xFFFFFFFF
                _material_target(state, keys[0], delta, streams)
                _material_target(
                    state,
                    keys[-1 if keys[0].duration >= EPSILON else 0],
                    delta,
                    streams,
                )
                state.key_previous = state.key_cached
                state.key_duration = keys[0].duration
                state.key_period = keys[0].period
        elif motion.type == 700:
            if streams is None:
                raise UnsupportedEffectProgram("texture selection random stream 缺失")
            requested = int(data["requested"])
            state.selection = (
                requested if requested >= 0 else next31(streams) % int(data["count"])
            )
        elif motion.type == 401:
            if streams is None:
                raise UnsupportedEffectProgram("texture pattern random stream 缺失")
            pattern: PatternProgram = data["pattern"]
            index = pattern.initial
            if index < 0:
                index = (
                    pattern.first
                    if pattern.first == pattern.last
                    else pattern.first
                    + next31(streams) % (pattern.last - pattern.first + 1)
                )
            state.pattern_index = min(index, pattern.last)
            state.pattern_elapsed = 0
        elif motion.type == 100:
            records: tuple[MatrixRecord, ...] = data["records"]
            state.matrix_values = [0.0] * (len(records) * 3)
            if data["has_integrated"]:
                state.matrix_integrated = [0.0] * (len(records) * 3)
            for index, record in enumerate(records):
                random_record = record.mode in {4, 5} or (
                    record.mode == 7 and data["has_random"]
                )
                if not random_record:
                    state.matrix_values[index * 3 : index * 3 + 3] = record.value
                    continue
                if streams is None or record.value_mode not in {2, 3}:
                    raise UnsupportedEffectProgram("matrix constructor random")
                if record.mode == 7:
                    if state.waves is None:
                        state.waves = [0.0] * (len(records) * 8)
                    low = [
                        random_scalar(streams, record.value[i], record.random_range[i])
                        for i in range(3)
                    ]
                    high = [
                        random_scalar(
                            streams,
                            record.wave_high_min[i],
                            f32(record.wave_high_max[i] - record.wave_high_min[i]),
                        )
                        for i in range(3)
                    ]
                    period = random_scalar(
                        streams,
                        record.period[0],
                        f32(record.period[1] - record.period[0]),
                    )
                    phase = random_scalar(
                        streams, record.phase[0], f32(record.phase[1] - record.phase[0])
                    )
                    if not period > 0:
                        raise UnsupportedEffectProgram("wave period 非正")
                    state.matrix_values[index * 3 : index * 3 + 3] = low
                    state.waves[index * 8 : index * 8 + 3] = low
                    state.waves[index * 8 + 3 : index * 8 + 6] = high
                    state.waves[index * 8 + 6] = f32(360 / period)
                    state.waves[index * 8 + 7] = phase
                elif record.uniform_axes:
                    value = random_scalar(
                        streams, record.value[0], record.random_range[0]
                    )
                    state.matrix_values[index * 3 : index * 3 + 3] = [
                        value,
                        value,
                        value,
                    ]
                else:
                    for axis in range(3):
                        state.matrix_values[index * 3 + axis] = random_scalar(
                            streams,
                            record.value[axis],
                            record.random_range[axis],
                        )
        elif motion.type == 106:
            goals: tuple[GoalRecord, ...] = data["goals"]
            state.goal_times = [0.0] * len(goals)
            state.goal_states = [0] * len(goals)
            state.goal_value = [1.0 if goals[0].kind == 2 else 0.0] * 3
        motions.append(state)
    state = AnimationState(color=program.color_initial, motions=motions)
    if program.node.type == 100:
        if program.primitive is None:
            raise UnsupportedEffectProgram("primitive program 缺失")
        if streams is None:
            raise UnsupportedEffectProgram("primitive random stream 缺失")
        state.has_birth = True
        state.random_before_low = streams.low
        state.random_before_high = streams.high
        state.center = _primitive_center(
            streams,
            program.primitive.minimum_radius,
            program.primitive.maximum_radius,
        )
        if program.primitive.angle_maximum != program.primitive.angle_minimum:
            state.has_angle = True
            state.angle_code = (
                next31(streams)
                % (
                    program.primitive.angle_maximum
                    - program.primitive.angle_minimum
                    + 1
                )
            ) + program.primitive.angle_minimum
        state.positions = _primitive_positions(program.primitive, state)
    return state


def _primitive_center(
    streams: EffectStreams,
    minimum: float,
    maximum: float,
) -> tuple[float, float, float]:
    radius = f32(
        f32(f32(next31(streams) * f32(maximum - minimum)) * RANDOM_SCALE) + minimum
    )
    values = [f32(f32(f32(next31(streams) * 2) * RANDOM_SCALE) - 1) for _ in range(3)]
    squared = f32(
        f32(f32(values[0] * values[0]) + f32(values[1] * values[1]))
        + f32(values[2] * values[2])
    )
    if abs(squared) >= EPSILON and abs(f32(squared - 1)) >= EPSILON:
        inverse = f32(1 / f32(math.sqrt(squared)))
        values = [f32(value * inverse) for value in values]
    return tuple(f32(value * radius) for value in values)  # type: ignore[return-value]


_CORNERS = (
    (-1.0, 1.0, 0.0, 1.0),
    (-1.0, -1.0, 0.0, 3.0),
    (1.0, 1.0, 2.0, 1.0),
    (1.0, 1.0, 2.0, 1.0),
    (-1.0, -1.0, 0.0, 3.0),
    (1.0, -1.0, 2.0, 3.0),
)


def _primitive_positions(
    primitive: PrimitiveProgram,
    state: AnimationState,
) -> tuple[float, ...]:
    positions: list[float] = []
    sin, cos = sin_cos_angle_code(state.angle_code) if state.has_angle else (0.0, 1.0)
    for x, y, _u, _v in _CORNERS:
        offset_x = (
            f32(
                f32(x * f32(cos * primitive.half_width))
                - f32(y * f32(sin * primitive.half_height))
            )
            if state.has_angle
            else f32(x * primitive.half_width)
        )
        offset_y = (
            f32(
                f32(x * f32(sin * primitive.half_width))
                + f32(y * f32(cos * primitive.half_height))
            )
            if state.has_angle
            else f32(y * primitive.half_height)
        )
        positions.extend(
            (
                f32(state.center[0] + offset_x),
                f32(state.center[1] + offset_y),
                state.center[2],
            )
        )
    return tuple(positions)


def _identity() -> list[float]:
    return _math_identity()


def _translate(matrix: list[float], x: float, y: float, z: float) -> None:
    _math_translate(matrix, x, y, z)


def _scale(matrix: list[float], x: float, y: float, z: float) -> None:
    _math_scale(matrix, x, y, z)


def _rotate(matrix: list[float], x: float, y: float, z: float) -> None:
    _math_rotate_degrees(matrix, x, y, z)


def _camera_facing(matrix: list[float], camera: EffectCamera) -> None:
    _matrix_camera_facing(matrix, camera.position)


def _billboard(matrix: list[float], camera: EffectCamera) -> None:
    _matrix_billboard(matrix, camera.position, camera.up)


def evaluate_curve(curve: Curve, time: float) -> float:
    """上游 ``eval/animation.ts::evaluateCurve``，包括 cubic Hermite 求根。"""
    keys = curve.keys
    count = curve.count
    if count == 0:
        raise UnsupportedEffectProgram("空 curve")
    if count == 1 or time <= keys[1]:
        return keys[0]
    next_index = -1
    for index in range(count):
        if keys[index * 6 + 1] > time:
            next_index = index
            break
    if next_index == -1:
        return keys[(count - 1) * 6]
    a = (next_index - 1) * 6
    b = next_index * 6
    a_value, a_time, b_value, b_time = keys[a], keys[a + 1], keys[b], keys[b + 1]
    duration = f32(b_time - a_time)
    if duration == 0:
        return a_value
    fraction = f32(f32(time - a_time) / duration)
    if curve.interpolation == 0:
        return a_value
    if curve.interpolation == 1:
        return f32(f32(f32(1 - fraction) * a_value) + f32(fraction * b_value))
    if curve.interpolation == 2:
        square = f32(fraction * fraction)
        cube2 = f32(f32(fraction * 2) * square)
        square3 = f32(square * 3)
        return f32(
            f32(f32(f32(cube2 - square3) + 1) * a_value)
            + f32(f32(square3 - cube2) * b_value)
        )

    def polynomial(coefficients: list[float], at: float) -> float:
        value = 0.0
        for coefficient in reversed(coefficients):
            value = f32(f32(value * at) + coefficient)
        return value

    def cubic_root(coefficients: list[float]) -> float | None:
        epsilon = f32(0.000001)
        low = 0.0
        high = 1.0
        left = polynomial(coefficients, low)
        right = polynomial(coefficients, high)
        if abs(left) <= epsilon:
            return low
        if abs(right) <= epsilon:
            return high
        iterations = 2 * math.ceil(
            f32(f32(f32(math.log(f32(high - low))) + 6) * f32(1.4426950408889634))
        )
        root = 0.0
        for _ in range(iterations):
            root = f32(f32(low + high) * 0.5)
            value = polynomial(coefficients, root)
            if abs(value) <= epsilon:
                break
            if f32(value * left) >= 0:
                if f32(value * right) >= 0:
                    return None
                low = root
                left = value
            else:
                high = root
                right = value
        return root

    outgoing_x = f32(0.0000001) if keys[a + 4] < f32(0.001) else keys[a + 4]
    incoming_x = max(keys[b + 2], f32(0.0000001))
    out_time = f32(f32(abs(outgoing_x) / duration) * duration)
    in_time = f32(f32(abs(incoming_x) / duration) * duration)
    out_value = f32(f32(keys[a + 5] / outgoing_x) * out_time)
    in_value = f32(f32(keys[b + 3] / incoming_x) * in_time)
    difference = f32(b_value - a_value)
    x_coefficients = [
        f32(a_time - time),
        out_time,
        f32(f32(f32(duration * 3) - f32(out_time + out_time)) - in_time),
        f32(f32(out_time - f32(duration + duration)) + in_time),
    ]
    root = cubic_root(x_coefficients)
    if root is None:
        return a_value
    y_coefficients = [
        a_value,
        out_value,
        f32(f32(f32(difference * 3) - f32(out_value * 2)) - in_value),
        f32(f32(out_value - f32(difference + difference)) + in_value),
    ]
    return polynomial(y_coefficients, root)


def _advance_matrix(
    motion: MotionProgram,
    state: MotionState,
    delta: float,
    camera: EffectCamera,
    streams: EffectStreams,
    matrix: list[float],
) -> None:
    records: tuple[MatrixRecord, ...] = motion.data["records"]
    values = state.matrix_values
    if values is None:
        raise UnsupportedEffectProgram("matrix state 缺失")
    for index, record in enumerate(records):
        mode = record.mode
        if mode in {4, 5} and record.value_mode == 3:
            first = random_scalar(streams, record.value[0], record.random_range[0])
            if record.uniform_axes:
                values[index * 3 : index * 3 + 3] = [first, first, first]
            else:
                values[index * 3] = first
                values[index * 3 + 1] = random_scalar(
                    streams, record.value[1], record.random_range[1]
                )
                values[index * 3 + 2] = random_scalar(
                    streams, record.value[2], record.random_range[2]
                )
        value = [0.0, 0.0, 0.0]
        for axis in range(3):
            raw = values[index * 3 + axis] if mode in {4, 5, 7} else record.value[axis]
            value[axis] = f32(raw * state.elapsed) if mode == 1 else raw
        if mode == 5:
            if state.matrix_integrated is None:
                raise UnsupportedEffectProgram("integrated matrix state 缺失")
            for axis in range(3):
                value[axis] = f32(
                    state.matrix_integrated[index * 3 + axis] + f32(value[axis] * delta)
                )
                state.matrix_integrated[index * 3 + axis] = value[axis]
        if mode == 7:
            if state.waves is None:
                raise UnsupportedEffectProgram("wave state 缺失")
            degrees = f32(
                f32(state.waves[index * 8 + 6] * state.elapsed)
                + state.waves[index * 8 + 7]
            )
            if degrees > 360:
                degrees = f32(
                    degrees - f32(math.trunc(math.trunc(degrees) / 360) * 360)
                )
            sine, _cosine = sin_cos_angle_code(
                int(f32(degrees * DEGREES_TO_ANGLE_CODE))
            )
            for axis in range(3):
                low = state.waves[index * 8 + axis]
                high = state.waves[index * 8 + 3 + axis]
                value[axis] = f32(
                    f32(f32(f32(low - high) * 0.5) * sine) + f32(f32(low + high) * 0.5)
                )
        kind = record.kind
        if kind == 100:
            _camera_facing(matrix, camera)
        elif kind == 101:
            _billboard(matrix, camera)
        elif kind == 0:
            _translate(matrix, *value)
        elif kind == 1:
            if mode == 5 and state.matrix_integrated is not None:
                for axis in range(3):
                    value[axis] = f32(value[axis] % 360)
                    state.matrix_integrated[index * 3 + axis] = value[axis]
            _rotate(matrix, *value)
        elif kind == 2:
            _scale(
                matrix,
                *(
                    f32(value[axis] + 1) if mode == 1 else value[axis]
                    for axis in range(3)
                ),
            )
        else:
            raise UnsupportedEffectProgram(f"matrix kind {kind}")
    state.elapsed = f32(state.elapsed + delta)


def _apply_placement(
    motion: MotionProgram,
    matrix: list[float],
    ordinal: int,
) -> list[float]:
    """上游 ``eval/animation.ts::applyPlacement`` 的 200/201 放置。"""
    count = int(motion.data["count"])
    if motion.type == 200:
        ratio = f32(f32(ordinal) / f32(count - 1)) if count > 1 else None
        values = [
            (
                f32(f32(first + last) * 0.5)
                if ratio is None
                else f32(f32(first * f32(1 - ratio)) + f32(last * ratio))
            )
            for first, last in zip(
                motion.data["first"],
                motion.data["last"],
                strict=True,
            )
        ]
        _translate(matrix, *values)
        return matrix

    code = 0
    if count > 1:
        difference = f32(motion.data["last"] - motion.data["first"])
        is_open = abs(difference) >= f32(0.0000001)
        denominator = count - int(is_open)
        degrees = f32(
            f32(
                f32(1 / denominator)
                * f32(f32(ordinal) * (difference if is_open else 360.0))
            )
            + motion.data["first"]
        )
        normalized = (
            f32(degrees - f32(math.trunc(math.trunc(degrees) / 360) * 360))
            if degrees > 360
            else degrees
        )
        code = math.trunc(f32(normalized * DEGREES_TO_ANGLE_CODE))
    sine, cosine = sin_cos_angle_code(code)
    axis = int(motion.data["axis"])
    radius = float(motion.data["radius"])
    if not motion.data["rotate"]:
        x = f32(cosine * radius)
        y = f32(sine * radius)
        if axis == 0:
            _translate(matrix, 0.0, y, x)
        elif axis == 1:
            _translate(matrix, y, 0.0, x)
        else:
            _translate(matrix, x, y, 0.0)
        return matrix
    scratch = _identity()
    a = 4 if axis == 0 else 0
    b = 4 if axis == 2 else 8
    if code != 0:
        for row in range(3):
            x = scratch[a + row]
            y = scratch[b + row]
            scratch[a + row] = (
                f32(f32(x * cosine) - f32(y * sine))
                if axis == 1
                else f32(f32(y * sine) + f32(x * cosine))
            )
            scratch[b + row] = (
                f32(f32(x * sine) + f32(y * cosine))
                if axis == 1
                else f32(f32(y * cosine) - f32(x * sine))
            )
    column = 0 if axis == 2 else 8
    for row in range(3):
        scratch[12 + row] = f32(f32(scratch[column + row] * radius) + scratch[12 + row])
    scratch[15] = 1.0
    return multiply_affine(matrix, scratch)


def _advance_goals(
    motion: MotionProgram,
    state: MotionState,
    delta: float,
    matrix: list[float],
) -> None:
    goals: tuple[GoalRecord, ...] = motion.data["goals"]
    if (
        state.goal_times is None
        or state.goal_states is None
        or state.goal_value is None
    ):
        raise UnsupportedEffectProgram("goal state 缺失")
    kind = goals[0].kind
    if not state.finished:
        state.goal_value[:] = [1.0 if kind == 2 else 0.0] * 3
        all_finished = True
        for index, goal in enumerate(goals):
            if goal.start >= 0:
                if state.elapsed < goal.start:
                    all_finished = False
                    continue
                if state.goal_states[index] == 0:
                    state.goal_times[index] = f32(state.elapsed - goal.start)
                    state.goal_states[index] = 1
            elif index > 0:
                if state.goal_states[index - 1] != 2:
                    all_finished = False
                    continue
                if state.goal_states[index] == 0:
                    previous_duration = goals[index - 1].duration
                    fraction = f32(previous_duration - math.trunc(previous_duration))
                    state.goal_times[index] = (
                        f32(delta - fraction) if fraction > EPSILON else 0.0
                    )
                    state.goal_states[index] = 1
            elapsed = state.goal_times[index]
            if elapsed < goal.duration:
                all_finished = False
                if goal.duration > EPSILON:
                    if goal.easing == 0:
                        fraction = f32(elapsed / goal.duration)
                    elif goal.easing in {1, 2}:
                        angle = f32(f32(elapsed * 90) / goal.duration)
                        degrees = f32(angle + 270) if goal.easing == 2 else angle
                        sine, _cosine = sin_cos_angle_code(
                            int(f32(degrees * DEGREES_TO_ANGLE_CODE))
                        )
                        fraction = f32(sine + 1) if goal.easing == 2 else sine
                    else:
                        fraction = math.pow(
                            f32(elapsed / goal.duration),
                            f32(1 / goal.exponent)
                            if goal.easing == 4
                            else goal.exponent,
                        )
                    for axis in range(3):
                        state.goal_value[axis] = f32(
                            state.goal_value[axis]
                            + f32(
                                f32(goal.target[axis] - state.goal_value[axis])
                                * fraction
                            )
                        )
            else:
                state.goal_value[:] = goal.target
                state.goal_states[index] = 2
            state.goal_times[index] = f32(elapsed + delta)
        endless = bool(motion.data.get("endless"))
        if all_finished and endless:
            state.elapsed = 0.0
            for index in range(len(goals)):
                state.goal_times[index] = 0.0
                state.goal_states[index] = 0
        elif all_finished:
            state.finished = True
        else:
            state.elapsed = f32(state.elapsed + delta)
    if kind == 2:
        _scale(matrix, *state.goal_value)
    else:
        _translate(matrix, *state.goal_value)


def _advance_material(
    motion: MotionProgram,
    state: MotionState,
    animation: AnimationState,
    delta: float,
    parent_color: int,
    streams: EffectStreams,
) -> None:
    keys: tuple[MaterialKey, ...] = motion.data["keys"]
    if not keys:
        raise UnsupportedEffectProgram("material keys 缺失")
    key = keys[state.index]
    color = state.previous
    keyed = bool(motion.data.get("keyed", False))
    if keyed and (not state.key_finished or len(keys) == 1):
        if state.key_previous_index == 0xFFFFFFFF:
            _material_target(state, keys[0], delta, streams)
            state.key_previous = state.key_cached
        key = keys[state.index]
        _material_target(state, key, delta, streams)
        color = state.key_cached
        if len(keys) > 1:
            if key.duration > EPSILON:
                color = packed_channels(
                    state.key_previous,
                    state.key_cached,
                    min(f32(state.key_elapsed / state.key_duration), 1.0),
                )
            state.key_elapsed = f32(state.key_elapsed + delta)
            if state.key_elapsed > state.key_duration:
                state.key_elapsed = delta
                state.key_previous_index = state.index
                state.index += 1
                state.key_previous = state.key_cached
                if state.index >= len(keys):
                    if bool(motion.data.get("loop")):
                        state.index = 0
                        state.key_elapsed = 0
                    else:
                        state.index = len(keys) - 1
                        state.key_finished = True
                state.key_duration = keys[state.index].duration
                state.key_period = keys[state.index].period
    elif len(keys) == 1 and key.mode == 5:
        degrees = f32(f32(state.phase_time / key.period) * 360)
        if degrees > 360:
            degrees = f32(degrees - f32(math.trunc(math.trunc(degrees) / 360) * 360))
        sine, _cosine = sin_cos_angle_code(int(f32(degrees * DEGREES_TO_ANGLE_CODE)))
        color = 0
        for shift in range(0, 32, 8):
            first = (key.second_color >> shift) & 255
            last = (key.color >> shift) & 255
            value = f32(
                f32(f32(f32(last - first) * 0.5) * sine) + f32(f32(first + last) * 0.5)
            )
            color |= (int(value) & 255) << shift
        state.phase_time = f32(f32(state.phase_time + delta) % key.period)
    elif not state.finished:
        color = (
            key.color
            if key.duration <= EPSILON
            else packed_channels(
                state.previous, key.color, min(f32(state.elapsed / key.duration), 1.0)
            )
        )
        state.elapsed = f32(state.elapsed + delta)
        if state.elapsed > key.duration:
            state.elapsed = delta
            state.previous = key.color
            state.index += 1
            if state.index >= len(keys):
                if bool(motion.data.get("loop")):
                    state.index = 0
                    state.elapsed = 0
                else:
                    state.index = len(keys) - 1
                    state.finished = True
    if bool(motion.data.get("parent_color")):
        color = parent_color
    mask = int(motion.data.get("mask", 0))
    for bit, shift in ((1, 16), (2, 8), (4, 0), (8, 24)):
        if mask & bit:
            animation.color = (
                (animation.color & ~(255 << shift)) | (color & (255 << shift))
            ) & 0xFFFFFFFF


def advance_animation(
    program: AnimationProgram,
    state: AnimationState,
    *,
    delta: float,
    parent_matrix: list[float],
    parent_color: int,
    camera: EffectCamera,
    instance_ordinal: int,
    streams: EffectStreams,
) -> tuple[AnimationState, list[float], tuple[float, ...] | None]:
    matrix = list(parent_matrix)
    has_uv = False
    uv = [0.0, 0.0, 1.0, 1.0]
    reset = False
    for motion_index, motion in enumerate(program.motions):
        motion_state = state.motions[motion_index]
        if motion.type == 751:
            reset = not motion_state.finished and motion_state.elapsed >= float(
                motion.data["reset_at"]
            )
            motion_state.elapsed = f32(motion_state.elapsed + delta)
            if reset:
                motion_state.finished = True
        elif motion.type == 120:
            _camera_facing(matrix, camera)
        elif motion.type in {200, 201}:
            matrix = _apply_placement(motion, matrix, instance_ordinal)
        elif motion.type == 202:
            if motion_state.instance_selected < 0:
                count = int(motion.data["count"])
                selected = instance_ordinal % count
                motion_state.instance_selected = selected
                rows = motion.data["rows"]
                base = selected * 9
                local = _identity()
                local[12:15] = rows[base : base + 3]
                codes: tuple[int, int, int] = (0, 0, 0)
                normalized: list[int] = []
                for angle in rows[base + 3 : base + 6]:
                    value = angle
                    if value > 360:
                        value = f32(
                            value - f32(math.trunc(math.trunc(value) / 360) * 360)
                        )
                    normalized.append(math.trunc(f32(value * DEGREES_TO_ANGLE_CODE)))
                codes = (normalized[0], normalized[1], normalized[2])
                rotate_codes(local, codes)
                scale_matrix = _identity()
                for axis in range(3):
                    scale_matrix[axis * 5] = rows[base + 6 + axis]
                motion_state.instance_matrix = multiply_affine(local, scale_matrix)
            if motion_state.instance_matrix is None:
                raise UnsupportedEffectProgram("instance matrix 缺失")
            matrix = multiply_affine(matrix, motion_state.instance_matrix)
        elif motion.type == 700:
            pass
        elif motion.type == 401:
            pattern: PatternProgram = motion.data["pattern"]
            dx = f32(1 / pattern.columns)
            dy = f32(1 / pattern.rows)
            column = (
                motion_state.pattern_index % pattern.columns
                if pattern.order == 0
                else math.trunc(motion_state.pattern_index / pattern.rows)
            )
            row = (
                math.trunc(motion_state.pattern_index / pattern.columns)
                if pattern.order == 0
                else motion_state.pattern_index % pattern.rows
            )
            x = f32(column * dx)
            y = f32(row * dy)
            motion_state.pattern_elapsed = f32(motion_state.pattern_elapsed + delta)
            while motion_state.pattern_elapsed >= pattern.interval:
                motion_state.pattern_index += 1 if pattern.direction == 0 else -1
                if motion_state.pattern_index > pattern.last:
                    motion_state.pattern_index = (
                        pattern.first if pattern.loop else pattern.last
                    )
                if motion_state.pattern_index < pattern.first:
                    motion_state.pattern_index = (
                        pattern.last if pattern.loop else pattern.first
                    )
                motion_state.pattern_elapsed = f32(
                    motion_state.pattern_elapsed - pattern.interval
                )
            uv[:] = (x, y, f32(x + dx), f32(y + dy))
            has_uv = True
        elif motion.type == 403:
            count = len(program.elements_300)
            if state.texture_offsets is None:
                state.texture_offsets = [0.0] * (count * 2)
            target = int(motion.data["target"])
            relative = bool(motion.data["relative"])
            value = motion.data["value"]
            for index in range(count):
                if target in {-1, index}:
                    for axis in range(2):
                        state.texture_offsets[index * 2 + axis] = (
                            f32(
                                state.texture_offsets[index * 2 + axis]
                                + f32(value[axis] * delta)
                            )
                            if relative
                            else value[axis]
                        )
            motion_state.elapsed = f32(motion_state.elapsed + delta)
        elif motion.type == 402:
            count = len(program.elements_300)
            if state.texture_uvs is None:
                state.texture_uvs = [0.0, 0.0, 1.0, 1.0] * count
            target = int(motion.data["target"])
            for index in range(count):
                if target in {-1, index}:
                    state.texture_uvs[index * 4 : index * 4 + 4] = motion.data["rect"]
            uv[:] = state.texture_uvs[:4]
            has_uv = True
        elif motion.type == 100:
            _advance_matrix(motion, motion_state, delta, camera, streams, matrix)
        elif motion.type == 1003:
            curves: tuple[Curve, ...] = motion.data["curves"]
            translate = rotate = scale = False
            tx = ty = tz = rx = ry = rz = 0.0
            sx = sy = sz = 1.0
            for curve in curves:
                value = evaluate_curve(curve, motion_state.elapsed)
                component = curve.component
                if component == 0:
                    tx, translate = value, True
                elif component == 1:
                    ty, translate = value, True
                elif component == 2:
                    tz, translate = value, True
                elif component == 3:
                    rx, rotate = value, True
                elif component == 4:
                    ry, rotate = value, True
                elif component == 5:
                    rz, rotate = value, True
                elif component == 6:
                    sx, scale = value, True
                elif component == 7:
                    sy, scale = value, True
                elif component == 8:
                    sz, scale = value, True
            if translate:
                _translate(matrix, tx, ty, tz)
            if rotate:
                _rotate(matrix, rx, ry, rz)
            if scale:
                _scale(matrix, sx, sy, sz)
            motion_state.elapsed = f32(motion_state.elapsed + delta)
        elif motion.type == 106:
            _advance_goals(motion, motion_state, delta, matrix)
        elif motion.type == 300:
            _advance_material(motion, motion_state, state, delta, parent_color, streams)
        else:
            raise UnsupportedEffectProgram(f"motion {motion.type}")
    vertices: tuple[float | int, ...] | None = None
    if program.node.type == 204 and program.geometry is not None:
        values: list[float] = []
        for index in range(program.geometry.count):
            base = index * 5
            authored = program.geometry.colors[index]
            argb = 0
            for shift in range(0, 32, 8):
                argb |= (
                    math.trunc(
                        ((authored >> shift) & 255)
                        * ((state.color >> shift) & 255)
                        / 255
                    )
                    << shift
                )
            words_color = (
                (argb & 0xFF00FF00) | ((argb & 0xFF) << 16) | ((argb >> 16) & 0xFF)
            ) & 0xFFFFFFFF
            values.extend(
                (
                    program.geometry.values[base + 2],
                    program.geometry.values[base + 3],
                    program.geometry.values[base + 4],
                    words_color,
                    f32(program.geometry.values[base] + (uv[0] if has_uv else 0)),
                    f32(program.geometry.values[base + 1] + (uv[1] if has_uv else 0)),
                )
            )
        vertices = tuple(values)
    elif program.node.type == 100 and program.primitive is not None:
        packed = (
            (state.color & 0xFF00FF00)
            | ((state.color & 0xFF) << 16)
            | ((state.color >> 16) & 0xFF)
        ) & 0xFFFFFFFF
        positions = state.positions
        if positions is None:
            raise UnsupportedEffectProgram("primitive positions 缺失")
        values = []
        for index, corner in enumerate(_CORNERS):
            values.extend(
                (
                    positions[index * 3],
                    positions[index * 3 + 1],
                    positions[index * 3 + 2],
                    packed,
                    uv[0] if corner[2] == 0 else uv[2],
                    uv[1] if corner[3] == 1 else uv[3],
                )
            )
        vertices = tuple(values)
    if reset:
        scratch = (
            EffectStreams(
                state.random_before_low, state.random_before_high, streams.crt
            )
            if state.has_birth
            else None
        )
        fresh = create_animation(program, scratch, delta)
        fresh.color = state.color
        fresh.texture_offsets = state.texture_offsets
        fresh.texture_uvs = state.texture_uvs
        return fresh, matrix, vertices
    return state, matrix, vertices


@dataclass(slots=True)
class ParticleProgram:
    rate: float
    capacity: int
    lifetime: float
    time_offset: int
    emit_mode: int
    emit_limit: float
    initially_emitting: bool
    property: int
    reverse: bool
    box: bool
    minimum_distance: float
    maximum_distance: float
    parameters: list[float]


@dataclass(slots=True)
class ParticleState:
    rotation: tuple[float, float, float, float]
    emitting: bool
    intervals: list[float]
    interval_count: int
    time: float
    scale: float
    matrix: list[float]
    previous_matrix: list[float]
    births: list[float] | None
    birth_cursor: int
    birth_wrapped: int
    birth_capacity: int
    updated: bool = False


def read_particle_program(resource: EffectResource, settings: int) -> ParticleProgram:
    """上游 ``eval/particle.ts::readParticleProgram``。"""
    if resource.i32(settings + 72) != 0 or resource.i32(settings + 48) in {11, 12}:
        raise UnsupportedEffectProgram("particle external coordinate/wrap provider")

    def read(offset: int) -> float:
        return resource.f32(settings + offset)

    def integer(offset: int) -> int:
        return resource.i32(settings + offset)

    def array(offset: int, stride: int) -> list[int]:
        count = resource.u32(settings + offset)
        head = resource.pointer(settings + offset + 4, nullable=count == 0)
        if count and head is None:
            raise UnsupportedEffectProgram("particle settings array 缺失")
        return (
            [head + index * stride for index in range(count)]
            if head is not None
            else []
        )

    maximum = max(resource.i32(settings + 104), resource.i32(settings + 108))
    minimum = (
        maximum
        if resource.i32(settings + 108) < 0
        else min(
            resource.i32(settings + 104),
            resource.i32(settings + 108),
        )
    )
    period = resource.f32(settings + 96)
    rate = f32(maximum / max(period, f32(0.0001)))
    lifetime = resource.f32(settings + 124)
    capacity = resource.i32(settings + 84)
    if not rate > 0 or lifetime < 0 or capacity < 0:
        raise UnsupportedEffectProgram("particle rate/lifetime/capacity")
    parameters = [0.0] * 236

    def set4(index: int, values: tuple[float, ...]) -> None:
        parameters[index * 4 : index * 4 + 4] = values

    set4(
        0,
        (
            0.0,
            f32(1 / rate),
            float(resource.i32(settings + 68)),
            float(resource.i32(settings + 160)),
        ),
    )
    width = sorted(
        (
            resource.f32(settings + 128),
            resource.f32(settings + 132)
            if resource.f32(settings + 132) >= 0
            else resource.f32(settings + 128),
        ),
        reverse=True,
    )
    height = sorted(
        (
            resource.f32(settings + 136),
            resource.f32(settings + 140)
            if resource.f32(settings + 140) >= 0
            else resource.f32(settings + 136),
        ),
        reverse=True,
    )
    set4(
        1,
        (
            f32(width[0] - width[1]),
            width[1],
            -1.0 if height[0] < 0 else f32(height[0] - height[1]),
            height[1],
        ),
    )
    angle = [
        f32(f32(resource.i32(settings + offset)) * f32(0.000095873802))
        for offset in (144, 148, 152, 156)
    ]
    if angle[1] > angle[0]:
        angle[0], angle[1] = angle[1], angle[0]
    if angle[3] > angle[2]:
        angle[2], angle[3] = angle[3], angle[2]
    set4(2, (f32(angle[0] - angle[1]), angle[1], f32(angle[2] - angle[3]), angle[3]))
    shape = resource.i32(settings + 48)
    set4(3, (10000.0, 10000.0, 10000.0, 10000.0))
    if shape in {2, 11, 12}:
        set4(
            3,
            (
                f32(resource.f32(settings + 52) * 0.5),
                f32(resource.f32(settings + 56) * 0.5),
                f32(resource.f32(settings + 60) * 0.5),
                10000.0,
            ),
        )
    else:
        parameters[15] = resource.f32(settings + 52)
        if shape == 3:
            parameters[13] = 0.0
    parameters[26] = resource.f32(settings + 100)
    parameters[27] = f32(f32(maximum - minimum) / maximum)

    def color(value: int) -> tuple[float, float, float, float]:
        return tuple(
            f32(channel / 255)
            for channel in (
                (value >> 16) & 255,
                (value >> 8) & 255,
                value & 255,
                value >> 24,
            )
        )  # type: ignore[return-value]

    colors = [
        (
            color(resource.u32(at + 4)),
            color(resource.u32(at + (8 if resource.u32(at) == 1 else 4))),
            resource.f32(at + 16),
        )
        for at in array(0, 28)
    ]
    if len(colors) > 5:
        raise UnsupportedEffectProgram("particle color keys 超过 5")
    for index in range(5):
        key = colors[index] if index < len(colors) else colors[-1] if colors else None
        if key is None:
            set4(8 + index * 2, (1.0, 1.0, 1.0, 1.0))
            set4(9 + index * 2, (1.0, 1.0, 1.0, 1.0))
            continue
        first, last, time = key
        set4(8 + index * 2, tuple(f32(first[axis] - last[axis]) for axis in range(4)))
        set4(9 + index * 2, last)
        if index < len(colors):
            parameters[28 + index if index < 4 else 24] = time

    scales = [
        (resource.f32(at + 4), resource.f32(at + 8), 1.0, resource.f32(at + 20))
        for at in array(8, 32)
    ]
    if len(scales) > 5:
        raise UnsupportedEffectProgram("particle scale keys 超过 5")
    for index in range(4):
        key = scales[index] if index < len(scales) else None
        last = scales[-1] if scales else None
        value = key or (
            (last[0], last[1], last[2], 1.0) if last else (1.0, 1.0, 1.0, 0.0)
        )
        set4(18 + index, value)

    groups: list[list[tuple[float, ...]]] = [[], [], [], [], []]
    for at in array(16, 52):
        kind = resource.i32(at + 32)
        if kind == 3:
            continue
        group = 1 if kind == 1 else 2 if kind == 2 else 0
        groups[group].append(
            (
                *(resource.f32(at + offset) for offset in (16, 20, 24, 0, 4, 8)),
                resource.f32(at + 36),
                resource.f32(at + 40),
            )
        )
    for at in array(24, 40):
        groups[3].append(
            (
                *(resource.f32(at + offset) for offset in (16, 20, 24, 0, 4, 8)),
                resource.f32(at + 32),
                resource.f32(at + 32),
            )
        )
    for at in array(32, 8):
        groups[4].append(
            (
                resource.f32(at),
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                resource.f32(at + 4),
                resource.f32(at + 4),
            )
        )
    for group, keys in enumerate(groups):
        if len(keys) > 3:
            raise UnsupportedEffectProgram("particle motion keys 超过 3")
        for index in range(3):
            key = keys[index] if index < len(keys) else keys[-1] if keys else None
            if key is None:
                continue
            slot = 22 + group * 6 + index * 2
            set4(
                slot,
                (
                    f32(key[0] - key[3]),
                    f32(key[1] - key[4]),
                    f32(key[2] - key[5]),
                    key[6] if index < len(keys) else 1.0,
                ),
            )
            set4(
                slot + 1,
                (
                    key[3],
                    key[4],
                    key[5],
                    (10_000_000.0 if key[7] < 0 else key[7])
                    if index < len(keys)
                    else 1.0,
                ),
            )

    columns = resource.i32(settings + 188)
    rows = (
        columns if resource.i32(settings + 192) <= 0 else resource.i32(settings + 192)
    )
    count = (
        columns * rows
        if resource.i32(settings + 200) <= 0
        else resource.i32(settings + 200)
    )
    interval = (
        f32(lifetime / f32(count))
        if resource.f32(settings + 204) < 0
        else resource.f32(settings + 204)
    )
    if columns <= 0 or rows <= 0 or count <= 0:
        raise UnsupportedEffectProgram("particle texture pattern 尺寸非正")
    set4(
        54,
        (
            f32(1 / f32(columns)),
            f32(1 / f32(rows)),
            f32(min(resource.i32(settings + 196), 1)),
            float(count),
        ),
    )
    parameters[220] = max(interval, f32(0.0001))
    parameters[221] = 1.0 if resource.i32(settings + 208) != 0 else 0.0
    return ParticleProgram(
        rate=rate,
        capacity=capacity,
        lifetime=lifetime,
        time_offset=resource.i32(settings + 92),
        emit_mode=resource.i32(settings + 112),
        emit_limit=resource.f32(settings + 116),
        initially_emitting=resource.i32(settings + 88) != 0,
        property=resource.i32(settings + 88),
        reverse=resource.i32(settings + 212) != 0,
        box=shape in {2, 11, 12},
        minimum_distance=resource.f32(settings + 220),
        maximum_distance=resource.f32(settings + 224)
        if resource.f32(settings + 224) > 0
        else 1_000_000_000.0,
        parameters=parameters,
    )


def create_particle_state(
    program: ParticleProgram,
    crt: int,
    maximum_particles: int = 10_000,
) -> tuple[ParticleState, int]:
    draws: list[int] = []
    state = crt
    for _ in range(3):
        draws.append(next_particle_random(state))
        state = next_particle_state(state)
    rotation = _particle_random_rotation(*draws)
    capacity = _particle_capacity_for(program, maximum_particles)
    return (
        ParticleState(
            rotation=rotation,
            emitting=program.initially_emitting,
            intervals=[0.0] * 10,
            interval_count=1,
            time=0.0,
            scale=0.0,
            matrix=_identity(),
            previous_matrix=_identity(),
            births=([0.0] * (capacity * 2 * 7) if program.parameters[2] != 0 else None),
            birth_cursor=0,
            birth_wrapped=0,
            birth_capacity=capacity,
        ),
        state,
    )


def _particle_random_rotation(
    a: int, b: int, c: int
) -> tuple[float, float, float, float]:
    """上游 ``eval/random.ts::particleRandomRotation``。"""
    unit = f32(0.0080645159)
    matrix = _radian_rotation_matrix(
        f32(f32(a % 1024) * unit),
        f32(f32(b % 1024) * unit),
        f32(f32(c % 1024) * unit),
    )
    x, y, z = matrix[0], matrix[5], matrix[10]
    trace = f32(f32(x + y) + z)
    if trace >= 0:
        root = f32(math.sqrt(f32(trace + 1)))
        factor = f32(-0.5 / root)
        q0 = f32(f32(matrix[6] - matrix[9]) * factor)
        q1 = f32(f32(matrix[8] - matrix[2]) * factor)
        q2 = f32(f32(matrix[1] - matrix[4]) * factor)
        q3 = f32(root * 0.5)
    else:
        axis = 2 if z > (y if y > x else x) else 1 if y > x else 0
        root = f32(
            math.sqrt(
                f32(
                    f32(f32(x - y) - z) + 1
                    if axis == 0
                    else f32(f32(y - x) - z) + 1
                    if axis == 1
                    else f32(z - f32(x + y)) + 1
                )
            )
        )
        factor = f32(0.5 / root)
        if axis == 0:
            q0 = f32(root * 0.5)
            q1 = f32(f32(matrix[4] + matrix[1]) * factor)
            q2 = f32(f32(matrix[8] + matrix[2]) * factor)
            q3 = -f32(f32(matrix[6] - matrix[9]) * factor)
        elif axis == 1:
            q0 = f32(f32(matrix[4] + matrix[1]) * factor)
            q1 = f32(root * 0.5)
            q2 = f32(f32(matrix[9] + matrix[6]) * factor)
            q3 = -f32(f32(matrix[8] - matrix[2]) * factor)
        else:
            q0 = f32(f32(matrix[8] + matrix[2]) * factor)
            q1 = f32(f32(matrix[9] + matrix[6]) * factor)
            q2 = f32(root * 0.5)
            q3 = -f32(f32(matrix[1] - matrix[4]) * factor)
    norm = f32(
        math.sqrt(f32(f32(f32(q0 * q0) + f32(q1 * q1)) + f32(q2 * q2)) + f32(q3 * q3))
    )
    if norm == 0:
        return q0, q1, q2, q3
    reciprocal = f32(1 / norm)
    scale = f32(f32(reciprocal + reciprocal) - f32(f32(reciprocal * reciprocal) * norm))
    return (
        f32(q0 * scale),
        f32(q1 * scale),
        f32(q2 * scale),
        f32(q3 * scale),
    )


def _radian_rotation_matrix(x: float, y: float, z: float) -> list[float]:
    """上游 random.ts 的 double-precision sin/cos 后 binary32 旋转矩阵。"""

    def sin_polynomial(value: float) -> float:
        square = value * value
        return (
            (
                (
                    (square * 0.000002755731922398589 - 0.0001984126984126984) * square
                    + 0.008333333333333333
                )
                * square
                - 0.1666666666666667
            )
            * square
            + 1
        ) * value

    def cos_polynomial(value: float) -> float:
        square = value * value
        return (
            (
                (square * 0.0000248015873015873 - 0.001388888888888889) * square
                + 0.04166666666666666
            )
            * square
            - 0.5
        ) * square + 1

    def turn_fraction(value: float) -> float:
        turns = value * 0.1591549430918953 + 0.125
        return turns - math.trunc(turns) - 0.125

    def sin_cos(angle: float) -> tuple[float, float]:
        cosine_fraction = turn_fraction(abs(angle))
        sine_fraction = turn_fraction(math.pi - angle if angle < 0 else angle)
        cosine = f32(
            sin_polynomial((cosine_fraction - 0.75) * math.tau)
            if cosine_fraction >= 0.625
            else -cos_polynomial((cosine_fraction - 0.5) * math.tau)
            if cosine_fraction >= 0.375
            else -sin_polynomial((cosine_fraction - 0.25) * math.tau)
            if cosine_fraction >= 0.125
            else cos_polynomial(cosine_fraction * math.tau)
        )
        sine = f32(
            -cos_polynomial((sine_fraction - 0.75) * math.tau)
            if sine_fraction >= 0.625
            else -sin_polynomial((sine_fraction - 0.5) * math.tau)
            if sine_fraction >= 0.375
            else cos_polynomial((sine_fraction - 0.25) * math.tau)
            if sine_fraction >= 0.125
            else sin_polynomial(sine_fraction * math.tau)
        )
        return sine, cosine

    matrix = _identity()
    for axis, angle in enumerate((x, y, z)):
        sine, cosine = sin_cos(angle)
        p = 1 if axis == 0 else 0
        q = 1 if axis == 2 else 2
        for row in range(3):
            first = matrix[row * 4 + p]
            second = matrix[row * 4 + q]
            if axis == 1:
                matrix[row * 4 + p] = f32(f32(second * -sine) + f32(first * cosine))
                matrix[row * 4 + q] = f32(f32(first * sine) + f32(second * cosine))
            else:
                matrix[row * 4 + p] = f32(f32(second * sine) + f32(first * cosine))
                matrix[row * 4 + q] = f32(f32(first * -sine) + f32(second * cosine))
    return matrix


def _particle_capacity_for(program: ParticleProgram, maximum_particles: int) -> int:
    """上游 ``eval/particle.ts::particleCapacity``。"""
    return (
        maximum_particles // 5
        if 2
        * min(
            math.trunc(f32(program.lifetime * program.rate)),
            program.capacity,
        )
        <= maximum_particles // 5
        else maximum_particles
    )


def _advance_emission(
    program: ParticleProgram,
    state: ParticleState,
    node_age: float,
) -> None:
    time = f32(f32(program.time_offset) + node_age)
    emitting = program.property == 1
    if program.emit_mode == 2 and time >= program.emit_limit:
        emitting = False
    if program.emit_mode == 1 and f32(program.rate * time) > f32(
        program.emit_limit + 1
    ):
        emitting = False
    elif emitting:
        earliest = max(f32(time - program.lifetime), 0.0)
        duration = 0.0
        for index in range(state.interval_count):
            duration = f32(
                max(
                    f32(
                        min(time, state.intervals[index * 2 + 1])
                        - max(earliest, state.intervals[index * 2])
                    ),
                    0.0,
                )
                + duration
            )
        count = math.trunc(f32(program.rate * duration))
        if count >= program.capacity:
            emitting = False
            if state.emitting:
                state.intervals[(state.interval_count - 1) * 2 + 1] = max(
                    f32(time - f32(f32(count - program.capacity) / program.rate)),
                    0.0,
                )
    if state.emitting != emitting:
        if emitting:
            state.intervals[state.interval_count * 2] = time
            state.intervals[state.interval_count * 2 + 1] = time
            state.interval_count += 1
            if state.interval_count > 4:
                state.intervals[:8] = state.intervals[2:10]
                state.interval_count = 4
        state.emitting = emitting
    if emitting:
        state.intervals[(state.interval_count - 1) * 2 + 1] = time


def _matrix_quaternion(matrix: list[float]) -> tuple[float, float, float, float]:
    x, y, z = matrix[0], matrix[5], matrix[10]
    trace = f32(f32(x + y) + z)
    if trace >= 0:
        root = f32(math.sqrt(f32(trace + 1)))
        factor = f32(-0.5 / root)
        return (
            f32(f32(matrix[9] - matrix[6]) * factor),
            f32(f32(matrix[2] - matrix[8]) * factor),
            f32(f32(matrix[4] - matrix[1]) * factor),
            f32(root * 0.5),
        )
    if x >= y and x >= z:
        root = f32(math.sqrt(f32(f32(f32(x - y) - z) + 1)))
        factor = f32(0.5 / root)
        return (
            f32(root * 0.5),
            f32(f32(matrix[1] + matrix[4]) * factor),
            f32(f32(matrix[2] + matrix[8]) * factor),
            -f32(f32(matrix[9] - matrix[6]) * factor),
        )
    if y >= z:
        root = f32(math.sqrt(f32(f32(f32(y - x) - z) + 1)))
        factor = f32(0.5 / root)
        return (
            f32(f32(matrix[1] + matrix[4]) * factor),
            f32(root * 0.5),
            f32(f32(matrix[6] + matrix[9]) * factor),
            -f32(f32(matrix[2] - matrix[8]) * factor),
        )
    root = f32(math.sqrt(f32(f32(z - f32(x + y)) + 1)))
    factor = f32(0.5 / root)
    return (
        f32(f32(matrix[2] + matrix[8]) * factor),
        f32(f32(matrix[6] + matrix[9]) * factor),
        f32(root * 0.5),
        -f32(f32(matrix[4] - matrix[1]) * factor),
    )


def _interpolate_birth_rotation(
    current: tuple[float, float, float, float],
    previous: tuple[float, float, float, float],
    weight: float,
) -> tuple[float, float, float, float]:
    dot = f32(
        f32(
            f32(f32(previous[1] * current[1]) + f32(previous[0] * current[0]))
            + f32(previous[2] * current[2])
        )
        + f32(previous[3] * current[3])
    )
    sign = -1 if dot < 0 else 1
    dot = f32(dot * sign)
    first = weight
    second = f32(1 - weight)
    epsilon = 1.1920928955078125e-7
    if epsilon <= f32(1 - dot):
        angle = f32(math.acos(dot))
        denominator = f32(math.sin(angle))
        second = f32(f32(math.sin(f32(f32(1 - weight) * angle))) / denominator)
        first = f32(f32(math.sin(f32(weight * angle))) / denominator)
    first = f32(first * sign)
    square = 0.0
    values: list[float] = []
    for index in range(4):
        value = f32(f32(previous[index] * second) + f32(first * current[index]))
        values.append(value)
        square = f32(square + f32(value * value))
    norm = f32(math.sqrt(square))
    inverse = 1.0 if norm == 0 else f32(1 / norm)
    return tuple(
        (math.trunc(f32(value * 32767 if norm else value)) | 0) / 32767
        for value in (
            f32(values[index] * inverse) if norm else values[index]
            for index in range(4)
        )
    )  # type: ignore[return-value]


def _advance_births(program: ParticleProgram, state: ParticleState) -> None:
    births = state.births
    if births is None:
        return
    first, count, _shader_time = _particle_range_for_capacity(
        program,
        state.time,
        state.birth_capacity,
    )
    start = 0
    if program.reverse:
        start = 2 * state.birth_capacity - first - count
    else:
        start = first
    end = start + count
    if end - state.birth_cursor < 0:
        state.birth_cursor = state.birth_wrapped
    pending = end - state.birth_cursor
    if pending + end > 2 * state.birth_capacity:
        pending = max(2 * state.birth_capacity - end, 0)
    if pending <= 0:
        return
    current = _matrix_quaternion(state.matrix)
    previous = _matrix_quaternion(state.previous_matrix)
    inverse = f32(1 / pending)
    first_copy = (
        2 * state.birth_capacity - pending - state.birth_cursor
        if program.reverse
        else state.birth_cursor
    )
    copy = (
        -1
        if state.birth_cursor < state.birth_capacity
        else first_copy + state.birth_capacity
        if program.reverse
        else first_copy - state.birth_capacity
    )
    for index in range(pending):
        weight = f32(index * inverse)
        target_index = pending - 1 - index if program.reverse else index
        at = (first_copy + target_index) * 7
        for axis in range(3):
            old = state.previous_matrix[12 + axis]
            births[at + axis] = f32(
                f32(f32(state.matrix[12 + axis] - old) * weight) + old
            )
        births[at + 3 : at + 7] = _interpolate_birth_rotation(
            current,
            previous,
            weight,
        )
        if copy >= 0:
            copy_at = (copy + target_index) * 7
            births[copy_at : copy_at + 7] = births[at : at + 7]
    state.birth_wrapped = (
        0
        if state.birth_cursor < state.birth_capacity
        else pending + state.birth_cursor - state.birth_capacity
    )
    state.birth_cursor = end


def _particle_range_for_capacity(
    program: ParticleProgram,
    time: float,
    capacity: int,
) -> tuple[int, int, float]:
    first = (
        math.trunc(f32(program.rate * max(f32(time - program.lifetime), 0.0)))
        & 0xFFFFFFFF
    )
    current = f32(program.rate * time)
    count = ((math.trunc(current) & 0xFFFFFFFF) - first) & 0xFFFFFFFF
    start = first % capacity
    if count > capacity:
        start += count - capacity
        count = capacity
    if start + count > 2 * capacity:
        count = max(2 * capacity - start, 0)
    shader_time = f32(
        f32(
            f32(f32(start + count) + f32(current - (math.trunc(current) & 0xFFFFFFFF)))
            / program.rate
        )
        - f32(1 / program.rate)
    )
    if program.reverse:
        start = 2 * capacity - start - count
    return start, count, shader_time


def particle_draw_range(
    program: ParticleProgram,
    time: float,
    maximum_particles: int,
) -> tuple[int, int, int, float]:
    """返回 ``(start, count, ring_index, shader_time)``。"""
    capacity = _particle_capacity_for(program, maximum_particles)
    start, count, shader_time = _particle_range_for_capacity(
        program,
        time,
        capacity,
    )
    ring = (
        (4 if program.box else 0)
        + (0 if capacity == maximum_particles else 2)
        + (1 if program.reverse else 0)
    )
    return start, count, ring, shader_time


def advance_particle(
    program: ParticleProgram,
    state: ParticleState,
    age: float,
    matrix: list[float],
) -> None:
    a0 = f32(f32(matrix[0] + matrix[4]) + matrix[8])
    a1 = f32(f32(matrix[1] + matrix[5]) + matrix[9])
    a2 = f32(f32(matrix[2] + matrix[6]) + matrix[10])
    norm = f32(math.sqrt(f32(f32(f32(a0 * a0) + f32(a1 * a1)) + f32(a2 * a2))))
    _advance_emission(program, state, age)
    if not state.updated:
        state.previous_matrix[:] = matrix
        state.updated = True
    else:
        state.previous_matrix, state.matrix = state.matrix, state.previous_matrix
    state.matrix[:] = matrix
    state.time = f32(f32(program.time_offset) + age)
    state.scale = f32(norm / f32(math.sqrt(3)))
    _advance_births(program, state)


def particle_frame_parameters(
    program: ParticleProgram,
    state: ParticleState,
    shader_time: float,
    color: int,
) -> list[float]:
    out = list(program.parameters)
    out[20:24] = state.rotation
    out[0] = shader_time
    out[16] = f32(((color >> 16) & 255) / 255)
    out[17] = f32(((color >> 8) & 255) / 255)
    out[18] = f32((color & 255) / 255)
    out[19] = f32((color >> 24) / 255)
    out[208:216] = [0.0] * 8
    for index in range(state.interval_count):
        out[208 + index * 2] = f32(state.intervals[index * 2] - state.time)
        out[209 + index * 2] = f32(state.intervals[index * 2 + 1] - state.time)
    out[224:227] = [0.0] * 3
    out[228:231] = [1_000_000_000.0] * 3
    out[232:235] = [0.0] * 3
    out[227] = program.minimum_distance
    out[231] = program.maximum_distance
    out[223] = state.scale
    return out


__all__ = [
    "AnimationState",
    "EffectCamera",
    "EffectStreams",
    "MotionState",
    "ParticleProgram",
    "ParticleState",
    "advance_animation",
    "advance_effect_random",
    "advance_particle",
    "create_animation",
    "create_particle_state",
    "evaluate_curve",
    "next31",
    "next_particle_random",
    "next_particle_state",
    "particle_draw_range",
    "particle_frame_parameters",
    "random_scalar",
    "read_particle_program",
]
