"""落雪 ``effects/eval/particleBirth.native.test.ts`` 的逐向量移植。"""

from __future__ import annotations


def _imports():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        effects_math as math,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        effects_animation as animation,
    )

    return animation, math


def _program(**overrides):
    animation, _math = _imports()
    parameters = [0.0] * 236
    parameters[2] = 2.0
    values = {
        "rate": 4.0,
        "capacity": 20,
        "lifetime": 2.0,
        "time_offset": 0,
        "emit_mode": 0,
        "emit_limit": 0.0,
        "initially_emitting": True,
        "property": 1,
        "reverse": False,
        "box": False,
        "minimum_distance": 0.0,
        "maximum_distance": 1_000_000_000.0,
        "parameters": parameters,
    }
    values.update(overrides)
    return animation.ParticleProgram(**values)


def _transform(x: float, rotated: bool = False) -> list[float]:
    _animation, math = _imports()
    matrix = list(math.identity())
    if rotated:
        matrix[0], matrix[1] = 0.0, 1.0
        matrix[4], matrix[5] = -1.0, 0.0
    matrix[12] = x
    return matrix


def test_particle_births_match_native_vectors_including_reversed_draw_ring():
    animation, _math = _imports()
    expected = [
        [12, 0, 32767],
        [17, 6392, 32137],
        [22, 12539, 30272],
        [27, 18204, 27244],
        [32, 23169, 23169],
        [37, 23169, 23169],
        [42, 23169, 23169],
        [47, 23169, 23169],
    ]
    for reverse in (False, True):
        program = _program(reverse=reverse)
        state, _next_stream = animation.create_particle_state(program, 1, 20)
        animation.advance_particle(program, state, 0, _transform(12))
        animation.advance_particle(program, state, 1, _transform(12))
        animation.advance_particle(program, state, 2, _transform(32, True))
        animation.advance_particle(program, state, 3, _transform(52, True))
        start, count, _ring, _shader_time = animation.particle_draw_range(
            program,
            state.time,
            20,
        )
        assert (start, count) == ((28, 8) if reverse else (4, 8))
        assert state.births is not None
        rows = [
            [
                state.births[(start + index) * 7],
                round(state.births[(start + index) * 7 + 5] * 32767),
                round(state.births[(start + index) * 7 + 6] * 32767),
            ]
            for index in range(count)
        ]
        assert rows == (list(reversed(expected)) if reverse else expected)


def test_stage_4801_initializes_the_full_first_birth_batch():
    animation, math = _imports()
    program = _program(
        rate=1.0,
        capacity=1000,
        lifetime=60.0,
        time_offset=500,
        box=True,
    )
    state, _next_stream = animation.create_particle_state(program, 1)
    matrix = list(math.identity())
    matrix[12:15] = [11.0, 22.0, 33.0]
    animation.advance_particle(program, state, 0, matrix)
    start, count, _ring, _shader_time = animation.particle_draw_range(
        program,
        state.time,
        10_000,
    )
    assert (start, count, state.birth_cursor, state.birth_wrapped) == (
        440,
        60,
        500,
        0,
    )
    assert state.births is not None
    for index in range(start, start + count):
        assert state.births[index * 7 : index * 7 + 7] == [
            11.0,
            22.0,
            33.0,
            0.0,
            0.0,
            0.0,
            1.0,
        ]


def test_draw_ring_keeps_native_contents_across_capacity_boundary():
    animation, math = _imports()
    expected = [
        [40, 42.5, 45, 47.5, 50, 52.5, 55, 57.5],
        [50, 52.5, 55, 57.5, 60, 62.5, 65, 67.5],
    ]
    for reverse in (False, True):
        program = _program(reverse=reverse)
        state, _next_stream = animation.create_particle_state(program, 1, 20)
        matrix = list(math.identity())
        animation.advance_particle(program, state, 0, matrix)
        for age in range(1, 8):
            matrix[12] = age * 10.0
            animation.advance_particle(program, state, age, matrix)
            if age < 6:
                continue
            start, count, _ring, _shader_time = animation.particle_draw_range(
                program,
                state.time,
                20,
            )
            assert state.births is not None
            rows = [state.births[(start + index) * 7] for index in range(count)]
            row = expected[age - 6]
            assert rows == (list(reversed(row)) if reverse else row)
