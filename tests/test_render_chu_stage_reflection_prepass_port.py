"""Stage reflection 同帧离屏预 pass 的执行顺序测试。"""

from __future__ import annotations


def _draw(label, reflection=None):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu import (
        StageGpuDraw,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        compile_device_state,
    )

    commands = (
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
        (24, 0),
        (25, 5),
        (7, 1),
        (14, 0),
        (23, 4),
        (195, 0x80000000),
        (175, 0x80000000),
        (52, 0),
        (22, 1),
        (174, 0),
        (168, 15),
        (8, 3),
    )
    return StageGpuDraw(
        label=label,
        pass_index=16,
        key=0x8000,
        depth=0.0,
        program=object(),
        state=compile_device_state(commands, label),
        executor=lambda _context: None,
        reflection=reflection,
    )


def test_prepare_frame_executes_mirror_pass_before_returning_main_draws():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu import (
        StageGpuFrame,
        StageMirrorPass,
        StageGpuRenderer,
        StageReflectionBinding,
    )

    events: list[object] = []

    class Target:
        def begin(self, width, height, hdr=False):
            events.append(("begin", width, height, hdr))
            return "reflection-texture"

        def finish(self):
            events.append("finish")

        def dispose(self):
            events.append("dispose")

    renderer = object.__new__(StageGpuRenderer)
    renderer._reflection_target = Target()
    renderer.draw = lambda draw, **kwargs: events.append(
        ("draw", draw.label, draw.mirror, draw.mirror_clip_plane)
    )
    main = _draw(
        "main",
        StageReflectionBinding("previous-texture", 7),
    )
    mirror_draw = _draw("mirror-caster")
    prepared = renderer.prepare_frame(
        StageGpuFrame(
            draws=(main,),
            mirror=StageMirrorPass(
                (0.0, 1.0, 0.0, 0.0),
                (mirror_draw,),
                width=32,
                height=16,
                hdr=True,
            ),
        ),
        width=128,
        height=128,
    )
    assert events == [
        ("begin", 32, 16, True),
        ("draw", "mirror-caster", True, (0.0, 1.0, 0.0, 0.0)),
        "finish",
    ]
    assert len(prepared) == 1
    assert prepared[0].label == "main"
    assert not prepared[0].mirror
    assert prepared[0].reflection == StageReflectionBinding(
        "reflection-texture",
        7,
    )


def test_prepare_frame_captures_mirror_target_snapshots_at_pass_boundaries():
    from dataclasses import replace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu import (
        StageGpuFrame,
        StageMirrorPass,
        StageGpuRenderer,
    )

    events: list[object] = []

    class Target:
        def begin(self, width, height, hdr=False):
            events.append(("begin", width, height, hdr))
            return "reflection-texture"

        def finish(self):
            events.append("finish")

        def dispose(self):
            events.append("dispose")

    renderer = object.__new__(StageGpuRenderer)
    renderer._reflection_target = Target()

    def depth_capture(width: int, height: int):
        events.append(("depth", width, height))
        return "mirror-depth"

    def color_capture():
        events.append("color")
        return "mirror-color"

    renderer._capture_mirror_depth = depth_capture
    renderer._capture_mirror_color = color_capture
    renderer.draw = lambda draw, **kwargs: events.append(
        (
            "draw",
            draw.label,
            kwargs["depth"],
            kwargs["color"],
        )
    )
    under = _draw("under")
    early = _draw("early")
    depth_reader = replace(
        _draw("depth-reader"),
        requires_depth_snapshot=True,
    )
    color_reader = replace(
        _draw("color-reader"),
        requires_color_snapshot=True,
    )
    draws = (
        replace(early, pass_index=16, key=0x10),
        replace(color_reader, pass_index=16, key=0x30),
        replace(depth_reader, pass_index=16, key=0x20),
        replace(under, pass_index=4, key=0x100),
    )
    prepared = renderer.prepare_frame(
        StageGpuFrame(
            draws=(_draw("main"),),
            mirror=StageMirrorPass(
                (0.0, 1.0, 0.0, 0.0),
                draws,
                width=64,
                height=32,
                hdr=True,
            ),
        ),
        width=128,
        height=128,
        depth="main-depth",
        color="main-color",
    )

    assert events == [
        ("begin", 64, 32, True),
        ("draw", "under", None, None),
        ("depth", 64, 32),
        ("draw", "early", "mirror-depth", None),
        ("draw", "depth-reader", "mirror-depth", None),
        "color",
        ("draw", "color-reader", "mirror-depth", "mirror-color"),
        "finish",
    ]
    assert len(prepared) == 1
