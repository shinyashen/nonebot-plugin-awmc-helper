"""落雪 ``gpu/deviceState.test.ts`` 的语义移植。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

BASE = [
    (27, 1),
    (206, 0),
    (171, 1),
    (19, 5),
    (20, 6),
    (209, 1),
    (207, 1),
    (208, 1),
    (193, 0xFF000000),
    (15, 0),
    (24, 25),
    (25, 5),
    (7, 1),
    (14, 0),
    (23, 4),
    (195, 0x80000000),
    (175, 0x80000000),
    (52, 0),
    (22, 2),
    (174, 0),
    (168, 15),
    (8, 3),
]


def _with(state: int, value: int):
    return [*BASE, (state, value)]


def _without(state: int):
    return [item for item in BASE if item[0] != state]


class FakeTarget:
    DEPTH_TEST = 1
    BLEND = 2
    CULL_FACE = 3
    CCW = 4
    BACK = 5
    FRONT = 6
    NEVER = 10
    LESS = 11
    EQUAL = 12
    LEQUAL = 13
    GREATER = 14
    NOTEQUAL = 15
    GEQUAL = 16
    ALWAYS = 17
    ZERO = 20
    ONE = 21
    SRC_COLOR = 22
    ONE_MINUS_SRC_COLOR = 23
    SRC_ALPHA = 24
    ONE_MINUS_SRC_ALPHA = 25
    DST_ALPHA = 26
    ONE_MINUS_DST_ALPHA = 27
    DST_COLOR = 28
    ONE_MINUS_DST_COLOR = 29
    SRC_ALPHA_SATURATE = 30
    FUNC_ADD = 40
    FUNC_SUBTRACT = 41
    FUNC_REVERSE_SUBTRACT = 42
    MIN = 43
    MAX = 44

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.held: dict[str, object] = {}
        self.uniforms: dict[int, dict[str, float | int]] = {}
        self.active = 0

    def enable(self, capability: int) -> None:
        self.calls.append(f"enable {capability}")
        self.held[f"cap{capability}"] = True

    def disable(self, capability: int) -> None:
        self.calls.append(f"disable {capability}")
        self.held[f"cap{capability}"] = False

    def depth_mask(self, flag: bool) -> None:
        self.calls.append(f"depthMask {str(flag).lower()}")
        self.held["depthMask"] = flag

    def depth_func(self, function: int) -> None:
        self.calls.append(f"depthFunc {function}")
        self.held["depthFunc"] = function

    def blend_func_separate(self, *values: int) -> None:
        self.calls.append(
            "blendFuncSeparate " + ",".join(str(value) for value in values)
        )
        self.held["blendFunc"] = values

    def blend_equation_separate(self, *values: int) -> None:
        self.calls.append(
            "blendEquationSeparate " + ",".join(str(value) for value in values)
        )
        self.held["blendEquation"] = values

    def blend_color(self, *values: float) -> None:
        self.calls.append("blendColor " + ",".join(str(value) for value in values))
        self.held["blendColor"] = values

    def front_face(self, mode: int) -> None:
        self.calls.append("frontFace")

    def cull_face(self, mode: int) -> None:
        self.calls.append(f"cullFace {mode}")
        self.held["cullFace"] = mode

    def color_mask(self, *values: bool) -> None:
        self.calls.append(
            "colorMask " + ",".join(str(value).lower() for value in values)
        )
        self.held["colorMask"] = values

    def uniform1f(self, location, value: float) -> None:
        name = getattr(location, "name", "<null>")
        rendered = "0" if value == 0 else str(value)
        self.calls.append(f"uniform1f {name} {rendered}")
        self.uniforms.setdefault(self.active, {})[name] = value

    def uniform1i(self, location, value: int) -> None:
        name = getattr(location, "name", "<null>")
        self.calls.append(f"uniform1i {name} {value}")
        self.uniforms.setdefault(self.active, {})[name] = value


LOCATIONS = {
    name: SimpleNamespace(name=name)
    for name in (
        "uDepthBias",
        "uAlphaTestEnabled",
        "uAlphaFunc",
        "uAlphaRef",
    )
}


def test_compile_accepts_complete_and_rejects_missing_or_invalid_states():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        DeviceStateError,
        compile_device_state,
    )

    compile_device_state(BASE, "test")
    with pytest.raises(DeviceStateError, match="render state 22 is missing"):
        compile_device_state(_without(22), "test")
    cases = [
        (52, 1, "stencil"),
        (174, 1, "scissor"),
        (8, 2, "solid fill"),
        (175, 0x80000001, "slope"),
        (181, 2, "multisample"),
        (999, 1, "not supported"),
        (19, 12, "blend factor"),
        (22, 4, "cull mode"),
        (168, -1, "invalid value"),
    ]
    for state, value, message in cases:
        with pytest.raises(DeviceStateError, match=message):
            compile_device_state(_with(state, value), "test")


def test_apply_uses_diff_cache_cull_alpha_separate_and_invalidate():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        create_device_state,
        compile_device_state,
    )

    target = FakeTarget()
    device = create_device_state(target)
    program = object()
    state = compile_device_state(BASE, "test")
    device.apply(state, program, LOCATIONS)
    assert "enable 1" in target.calls
    assert "depthMask false" in target.calls
    assert "depthFunc 13" in target.calls
    assert "enable 2" in target.calls
    assert "blendFuncSeparate 24,25,24,25" in target.calls
    assert "blendEquationSeparate 40,40" in target.calls
    assert "enable 3" in target.calls
    assert "cullFace 5" in target.calls
    assert "colorMask true,true,true,true" in target.calls
    assert "uniform1f uAlphaRef 0.09803921568627451" in target.calls

    target.calls.clear()
    device.apply(state, program, LOCATIONS)
    assert target.calls == []

    next_state = compile_device_state(
        [(st, 3 if st == 22 else value) for st, value in BASE],
        "next",
    )
    device.apply(next_state, program, LOCATIONS)
    assert target.calls == ["enable 3", "frontFace", "cullFace 6"]

    target2 = FakeTarget()
    tracker2 = create_device_state(target2)
    cull_off = compile_device_state(
        [(st, 1 if st == 22 else value) for st, value in BASE],
        "off",
    )
    tracker2.apply(cull_off, object(), LOCATIONS)
    assert "disable 3" in target2.calls
    assert not any(call.startswith("cullFace") for call in target2.calls)

    target3 = FakeTarget()
    tracker3 = create_device_state(target3)
    separated = compile_device_state(
        [(st, 1 if st == 206 else 2 if st == 207 else value) for st, value in BASE],
        "separate",
    )
    tracker3.apply(separated, object(), LOCATIONS)
    assert "blendFuncSeparate 24,25,21,20" in target3.calls

    target3.calls.clear()
    tracker3.invalidate()
    tracker3.apply(separated, object(), LOCATIONS)
    assert "enable 1" in target3.calls
    assert "uniform1i uAlphaFunc 5" in target3.calls


def test_uniform_upload_per_program_validation_and_other_tracker():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        DeviceStateError,
        create_device_state,
        compile_device_state,
        assert_device_uniforms,
    )

    target = FakeTarget()
    device = create_device_state(target)
    state = compile_device_state(BASE, "test")
    first = object()
    second = object()
    device.apply(state, first, LOCATIONS)
    target.calls.clear()
    target.active = id(second)
    device.apply(state, second, LOCATIONS)
    assert [call for call in target.calls if call.startswith("uniform")] == [
        "uniform1f uDepthBias 0",
        "uniform1i uAlphaTestEnabled 0",
        "uniform1i uAlphaFunc 5",
        "uniform1f uAlphaRef 0.09803921568627451",
    ]

    alpha = compile_device_state(
        [(st, 1 if st == 15 else value) for st, value in BASE],
        "alpha",
    )
    missing = {**LOCATIONS, "uAlphaRef": None}
    with pytest.raises(DeviceStateError, match="alpha test uniforms"):
        assert_device_uniforms(alpha, missing, "test")
    biased = compile_device_state(
        [(st, 0x3F800000 if st == 195 else value) for st, value in BASE],
        "biased",
    )
    no_bias = {**LOCATIONS, "uDepthBias": None}
    with pytest.raises(DeviceStateError, match="depth bias uniform"):
        assert_device_uniforms(biased, no_bias, "test")
    assert_device_uniforms(compile_device_state(BASE, "base"), no_bias, "test")

    shared = FakeTarget()
    tracker_a = create_device_state(shared)
    tracker_b = create_device_state(shared)
    state_a = compile_device_state(BASE, "a")
    state_b = compile_device_state(
        [(st, 3 if st == 22 else value) for st, value in BASE],
        "b",
    )
    tracker_a.apply(state_a, object(), LOCATIONS)
    tracker_b.apply(state_b, object(), LOCATIONS)
    shared.calls.clear()
    tracker_a.apply(state_a, object(), LOCATIONS)
    assert "cullFace 5" in shared.calls


def test_stateful_random_sequence_preserves_applied_device_state():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        create_device_state,
        compile_device_state,
    )

    seed = 3

    def next_random() -> float:
        nonlocal seed
        seed = (seed * 1664525 + 1013904223) & 0xFFFFFFFF
        return seed / 0x100000000

    variants = []
    for index in range(8):
        commands = []
        for state, value in BASE:
            if state == 22:
                value = 1 + (index % 3)
            elif state == 23:
                value = 1 + ((index * 3) % 8)
            elif state == 14:
                value = index & 1
            elif state == 168:
                value = (index * 5) & 15
            elif state == 20:
                value = 1 + (index % 11)
            elif state == 27:
                value = (index >> 1) & 1
            elif state == 195:
                value = 0x80000000 if index < 4 else 0x3F800000
            commands.append((state, value))
        variants.append(compile_device_state(commands, f"v{index}"))
    targets = [FakeTarget(), FakeTarget()]
    programs = [(object(), object(), object()), (object(), object())]
    trackers = [create_device_state(target) for target in targets]
    for _ in range(500):
        roll = next_random()
        if roll < 0.1:
            trackers[int(next_random() * 2)].invalidate()
            continue
        which = int(next_random() * 2)
        state = variants[int(next_random() * len(variants))]
        program_number = int(next_random() * len(programs[which]))
        program = programs[which][program_number]
        target = targets[which]
        target.active = id(program)
        trackers[which].apply(state, program, LOCATIONS)
        values = state.values
        separate = values[206] != 0

        def factor(slot: int) -> int:
            return 20 + int(values[slot]) - 1

        assert target.held["cap1"] is (values[7] != 0)
        assert target.held["depthMask"] is (values[14] != 0)
        assert target.held["depthFunc"] == 10 + int(values[23]) - 1
        assert target.held["cap2"] is (values[27] != 0)
        assert target.held["blendFunc"] == (
            factor(19),
            factor(20),
            factor(207) if separate else factor(19),
            factor(208) if separate else factor(20),
        )
        assert target.held["blendEquation"] == (
            40 + int(values[171]) - 1,
            40 + int(values[209] if separate else values[171]) - 1,
        )
        assert target.held["cap3"] is (values[22] != 1)
        mask = int(values[168])
        assert target.held["colorMask"] == (
            bool(mask & 1),
            bool(mask & 2),
            bool(mask & 4),
            bool(mask & 8),
        )
