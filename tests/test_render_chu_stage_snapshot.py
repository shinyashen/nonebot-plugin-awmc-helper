# ruff: noqa: E501
"""Stage snapshot rewind、对象克隆与帧间显示插值测试。"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest


def _scene(*, class_state=None, nodes=None, held_states=None):
    nodes_map = {} if nodes is None else dict(nodes)
    return SimpleNamespace(
        tick=0,
        failure=None,
        traversal_clock=SimpleNamespace(frame_phase=0),
        top=SimpleNamespace(
            flags=0x15,
            children=[],
            graveyard=[],
            controller=None,
            before=[],
            state_motions=[],
            after=[],
        ),
        class_state={} if class_state is None else class_state,
        options=SimpleNamespace(
            nodes=nodes_map,
            held_states={} if held_states is None else held_states,
        ),
    )


def _finish(behavior, callback):
    behavior.finish_step = callback
    return behavior


def test_rewind_keeps_motion_state_in_checkpoints_and_held_displays_only():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_snapshot import (
        create_stage_rewind,
    )

    def build():
        scene = None

        def finish(current):
            for node in current.class_state.values():
                state = node.state_motions[0].instance
                state.elapsed += 1
                node.world[0] = state.elapsed

        scene = _scene(
            nodes={0: _finish(SimpleNamespace(), finish)},
            held_states={100: SimpleNamespace(state=1, match=-1)},
        )
        for identifier in (100, 200):
            scene.class_state[str(identifier)] = SimpleNamespace(
                scene=scene,
                record=SimpleNamespace(id=identifier, type=0),
                birth=0,
                world=np.asarray((0.0,), dtype=np.float32),
                state_motions=[SimpleNamespace(instance=SimpleNamespace(elapsed=0))],
                before=[],
                after=[],
                pending=[],
                graveyard=[],
                controller=SimpleNamespace(
                    schedule=[SimpleNamespace(remaining=10)],
                    killWhenChildrenDone=False,
                ),
                extension=SimpleNamespace(
                    provider=SimpleNamespace(
                        poses=[np.asarray((1.0, 2.0, 3.0), dtype=np.float32)],
                        playback=SimpleNamespace(
                            samples=[np.asarray((4.0, 5.0, 6.0), dtype=np.float32)]
                        ),
                        pose=SimpleNamespace(
                            worlds=[np.asarray((7.0,), dtype=np.float32)],
                            active=[True],
                        ),
                    )
                ),
            )
        return [scene]

    rewind = create_stage_rewind(build, 2)
    for tick in (3, 7, 2, 6):
        display = rewind.sample(tick, 0.5)[0]
        held = display.class_state["100"]
        ordinary = display.class_state["200"]
        assert ordinary.state_motions == []
        assert len(held.state_motions) == 1
        assert ordinary.controller.schedule == []
        assert len(held.controller.schedule) == 1
        assert ordinary.extension.provider.poses == []
        assert ordinary.extension.provider.playback is None
        assert ordinary.extension.provider.pose.worlds[0][0] == 7.0
        assert len(held.extension.provider.poses) == 1
        assert held.extension.provider.playback is not None
        assert ordinary.world[0] == tick + 0.5
        assert held.world[0] == tick + 0.5
    restored = rewind.seek(4)[0]
    ordinary = restored.class_state["200"]
    assert len(ordinary.state_motions) == 1
    assert ordinary.world[0] == 4.0
    assert len(ordinary.controller.schedule) == 1


def test_rewind_samples_repeated_fractions_forward_steps_and_rewinds():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_snapshot import (
        create_stage_rewind,
    )

    def build():
        def finish(current):
            current.class_state["pose"] = SimpleNamespace(
                frame=current.tick,
                world=np.asarray((current.tick * 2.0,), dtype=np.float32),
            )

        scene = _scene(nodes={0: _finish(SimpleNamespace(), finish)})
        scene.class_state["pose"] = SimpleNamespace(
            frame=0.0,
            world=np.asarray((0.0,), dtype=np.float32),
        )
        return [scene]

    def now() -> float:
        return 100.0

    rewind = create_stage_rewind(build, 2, now=now)
    for tick, fraction in (
        (3, 0.25),
        (3, 0.75),
        (3, 0),
        (4, 0.5),
        (1, 0.5),
        (5, 0.25),
    ):
        scene = rewind.sample(tick, fraction)[0]
        pose = scene.class_state["pose"]
        rewind.prepare_display(tick + 1)
        assert scene.tick == tick
        assert pose.frame == pytest.approx(tick + fraction)
        assert pose.world[0] == pytest.approx((tick + fraction) * 2)
    assert rewind.seek(5)[0].tick == 5
    assert rewind.seek(5)[0].class_state["pose"].frame == 5.0
    displayed = rewind.sample(5, 0.25)[0]
    assert not rewind.warm(30, now())
    assert rewind.warm(30, math.inf)
    assert displayed.tick == 5
    assert displayed.class_state["pose"].frame == pytest.approx(5.25)
    for tick in (25, 10, 29, 2):
        warmed = rewind.sample(tick, 0.5)[0]
        assert warmed.class_state["pose"].frame == pytest.approx(tick + 0.5)


def test_rewind_holds_looping_transforms_and_children_across_reset():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_snapshot import (
        create_stage_rewind,
    )

    def build():
        def finish(current):
            parent = current.class_state["parent"]
            child = current.class_state["child"]
            parent.transform_epoch = 1 if current.tick >= 2 else 0
            parent.world[0] = 500.0 if current.tick == 1 else current.tick - 2
            child.world[0] = parent.world[0] + 10.0

        scene = _scene(nodes={0: _finish(SimpleNamespace(), finish)})
        parent = SimpleNamespace(
            scene=scene,
            record=SimpleNamespace(id=1, type=0),
            birth=0,
            coordinate_mode=1,
            coordinate_parent=None,
            transform_epoch=0,
            world=np.asarray((499.0,), dtype=np.float32),
            state_motions=[],
            before=[],
            after=[],
            pending=[],
            graveyard=[],
            controller=None,
            extension=None,
        )
        child = SimpleNamespace(
            scene=scene,
            record=SimpleNamespace(id=2, type=0),
            birth=0,
            coordinate_mode=0,
            coordinate_parent=parent,
            transform_epoch=0,
            world=np.asarray((509.0,), dtype=np.float32),
            state_motions=[],
            before=[],
            after=[],
            pending=[],
            graveyard=[],
            controller=None,
            extension=None,
        )
        scene.class_state["parent"] = parent
        scene.class_state["child"] = child
        return [scene]

    rewind = create_stage_rewind(build, 2)
    for fraction in (0.25, 0.75, 0.0):
        scene = rewind.sample(1, fraction)[0]
        assert scene.class_state["parent"].world[0] == 500.0
        assert scene.class_state["child"].world[0] == 510.0
    scene = rewind.sample(2, 0.5)[0]
    assert scene.class_state["parent"].world[0] == pytest.approx(0.5)
    assert scene.class_state["child"].world[0] == pytest.approx(10.5)


def test_clone_stage_scene_isolates_material_uv_cells():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (
        UvTrack,
        UvAnimation,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_snapshot import (
        clone_stage_scene,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material_uv import (
        StageUvDraw,
        StageMaterialUvState,
        bind_stage_material_uv,
    )

    shape = StageUvDraw(
        shape=SimpleNamespace(
            state={"_name": "material"},
            textures=[],
        )
    )

    def animation(offset: float) -> UvAnimation:
        return UvAnimation(
            frame_count=1,
            tracks=(
                UvTrack(
                    material_name="material",
                    texture_name="image",
                    channel="UV0",
                    frame_count=1,
                    static_values=(offset, 0.0, 1.0, 1.0),
                    curves=(None, None, None, None),
                ),
            ),
        )

    initial = animation(0.25)
    binding = bind_stage_material_uv(initial, [shape])
    material = StageMaterialUvState(1)
    material.apply(initial, binding, 0.0)
    scene = SimpleNamespace(
        options=SimpleNamespace(),
        extension=SimpleNamespace(material=material, binding=binding),
    )
    copy = clone_stage_scene(scene).scene
    assert copy.extension.material is not material
    assert copy.extension.material.parameter(0, 0).tolist() == [
        0.25,
        0.0,
        1.0,
        1.0,
    ]
    material.apply(animation(0.5), binding, 0.0)
    assert copy.extension.material.parameter(0, 0).tolist() == [
        0.25,
        0.0,
        1.0,
        1.0,
    ]
    copy.extension.material.apply(
        animation(0.75),
        copy.extension.binding,
        0.0,
    )
    assert material.parameter(0, 0).tolist() == [0.5, 0.0, 1.0, 1.0]
    assert copy.extension.material.parameter(0, 0).tolist() == [
        0.75,
        0.0,
        1.0,
        1.0,
    ]


def test_rewind_leaves_packed_integer_words_unblended_between_ticks():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_snapshot import (
        create_stage_rewind,
    )

    def build():
        buffer = bytearray(8)
        pool = SimpleNamespace(
            i=np.ndarray(
                shape=(2,),
                dtype=np.int32,
                buffer=buffer,
            ),
            f=np.ndarray(
                shape=(2,),
                dtype=np.float32,
                buffer=buffer,
            ),
        )
        pool.i[0] = 1
        pool.i[1] = -1

        def finish(current):
            live = current.class_state["pool"]
            live.i[0] = 9 if current.tick % 2 else 1

        scene = _scene(
            class_state={"pool": pool},
            nodes={0: _finish(SimpleNamespace(), finish)},
        )
        return [scene]

    rewind = create_stage_rewind(build, 2)
    for fraction in (0.5, 0.25, 0.0):
        scene = rewind.sample(2, fraction)[0]
        assert scene.class_state["pool"].i.tolist() == [1, -1]


def test_rewind_reuses_display_storage_without_mutating_rewind_snapshots():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_snapshot import (
        create_stage_rewind,
    )

    def build():
        pose = SimpleNamespace(
            frame=0,
            world=np.asarray((0.0,), dtype=np.float32),
            fixed=np.asarray((1.0,), dtype=np.float32),
            old=True,
        )

        def finish(current):
            live = current.class_state["pose"]
            live.frame = current.tick
            live.world[0] = current.tick * 2.0
            if current.tick >= 4 and hasattr(live, "old"):
                delattr(live, "old")

        scene = _scene(
            class_state={"pose": pose},
            nodes={0: _finish(SimpleNamespace(), finish)},
        )
        return [scene]

    rewind = create_stage_rewind(build, 2)
    first_scene = rewind.sample(3, 0.5)[0]
    pose = first_scene.class_state["pose"]
    buffer = pose.world
    assert pose.world[0] == 7.0
    pose.fixed[0] = 9.0
    rewind.sample(3, 0.75)
    assert pose.fixed[0] == 1.0
    assert pose.world[0] == 7.5
    second_scene = rewind.sample(4, 0.5)[0]
    assert second_scene is not first_scene
    next_pose = second_scene.class_state["pose"]
    assert next_pose is not pose
    assert next_pose.world is buffer
    assert next_pose.world[0] == 9.0
    assert not hasattr(next_pose, "old")
    back = rewind.sample(2, 0.5)[0].class_state["pose"]
    assert back.world[0] == 5.0
    assert back.old is True


@pytest.mark.parametrize(
    ("key", "stride"),
    [("vertices", 6), ("normal_vertices", 9)],
)
def test_rewind_interpolates_packed_vertices_and_colour_words(key, stride):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_snapshot import (
        create_stage_rewind,
    )

    def build():
        raw = bytearray(stride * 4)
        vertices = np.ndarray(
            shape=(stride,),
            dtype=np.float32,
            buffer=raw,
        )
        words = np.ndarray(
            shape=(stride,),
            dtype=np.uint32,
            buffer=raw,
        )
        mesh = SimpleNamespace(**{key: vertices, "words": words})

        def finish(current):
            live = current.class_state["mesh"]
            live.__dict__[key][0] = current.tick * 10.0
            live.words[stride - 3] = 0xFFFFFFFF if current.tick % 2 else 0xFF000000

        scene = _scene(
            class_state={"mesh": mesh},
            nodes={0: _finish(SimpleNamespace(), finish)},
        )
        return [scene]

    rewind = create_stage_rewind(build, 2)
    for tick, fraction, x, colour in (
        (2, 0.5, 25.0, 0xFF808080),
        (2, 0.25, 22.5, 0xFF404040),
        (3, 0.5, 35.0, 0xFF808080),
        (2, 0.0, 20.0, 0xFF000000),
    ):
        mesh = rewind.sample(tick, fraction)[0].class_state["mesh"]
        assert mesh.__dict__[key][0] == pytest.approx(x)
        assert int(mesh.words[stride - 3]) == colour
        assert mesh.words.base is mesh.__dict__[key].base
