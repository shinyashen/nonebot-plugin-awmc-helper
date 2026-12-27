"""落雪页面 ``rendering/notes.ts::createNoteHost`` 的可注入 Host 合同。"""

from __future__ import annotations

import inspect
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Sequence

import numpy as np

from .frame_host import FrameExternalFrame
from .note_layer import (
    NoteFrameOrder,
    NoteLayerInput,
    create_note_layer,
)
from .record_plans import build_record_plans
from .note_renderer import create_note_renderer
from .note_score_adapter import adapt_loaded_note_chart
from ...games.chunithm.chart_preview.lxchu_note_visibility import (
    step_for_seconds,
)

VISIBILITY_BLOCK_STEPS = 240
STEPS_PER_SECOND = 120.0
ACTIVE_AFTER = 2


class NoteHostError(RuntimeError):
    """页面 Note Host 的生命周期或依赖契约失败。"""


def _field(value: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if isinstance(value, Mapping) and name in value:
            return value[name]
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _throw_if_aborted(signal: Any) -> None:
    if signal is not None and bool(_field(signal, "aborted", default=False)):
        raise NoteHostError("The operation was aborted")


def _add_abort_listener(signal: Any, callback: Callable[[], None]) -> None:
    if signal is None:
        return
    for name in ("add_listener", "addEventListener"):
        method = getattr(signal, name, None)
        if method is not None:
            method("abort", callback)
            return


def _remove_abort_listener(signal: Any, callback: Callable[[], None]) -> None:
    if signal is None:
        return
    for name in ("remove_listener", "removeEventListener"):
        method = getattr(signal, name, None)
        if method is not None:
            method("abort", callback)
            return


async def _resolve(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _canvas_context(canvas: Any) -> Any:
    for name in ("get_context", "getContext"):
        method = getattr(canvas, name, None)
        if method is not None:
            return method("webgl2")
    return None


def _context_lost(gl: Any) -> bool:
    method = getattr(gl, "is_context_lost", None)
    if method is None:
        method = getattr(gl, "isContextLost", None)
    return bool(method()) if method is not None else False


def _scene_with_presentation(scene: Any, action: Callable[[Any], Any]) -> Any:
    for name in ("with_presentation", "withPresentation"):
        method = getattr(scene, name, None)
        if method is not None:
            return method(action)
    raise NoteHostError("The scene has no presentation hook")


def _scene_set_external(scene: Any, producer: Any) -> None:
    for name in ("set_external_note_renderer", "setExternalNoteRenderer"):
        method = getattr(scene, name, None)
        if method is not None:
            method(producer)
            return
    raise NoteHostError("The scene has no external note renderer slot")


def _scene_effect_camera(scene: Any) -> Any:
    for name in ("read_effect_camera", "readEffectCamera"):
        method = getattr(scene, name, None)
        if method is not None:
            return method()
    raise NoteHostError("The scene has no effect camera")


def _capture_gpu_epoch(scene: Any) -> Callable[[], Any] | None:
    """捕获宿主 presentation 的 execution sequence getter。"""
    captured: dict[str, Callable[[], Any]] = {}

    def action(device: Any) -> None:
        for canonical, alias in (
            ("execution_sequence", "executionSequence"),
            ("executionSequence", "execution_sequence"),
        ):
            value = getattr(device, canonical, None)
            if type(value) is int:
                captured["getter"] = lambda device=device, name=canonical: getattr(
                    device,
                    name,
                )
                return

    try:
        _scene_with_presentation(scene, action)
    except NoteHostError:
        return None
    return captured.get("getter")


def _invalidate_resources(scene: Any, signal: Any) -> None:
    if signal is not None and bool(_field(signal, "aborted", default=False)):
        return
    try:
        _scene_with_presentation(
            scene,
            lambda device: (
                device.mark_resources_unknown()
                if hasattr(device, "mark_resources_unknown")
                else device.markResourcesUnknown()
            ),
        )
    except NoteHostError:
        pass


@dataclass(frozen=True, slots=True)
class LoadedChartLike:
    score: Any
    timeline: Any
    effects: Any = None
    motion: Any = None
    lifetimes: Any = None
    live_playback: Any = None
    mirrored: Any = None


@dataclass(frozen=True, slots=True)
class NoteHostInput:
    canvas: Any
    scene: Any
    speed_row: int
    chart: Any
    base: str
    signal: Any
    judge_position_offset: Callable[[], float]
    critical_display_row: Callable[[], int]
    first: Any = None
    take_pack: Callable[[], Any] | None = None
    field: Any = None
    session: Any = None
    effects: Any = None
    on_change: Callable[[], None] | None = None
    live: Callable[[Any], Any] | None = None
    live_effects: Callable[[], Any] | None = None
    load_chart: Callable[[Any, int, Any], Any] | None = None
    load_assets: Callable[[Any, str, dict[str, Any]], Any] | None = None
    create_layer: Callable[[Any], Any] | None = None
    renderer_factory: Callable[[Any, Any, dict[str, Any]], Any] | None = None
    create_effect_slot: Callable[[Any, Any], Any] | None = None
    camera_view_projection: Callable[[int, int], np.ndarray] | None = None
    create_sort_camera: Callable[[Any, Any, Any], Any] | None = None


@dataclass(slots=True)
class _State:
    first: Any
    assets: Any
    layer: Any
    mirrored_layer: Any
    renderer: Any
    effect_slot: Any
    layout_mirror: bool
    mirror: bool
    registered: bool = False
    disposed: bool = False
    live: Any = None
    live_slack: int = 0
    speed_row: int = 0
    speed_multiplier: float = 1.0
    gpu_epoch: Callable[[], Any] | None = None


def _normalize_chart(chart: Any, speed_row: int) -> Any:
    """把 worker 的 PlayScore/timeline 结果接到上游 NoteScore。

    已经适配的 chart 保持原对象；测试或宿主提供的已 shaped chart 也不会被复制。
    """
    score = _field(chart, "score")
    if score is not None and hasattr(score, "source"):
        return adapt_loaded_note_chart(chart, speed_row=speed_row)
    return chart


def _create_note_layer_from_options(options: dict[str, Any]) -> Any:
    """``NoteHostInput.create_layer`` 缺省时的生产 layer 构造。"""
    renderer_factory = options.get("renderer_factory") or create_note_renderer
    return create_note_layer(
        NoteLayerInput(
            pack=options["pack"],
            score=options["score"],
            timeline=options["timeline"],
            speed_row=int(options["speed_row"]),
            view_projection=options["view_projection"],
            renderer=options.get("renderer"),
            renderer_factory=renderer_factory,
            gl=options.get("gl"),
            strict_resources=bool(options.get("strict_resources", False)),
            record_plans=options.get("record_plans"),
            motion=options.get("motion"),
            lifetimes=options.get("lifetimes"),
            live_playback_data=options.get("live_playback_data"),
            visibility_block_steps=options.get("visibility_block_steps"),
            textures=options.get("textures"),
            textures_by_name=options.get("textures_by_name"),
            live=options.get("live"),
            live_slack=int(options.get("live_slack", 0)),
            band_assemblers=options.get("band_assemblers"),
        )
    )


class NoteHost:
    """绑定 NoteLayer、资源与 FrameSurface producer 的 page host。"""

    def __init__(
        self,
        input: NoteHostInput,
        state: _State,
        view_projection: np.ndarray,
    ):
        self.input = input
        self._state = state
        self._view_projection = view_projection
        self._textures_by_name: dict[str, Any] = {}
        self._textures = state.assets.textures
        self._layer_options: dict[str, Any] = {}
        self._band_sort_inputs: dict[str, tuple[Sequence[float], float]] = {}

    @property
    def chart(self) -> Any:
        return self._state.first

    @property
    def score(self) -> Any:
        return self._state.first.score

    @property
    def timeline(self) -> Any:
        return self._state.first.timeline

    @property
    def effects(self) -> Any:
        return getattr(self._state.first, "effects", None)

    @property
    def textures(self) -> Any:
        return self._textures

    @property
    def view_projection(self) -> np.ndarray:
        return self._view_projection

    def select_mirror(self, mirror: bool) -> None:
        if mirror != self._state.layout_mirror and self._state.mirrored_layer is None:
            raise NoteHostError("Mirrored note layout is unavailable")
        self._state.mirror = bool(mirror)

    def _dispose_layers(self, primary: Any, alternate: Any) -> None:
        if alternate is not None:
            alternate.dispose()
        if primary is not None:
            primary.dispose()

    def _rebuild(
        self,
        next_chart: Any,
        next_mirror: bool,
        next_live: Any,
    ) -> None:
        next_chart = _normalize_chart(next_chart, self._state.speed_row)
        create_layer = self.input.create_layer or _create_note_layer_from_options
        plans = build_record_plans(self._state.assets.pack, next_chart.score)
        mirror_chart = getattr(next_chart, "mirrored", None)
        alternate = (
            build_record_plans(
                self._state.assets.pack,
                mirror_chart.score,
            )
            if mirror_chart is not None
            else None
        )
        models = set(plans.required_models)
        if alternate is not None:
            models.update(alternate.required_models)
        texture_ids: set[str] = set()
        for name in models:
            meta = self._state.assets.pack.entries[name].meta
            for material in meta.get("materials", ()):
                for texture in material.get("textureNames", ()):
                    if texture is not None:
                        texture_ids.add(texture)
        ensure_textures = getattr(
            self._state.assets,
            "ensure_textures",
            None,
        )
        if ensure_textures is not None:
            ensure_textures(texture_ids)
        for name, value in self._state.assets.textures.items():
            texture = _field(value, "texture", default=value)
            if isinstance(self._textures_by_name, dict):
                self._textures_by_name[name] = texture
        ensure_models = getattr(
            self._state.renderer,
            "ensure_models",
            None,
        )
        if ensure_models is not None:
            ensure_models(set(models))

        options = {
            **self._layer_options,
            "timeline": next_chart.timeline,
            "score": next_chart.score,
            "motion": getattr(next_chart, "motion", None),
            "lifetimes": getattr(next_chart, "lifetimes", None),
            "live_playback_data": getattr(
                next_chart,
                "live_playback",
                getattr(next_chart, "livePlayback", None),
            ),
            "live": next_live,
            "live_slack": self._state.live_slack,
            "speed_row": self._state.speed_row,
            "record_plans": plans,
            "gl": self._layer_options.get("gl"),
            "renderer_factory": (self.input.renderer_factory or create_note_renderer),
            "textures": self._layer_options.get("textures"),
            "textures_by_name": self._textures_by_name,
            "visibility_block_steps": VISIBILITY_BLOCK_STEPS,
            "strict_resources": True,
        }
        next_layer = None
        next_alternate = None
        try:
            attached = {
                **options,
                "renderer": self._state.renderer,
            }
            if create_layer in {
                _create_note_layer_from_options,
                create_note_layer,
            }:
                next_layer = self._make_layer(
                    create_layer,
                    attached,
                )
            else:
                try:
                    next_layer = self._make_layer(create_layer, attached)
                except TypeError:
                    next_layer = self._make_layer(
                        create_layer,
                        options,
                        attached_renderer=self._state.renderer,
                    )
            if mirror_chart is not None:
                mirror_options = {
                    **options,
                    "score": mirror_chart.score,
                    "record_plans": alternate,
                    "renderer": self._state.renderer,
                }
                if create_layer in {
                    _create_note_layer_from_options,
                    create_note_layer,
                }:
                    next_alternate = self._make_layer(
                        create_layer,
                        mirror_options,
                    )
                else:
                    try:
                        next_alternate = self._make_layer(
                            create_layer,
                            mirror_options,
                        )
                    except TypeError:
                        next_alternate = self._make_layer(
                            create_layer,
                            {
                                **options,
                                "score": mirror_chart.score,
                                "record_plans": alternate,
                            },
                            attached_renderer=self._state.renderer,
                        )
            next_layer.set_speed(
                self._state.speed_row,
                self._state.speed_multiplier,
            )
            if next_alternate is not None:
                next_alternate.set_speed(
                    self._state.speed_row,
                    self._state.speed_multiplier,
                )
        except Exception:
            self._dispose_layers(next_layer, next_alternate)
            raise
        finally:
            _invalidate_resources(self.input.scene, self.input.signal)
        self._dispose_layers(
            self._state.layer,
            self._state.mirrored_layer,
        )
        self._state.layer = next_layer
        self._state.mirrored_layer = next_alternate
        self._state.first = next_chart
        self._state.layout_mirror = bool(next_mirror)
        self._state.live = next_live

    def _make_layer(
        self,
        factory: Callable[[Any], Any],
        options: dict[str, Any],
        attached_renderer: Any = None,
    ) -> Any:
        if factory in {_create_note_layer_from_options, create_note_layer}:
            return create_note_layer(
                NoteLayerInput(
                    pack=self._state.assets.pack,
                    score=options["score"],
                    timeline=options["timeline"],
                    speed_row=int(options["speed_row"]),
                    view_projection=self._view_projection,
                    renderer=attached_renderer or options.get("renderer"),
                    renderer_factory=(
                        options.get("renderer_factory") or create_note_renderer
                    ),
                    gl=options.get("gl"),
                    strict_resources=True,
                    record_plans=options["record_plans"],
                    motion=options.get("motion"),
                    lifetimes=options.get("lifetimes"),
                    live_playback_data=options.get("live_playback_data"),
                    visibility_block_steps=VISIBILITY_BLOCK_STEPS,
                    textures=options.get("textures"),
                    textures_by_name=self._textures_by_name,
                    live=options.get("live"),
                    live_slack=int(options.get("live_slack", 0)),
                )
            )
        return factory(options)

    def replace_chart(self, next_chart: Any, next_mirror: bool) -> None:
        next_chart = _normalize_chart(next_chart, self._state.speed_row)
        next_live = self.input.live(next_chart) if self.input.live is not None else None
        self._rebuild(next_chart, next_mirror, next_live)

    def show_recorded(self) -> Callable[[], None]:
        previous = self._state.live
        self._rebuild(
            self._state.first,
            self._state.layout_mirror,
            None,
        )

        def restore() -> None:
            self._rebuild(
                self._state.first,
                self._state.layout_mirror,
                previous,
            )

        return restore

    def set_live_slack(self, steps: int) -> None:
        if steps == self._state.live_slack:
            return
        self._state.live_slack = int(steps)
        self._rebuild(
            self._state.first,
            self._state.layout_mirror,
            self._state.live,
        )

    def dispose(self) -> None:
        state = self._state
        if state.disposed:
            return
        state.disposed = True
        _remove_abort_listener(self.input.signal, self.dispose)
        if state.registered:
            _scene_set_external(self.input.scene, None)
        try:
            if state.effect_slot is not None:
                state.effect_slot.dispose()
            self._dispose_layers(state.layer, state.mirrored_layer)
            if state.renderer is not None:
                state.renderer.dispose()
            state.assets.dispose()
        finally:
            _invalidate_resources(self.input.scene, self.input.signal)


def create_producer(
    host: NoteHost,
    state: _State,
) -> Callable[[Any], FrameExternalFrame]:
    def frame(input: Any) -> FrameExternalFrame:
        _throw_if_aborted(host.input.signal)
        if state.disposed:
            raise NoteHostError("Note host is disposed")
        gl = _field(host, "_gl", default=None)
        if gl is not None and _context_lost(gl):
            raise NoteHostError("WebGL 上下文已丢失")
        selected = (
            state.layer if state.mirror == state.layout_mirror else state.mirrored_layer
        )
        if selected is None:
            raise NoteHostError("Selected note layout is unavailable")
        speed_row = int(_field(input, "speed_row", "speedRow", default=state.speed_row))
        multiplier = float(
            _field(
                input,
                "speed_multiplier",
                "speedMultiplier",
                default=1.0,
            )
        )
        if speed_row != state.speed_row or multiplier != state.speed_multiplier:
            state.layer.set_speed(speed_row, multiplier)
            if state.mirrored_layer is not None:
                state.mirrored_layer.set_speed(
                    speed_row,
                    multiplier,
                )
            state.speed_row = speed_row
            state.speed_multiplier = multiplier
        seconds = float(_field(input, "seconds"))
        camera = _field(input, "camera")
        view_projection = _field(
            camera,
            "view_projection",
            "viewProjection",
        )
        if view_projection is not None:
            host._view_projection[:] = np.asarray(
                view_projection,
                dtype="f4",
            )
        selected.set_view_projection(host._view_projection)
        step = max(step_for_seconds(seconds), ACTIVE_AFTER)
        inactive = state.mirrored_layer if selected is state.layer else state.layer
        if inactive is not None:
            inactive.advance(step)
        camera_position = list(
            _field(_scene_effect_camera(host.input.scene), "position")
        )
        sorter: dict[str, Any] = {}

        def get_sorter() -> Any:
            if "value" not in sorter:
                camera_a = _field(camera, "camera_a", "cameraA")
                camera_b = _field(camera, "camera_b", "cameraB")
                environment = _field(input, "environment")
                if host.input.create_sort_camera is not None:
                    sorter["value"] = host.input.create_sort_camera(
                        camera_a,
                        camera_b,
                        environment,
                    )
                else:
                    from .sort_depth import create_sort_depth_camera

                    sorter["value"] = create_sort_depth_camera(
                        camera_a,
                        camera_b,
                        environment,
                    )
            return sorter["value"]

        def model_depth(joint: Any, offset: float) -> float:
            return float(get_sorter().model(joint, offset))

        def band_depth(profile: str) -> float:
            inputs = host._band_sort_inputs.get(profile)
            if inputs is None:
                entry = state.assets.pack.entries.get(profile)
                meta = getattr(entry, "meta", {}) if entry is not None else {}
                position = meta.get("sortPosition")
                offset = meta.get("sortDistanceOffset")
                if (
                    not isinstance(position, (list, tuple))
                    or len(position) != 3
                    or not isinstance(offset, (int, float))
                ):
                    raise ValueError(
                        f"Band {profile} has no primitive sort inputs; "
                        "rebuild the note pack"
                    )
                inputs = (position, float(offset))
                host._band_sort_inputs[profile] = inputs
            return float(get_sorter().primitive(inputs[0], inputs[1]))

        order = NoteFrameOrder(
            camera_position=camera_position,
            model_depth=model_depth,
            band_depth=band_depth,
            gpu_epoch=state.gpu_epoch,
        )
        frame = selected.prepare(
            step,
            order,
            max(seconds * STEPS_PER_SECOND, ACTIVE_AFTER),
        )
        effect_elements: Sequence[Any] = ()
        if state.effect_slot is not None:
            from types import SimpleNamespace

            effect_input = SimpleNamespace(
                seconds=seconds,
                speed_row=speed_row,
                speed_multiplier=multiplier,
                camera=camera,
                environment=_field(input, "environment"),
                effects=(
                    host.input.live_effects()
                    if host.input.live_effects is not None
                    else (
                        state.first.effects
                        if state.mirror == state.layout_mirror
                        else state.first.mirrored.effects
                    )
                ),
                playback_rate=float(
                    _field(input, "playback_rate", "playbackRate", default=1.0)
                ),
                playback_epoch=int(
                    _field(input, "playback_epoch", "playbackEpoch", default=0)
                ),
                judge_position_offset=host.input.judge_position_offset(),
                critical_display_row=host.input.critical_display_row(),
            )
            effect_elements = state.effect_slot.frame(effect_input) or ()
        entries: list[Any] = []
        field_effects: list[Any] = []
        for entry in frame.entries:
            raw_pass = _field(
                entry,
                "pass_index",
                "pass",
                default=None,
            )
            key = int(_field(entry, "key", default=0))
            mapped = (
                8
                if raw_pass == 0
                else 12
                if raw_pass == 1
                else 16
                if raw_pass == 2
                else (4 if key < 0x8000 else 24)
                if raw_pass == 3
                else None
            )
            if mapped is None:
                raise ValueError(f"Unsupported note pass {raw_pass}")
            entries.append(
                type(
                    "_MappedEntry",
                    (),
                    {
                        "entry": entry,
                        "pass_index": mapped,
                        "key": key,
                        "depth": _field(entry, "depth", default=0.0),
                        "source": _field(entry, "source", default=None),
                        "requires_depth_snapshot": False,
                        "draw": lambda context=None, entry=entry: entry.draw(),
                    },
                )()
            )
        for effect in effect_elements:
            if int(_field(effect, "key", default=0)) < 0x100:
                field_effects.append(effect)
            else:
                entries.append(effect)
        return FrameExternalFrame(
            entries=tuple(entries),
            notes=int(frame.notes),
            field_effects=(tuple(field_effects) if field_effects else None),
        )

    return frame


async def create_note_host(input: NoteHostInput) -> NoteHost:
    """创建页面 Note Host；所有 GL/资源/Worker 入口均可注入。"""
    if input.load_chart is None and input.first is None:
        raise NoteHostError("NoteHost requires first or load_chart")
    if input.load_assets is None:
        raise NoteHostError("NoteHost requires load_assets")
    effect_slot = None
    if input.effects is not None:
        if input.create_effect_slot is None:
            raise NoteHostError("Effect host requires create_effect_slot")
        effect_slot = input.create_effect_slot(
            input.effects,
            input.on_change,
        )
    try:
        _throw_if_aborted(input.signal)
        first_source = input.first
        if first_source is None:
            assert input.load_chart is not None
            first_source = input.load_chart(
                input.chart,
                input.speed_row,
                input.signal,
            )
        first = await _resolve(first_source)
        _throw_if_aborted(input.signal)
        gl = _canvas_context(input.canvas)
        if gl is None:
            raise NoteHostError("The scene's WebGL context is not available")
        first = _normalize_chart(first, input.speed_row)
    except Exception:
        if effect_slot is not None:
            effect_slot.dispose()
        raise

    pack_request = input.take_pack() if input.take_pack is not None else None
    asset_options = {
        "compile_programs": False,
        "pack": pack_request,
    }
    plans = None
    mirrored_plans = None
    if input.field is not None:

        def texture_ids(pack: Any) -> set[str]:
            nonlocal plans, mirrored_plans
            plans = build_record_plans(pack, first.score)
            if getattr(first, "mirrored", None) is not None:
                mirrored_plans = build_record_plans(
                    pack,
                    first.mirrored.score,
                )
                models = set(plans.required_models)
                models.update(mirrored_plans.required_models)
            else:
                models = set(plans.required_models)
            ids: set[str] = set()
            for name in models:
                meta = pack.entries[name].meta
                for material in meta.get("materials", ()):
                    ids.update(
                        texture
                        for texture in material.get(
                            "textureNames",
                            (),
                        )
                        if texture is not None
                    )
            for name, entry in pack.entries.items():
                if name.startswith("note/band/"):
                    ids.add(entry.meta["texture"])
            return ids

        asset_options["texture_ids"] = texture_ids
    try:
        assets = await _resolve(
            input.load_assets(
                gl,
                input.base,
                asset_options,
            )
        )
        _throw_if_aborted(input.signal)
    except Exception:
        if effect_slot is not None:
            effect_slot.dispose()
        _invalidate_resources(input.scene, input.signal)
        raise

    view_projection = (
        input.camera_view_projection(
            input.canvas.width,
            input.canvas.height,
        )
        if input.camera_view_projection is not None
        else np.zeros(16, dtype="f4")
    )
    textures_by_name = {
        name: _field(value, "texture", default=value)
        for name, value in assets.textures.items()
    }
    live = input.live(first) if input.live is not None else None
    renderer_factory = input.renderer_factory or create_note_renderer
    options = {
        "gl": gl,
        "strict_resources": True,
        "pack": assets.pack,
        "speed_row": input.speed_row,
        "visibility_block_steps": VISIBILITY_BLOCK_STEPS,
        "view_projection": view_projection,
        "textures_by_name": textures_by_name,
        "score": first.score,
        "timeline": first.timeline,
        "motion": getattr(first, "motion", None),
        "lifetimes": getattr(first, "lifetimes", None),
        "live_playback_data": getattr(
            first,
            "live_playback",
            getattr(first, "livePlayback", None),
        ),
        "live": live,
        "live_slack": 0,
        "record_plans": plans,
        "renderer_factory": renderer_factory,
    }
    layer = None
    mirrored_layer = None
    renderer = None
    try:
        _throw_if_aborted(input.signal)
        create_layer = input.create_layer or _create_note_layer_from_options
        layer = create_layer(options)
        renderer = layer.renderer
        detach = getattr(layer, "detach_renderer", None)
        if detach is None:
            detach = getattr(layer, "detachRenderer")
        detach()
        if getattr(first, "mirrored", None) is not None:
            mirrored_options = {
                **options,
                "score": first.mirrored.score,
                "record_plans": mirrored_plans,
                "renderer": renderer,
            }
            mirrored_layer = create_layer(mirrored_options)
        _invalidate_resources(input.scene, input.signal)
    except Exception:
        if mirrored_layer is not None:
            mirrored_layer.dispose()
        if layer is not None:
            layer.dispose()
        if renderer is not None:
            renderer.dispose()
        assets.dispose()
        if effect_slot is not None:
            effect_slot.dispose()
        _invalidate_resources(input.scene, input.signal)
        raise

    layout_mirror = bool(
        _field(first.score, "mirror", default=getattr(input.chart, "mirror", False))
    )
    state = _State(
        first=first,
        assets=assets,
        layer=layer,
        mirrored_layer=mirrored_layer,
        renderer=renderer,
        effect_slot=effect_slot,
        layout_mirror=layout_mirror,
        mirror=layout_mirror,
        live=live,
        speed_row=input.speed_row,
        gpu_epoch=_capture_gpu_epoch(input.scene),
    )
    host = NoteHost(input, state, view_projection)
    host._textures = assets.textures
    host._textures_by_name = textures_by_name
    host._layer_options = {
        "gl": gl,
        "pack": assets.pack,
        "visibility_block_steps": VISIBILITY_BLOCK_STEPS,
        "view_projection": view_projection,
        "textures_by_name": textures_by_name,
        "textures": None,
        "renderer_factory": renderer_factory,
        "strict_resources": True,
    }
    host._gl = gl  # type: ignore[attr-defined]
    producer = create_producer(host, state)
    _scene_set_external(input.scene, producer)
    state.registered = True
    _add_abort_listener(input.signal, host.dispose)
    _throw_if_aborted(input.signal)
    return host


__all__ = [
    "ACTIVE_AFTER",
    "STEPS_PER_SECOND",
    "VISIBILITY_BLOCK_STEPS",
    "LoadedChartLike",
    "NoteHost",
    "NoteHostError",
    "NoteHostInput",
    "create_note_host",
]
