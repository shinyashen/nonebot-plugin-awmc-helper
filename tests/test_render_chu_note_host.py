"""落雪页面 ``createNoteHost`` 的 7 个纯依赖编排 block。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest


class _Signal:
    def __init__(self):
        self.aborted = False
        self.listeners = []

    def add_listener(self, name, callback):
        if name != "abort":
            raise AssertionError(name)
        self.listeners.append(callback)

    def remove_listener(self, name, callback):
        if callback in self.listeners:
            self.listeners.remove(callback)

    def abort(self):
        if self.aborted:
            return
        self.aborted = True
        for callback in tuple(self.listeners):
            callback()


class _Scene:
    def __init__(self):
        self.producer = None
        self.invalidations = 0
        self.camera_position = [0, 57, 44]

    def with_presentation(self, action):
        return action(
            SimpleNamespace(
                mark_resources_unknown=self.invalidate,
                execution_sequence=0,
            )
        )

    def invalidate(self):
        self.invalidations += 1

    def set_external_note_renderer(self, producer):
        self.producer = producer

    def read_effect_camera(self):
        return SimpleNamespace(
            position=list(self.camera_position),
            up=[0, 1, 0],
        )


class _Renderer:
    def __init__(self):
        self.disposed = 0
        self.models = []

    def ensure_models(self, models):
        self.models.append(set(models))

    def prepare(self, frame, order):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (  # noqa: E501
            DrawStats,
            PreparedNoteFrame,
        )

        return PreparedNoteFrame(entries=(), stats=DrawStats())

    def frame(self, frame):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (  # noqa: E501
            DrawStats,
        )

        return DrawStats()

    def bands(self):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.render_buffers import (  # noqa: E501
            create_band_buffer,
        )

        return getattr(self, "_bands", None) or (
            setattr(self, "_bands", create_band_buffer(64)) or self._bands
        )

    def set_view_projection(self, matrix):
        self.view_projection = np.array(matrix, copy=True)

    def dispose(self):
        self.disposed += 1


class _Layer:
    def __init__(self, options):
        self.options = options
        self.renderer = options.get("renderer") or _Renderer()
        self.prepared = []
        self.view_projection = None
        self.speeds = []
        self.advanced = []
        self.disposed = 0

    def prepare(self, step, order, presentation=None):
        self.prepared.append((step, order, presentation))
        return SimpleNamespace(
            entries=(
                SimpleNamespace(
                    pass_index=2,
                    key=0x1401,
                    depth=0.0,
                    draw=lambda: SimpleNamespace(draws=1),
                ),
            ),
            notes=1,
            stats=SimpleNamespace(),
        )

    def set_view_projection(self, matrix):
        self.view_projection = np.array(matrix)

    def set_speed(self, row, multiplier):
        self.speeds.append((row, multiplier))

    def advance(self, step):
        self.advanced.append(step)

    def detach_renderer(self):
        pass

    def dispose(self):
        self.disposed += 1


def _setup(*, first=None, take_pack=None, build_layer=None, inject_layer=True):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_host import (
        NoteHostInput,
    )

    signal = _Signal()
    scene = _Scene()
    layers = []
    load_calls = []
    asset_calls = []
    disposed_assets = []

    async def default_load(_chart, speed_row, _signal):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (  # noqa: E501
            ScrollTable,
        )

        load_calls.append(speed_row)
        return SimpleNamespace(
            score=SimpleNamespace(records=(), timeline={}, scroll=ScrollTable()),
            timeline=SimpleNamespace(
                meta=SimpleNamespace(default_speed_row=0),
                column=lambda _kind, _name: (),
                count=lambda _kind: 0,
            ),
            effects=(),
        )

    async def load_assets(gl, base, options):
        asset_calls.append((gl, base, options))
        return SimpleNamespace(
            textures={},
            pack=SimpleNamespace(entries={}),
            dispose=lambda: disposed_assets.append(1),
        )

    def create_layer(options):
        if build_layer is not None:
            result = build_layer(options)
            layers.append(result)
            return result
        result = _Layer(options)
        layers.append(result)
        return result

    def renderer_factory(_gl, _pack, _options):
        return _Renderer()

    input = NoteHostInput(
        canvas=SimpleNamespace(
            width=640,
            height=640,
            get_context=lambda _kind: SimpleNamespace(is_context_lost=lambda: False),
        ),
        scene=scene,
        speed_row=0,
        chart=SimpleNamespace(
            bytes=b"",
            mirror=False,
            musicId=2999,
        ),
        base="https://assets.test/",
        signal=signal,
        judge_position_offset=lambda: 0,
        critical_display_row=lambda: 0,
        first=first,
        take_pack=take_pack,
        load_chart=default_load,
        load_assets=load_assets,
        create_layer=create_layer if inject_layer else None,
        renderer_factory=renderer_factory,
        camera_view_projection=lambda _w, _h: np.zeros(16, dtype="f4"),
    )
    return input, scene, layers, disposed_assets, load_calls, asset_calls


def _frame_input(seconds=1.0, speed_row=0):
    return SimpleNamespace(
        seconds=seconds,
        speed_row=speed_row,
        speed_multiplier=1.0,
        playback_rate=1.0,
        playback_epoch=0,
        camera=SimpleNamespace(
            viewport=(640, 640),
            camera_a=np.zeros(16, dtype="f4"),
            camera_b=np.zeros(16, dtype="f4"),
            view_projection=np.eye(4, dtype="f4").reshape(-1),
        ),
        environment=SimpleNamespace(fpcw=0x037F, mxcsr=0x1F80),
    )


@pytest.mark.asyncio
async def test_host_registers_sortable_producer_and_disposes_once():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_host import (
        create_note_host,
    )

    input, scene, layers, disposed, _loads, _assets = _setup()
    host = await create_note_host(input)
    try:
        assert callable(scene.producer)
        frame = scene.producer(_frame_input())
        assert frame.notes == 1
        assert [entry.pass_index for entry in frame.entries] == [16]
        assert layers[0].prepared[0][0] == 120
        scene.producer(_frame_input(speed_row=4))
        assert len(layers) == 1
        assert layers[0].speeds[-1] == (4, 1.0)
        assert layers[0].disposed == 0
    finally:
        host.dispose()
    assert scene.producer is None
    assert layers[0].disposed == 1
    assert len(disposed) == 1
    host.dispose()
    assert len(disposed) == 1


@pytest.mark.asyncio
async def test_host_passes_live_effect_camera_position_to_each_prepare():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_host import (
        create_note_host,
    )

    input, scene, layers, _disposed, _loads, _assets = _setup()
    host = await create_note_host(input)
    try:
        scene.camera_position = [3, 57, 44]
        scene.producer(_frame_input())
        scene.camera_position = [-5, 40, 61]
        scene.producer(_frame_input())
        assert [call[1].camera_position for call in layers[0].prepared] == [
            [3, 57, 44],
            [-5, 40, 61],
        ]
    finally:
        host.dispose()


@pytest.mark.asyncio
async def test_host_reuses_already_started_chart_and_pack_request():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_host import (
        create_note_host,
    )

    first_chart = SimpleNamespace(
        score=SimpleNamespace(records=()),
        timeline=SimpleNamespace(started=True),
        effects=(),
    )

    async def first():
        return first_chart

    pack_request = SimpleNamespace(entries={})
    take_pack_calls = []

    def take_pack():
        take_pack_calls.append(1)
        return pack_request

    input, _scene, _layers, _disposed, loads, assets = _setup(
        first=first(),
        take_pack=take_pack,
    )

    host = await create_note_host(input)
    try:
        assert loads == []
        assert host.timeline is first_chart.timeline
        assert len(take_pack_calls) == 1
        assert assets[0][2]["pack"] is pack_request
    finally:
        host.dispose()


@pytest.mark.asyncio
async def test_host_abort_unregisters_producer_and_releases_assets():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_host import (
        create_note_host,
    )

    input, scene, layers, disposed, _loads, _assets = _setup()
    host = await create_note_host(input)
    input.signal.abort()
    assert scene.producer is None
    assert len(disposed) == 1
    assert layers[0].disposed == 1
    host.dispose()
    assert len(disposed) == 1


@pytest.mark.asyncio
async def test_host_releases_assets_when_layer_construction_fails():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_host import (
        create_note_host,
    )

    def fail(_options):
        raise ValueError("Judge attribution missing; rebake")

    input, scene, _layers, disposed, _loads, _assets = _setup(
        build_layer=fail,
    )
    with pytest.raises(ValueError, match="attribution"):
        await create_note_host(input)
    assert len(disposed) == 1
    assert scene.invalidations > 0


@pytest.mark.asyncio
async def test_host_retains_assets_until_successful_host_disposal():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_host import (
        create_note_host,
    )

    input, _scene, _layers, disposed, _loads, _assets = _setup()
    host = await create_note_host(input)
    assert disposed == []
    host.dispose()
    assert len(disposed) == 1


@pytest.mark.asyncio
async def test_host_invalidates_shared_gl_bindings_when_construction_fails():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_host import (
        create_note_host,
    )

    def fail(_options):
        raise RuntimeError("controlled construction failure")

    input, scene, _layers, _disposed, _loads, _assets = _setup(
        build_layer=fail,
    )
    with pytest.raises(RuntimeError, match="controlled construction"):
        await create_note_host(input)
    assert scene.invalidations > 0


@pytest.mark.asyncio
async def test_host_default_create_layer_uses_note_layer_and_injected_renderer():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_host import (
        create_note_host,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        NoteLayer,
    )

    input, scene, _layers, disposed, _loads, _assets = _setup(
        inject_layer=False,
    )
    host = await create_note_host(input)
    try:
        assert isinstance(host._state.layer, NoteLayer)
        assert isinstance(host._state.renderer, _Renderer)
        assert callable(scene.producer)
        frame = scene.producer(_frame_input())
        assert frame.entries == ()
        assert frame.notes == 0
    finally:
        renderer = host._state.renderer
        host.dispose()
    assert renderer.disposed == 1
    assert len(disposed) == 1
