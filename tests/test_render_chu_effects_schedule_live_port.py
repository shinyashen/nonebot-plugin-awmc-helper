"""落雪 ``effects/schedule.test.ts`` 的 live update / advanceTo 状态机移植。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


def _spec(
    instance_id: int,
    created: int,
    *,
    resource_id: int = 23,
    end: int = 100,
    moves=(),
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectCreation,
        EffectInstanceSpec,
    )

    return EffectInstanceSpec(
        resource_id=resource_id,
        created_step=created,
        end_step=end,
        creation=EffectCreation(
            instance_id=instance_id,
            animation=100,
            display_state=0,
            position=(0.0, 0.0, 0.0),
        ),
        moves=moves,
    )


class _Sink:
    def __init__(self):
        self.packets = []

    def primitive(self, packet):
        self.packets.append(packet)

    def particle(self, packet):
        self.packets.append(packet)


class _FakeInstance:
    def __init__(self, spec, resource_id):
        self.spec = spec
        self.resource_id = resource_id
        self.root = -1
        self.built = False
        self.hidden = False
        self.move_cursor = 0
        self.birth_cursor = 0
        self.position = None
        self.rendered_position = None
        self.age = 0.0

    @property
    def instance_id(self):
        return self.spec.creation.instance_id

    @property
    def order(self):
        return self.resource_id


def _install_fake_simulation(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        effects_runtime as runtime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        effects_schedule as schedule,
    )

    created = []

    class FakeRuntime:
        def __init__(
            self,
            resources,
            *,
            camera=None,
            layer_parameters=None,
            scene_mask=1,
            **_kwargs,
        ):
            self.resources = resources
            self.camera = camera
            self.layer_parameters = layer_parameters
            self.scene_mask = scene_mask

        def _create_instance(self, spec):
            instance = _FakeInstance(spec, spec.resource_id)
            created.append(instance)
            return instance

    def build(self, instance):
        instance.built = True
        instance.root = 0

    def animate(self, instance):
        instance.rendered_position = (
            instance.position or instance.spec.creation.position
        )

    def collect(self, instance):
        return [
            SimpleNamespace(
                instance_id=instance.instance_id,
                resource_id=instance.resource_id,
                position=instance.rendered_position,
                vertices=(),
            )
        ]

    def finish(self, instance):
        instance.age += self.delta

    monkeypatch.setattr(schedule, "EffectRuntime", FakeRuntime)
    monkeypatch.setattr(runtime._ScheduleSimulation, "_build", build)
    monkeypatch.setattr(runtime._ScheduleSimulation, "_animate", animate)
    monkeypatch.setattr(runtime._ScheduleSimulation, "_collect", collect)
    monkeypatch.setattr(runtime._ScheduleSimulation, "_finish", finish)
    return created


def test_scheduler_catches_up_additions_and_evicts_active_instance(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        effects_schedule as schedule,
    )

    created = _install_fake_simulation(monkeypatch)
    specs = (
        _spec(1, 0),
        _spec(2, 2, resource_id=24),
    )
    scheduler = schedule.create_effect_scheduler(
        {
            "resources": {23: object(), 24: object()},
            "specs": specs,
            "camera": object(),
        }
    )
    sink = _Sink()
    scheduler.advance_to(10, None, sink)
    assert scheduler.step == 10
    assert scheduler.live_count == 2
    retained = created[0]
    age = retained.age

    published = []

    def sink_at(step):
        published.append(step)
        return _Sink()

    updated = (*specs, _spec(3, 9))
    assert scheduler.update(updated, object(), sink_at) is True
    assert len(created) == 3
    assert created[0] is retained
    assert retained.age == age
    assert published == [9, 10]
    assert scheduler.live_count == 3

    assert scheduler.update((), object(), lambda _step: _Sink()) is False
    assert scheduler.specs == updated
    sink11 = _Sink()
    scheduler.advance_to(11, None, sink11)
    assert [packet.instance_id for packet in sink11.packets] == [1, 3, 2]
    assert retained.age == age + 0.5

    assert (
        scheduler.update(
            (_spec(2, 2, resource_id=24), _spec(3, 9)),
            object(),
            lambda _step: _Sink(),
        )
        is False
    )
    assert scheduler.specs == updated


def test_scheduler_keeps_move_cursor_and_rebuilds_on_backward_seek(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        effects_schedule as schedule,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectMove,
    )

    created = _install_fake_simulation(monkeypatch)
    original = (
        _spec(
            1,
            0,
            end=4,
            moves=(EffectMove(0, (1.0, 0.0, 0.0)),),
        ),
        _spec(
            2,
            1,
            moves=(EffectMove(12, (9.0, 0.0, 0.0)),),
        ),
    )
    scheduler = schedule.create_effect_scheduler(
        {"resources": {23: object()}, "specs": original, "camera": object()}
    )
    scheduler.advance_to(10, None, _Sink())
    retained = created[-1]
    assert scheduler.live_count == 1

    updated = (
        _spec(
            2,
            1,
            moves=(
                EffectMove(2, (3.0, 0.0, 0.0)),
                EffectMove(12, (9.0, 0.0, 0.0)),
            ),
        ),
        _spec(3, 15),
    )
    assert scheduler.update(updated, object(), lambda _step: _Sink()) is True
    assert created[-1] is retained

    sink12 = _Sink()
    scheduler.advance_to(12, None, sink12)
    assert [packet.position for packet in sink12.packets] == [(9.0, 0.0, 0.0)]
    assert scheduler.live_count == 1

    sink15 = _Sink()
    scheduler.advance_to(15, None, sink15)
    assert [packet.instance_id for packet in sink15.packets] == [2, 3]
    assert scheduler.live_count == 2

    rebuilt = _Sink()
    scheduler.advance_to(2, None, rebuilt)
    assert scheduler.step == 2
    assert scheduler.live_count == 1
    assert rebuilt.packets[0].instance_id == 2
    assert rebuilt.packets[0].position == (3.0, 0.0, 0.0)
    assert created[-1].age == 1.0


def test_scheduler_rejects_active_removal_and_unknown_player_layer(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        effects_schedule as schedule,
    )

    _install_fake_simulation(monkeypatch)
    scheduler = schedule.create_effect_scheduler(
        {
            "resources": {23: object()},
            "specs": (_spec(1, 0),),
            "camera": object(),
        }
    )
    scheduler.advance_to(5, None, _Sink())
    assert scheduler.update((), object(), lambda _step: _Sink()) is False
    assert scheduler.live_count == 1

    with pytest.raises(ValueError, match="update order"):
        schedule.create_effect_scheduler(
            {
                "resources": {1: object()},
                "specs": (_spec(1, 0, resource_id=1),),
                "camera": object(),
            }
        )


def test_effect_sweep_consumption_seeds_follow_player_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_schedule import (  # noqa: E501
        EffectRequest,
        effect_sweep,
    )

    requests = (
        EffectRequest(0, 0, 0, 0, 0, 23),
        EffectRequest(0, 0, 0, 1, 0, 24),
    )
    schedule = effect_sweep(requests, 10)
    particle = schedule.specs[0].consumption[0]
    effect = schedule.specs[1].consumption[0]
    assert (
        particle.entry,
        particle.step,
        particle.low,
        particle.high,
        particle.crt,
    ) == (
        0,
        1,
        1,
        0,
        1,
    )
    crt = 1
    for _ in range(3):
        crt = (crt * 0x343FD + 0x269EC3) & 0xFFFFFFFF
    assert (effect.step, effect.low, effect.high, effect.crt) == (1, 1, 0, crt)


def test_runtime_prepare_restores_cross_step_consumption_stream():
    from dataclasses import replace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectConsumption,
        _ScheduleSimulation,
    )

    spec = replace(
        _spec(1, 0),
        consumption=(EffectConsumption(0, 2, 0x1234, 0x5678, 0x9ABC),),
    )
    simulation = _ScheduleSimulation(SimpleNamespace(), (spec,))
    instance = _FakeInstance(spec, spec.resource_id)
    simulation._prepare(instance, 2)
    assert (
        simulation.streams.low,
        simulation.streams.high,
        simulation.streams.crt,
    ) == (
        0x1234,
        0x5678,
        0x9ABC,
    )
    assert instance.birth_cursor == 0
    simulation._prepare(instance, 3)
    assert instance.birth_cursor == 1
    assert (
        simulation.streams.low,
        simulation.streams.high,
        simulation.streams.crt,
    ) == (
        0x1234,
        0x5678,
        0x9ABC,
    )
