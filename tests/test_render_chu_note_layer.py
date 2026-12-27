"""落雪 ``notes/noteLayer.test.ts`` 的无 GL 编排合同迁移。"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest


class _Timeline:
    def __init__(self, columns=None, default_speed=0):
        self.columns = columns or {}
        self.meta = SimpleNamespace(default_speed_row=default_speed)

    def column(self, kind, name):
        return tuple(self.columns.get(kind, {}).get(name, ()))

    def count(self, kind):
        rows = self.columns.get(kind, {})
        return len(next(iter(rows.values()), ()))


class _Renderer:
    def __init__(self):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.render_buffers import (  # noqa: E501
            create_band_buffer,
        )

        self.frames = []
        self.probes = []
        self.snapshots = []
        self.instance_frames = []
        self._bands = create_band_buffer(65536)
        self.disposed = 0
        self.view_projection = None

    def prepare(self, frame, order):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (  # noqa: E501
            DrawStats,
            PreparedNoteFrame,
        )

        entries = [
            SimpleNamespace(
                pass_index=2,
                key=1,
                depth=0.0,
                source=self,
                draw=lambda instance=instance: self._draw_instance(instance),
            )
            for instance in frame.instances
        ]
        return PreparedNoteFrame(
            entries=entries,
            stats=DrawStats(),
        )

    def _draw_instance(self, instance):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (  # noqa: E501
            DrawStats,
        )

        self.snapshots.append([{"model": instance.model, "world": []}])
        return DrawStats(draws=1, instances=1)

    def frame(self, frame):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (  # noqa: E501
            DrawStats,
        )

        self.frames.append(frame.animation_frame)
        self.instance_frames.append([instance.frame for instance in frame.instances])
        frame_of = frame.animation_frame_of
        self.probes.append(
            (
                None if frame_of is None else frame_of("note/model/146"),
                None if frame_of is None else frame_of("note/model/5"),
            )
        )
        self.snapshots.append(
            [
                {
                    "model": instance.model,
                    "world": np.array(instance.world, dtype="f4").tolist(),
                }
                for instance in frame.instances
            ]
        )
        return DrawStats(
            draws=1,
            instances=len(frame.instances),
        )

    def bands(self):
        return self._bands

    def set_view_projection(self, matrix):
        self.view_projection = np.array(matrix, copy=True)

    def dispose(self):
        self.disposed += 1


def _layer(
    *,
    air=False,
    visibility_block_steps=None,
    clock_bound=False,
    primary=0,
    strict_resources=False,
    motion_rows=(),
    speed_row=0,
    air_observed=None,
    ground_shown=(),
    motion=None,
    lifetimes=None,
    renderer=None,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        NoteLayerInput,
        create_note_layer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollTable,
    )

    if air_observed is None:
        air_observed = air
    record = SimpleNamespace(
        time_ms=1025.0,
        primary_type=primary,
        secondary_type=3 if air else -1,
        lane=0,
        width_index=0,
        timeline_key=0,
        head_key=0,
        tail_key=0,
        primary_end_time_ms=0.0,
        secondary_end_time_ms=0.0,
        group=0.0,
        beat=0.0,
        marker=0,
        tail_time_ms=0.0,
        tail_beat=0.0,
        tail_element=0,
        slide_kind=0,
        air_direction=0,
        air_colour=0,
        air_height_tenths=0,
    )
    entries = {}
    for model_id in range(200):
        name = f"note/model/{model_id}"
        entries[name] = PackEntry(
            name,
            "table",
            0,
            0,
            {
                "meshes": [f"mesh/{model_id}"],
                "units": 16,
                "pass": 2,
                "layer": 20,
                "widthBase": 1,
                "initialKey": 0x8580,
                "widthStepI32": 0,
            },
        )
    if clock_bound:
        entries["uvc/ntt_airup"] = PackEntry(
            "uvc/ntt_airup",
            "uvc",
            0,
            0,
            {"frameCount": 121},
        )
        for model_id in (146, 161):
            entry = entries[f"note/model/{model_id}"]
            entries[entry.name] = PackEntry(
                entry.name,
                entry.kind,
                entry.offset,
                entry.length,
                {
                    **entry.meta,
                    "materials": [
                        {
                            "uvAnimation": {
                                "resource": "uvc/ntt_airup",
                                "tracks": [0],
                                "loop": True,
                            }
                        }
                    ],
                },
            )
    if primary == 9:
        entries["note/band/slide/2/13"] = PackEntry(
            "note/band/slide/2/13",
            "table",
            0,
            0,
            {"layer": 30, "initialKey": 0x8580},
        )
    pack = Pack(1, "chunithm", entries, b"")

    event_rows = {
        "judge": {
            "time": [1.025] + ([1.0333333333333334] if air else []),
            "note": [0] + ([0] if air else []),
            "kind": [0] + ([0] if air else []),
            "part": [1] + ([2] if air else []),
            "result": [4] + ([4] if air else []),
        },
        "airmodel": {"time": [], "note": [], "part": [], "shown": []},
        "airband": {"time": [], "note": [], "mode": []},
        "motion": {"time": [], "note": [], "part": [], "model": [], "frame": []},
    }
    if air_observed:
        event_rows["airmodel"]["time"].append(0.0)
        event_rows["airmodel"]["note"].append(0)
        event_rows["airmodel"]["part"].append(0xFFFA)
        event_rows["airmodel"]["shown"].append(1)
    for time_seconds, shown in ground_shown:
        event_rows["airmodel"]["time"].append(time_seconds)
        event_rows["airmodel"]["note"].append(0)
        event_rows["airmodel"]["part"].append(0xFFF8)
        event_rows["airmodel"]["shown"].append(shown)
    for time_seconds, note, part, model, frame in motion_rows:
        event_rows["motion"]["time"].append(time_seconds)
        event_rows["motion"]["note"].append(note)
        event_rows["motion"]["part"].append(part)
        event_rows["motion"]["model"].append(model)
        event_rows["motion"]["frame"].append(frame)
    timeline = _Timeline(event_rows)

    extra = {}
    if primary == 9:
        extra["ladders"] = {
            0: SimpleNamespace(
                joints=(
                    SimpleNamespace(
                        time_ms=3000.0,
                        lane=4,
                        width_index=3,
                        height_tenths=0,
                        closes_chain=1,
                    ),
                ),
                samples=(),
            )
        }
    score = SimpleNamespace(
        records=(record,),
        timeline={},
        scroll=ScrollTable(),
        **extra,
    )

    return create_note_layer(
        NoteLayerInput(
            pack=pack,
            score=score,
            timeline=timeline,
            speed_row=speed_row,
            visibility_block_steps=visibility_block_steps,
            strict_resources=strict_resources,
            motion=motion,
            lifetimes=lifetimes,
            view_projection=np.zeros(16, dtype="f4"),
            renderer=renderer,
            renderer_factory=(
                (lambda *_args: _Renderer()) if renderer is None else None
            ),
        )
    )


def test_note_layer_animation_clocks_follow_seeks_without_accumulation():
    notes = _layer()
    renderer = notes.renderer
    for step in (0, 100, 0):
        notes.frame(step)
    assert renderer.frames == [0.5, 0.5, 0.5]
    notes.dispose()

    notes = _layer(clock_bound=True)
    renderer = notes.renderer
    for step in (0, 100, 0):
        notes.frame(step)
    assert [probe[0] for probe in renderer.probes] == [0.5, 50.5, 0.5]
    assert [probe[1] for probe in renderer.probes] == [None, None, None]
    notes.dispose()


def test_note_layer_result_visibility_and_air_tail_after_parent_hidden():
    notes = _layer()
    assert [notes.frame(step).instances for step in (122, 123, 124, 122)] == [
        1,
        0,
        0,
        1,
    ]
    notes.dispose()

    notes = _layer(air=True)
    assert [notes.frame(step).instances for step in (122, 123, 124, 125, 122)] == [
        2,
        1,
        0,
        0,
        2,
    ]
    notes.dispose()


def test_note_layer_object_lifetimes_override_visibility_and_never_scan(monkeypatch):
    import nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer as module  # noqa: E501

    lifetimes = SimpleNamespace(
        records=(0,),
        spawns=(100,),
        removals=(123,),
    )
    calls = []
    real = module.compute_appear

    def scan(**kwargs):
        calls.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(module, "compute_appear", scan)
    notes = _layer(
        visibility_block_steps=60,
        lifetimes=lifetimes,
    )
    try:
        assert [
            notes.frame(step).instances for step in (99, 100, 122, 123, 60, 110)
        ] == [0, 1, 1, 0, 0, 1]
        assert calls == []
    finally:
        notes.dispose()


def test_note_layer_bounded_visibility_scans_half_open_blocks(monkeypatch):
    import nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer as module  # noqa: E501

    calls = []
    real = module.compute_appear

    def scan(**kwargs):
        calls.append((kwargs["from_step"], kwargs["to_step"]))
        return real(**kwargs)

    monkeypatch.setattr(module, "compute_appear", scan)
    notes = _layer(air=True, visibility_block_steps=60)
    try:
        assert calls == []
        for step in (100, 119, 120, 100, 123, 122):
            notes.frame(step)
        assert calls == [
            (60, 120),
            (120, 180),
            (60, 120),
            (120, 180),
        ]
    finally:
        notes.dispose()


def test_note_layer_bounded_frames_equal_full_scan_at_edges_and_reverse_seeks():
    full = _layer(air=True)
    blocked = _layer(air=True, visibility_block_steps=60)
    try:
        for step in (0, 59, 60, 119, 120, 122, 123, 124, 125, 180, 60, 122, 0):
            full.renderer.snapshots.clear()
            blocked.renderer.snapshots.clear()
            full.frame(step)
            blocked.frame(step)
            assert blocked.renderer.snapshots == full.renderer.snapshots, step
    finally:
        full.dispose()
        blocked.dispose()


@pytest.mark.parametrize("size", [0, -1, 1.5, math.nan, math.inf])
def test_note_layer_rejects_invalid_visibility_block(size):
    with pytest.raises(ValueError, match="Visibility block size"):
        _layer(visibility_block_steps=size)


def test_note_layer_ground_observed_runs_widen_visible_blocks(monkeypatch):
    import nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.appear as appear
    import nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer as module  # noqa: E501
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.appear import (
        VisibleIntervals,
    )

    real = appear.compute_appear

    def gapped(**kwargs):
        from_step = kwargs.get("from_step")
        from_step = 0 if from_step is None else from_step
        steps = kwargs.get("steps")
        assert steps is not None
        to_step = kwargs.get("to_step")
        to_step = steps + 1 if to_step is None else to_step
        runs = []
        for start, end in ((0, 40), (80, 200)):
            clipped_start = max(start, from_step)
            clipped_end = min(end, to_step)
            if clipped_start < clipped_end:
                runs.append((clipped_start, clipped_end))
        return VisibleIntervals(
            row=kwargs["row"],
            steps=steps,
            from_step=from_step,
            to_step=to_step,
            intervals=tuple(value for run in runs for value in run),
            interval_counts=(len(runs),),
        )

    try:
        for block in (None, 60):
            monkeypatch.setattr(module, "compute_appear", gapped)
            notes = _layer(
                visibility_block_steps=block,
                ground_shown=((0, 1), (1, 0)),
            )
            try:
                assert [
                    notes.frame(step).instances for step in (20, 60, 100, 119, 120)
                ] == [1, 1, 1, 1, 0]
            finally:
                notes.dispose()
    finally:
        module.compute_appear = real


def test_note_layer_prepare_counts_records_and_passes_camera():
    import nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate as evaluate  # noqa: E501
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        NoteFrameOrder,
    )

    notes = _layer(air=True, visibility_block_steps=60)
    calls = []
    real = evaluate.evaluate_instances

    def capture(frame_input, store):
        calls.append(frame_input)
        return real(frame_input, store)

    # evaluate.py is imported by NoteLayer as a function; monkeypatch the module
    # binding directly.
    import nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer as module  # noqa: E501

    old = module.evaluate_instances
    module.evaluate_instances = capture
    try:
        order = NoteFrameOrder(camera_position=(0, 0, 0))
        both = notes.prepare(122, order)
        assert notes.renderer.snapshots == []
        assert len(both.entries) == 2
        assert both.notes == 1
        both.entries[0].draw()
        assert len(notes.renderer.snapshots) == 1
        assert notes.prepare(124, order).notes == 0
        assert len(notes.prepare(-1, order).entries) == 0

        camera = (0, 40, 60)
        notes.prepare(
            122,
            NoteFrameOrder(camera_position=camera),
        )
        assert calls[-1].camera_position is camera
    finally:
        module.evaluate_instances = old
        notes.dispose()


def test_note_layer_strict_resource_contracts():
    with pytest.raises(ValueError, match=r"HOLD.*band profile"):
        _layer(
            primary=1,
            strict_resources=True,
        )
    notes = _layer(
        primary=9,
        visibility_block_steps=60,
        strict_resources=True,
    )
    try:
        assert notes.steps > 0
    finally:
        notes.dispose()


def test_note_layer_strict_recorded_motion_windows():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.baked_speed import (  # noqa: E501
        BakedSpeedMismatchError,
    )

    rows = tuple((step / 120.0, 0, 0xFFFA, 161, step + 0.25) for step in range(300))
    parent_shown = ((0, 1),)
    notes = _layer(
        air=True,
        clock_bound=True,
        strict_resources=True,
        air_observed=True,
        ground_shown=parent_shown,
    )
    with pytest.raises(ValueError, match="recorded"):
        notes.frame(122)
    notes.dispose()

    notes = _layer(
        air=True,
        clock_bound=True,
        strict_resources=True,
        motion_rows=rows,
        air_observed=True,
        ground_shown=parent_shown,
    )
    try:
        notes.renderer.instance_frames.clear()
        notes.frame(122)
        assert notes.renderer.instance_frames[-1] == [None, 122.25]
    finally:
        notes.dispose()

    with pytest.raises(ValueError, match="observed model states"):
        _layer(
            air=True,
            clock_bound=True,
            strict_resources=True,
            motion_rows=rows,
            air_observed=False,
        )
    with pytest.raises(BakedSpeedMismatchError):
        _layer(
            air=True,
            clock_bound=True,
            strict_resources=True,
            motion_rows=rows,
            speed_row=3,
            air_observed=True,
        )

    tracks = SimpleNamespace(
        speed_row=0,
        records=(0,),
        parts=(0xFFFA,),
        models=(161,),
        firsts=(100,),
        offsets=(0, 50),
        frames=tuple(k + 0.75 for k in range(50)),
    )
    notes = _layer(
        air=True,
        clock_bound=True,
        strict_resources=True,
        motion=tracks,
        air_observed=True,
        ground_shown=parent_shown,
    )
    try:
        notes.renderer.instance_frames.clear()
        notes.frame(122)
        assert notes.renderer.instance_frames[-1] == [None, 22.75]
    finally:
        notes.dispose()
    with pytest.raises(BakedSpeedMismatchError):
        _layer(
            air=True,
            clock_bound=True,
            strict_resources=True,
            motion=SimpleNamespace(**{**tracks.__dict__, "speed_row": 3}),
            air_observed=True,
            ground_shown=parent_shown,
        )


def test_note_layer_lifecycle_hooks():
    renderer = _Renderer()
    notes = _layer(renderer=renderer)
    matrix = np.arange(16, dtype="f4")
    notes.set_view_projection(matrix)
    np.testing.assert_array_equal(renderer.view_projection, matrix)
    notes.frame(-1)
    assert renderer.frames == []
    notes.advance(20)
    notes.detach_renderer()
    notes.dispose()
    assert renderer.disposed == 0

    owned = _layer()
    owned._instances = []
    owned.dispose()
    assert owned.renderer.disposed == 1
    with pytest.raises(RuntimeError, match="Live speed data"):
        owned.set_speed(1)
