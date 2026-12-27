"""CP1 最优先的落雪语义测试移植。

来源固定为 maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``。本文件只迁移不依赖浏览器、
Node 或真实网络素材的纯语义契约，用于在 CP2 分块/并行前固定对象出现、
绝对 seek、effect 重建和 120 Hz 时钟边界。
"""

from __future__ import annotations

import json
import math
import struct


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _pack_with(entries: list[dict[str, object]], payload: bytes = b"") -> bytes:
    base = 12
    for _ in range(3):
        adjusted = [
            {**entry, "offset": base + int(entry["offset"])} for entry in entries
        ]
        index = json.dumps(
            {"version": 1, "engine": "chunithm", "entries": adjusted}
        ).encode()
        next_base = 12 + len(index)
        if next_base == base:
            break
        base = next_base
    return b"CHUNPACK" + struct.pack("<I", len(index)) + index + payload


def _parse_score(*body: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )

    text = "\n".join(
        (
            "&format=lxchu/1",
            "&id=1",
            "&title=Semantic Port",
            "&artist=Test",
            "&lv_3=1",
            "&chart_3=",
            *body,
            "",
        )
    )
    return parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))


def test_spawn_steps_reports_never_in_grid():
    """默认集保留快速边界；随机 dense oracle 位于本地重量级验收。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        spawn_steps,
    )

    never = _parse_score("bpm 0 120", "tap 38400 0-3")
    assert spawn_steps(never, speed=6.4, step_count=1200) == (-1,)


def _motion_pack():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    def material(resource: str, *, tracks: list[int], loop: bool = True) -> dict:
        uv: dict[str, object] = {
            "resource": resource,
            "tracks": tracks,
        }
        if loop:
            uv["loop"] = True
        return {"uvAnimation": uv}

    entries: dict[str, object] = {}
    model_materials = {
        "146": [
            material("uvc/ntt_airup", tracks=[0]),
            material("uvc/ntt_airup", tracks=[0]),
        ],
        "178": [material("uvc/ntt_airup", tracks=[0])],
        "342": [{}, material("uvc/ntt_ahact", tracks=[0])],
        "146~1": [material("uvc/ntt_airup", tracks=[0])],
        "82": [
            material(
                "uvc/ntt_extap_nml",
                tracks=[0, 1],
                loop=False,
            )
        ],
        "7": [{}],
    }
    for model, materials in model_materials.items():
        name = f"note/model/{model}"
        entries[name] = PackEntry(
            name=name,
            kind="table",
            offset=0,
            length=0,
            meta={"materials": materials},
        )
    for name, frame_count in {
        "uvc/ntt_airup": 121,
        "uvc/ntt_ahact": 21,
        "uvc/ntt_extap_nml": 51,
    }.items():
        entries[name] = PackEntry(
            name=name,
            kind="uvc",
            offset=0,
            length=0,
            meta={"frameCount": frame_count},
        )
    return Pack(
        version=1,
        engine="chunithm",
        entries=entries,
        data=b"",
    )


def test_motion_supply_binds_model_clocks_and_shared_frame():
    """迁移 ``notes/motionSupply.test.ts`` 的逐模型时钟和 resource 校验。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/motionSupply.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_clock import (  # noqa: E501
        MotionTick,
        MotionBinding,
        motion_seed,
        motion_frame,
        create_motion_supply,
    )

    tick = MotionTick(0.5, False)
    frame_of = create_motion_supply(_motion_pack()).at(216037.5, tick)
    assert frame_of("note/model/146") == motion_frame(
        MotionBinding(120, True),
        motion_seed(216037.5, 1),
        tick,
    )
    assert frame_of("note/model/146~1") == frame_of("note/model/146")
    assert frame_of("note/model/178") == motion_frame(
        MotionBinding(120, True),
        motion_seed(216037.5, _f32(0.4)),
        tick,
    )
    assert frame_of("note/model/342") == motion_frame(
        MotionBinding(20, True),
        motion_seed(216037.5, 1),
        tick,
    )
    assert frame_of("note/model/178") != frame_of("note/model/146")
    assert frame_of("note/model/82") is None
    assert frame_of("note/model/7") is None
    assert frame_of("note/model/999") is None


def test_motion_supply_absolute_seek_is_order_independent():
    """迁移 ``notes/motionSupply.test.ts`` 的访问顺序无关契约。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/motionSupply.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_clock import (  # noqa: E501
        MotionTick,
        create_motion_supply,
    )

    supply = create_motion_supply(_motion_pack())
    tick = MotionTick(0.5, False)
    models = (
        "note/model/146",
        "note/model/178",
        "note/model/342",
    )

    def sample(absolute: float) -> tuple[float | None, ...]:
        frame_of = supply.at(absolute, tick)
        return tuple(frame_of(model) for model in models)

    order = (216000, 216123.5, 217000.25, 216000.5)
    forward = [sample(absolute) for absolute in order]
    backward = [sample(absolute) for absolute in reversed(order)][::-1]
    assert backward == forward
    assert len({row[0] for row in forward}) > 1


def test_effect_playback_rebuilds_simulation_on_backward_seek():
    """迁移 ``effects/schedule.test.ts`` 的反向 seek 重建契约。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/effects/schedule.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectRuntime,
    )

    runtime = EffectRuntime({})
    playback = runtime.playback(())
    assert playback.advance_to(10) == []
    assert runtime.last_step == 10
    assert playback.advance_to(2) == []
    assert runtime.last_step == 2


def test_effect_scene_rebuilds_packet_state_on_backward_fraction(
    monkeypatch,
):
    """适配 ``effects/schedule.test.ts`` 的 CP1 静态 EffectScene 反向 seek。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/effects/schedule.test.ts``。
    CP1 的 effect source 是静态 plan，因此这里以最小 fake playback 验证：
    反向 seek 必须重新调用 ``runtime.playback``，不能复用已经前进的游标。
    """
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        effect_scene,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectCreation,
        EffectInstanceSpec,
    )

    created_runtimes = []

    class FakePlayback:
        def __init__(self, specs):
            self.specs = tuple(specs)
            self.step = -1
            self.calls: list[int] = []

        def advance_to(self, step: int):
            if step < self.step:
                raise AssertionError("EffectScene 必须先重建再反向 seek")
            self.step = step
            self.calls.append(step)
            return tuple(
                SimpleNamespace(
                    resource_id=spec.resource_id,
                    instance_id=spec.creation.instance_id,
                    interpolation_key=(
                        f"{spec.creation.instance_id}/{spec.resource_id}"
                    ),
                    step=step,
                )
                for spec in self.specs
                if spec.created_step <= step < spec.end_step
            )

    class FakeRuntime:
        def __init__(self, resources, *, camera=None, layer_parameters=None):
            self.resources = resources
            self.camera = camera
            self.layer_parameters = layer_parameters
            self.playbacks: list[FakePlayback] = []
            created_runtimes.append(self)

        def playback(self, specs):
            playback = FakePlayback(specs)
            self.playbacks.append(playback)
            return playback

    monkeypatch.setattr(effect_scene, "EffectRuntime", FakeRuntime)
    specs = (
        EffectInstanceSpec(
            resource_id=23,
            created_step=0,
            end_step=50,
            creation=EffectCreation(1, 100, 0, (0.0, 0.0, -65.0)),
        ),
        EffectInstanceSpec(
            resource_id=24,
            created_step=8,
            end_step=50,
            creation=EffectCreation(2, 100, 0, (0.0, 0.0, -65.0)),
        ),
    )
    plan = effect_scene.EffectScenePlan(
        requests=SimpleNamespace(unsupported=(), possible_resources=()),
        schedule=SimpleNamespace(specs=specs),
        steps=60,
    )
    scene = effect_scene.EffectScene(plan, {})
    first_runtime = created_runtimes[0]
    forward = scene.packets_at_fraction((10 + 0.25) / 120)
    assert [packet.instance_id for packet in forward] == [1, 2]

    backward = scene.packets_at_fraction((2 + 0.25) / 120)
    assert [packet.instance_id for packet in backward] == [1]
    assert len(first_runtime.playbacks) == 2
    assert first_runtime.playbacks[0].calls == [10, 11]
    assert first_runtime.playbacks[1].calls == [2, 3]

    expected = effect_scene.EffectScene(plan, {}).packets_at_fraction((2 + 0.25) / 120)
    assert backward == expected


def test_loop_step_for_seconds_keeps_every_exact_120hz_boundary():
    """迁移 ``loop/audioClock.test.ts`` 的 120 Hz 网格与前一浮点值测试。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/loop/audioClock.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_scene import (  # noqa: E501
        step_for_seconds,
    )

    for bad in (-1.0, -0.001, float("nan"), math.inf, -math.inf):
        assert step_for_seconds(bad) == 0
    for step in range(200_000):
        seconds = step / 120
        assert step_for_seconds(seconds) == step
        if step > 0:
            before = math.nextafter(seconds, -math.inf)
            assert step_for_seconds(before) == step - 1
    for step in (0, 1, 120, 240, 21_511):
        assert step_for_seconds(step / 120) == step


def _note_and_air_pack():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )

    def model(model_id: int) -> dict[str, object]:
        mesh = f"mesh/{model_id}"
        return {
            "name": f"note/model/{model_id}",
            "kind": "table",
            "offset": 0,
            "length": 0,
            "meta": {
                "units": 16,
                "initialKey": 0x8580,
                "layer": 23,
                "pass": 2,
                "widthBase": 15,
                "widthStepI32": -1,
                "meshes": [mesh],
                "materials": [
                    {
                        "mesh": mesh,
                        "program": "test",
                        "pass": 2,
                        "sortDistanceOffset": 0,
                        "textures": [],
                        "uniforms": {},
                        "commands": [],
                    }
                ],
            },
        }

    return read_pack(_pack_with([model(66), model(146)]))


def test_note_and_air_runtime_order_and_backward_seek_match_fresh_evaluation():
    """适配 ``notes/noteLayer.test.ts`` 的顺序/反向 seek 与结果 tick 契约。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/noteLayer.test.ts``。
    CP1 将 ground note 与 AIR 拆成两个 producer；这里分别评估后再合并观察，
    验证父对象判定后 AIR 独存、反向 seek 和全新 evaluator 三者一致。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sort_depth import (
        SortDepthEnvironment,
        create_sort_depth_camera,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AirRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (  # noqa: E501
        FIELD_CAMERA_A,
        FIELD_CAMERA_B,
        FIELD_CAMERA_FPCW,
        FIELD_CAMERA_MXCSR,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteRuntime,
        ObservedGroundStates,
    )

    pack = _note_and_air_pack()
    score = _parse_score(
        "bpm 0 120",
        "tap 384 0-15",
        "  air up",
    )
    lifecycle = LxchuLifecycle(score)
    camera = create_sort_depth_camera(
        FIELD_CAMERA_A,
        FIELD_CAMERA_B,
        SortDepthEnvironment(
            fpcw=FIELD_CAMERA_FPCW,
            mxcsr=FIELD_CAMERA_MXCSR,
        ),
    )

    def runtimes():
        note = NoteRuntime(
            pack,
            lifecycle.score,
            lifecycle,
            sort_depth_camera=camera,
            ground_states=ObservedGroundStates(
                len(lifecycle.score.notes),
                lifecycle.score.air_model_events,
            ),
        )
        air = AirRuntime(
            pack,
            lifecycle.score,
            lifecycle,
            sort_depth_camera=camera,
        )
        return note, air

    note, air = runtimes()

    def sample(runtime_pair, step: int):
        target_note, target_air = runtime_pair
        seconds = step / 120
        return (
            target_note.evaluate(seconds),
            target_air.evaluate(seconds),
        )

    steps = (0, 190, 239, 240, 241, 242, 190, 0)
    forward = [sample((note, air), step) for step in steps]
    assert [
        len(note_result.instances) + len(air_result.instances)
        for note_result, air_result in forward
    ] == [0, 2, 1, 1, 0, 0, 2, 0]

    backward = [sample((note, air), step) for step in reversed(steps)][::-1]
    assert backward == forward

    fresh_by_step = {step: sample(runtimes(), step) for step in sorted(set(steps))}
    assert all(result == fresh_by_step[step] for step, result in zip(steps, forward))
