"""落雪 ``render/frameHost.test.ts`` 的 Python 语义移植。"""

from __future__ import annotations

from types import SimpleNamespace
from dataclasses import dataclass

import pytest


class _Object:
    def __init__(self, ident: int) -> None:
        self.ident = ident


class _Recorder:
    READ_FRAMEBUFFER_BINDING = 0x8CAA
    DRAW_FRAMEBUFFER_BINDING = 0x8CA6
    SCISSOR_TEST = 0x0C11
    FRAMEBUFFER = 0x8D40
    DEPTH_BITS = 0x0D56
    STENCIL_BITS = 0x0D57
    TEXTURE_2D = 0x0DE1
    DEPTH24_STENCIL8 = 0x88F0
    DEPTH_STENCIL = 0x84F9
    UNSIGNED_INT_24_8 = 0x84FA
    TEXTURE_BASE_LEVEL = 0x813C
    TEXTURE_MAX_LEVEL = 0x813D
    DRAW_FRAMEBUFFER = 0x8CA9
    DEPTH_STENCIL_ATTACHMENT = 0x821A
    NONE = 0
    FRAMEBUFFER_COMPLETE = 0x8CD5
    DEPTH_BUFFER_BIT = 0x0100
    NEAREST = 0x2600
    TEXTURE_BINDING_2D = 0x8069
    READ_FRAMEBUFFER = 0x8CA8
    TEXTURE_WRAP_S = 0x2802
    TEXTURE_WRAP_T = 0x2803
    TEXTURE_MIN_FILTER = 0x2801
    TEXTURE_MAG_FILTER = 0x2800
    REPEAT = 0x2901

    def __init__(self) -> None:
        self.log: list[tuple[str, tuple[object, ...]]] = []
        self.read_binding: object | None = None
        self.draw_binding: object | None = None
        self.texture_binding: object | None = None
        self.scissor = False
        self.next_object = 0
        self.fail_status = 0
        self.canvas: object | None = None

    def _call(self, name: str, *args: object) -> None:
        self.log.append((name, args))

    def _object(self) -> _Object:
        self.next_object += 1
        return _Object(self.next_object)

    def create_texture(self) -> _Object:
        return self._object()

    def create_sampler(self) -> _Object:
        return self._object()

    def create_framebuffer(self) -> _Object:
        return self._object()

    def disable(self, capability: int) -> None:
        self._call("disable", capability)
        if capability == self.SCISSOR_TEST:
            self.scissor = False

    def enable(self, capability: int) -> None:
        self._call("enable", capability)
        if capability == self.SCISSOR_TEST:
            self.scissor = True

    def is_enabled(self, capability: int) -> bool:
        return capability == self.SCISSOR_TEST and self.scissor

    def color_mask(self, *values: bool) -> None:
        self._call("color_mask", *values)

    def clear_color(self, *values: float) -> None:
        self._call("clear_color", *values)

    def clear(self, mask: int) -> None:
        self._call("clear", mask)

    def viewport(self, *values: int) -> None:
        self._call("viewport", *values)

    def depth_mask(self, value: bool) -> None:
        self._call("depth_mask", value)

    def clear_depth(self, value: float) -> None:
        self._call("clear_depth", value)

    def stencil_mask(self, value: int) -> None:
        self._call("stencil_mask", value)

    def clear_stencil(self, value: int) -> None:
        self._call("clear_stencil", value)

    def get_parameter(self, name: int) -> object | None:
        if name == self.READ_FRAMEBUFFER_BINDING:
            return self.read_binding
        if name == self.DRAW_FRAMEBUFFER_BINDING:
            return self.draw_binding
        if name == self.TEXTURE_BINDING_2D:
            return self.texture_binding
        if name == self.DEPTH_BITS:
            return 24
        if name == self.STENCIL_BITS:
            return 8
        raise AssertionError(f"unexpected parameter {name}")

    def bind_framebuffer(self, target: int, framebuffer: object | None) -> None:
        self._call("bind_framebuffer", target, framebuffer)
        if target == self.FRAMEBUFFER:
            self.read_binding = framebuffer
            self.draw_binding = framebuffer
        elif target == self.READ_FRAMEBUFFER:
            self.read_binding = framebuffer
        else:
            self.draw_binding = framebuffer

    def bind_texture(self, target: int, texture: object | None) -> None:
        self._call("bind_texture", target, texture)
        self.texture_binding = texture

    def sampler_parameteri(self, sampler: object, name: int, value: int) -> None:
        self._call("sampler_parameteri", sampler, name, value)

    def tex_image_2d(self, *values: object) -> None:
        self._call("tex_image_2d", *values)

    def tex_parameteri(self, *values: object) -> None:
        self._call("tex_parameteri", *values)

    def framebuffer_texture_2d(self, *values: object) -> None:
        self._call("framebuffer_texture_2d", *values)

    def draw_buffers(self, buffers: list[int]) -> None:
        self._call("draw_buffers", tuple(buffers))

    def check_framebuffer_status(self, target: int) -> int:
        self._call("check_framebuffer_status", target)
        if self.fail_status:
            self.fail_status -= 1
            return 0
        return self.FRAMEBUFFER_COMPLETE

    def blit_framebuffer(self, *values: object) -> None:
        self._call("blit_framebuffer", *values)

    def delete_texture(self, texture: object) -> None:
        self._call("delete_texture", texture)

    def delete_sampler(self, sampler: object) -> None:
        self._call("delete_sampler", sampler)

    def delete_framebuffer(self, framebuffer: object) -> None:
        self._call("delete_framebuffer", framebuffer)


class _Canvas:
    def __init__(self, width: int, height: int, gl: _Recorder) -> None:
        self.width = width
        self.height = height
        self._gl = gl
        gl.canvas = self

    def get_context(self, kind: str, attributes: dict[str, bool]) -> _Recorder:
        assert kind == "webgl2"
        assert attributes == {
            "alpha": False,
            "antialias": False,
            "depth": True,
            "stencil": True,
            "premultiplied_alpha": False,
        }
        return self._gl


@dataclass(slots=True)
class _Draw:
    pass_index: int
    key: int
    depth: float
    action: object
    requires_depth_snapshot: bool = False
    source: object | None = None

    def draw(self, context):
        return self.action(context)


def _host(width: int = 640, height: int = 360):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.frame_host import (
        SpeedOption,
        FrameHostOptions,
        create_frame_host,
    )

    gl = _Recorder()
    canvas = _Canvas(width, height, gl)
    identity = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]

    def evaluate(_width: int, _height: int) -> SimpleNamespace:
        return SimpleNamespace(
            viewport=(width, height),
            view=identity,
            projection=identity,
            view_projection=identity,
            eye=(0.0, 0.0, 0.0),
            up=(0.0, 1.0, 0.0),
            stage_environment=None,
        )

    options = FrameHostOptions(
        canvas=canvas,
        environment=SimpleNamespace(fpcw=0x037F, mxcsr=0x1F80),
        speed_options=(SpeedOption("0", "1"), SpeedOption("4", "1.5")),
        evaluate_camera=evaluate,
    )
    return create_frame_host(options), gl, canvas, options, evaluate


def _entry(label: str, order: list[str], **overrides) -> _Draw:
    values = {
        "pass_index": 16,
        "key": 1,
        "depth": 1.0,
        "action": lambda _context: (order.append(label), {"draws": 1})[1],
    }
    values.update(overrides)
    return _Draw(**values)


def test_frame_host_clear_and_camera_environment_contract():
    host, gl, _canvas, _options, evaluate = _host()
    environment = SimpleNamespace(
        eye=(0, 57, 44),
        target=(0, 0, 0),
        up=(0, 1, 0),
        fov_code=9000,
    )

    def evaluate_with_environment(width: int, height: int) -> SimpleNamespace:
        base = evaluate(width, height)
        return SimpleNamespace(
            viewport=base.viewport,
            view=base.view,
            projection=base.projection,
            view_projection=base.view_projection,
            eye=base.eye,
            up=base.up,
            stage_environment=environment,
        )

    host.options = host.options.__class__(
        canvas=host.options.canvas,
        environment=host.options.environment,
        speed_options=host.options.speed_options,
        evaluate_camera=evaluate_with_environment,
    )
    assert host.read_camera().stage_environment is environment

    gl.log.clear()
    host.render(0, 0)
    assert gl.log == [
        ("disable", (0x0C11,)),
        ("color_mask", (True, True, True, True)),
        ("clear_color", (0.0, 0.0, 0.0, 0.0)),
        ("clear", (0x4000,)),
        ("viewport", (0, 0, 640, 360)),
        ("disable", (0x0C11,)),
        ("depth_mask", (True,)),
        ("clear_depth", (1.0,)),
        ("stencil_mask", (255,)),
        ("clear_stencil", (0,)),
        ("clear", (0x0500,)),
    ]


def test_frame_host_background_history_and_callback_order():
    host, _gl, _canvas, _options, _evaluate = _host()
    resets: list[bool] = []
    order: list[str] = []
    ready = False

    def background(seconds, presentation, reset, _take_effects):
        resets.append(reset)
        order.append(f"background {seconds} {presentation.canvas.width}")
        return ready

    host.set_background_renderer(background)
    host.set_external_note_renderer(
        lambda input: SimpleNamespace(
            entries=[_entry(f"notes {input.seconds}", order)],
            notes=1,
            field_effects=None,
        )
    )
    first = host.render(10, 0)
    assert first.background_drawn is False
    ready = True
    host.render(10, 0)
    host.render(10, 0)
    host.reset_background_history()
    host.render(10, 0)
    host.render(10, 0)
    assert resets == [True, True, False, True, False]
    assert order[:2] == ["background 10.0 640", "notes 10.0"]
    host.dispose()
    with pytest.raises(RuntimeError):
        host.reset_background_history()


def test_frame_host_passes_music_and_chart_times_and_effect_camera():
    host, _gl, _canvas, _options, _evaluate = _host()
    order: list[str] = []
    host.set_background_renderer(
        lambda seconds, *_args: (order.append(f"background {seconds}"), True)[1]
    )
    host.set_external_note_renderer(
        lambda input: SimpleNamespace(
            entries=[_entry(f"notes {input.seconds}", order)],
            notes=1,
            field_effects=(),
        )
    )
    host.render(2.5, 0, 2.4)
    host.render(0, 0, -0.02)
    assert order == [
        "background 2.5",
        "notes 2.4",
        "background 0.0",
        "notes -0.02",
    ]
    with pytest.raises(ValueError, match="音乐时间"):
        host.render(-1, 0)
    effect_camera = host.read_effect_camera()
    assert effect_camera.position == (0.0, 0.0, 0.0)
    assert effect_camera.up == (0.0, 1.0, 0.0)


def test_frame_host_pass_order_ties_and_counts():
    host, _gl, _canvas, _options, _evaluate = _host()
    order: list[str] = []
    host.set_scenery(
        lambda *_args: [_entry("field", order, pass_index=16, key=3, depth=2.0)]
    )
    host.set_external_note_renderer(
        lambda _input: SimpleNamespace(
            entries=(
                _entry("p24", order, pass_index=24),
                _entry("p16-a", order, pass_index=16, key=2),
                _entry("p8", order, pass_index=8, depth=3.0),
                _entry("p16-b", order, pass_index=16, key=1, depth=5.0),
                _entry("p4", order, pass_index=4, depth=0.0),
                _entry("p16-c", order, pass_index=16, key=2, depth=9.0),
                _entry("n1", order, key=3, depth=2.0),
                _entry("n2", order, key=3, depth=2.0),
            ),
            notes=7,
            field_effects=None,
        )
    )
    result = host.render(0, 0)
    assert order == [
        "p4",
        "p8",
        "p16-b",
        "p16-c",
        "p16-a",
        "field",
        "n1",
        "n2",
        "p24",
    ]
    assert result.draws == 9
    assert result.notes == 7


def test_frame_host_field_effects_are_taken_by_background_once():
    host, _gl, _canvas, _options, _evaluate = _host()
    order: list[str] = []

    def background(_seconds, _presentation, _reset, take_effects):
        effects = take_effects()
        assert effects is not None
        assert (
            effects.draw(
                effects.entries[0],
                SimpleNamespace(depth=None),
            )
            == 2
        )
        order.append("background")
        return True

    host.set_background_renderer(background)
    host.set_external_note_renderer(
        lambda _input: SimpleNamespace(
            entries=[_entry("note", order)],
            notes=1,
            field_effects=[
                _entry(
                    "effect",
                    order,
                    action=lambda _context: (order.append("effect"), {"draws": 2})[1],
                )
            ],
        )
    )
    result = host.render(0, 0)
    assert order == ["effect", "background", "note"]
    assert result.draws == 3
    assert result.background_drawn is True


def test_frame_host_depth_snapshot_once_shared_and_sequence_reset():
    host, gl, _canvas, _options, _evaluate = _host()
    seen: list[object | None] = []
    sequence: list[int] = []
    host.set_external_note_renderer(
        lambda _input: SimpleNamespace(
            entries=[
                _Draw(
                    8,
                    1,
                    1.0,
                    lambda context: (
                        seen.append(context.depth),
                        sequence.append(
                            host.with_presentation(
                                lambda presentation: presentation.execution_sequence
                            )
                        ),
                        {"draws": 1},
                    )[2],
                ),
                _Draw(
                    16,
                    1,
                    1.0,
                    lambda context: (
                        seen.append(context.depth),
                        sequence.append(
                            host.with_presentation(
                                lambda presentation: presentation.execution_sequence
                            )
                        ),
                        {"draws": 1},
                    )[2],
                    requires_depth_snapshot=True,
                ),
                _Draw(
                    24,
                    1,
                    1.0,
                    lambda context: (
                        seen.append(context.depth),
                        {"draws": 1},
                    )[1],
                ),
            ],
            notes=0,
            field_effects=None,
        )
    )
    host.render(0, 0)
    blits = [value for name, value in gl.log if name == "blit_framebuffer"]
    assert len(blits) == 1
    assert seen[0] is None
    assert seen[1] is not None
    assert seen[2] is seen[1]
    assert sequence[1] > sequence[0]

    for name, args in gl.log:
        if name == "sampler_parameteri" and args[1] in {
            gl.TEXTURE_MIN_FILTER,
            gl.TEXTURE_MAG_FILTER,
        }:
            assert args[2] == gl.NEAREST


def test_frame_host_snapshot_failure_retries_and_disposes_objects():
    host, gl, _canvas, _options, _evaluate = _host()
    gl.fail_status = 1
    host.set_external_note_renderer(
        lambda _input: SimpleNamespace(
            entries=[
                _Draw(
                    16,
                    1,
                    1.0,
                    lambda _context: {"draws": 1},
                    requires_depth_snapshot=True,
                )
            ],
            notes=1,
            field_effects=None,
        )
    )
    with pytest.raises(RuntimeError, match="帧缓冲不完整"):
        host.render(0, 0)
    host.render(0, 0)
    assert len([x for x in gl.log if x[0] == "blit_framebuffer"]) == 1
    host.dispose()
    assert [name for name, _ in gl.log if name.startswith("delete")] == [
        "delete_framebuffer",
        "delete_texture",
        "delete_sampler",
    ]


def test_frame_host_presentation_sequence_and_validation():
    host, _gl, _canvas, _options, _evaluate = _host()
    seen: list[int] = []
    source = object()

    def sample(_context):
        seen.append(
            host.with_presentation(lambda presentation: presentation.execution_sequence)
        )
        return {"draws": 1}

    host.set_external_note_renderer(
        lambda _input: SimpleNamespace(
            entries=[
                _Draw(16, 1, 1.0, sample, source=source),
                _Draw(16, 1, 1.0, sample, source=source),
                _Draw(16, 1, 1.0, sample, source=object()),
                _Draw(16, 1, 1.0, sample, source=source),
            ],
            notes=4,
            field_effects=None,
        )
    )
    host.render(0, 0)
    assert seen[1] == seen[0]
    assert seen[2] > seen[1]
    assert seen[3] > seen[2]
    before = host.with_presentation(lambda p: p.execution_sequence)
    host.with_presentation(lambda p: p.mark_external_bindings_unknown())
    assert host.with_presentation(lambda p: p.execution_sequence) == before + 1

    with pytest.raises(ValueError, match="流速"):
        host.render(0, 9)
    for overrides, message in (
        ({"pass_index": 5}, "不支持的绘制 pass"),
        ({"key": 0x10000}, "绘制键"),
        ({"depth": 0.1}, "binary32"),
        ({"pass_index": 12, "requires_depth_snapshot": True}, "深度快照"),
    ):
        host.set_external_note_renderer(
            lambda _input, values=overrides: SimpleNamespace(
                entries=[_entry("x", [], **values)],
                notes=0,
                field_effects=None,
            )
        )
        with pytest.raises(ValueError, match=message):
            host.render(0, 0)
    host.dispose()
    with pytest.raises(RuntimeError):
        host.render(0, 0)
