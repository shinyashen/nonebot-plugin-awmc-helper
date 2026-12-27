"""落雪 ``notes/render/noteRenderer.ts`` 的 Notes 生产 renderer。

CPU 侧的实例/band 缓冲、binding 生成、排序、合批、prepared frame 生命周期与 GPU
epoch 状态在这里闭合；具体 GL 调用经 ``NoteDrawContext`` 适配。默认上下文直接驱动
ModernGL，也让同一合同可以用记录型上下文做无硬件验收。
"""

from __future__ import annotations

import math
import time
import struct
from typing import Any, Protocol, cast
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

import numpy as np

from .pack import Pack
from .evaluate import EvaluatedInstance
from .note_layer import (
    DrawStats,
    FrameInput,
    NoteFrameOrder,
    PreparedNoteFrame,
)
from .draw_groups import (
    PassSortMode,
    order_instances,
    rebatch_by_mesh,
    create_group_order,
)
from .gpu_moderngl import ModernglGpuRuntime
from .gpu_samplers import SamplerCache, slot_samplers, create_sampler_cache
from .gpu_uniforms import (
    AppliedUniforms,
    resolve_uniforms,
    apply_packed_textures,
    apply_program_uniforms,
    create_uniform_scratch,
    clear_packed_texture_cache,
)
from .note_runtime import NoteInstance
from .note_material import (
    NoteSampler,
    read_note_model_materials,
)
from .note_programs import (
    INSTANCED_ATTRIBUTES,
    split_shader,
    instanced_shader,
)
from .render_buffers import (
    INSTANCE_BYTES,
    HOLD_VERTEX_BYTES,
    BandBuffer,
    InstanceBuffer,
    create_band_buffer,
    create_instance_buffer,
)
from .gpu_device_state import (
    DEVICE_UNIFORMS,
    DeviceState,
    DeviceStateSet,
    create_device_state,
    compile_device_state,
    assert_device_uniforms,
)
from .gpu_mesh_binding import MeshBindingFields, mesh_binding_of
from .note_gl_bindings import NoteGlBinding, build_note_gl_binding
from .note_binding_adapter import (
    selected_frame,
    runtime_instance_for,
    pack_material_resolver,
)

MAX_PASSES = 64
DEFAULT_INSTANCE_CAPACITY = 32768
DEFAULT_BAND_VERTEX_CAPACITY = 65536
# GPU 缓冲按 four vec3 分开上传；这是现代 GL 的布局，和 packed buffer stride 一致。
_INSTANCE_FORMAT = "3f 3f 3f 3f/i"
_MESH_FORMATS = {
    "pos_uv0": ("3f 2f", ("aPosition", "aUv0")),
    "pos_uv0_color": ("3f 2f 4f", ("aPosition", "aUv0", "aColor")),
    "pos_uv0_uv1_color": (
        "3f 2f 2f 4f",
        ("aPosition", "aUv0", "aUv1", "aColor"),
    ),
}
_BAND_FORMAT = "3f 4f 2f"
_BAND_ATTRIBUTES = ("aPosition", "aColor", "aUv0")


class NoteRendererError(ValueError):
    """Notes renderer 的容量、排序、状态或生命周期契约失败。"""


class NoteDrawContext(Protocol):
    """GL 提交边界；renderer 的排序与生命周期不依赖具体上下文。"""

    def ensure_models(self, models: set[str]) -> None: ...

    def supports_model(self, model: str) -> bool: ...

    def begin_frame(self, serial: int) -> None: ...

    def invalidate_state(self) -> None: ...

    def draw_binding(
        self,
        binding: NoteGlBinding,
        packets: Sequence[NoteInstance],
        view_projection: np.ndarray,
    ) -> int: ...

    def draw_band(
        self,
        profile: str,
        vertices: Sequence[bytes],
        scalar: float,
        view_projection: np.ndarray,
    ) -> int: ...

    def dispose(self) -> None: ...


@dataclass(frozen=True, slots=True)
class _Resolved:
    evaluated: EvaluatedInstance
    instance: NoteInstance
    binding: NoteGlBinding
    pass_index: int
    key: int
    depth: float
    material_order: int
    mesh_order: int


@dataclass(frozen=True, slots=True)
class _BandResolved:
    profile: str
    first: int
    vertices: int
    key: int
    scalar: float
    pass_index: int
    depth: float


def _finite_depth(value: float, label: str) -> float:
    number = float(np.float32(value))
    if not math.isfinite(number) or number != float(value):
        raise NoteRendererError(
            f"{label} has a non-finite or non-binary32 sort depth {value!r}"
        )
    return number


def _depth_bits(value: float) -> int:
    normal = 0.0 if value == 0 else float(value)
    return int(np.asarray([normal], dtype="<f4").view("<u4")[0])


def _integer_value(value: Any, label: str) -> int:
    if type(value) is not int:
        raise NoteRendererError(f"{label} must be an integer, got {value!r}")
    return value


def _state_commands(value: Any, label: str) -> tuple[tuple[int, int], ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise NoteRendererError(f"{label} render state commands must be a sequence")
    output: list[tuple[int, int]] = []
    for command in value:
        if (
            not isinstance(command, (list, tuple))
            or len(command) != 2
            or type(command[0]) is not int
            or type(command[1]) is not int
        ):
            raise NoteRendererError(f"{label} has a malformed render state command")
        output.append((command[0], command[1]))
    return tuple(output)


class NoteRenderer:
    """把一份 ``FrameInput`` 转为可提交的 ``NoteGlBinding`` 与绘制条目。"""

    def __init__(
        self,
        gl: Any,
        pack: Pack,
        options: Mapping[str, Any],
        *,
        context: NoteDrawContext | None = None,
    ) -> None:
        self.gl = gl
        self.pack = pack
        self.options = dict(options)
        self.instance_capacity = int(
            options.get("instance_capacity", DEFAULT_INSTANCE_CAPACITY)
        )
        self.band_vertex_capacity = int(
            options.get("band_vertex_capacity", DEFAULT_BAND_VERTEX_CAPACITY)
        )
        if (
            type(self.instance_capacity) is not int
            or self.instance_capacity <= 0
            or type(self.band_vertex_capacity) is not int
            or self.band_vertex_capacity <= 0
        ):
            raise NoteRendererError(
                "Note renderer capacities must be positive integers"
            )
        self._instance_buffer = create_instance_buffer(self.instance_capacity)
        self._band_buffer = create_band_buffer(self.band_vertex_capacity)
        self._sort_modes: dict[int, PassSortMode] = {
            int(key): cast(PassSortMode, str(value))
            for key, value in dict(options.get("pass_sort_modes", {})).items()
        }
        view_projection = options.get("view_projection")
        self._view_projection = (
            np.asarray(view_projection, dtype="f4").reshape(-1).copy()
            if view_projection is not None
            else np.zeros(16, dtype="f4")
        )
        if len(self._view_projection) not in {12, 16}:
            raise NoteRendererError(
                "A view-projection matrix must have 12 or 16 floats"
            )
        self._resolve_material = pack_material_resolver(pack)
        for name, entry in pack.entries.items():
            if not name.startswith("note/band/"):
                continue
            pass_index = _integer_value(entry.meta.get("pass", 0), f"Band {name}")
            mode = self._sort_modes.get(pass_index, "keyAscending")
            if mode != "keyAscending":
                raise NoteRendererError(
                    f"Band {name} is in pass {pass_index}, which sorts by {mode}"
                )
        self._draw_context = context or self._create_context(gl, pack, options)
        self._source = object()
        self._preparation = 0
        self._frame_serial = 0
        self._last_epoch: Any = None
        self._disposed = False
        self._required_models = frozenset(options.get("required_models") or ())
        self._per_note_only: set[str] = set()
        models = options.get("models")
        if models is not None:
            self.ensure_models(set(models))

    @staticmethod
    def _create_context(
        gl: Any,
        pack: Pack,
        options: Mapping[str, Any],
    ) -> NoteDrawContext:
        supplied = options.get("draw_context")
        if supplied is not None:
            return supplied  # type: ignore[return-value]
        factory = getattr(gl, "create_note_draw_context", None)
        if callable(factory):
            return cast(NoteDrawContext, factory(pack, options))
        if gl is None:
            raise NoteRendererError("A WebGL/modern GL context is required")
        return ModernglNoteDrawContext(
            gl,
            pack,
            textures=options.get("textures"),
            textures_by_name=options.get("textures_by_name"),
            instance_capacity=options.get(
                "instance_capacity",
                DEFAULT_INSTANCE_CAPACITY,
            ),
            band_vertex_capacity=options.get(
                "band_vertex_capacity",
                DEFAULT_BAND_VERTEX_CAPACITY,
            ),
        )

    def ensure_models(self, models: set[str]) -> None:
        if self._disposed:
            raise NoteRendererError("The note renderer has been disposed")
        self._draw_context.ensure_models(set(models))
        for model in models:
            if not self._draw_context.supports_model(model):
                self._per_note_only.add(model)
        for model in self._required_models:
            if not self._draw_context.supports_model(model):
                raise NoteRendererError(
                    f"Required model {model} has no usable GL binding"
                )

    def set_view_projection(self, matrix: np.ndarray) -> None:
        if self._disposed:
            raise NoteRendererError("The note renderer has been disposed")
        value = np.asarray(matrix, dtype="f4").reshape(-1).copy()
        if len(value) not in {12, 16}:
            raise NoteRendererError(
                "A view-projection matrix must have 12 or 16 floats"
            )
        if not np.all(np.isfinite(value)):
            raise NoteRendererError("The view-projection matrix must be finite")
        self._view_projection = value

    def instances(self) -> InstanceBuffer:
        return self._instance_buffer

    def bands(self) -> BandBuffer:
        return self._band_buffer

    def per_note_only(self) -> frozenset[str]:
        return frozenset(self._per_note_only)

    def _resolve_frame(
        self,
        frame: FrameInput,
    ) -> tuple[list[_Resolved | None], list[_BandResolved]]:
        if len(frame.instances) > self.instance_capacity:
            raise NoteRendererError(
                f"Frame has {len(frame.instances)} instances, "
                f"capacity {self.instance_capacity}"
            )
        resolved: list[_Resolved | None] = []
        for evaluated in frame.instances:
            material = self._resolve_material(evaluated.model, evaluated.mesh)
            uv_frame = selected_frame(evaluated, material, frame)
            packet = runtime_instance_for(evaluated, material, uv_frame)
            binding = build_note_gl_binding(
                packet,
                material,
                frame=uv_frame,
            )
            entry = _Resolved(
                evaluated=evaluated,
                instance=packet,
                binding=binding,
                pass_index=binding.note_pass,
                key=binding.key,
                depth=binding.depth,
                material_order=material.order,
                mesh_order=material.order,
            )
            if (
                evaluated.model in self._per_note_only
                or not self._draw_context.supports_model(evaluated.model)
            ):
                resolved.append(None)
            else:
                resolved.append(entry)
        bands: list[_BandResolved] = []
        for raw in frame.bands:
            profile = str(
                raw.get("profile")
                if isinstance(raw, Mapping)
                else getattr(raw, "profile")
            )
            entry = self.pack.entries.get(profile)
            if entry is None or entry.kind != "table":
                raise NoteRendererError(f"The pack carries no band {profile}")
            first = _integer_value(
                raw.get("first") if isinstance(raw, Mapping) else getattr(raw, "first"),
                f"Band {profile} first",
            )
            vertices = _integer_value(
                raw.get("vertices")
                if isinstance(raw, Mapping)
                else getattr(raw, "vertices"),
                f"Band {profile} vertices",
            )
            if (
                first < 0
                or vertices < 0
                or first + vertices > self._band_buffer.count()
            ):
                raise NoteRendererError(
                    f"Prepared band {profile} lies outside the written vertex buffer"
                )
            if vertices == 0:
                continue
            key = _integer_value(
                raw.get("key") if isinstance(raw, Mapping) else getattr(raw, "key"),
                f"Band {profile} key",
            )
            if not 0 <= key <= 0xFFFF:
                raise NoteRendererError("Band key must be a u16")
            pass_index = _integer_value(
                entry.meta.get("pass", 0),
                f"Band {profile} pass",
            )
            if not 0 <= pass_index < MAX_PASSES:
                raise NoteRendererError(
                    f"Band {profile} names pass {pass_index}, outside "
                    f"0..{MAX_PASSES - 1}"
                )
            bands.append(
                _BandResolved(
                    profile=profile,
                    first=first,
                    vertices=vertices,
                    key=key,
                    scalar=float(
                        raw.get("scalar", 0.0)
                        if isinstance(raw, Mapping)
                        else getattr(raw, "scalar", 0.0)
                    ),
                    pass_index=pass_index,
                    depth=0.0,
                )
            )
        return resolved, bands

    def _sort_position(
        self,
        resolved: _Resolved,
    ) -> tuple[int, ...] | None:
        mode = self._sort_modes.get(resolved.pass_index)
        if mode is None:
            return None
        bits = _depth_bits(resolved.depth)
        if mode in {"depthAscending", "depthDescending"}:
            return (bits,)
        return (resolved.key, bits)

    def _run_groups(
        self,
        resolved: Sequence[_Resolved | None],
        frame: FrameInput,
    ) -> tuple[list[int], list[list[_Resolved]]]:
        run_of = [-1] * len(resolved)
        runs: list[list[_Resolved]] = []
        class_last: dict[int, dict[tuple[int, ...], int]] = {}
        for index, item in enumerate(resolved):
            if item is None:
                continue
            position = self._sort_position(item)
            run = -1
            if position is not None:
                positions = class_last.setdefault(item.pass_index, {})
                previous_index = positions.get(position)
                if previous_index is not None:
                    previous = resolved[previous_index]
                    assert previous is not None
                    if (
                        previous.instance.model == item.instance.model
                        and previous.instance.mesh == item.instance.mesh
                        and (
                            previous.binding.uv_tracks == ()
                            or previous.binding.frame == item.binding.frame
                        )
                    ):
                        run = run_of[previous_index]
                positions[position] = index
            if run < 0:
                run = len(runs)
                runs.append([])
            run_of[index] = run
            runs[run].append(item)
        return run_of, runs

    def _ordered_instances(
        self,
        resolved: Sequence[_Resolved | None],
    ) -> list[list[_Resolved]]:
        buckets: dict[int, list[_Resolved]] = {}
        for item in resolved:
            if item is None:
                continue
            buckets.setdefault(item.pass_index, []).append(item)
        output: list[list[_Resolved]] = []
        for pass_index in sorted(buckets):
            members = buckets[pass_index]
            keys = np.asarray([member.key for member in members], dtype="i4")
            depths = np.asarray([member.depth for member in members], dtype="f8")
            state = create_group_order(len(members))
            mode = self._sort_modes.get(pass_index, "keyAscending")
            groups = order_instances(keys, depths, len(members), mode, state)
            ordered = [
                members[int(state.order[position])] for position in range(len(members))
            ]
            # Re-batch each equal-key span by mesh when the pattern is regular; this
            # preserves order between different depths and sort positions.
            for group in range(groups):
                first = int(state.group_starts[group])
                end = (
                    int(state.group_starts[group + 1])
                    if group + 1 < groups
                    else len(members)
                )
                span = ordered[first:end]
                if len(span) > 1:
                    indices = np.arange(len(span), dtype="i4")
                    target = np.empty_like(indices)
                    _, changed = rebatch_by_mesh(
                        indices,
                        0,
                        len(span),
                        lambda slot: span[slot].instance.model,
                        lambda slot: span[slot].depth,
                        lambda slot: span[slot].mesh_order,
                        target,
                    )
                    if changed:
                        span = [span[int(slot)] for slot in target[: len(span)]]
                ordered[first:end] = span
            output.append(ordered)
        return output

    def _validate_order(self, order: NoteFrameOrder) -> None:
        if len(order.camera_position) != 3 or not all(
            math.isfinite(float(value)) for value in order.camera_position
        ):
            raise NoteRendererError("The camera position must be three finite numbers")

    def _recompute_depths(
        self,
        resolved: Sequence[_Resolved | None],
        order: NoteFrameOrder,
    ) -> list[_Resolved | None]:
        output: list[_Resolved | None] = []
        for index, item in enumerate(resolved):
            if item is None:
                output.append(None)
                continue
            material = self._resolve_material(
                item.instance.model,
                item.instance.mesh,
            )
            depth = _finite_depth(
                float(
                    order.model_depth(
                        item.instance.sort_joint,
                        material.sort_distance_offset,
                    )
                ),
                f"{item.instance.model} mesh {item.instance.mesh}",
            )
            output.append(
                _Resolved(
                    evaluated=item.evaluated,
                    instance=item.instance,
                    binding=item.binding,
                    pass_index=item.pass_index,
                    key=item.key,
                    depth=depth,
                    material_order=item.material_order,
                    mesh_order=item.mesh_order,
                )
            )
        return output

    def _draw_batch(
        self,
        entries: Sequence[_Resolved],
        view_projection: np.ndarray,
        *,
        timing: bool,
    ) -> DrawStats:
        started = time.perf_counter() if timing else 0.0
        # A run is one model+mesh+frame, so one call covers all its instances.
        first = entries[0]
        draws = self._draw_context.draw_binding(
            first.binding,
            tuple(entry.instance for entry in entries),
            view_projection,
        )
        return DrawStats(
            draws=draws,
            instances=len(entries) if draws else 0,
            band_vertices=0,
            cpu_ms=((time.perf_counter() - started) * 1000.0 if timing else 0.0),
        )

    def _draw_band(
        self,
        band: _BandResolved,
        *,
        timing: bool,
    ) -> DrawStats:
        started = time.perf_counter() if timing else 0.0
        vertices = tuple(
            bytes(
                self._band_buffer.bytes()[
                    (band.first + index) * HOLD_VERTEX_BYTES : (band.first + index + 1)
                    * HOLD_VERTEX_BYTES
                ]
            )
            for index in range(band.vertices)
        )
        draws = self._draw_context.draw_band(
            band.profile,
            vertices,
            band.scalar,
            self._view_projection,
        )
        return DrawStats(
            draws=draws,
            instances=0,
            band_vertices=band.vertices if draws else 0,
            cpu_ms=((time.perf_counter() - started) * 1000.0 if timing else 0.0),
        )

    def _submit_epoch(self, order: NoteFrameOrder) -> None:
        epoch_getter = order.gpu_epoch if hasattr(order, "gpu_epoch") else None
        epoch = epoch_getter() if callable(epoch_getter) else None
        if epoch is None or epoch != self._last_epoch:
            self._draw_context.invalidate_state()
            self._last_epoch = None
        if epoch is None:
            return
        self._last_epoch = epoch

    def _draw_entry(
        self,
        submit: Any,
        order: NoteFrameOrder,
        *,
        covered: bool = False,
    ) -> DrawStats:
        if self._disposed:
            raise NoteRendererError("The note renderer has been disposed")
        if covered:
            return DrawStats()
        self._submit_epoch(order)
        return submit()

    def prepare(
        self,
        frame: FrameInput,
        order: NoteFrameOrder,
    ) -> PreparedNoteFrame:
        if self._disposed:
            raise NoteRendererError("The note renderer has been disposed")
        self._validate_order(order)
        self._preparation += 1
        stamp = self._preparation
        self._frame_serial += 1
        self._draw_context.begin_frame(self._frame_serial)
        resolved, bands = self._resolve_frame(frame)
        resolved = self._recompute_depths(resolved, order)
        run_of, runs = self._run_groups(resolved, frame)
        run_drawn = [False] * len(runs)
        stats = DrawStats()
        entries: list[Any] = []

        def append_entry(
            pass_index: int,
            key: int,
            depth: float,
            submit: Any,
            *,
            get_covered: Any = None,
        ) -> None:
            submitted = False

            def draw() -> DrawStats:
                nonlocal submitted
                if self._disposed:
                    raise NoteRendererError("The note renderer has been disposed")
                if stamp != self._preparation:
                    raise NoteRendererError("Prepared note frame expired")
                if submitted:
                    raise NoteRendererError("Prepared note draw already submitted")
                submitted = True
                result = self._draw_entry(
                    submit,
                    order,
                    covered=bool(get_covered and get_covered()),
                )
                stats.draws += result.draws
                stats.instances += result.instances
                stats.band_vertices += result.band_vertices
                stats.cpu_ms += result.cpu_ms
                return result

            entries.append(
                _PreparedEntry(
                    pass_index=pass_index,
                    key=key,
                    depth=depth,
                    source=self._source,
                    _draw=draw,
                )
            )

        for band in bands:
            depth = _finite_depth(
                float(order.band_depth(band.profile)),
                f"band {band.profile}",
            )
            append_entry(
                band.pass_index,
                band.key,
                depth,
                lambda band=band: self._draw_band(
                    band,
                    timing=bool(self.options.get("time_draws", False)),
                ),
            )

        for index, item in enumerate(resolved):
            if item is None:
                continue
            run = run_of[index]

            def submit(run: int = run) -> DrawStats:
                run_drawn[run] = True
                return self._draw_batch(
                    runs[run],
                    self._view_projection,
                    timing=bool(self.options.get("time_draws", False)),
                )

            append_entry(
                item.pass_index,
                item.key,
                item.depth,
                submit,
                get_covered=lambda run=run: run_drawn[run],
            )
        return PreparedNoteFrame(entries=tuple(entries), stats=stats)

    def frame(self, frame: FrameInput) -> DrawStats:
        if self._disposed:
            raise NoteRendererError("The note renderer has been disposed")
        self._preparation += 1
        self._frame_serial += 1
        self._draw_context.begin_frame(self._frame_serial)
        self._draw_context.invalidate_state()
        self._last_epoch = None
        resolved, bands = self._resolve_frame(frame)
        ordered_passes = self._ordered_instances(resolved)
        ordered_by_pass = {
            item[0].pass_index: item
            for item in ordered_passes
            if item and item[0] is not None
        }
        stats = DrawStats()
        timing = bool(self.options.get("time_draws", False))
        for pass_index in sorted(
            {entry.pass_index for entry in resolved if entry is not None}
            | {band.pass_index for band in bands}
        ):
            pass_notes = [
                item for item in ordered_by_pass.get(pass_index, ()) if item is not None
            ]
            pass_bands = [band for band in bands if band.pass_index == pass_index]
            pass_bands.sort(key=lambda item: item.key)
            mode = self._sort_modes.get(pass_index, "keyAscending")
            if pass_bands and mode != "keyAscending":
                raise NoteRendererError(
                    f"A band is in pass {pass_index}, which sorts by {mode}"
                )
            band_at = 0
            note_at = 0
            while note_at < len(pass_notes) or band_at < len(pass_bands):
                note_key = (
                    pass_notes[note_at].key if note_at < len(pass_notes) else 0x10000
                )
                while band_at < len(pass_bands) and pass_bands[band_at].key <= note_key:
                    band = pass_bands[band_at]
                    band_at += 1
                    result = self._draw_band(band, timing=timing)
                    stats.draws += result.draws
                    stats.band_vertices += result.band_vertices
                    stats.cpu_ms += result.cpu_ms
                if note_at >= len(pass_notes):
                    continue
                first = pass_notes[note_at]
                end = note_at + 1
                while end < len(pass_notes):
                    candidate = pass_notes[end]
                    if (
                        candidate.instance.model != first.instance.model
                        or candidate.instance.mesh != first.instance.mesh
                        or candidate.key != first.key
                        or candidate.binding.frame != first.binding.frame
                    ):
                        break
                    end += 1
                result = self._draw_batch(
                    pass_notes[note_at:end],
                    self._view_projection,
                    timing=timing,
                )
                stats.draws += result.draws
                stats.instances += result.instances
                stats.cpu_ms += result.cpu_ms
                note_at = end
            while band_at < len(pass_bands):
                band = pass_bands[band_at]
                band_at += 1
                result = self._draw_band(band, timing=timing)
                stats.draws += result.draws
                stats.band_vertices += result.band_vertices
                stats.cpu_ms += result.cpu_ms
        return stats

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._preparation += 1
        self._draw_context.dispose()


@dataclass(slots=True)
class _PreparedEntry:
    pass_index: int
    key: int
    depth: float
    source: object
    _draw: Any

    def draw(self) -> DrawStats:
        return self._draw()


class ModernglNoteDrawContext:
    """将 ``NoteGlBinding`` 落到单个 ModernGL context 的生产后端。"""

    def __init__(
        self,
        gl: Any,
        pack: Pack,
        *,
        textures: Mapping[int, Any] | None = None,
        textures_by_name: Mapping[str, Any] | None = None,
        instance_capacity: int = DEFAULT_INSTANCE_CAPACITY,
        band_vertex_capacity: int = DEFAULT_BAND_VERTEX_CAPACITY,
    ) -> None:
        self.context = gl
        self.pack = pack
        # 资源映射由 host 持有并增量更新；复制会丢掉后续 ensureTextures 的补传。
        self.textures = textures if textures is not None else {}
        self.textures_by_name = textures_by_name if textures_by_name is not None else {}
        self._instance_capacity = instance_capacity
        self._band_vertex_capacity = band_vertex_capacity
        framebuffer = getattr(gl, "fbo", None) or getattr(gl, "screen", None)
        self._owned_framebuffer_resources: list[Any] = []
        if framebuffer is None and hasattr(gl, "framebuffer"):
            colour = gl.texture((1, 1), components=4)
            depth = gl.depth_texture((1, 1))
            framebuffer = gl.framebuffer(
                color_attachments=[colour],
                depth_attachment=depth,
            )
            framebuffer.use()
            self._owned_framebuffer_resources.extend((framebuffer, colour, depth))
        self._runtime = ModernglGpuRuntime(
            gl,
            framebuffer,
        )
        self._state: DeviceState = create_device_state(self._runtime.device)
        self._sampler_cache: SamplerCache = create_sampler_cache(self._runtime.sampler)
        self._uniform_scratch = create_uniform_scratch()
        self._applied_uniforms: AppliedUniforms = {}
        self._device_states: dict[tuple[tuple[int, int], ...], DeviceStateSet] = {}
        self._programs: dict[str, Any] = {}
        self._band_programs: dict[
            str,
            tuple[Any, dict[str, Any]] | None,
        ] = {}
        self._program_locations: dict[tuple[int, str], Any] = {}
        self._meshes: dict[Any, Any] = {}
        self._buffers: list[Any] = []
        self._vaos: list[Any] = []
        self._instance_buffer = gl.buffer(
            reserve=max(INSTANCE_BYTES, instance_capacity * INSTANCE_BYTES)
        )
        self._buffers.append(self._instance_buffer)
        self._band_buffer = gl.buffer(
            reserve=max(1, band_vertex_capacity * HOLD_VERTEX_BYTES * 9 // 6)
        )
        self._buffers.append(self._band_buffer)
        self._supported: set[str] = set()
        self._per_note_only: set[str] = set()
        self._frame_serial = 0
        self._view_projection_serial: dict[int, int] = {}
        self._disposed = False

    def begin_frame(self, serial: int) -> None:
        self._frame_serial = serial

    def invalidate_state(self) -> None:
        self._state.invalidate()

    def ensure_models(self, models: set[str]) -> None:
        if self._disposed:
            raise NoteRendererError("The modern GL note context has been disposed")
        for model in sorted(models):
            entry = self.pack.entries.get(model)
            if entry is None:
                raise NoteRendererError(f"Missing note model {model}")
            materials = read_note_model_materials(self.pack, model)
            usable = True
            for material in materials.materials:
                shader = self._program_for(material.program)
                if shader is None:
                    usable = False
                    break
                self._mesh_vao(shader, material.program, material.mesh)
            if usable:
                self._supported.add(model)
            else:
                self._per_note_only.add(model)

    def supports_model(self, model: str) -> bool:
        if model in self._supported:
            return True
        if model in self._per_note_only:
            return False
        self.ensure_models({model})
        return model in self._supported

    def _program_for(self, name: str) -> Any | None:
        known = self._programs.get(name)
        if known is not None:
            return known
        if name in self._programs:
            return None
        entry = self.pack.entries.get(f"shader/{name}")
        if entry is None or entry.kind != "shader":
            self._programs[name] = None  # type: ignore[assignment]
            return None
        source = split_shader(self.pack.read(entry.name))
        rewritten = instanced_shader(source.vertex, source.fragment)
        if rewritten is None:
            self._programs[name] = None  # type: ignore[assignment]
            return None
        try:
            program = self.context.program(
                vertex_shader=rewritten.vertex,
                fragment_shader=rewritten.fragment,
            )
        except Exception:
            self._programs[name] = None  # type: ignore[assignment]
            return None
        self._programs[name] = program
        self._buffers.append(program)
        return program

    def _mesh_vao(
        self,
        program: Any,
        program_name: str,
        mesh_name: str,
    ) -> Any | None:
        cache_key = (program_name, mesh_name)
        known = self._meshes.get(cache_key)
        if known is not None:
            return known
        fields: MeshBindingFields = mesh_binding_of(self.pack, mesh_name)
        layout = _MESH_FORMATS.get(fields.layout)
        if layout is None:
            raise NoteRendererError(f"Unknown packed mesh layout {fields.layout}")
        fmt, attributes = layout
        vertex_bytes, index_bytes = _split_mesh(fields)
        vertex_buffer = self.context.buffer(vertex_bytes)
        index_buffer = self.context.buffer(index_bytes)
        self._buffers.extend((vertex_buffer, index_buffer))
        try:
            vao = self.context.vertex_array(
                program,
                [
                    (vertex_buffer, fmt, *attributes),
                    (
                        self._instance_buffer,
                        _INSTANCE_FORMAT,
                        *INSTANCED_ATTRIBUTES,
                    ),
                ],
                index_buffer=index_buffer,
                index_element_size=2 if fields.index_type == "u16" else 4,
            )
        except Exception as exc:
            raise NoteRendererError(
                f"Program {program_name} cannot bind mesh {mesh_name}: {exc}"
            ) from exc
        self._meshes[cache_key] = vao
        self._vaos.append(vao)
        return vao

    def _binding_state(
        self,
        binding: NoteGlBinding,
    ) -> tuple[Any, dict[str, Any], Any, tuple[Any, ...]]:
        program = self._programs.get(binding.program)
        if program is None:
            return None, {}, None, ()
        vao = self._mesh_vao(program, binding.program, binding.mesh)
        if vao is None:
            return None, {}, None, ()
        uniforms = binding.uniforms
        key = (id(program), repr(sorted(uniforms.items())))
        locations = self._program_locations.get(key)
        if locations is None:
            locations = resolve_uniforms(
                self._runtime.uniform,
                program,
                uniforms,
                (
                    "uViewProjection",
                    "uUvOffsetScale",
                    *DEVICE_UNIFORMS,
                ),
            )
            self._program_locations[key] = locations
        commands = tuple(binding.commands)
        state = self._device_states.get(commands)
        if state is None:
            state = compile_device_state(
                commands,
                f"Note {binding.model} mesh {binding.mesh}",
            )
            self._device_states[commands] = state
        assert_device_uniforms(state, locations, binding.model)
        samplers = tuple(
            sampler
            for sampler in slot_samplers(
                self._runtime.sampler,
                self._sampler_cache,
                tuple(NoteSampler(*key) for key in binding.sampler_keys),
                len(binding.units),
                f"Model {binding.model} part {binding.mesh}",
            )
        )
        return vao, locations, state, samplers

    def draw_binding(
        self,
        binding: NoteGlBinding,
        packets: Sequence[NoteInstance],
        view_projection: np.ndarray,
    ) -> int:
        if self._disposed:
            raise NoteRendererError("The modern GL note context has been disposed")
        program = self._programs.get(binding.program)
        if program is None:
            return 0
        vao, locations, state, samplers = self._binding_state(binding)
        if vao is None or state is None:
            return 0
        self._state.apply(state, program, locations)
        view_location = locations.get("uViewProjection")
        if (
            view_location is not None
            and self._view_projection_serial.get(id(program)) != self._frame_serial
        ):
            self._view_projection_serial[id(program)] = self._frame_serial
            matrix = _column_major_view_projection(view_projection)
            self._runtime.uniform.uniform_matrix4fv(
                view_location,
                False,
                matrix,
            )
        apply_program_uniforms(
            self._runtime.uniform,
            self._applied_uniforms,
            program,
            locations,
            binding.uniforms,
            self._uniform_scratch,
        )
        uv = binding.uv_transform()
        if uv is not None:
            uv_location = locations.get("uUvOffsetScale")
            if uv_location is None:
                raise NoteRendererError(
                    f"{binding.model} {binding.mesh} lacks uUvOffsetScale"
                )
            self._runtime.uniform.uniform4fv(
                uv_location,
                np.asarray(uv, dtype="f4"),
            )
        if binding.units:
            textures: dict[int, Any] = {}
            names: dict[str, Any] = {}
            for slot, unit in enumerate(binding.units):
                name = binding.texture_names[slot]
                texture = self.textures_by_name.get(name)
                if texture is None:
                    texture = self.textures.get(unit)
                if texture is None:
                    raise NoteRendererError(
                        f"Material samples image {name}, which was not uploaded"
                    )
                textures[unit] = texture
                names[name] = texture
            apply_packed_textures(
                self._runtime.uniform,
                program,
                binding.units,
                textures,
                binding.texture_names,
                names,
                samplers,
            )
        raw = bytearray(len(packets) * INSTANCE_BYTES)
        for index, packet in enumerate(packets):
            world = np.asarray(packet.world, dtype="f4")
            if world.size != 12:
                raise NoteRendererError("Note instance world must contain 12 floats")
            raw[index * INSTANCE_BYTES : (index + 1) * INSTANCE_BYTES] = world.astype(
                "<f4", copy=False
            ).tobytes()
        self._instance_buffer.orphan(len(raw))
        self._instance_buffer.write(raw)
        self.context.enable(getattr(self.context, "DEPTH_TEST", 0xB71))
        vao.render(
            getattr(self.context, "TRIANGLES", 0x0004),
            vertices=_index_count(self.pack, binding.mesh),
            instances=len(packets),
        )
        for slot in range(len(samplers)):
            self._runtime.uniform.bind_sampler(slot, None)
        return 1

    def draw_band(
        self,
        profile: str,
        vertices: Sequence[bytes],
        scalar: float,
        view_projection: np.ndarray,
    ) -> int:
        if self._disposed:
            raise NoteRendererError("The modern GL note context has been disposed")
        entry = self.pack.entries.get(profile)
        if entry is None:
            raise NoteRendererError(f"The pack carries no band {profile}")
        meta = entry.meta
        program_name = meta.get("program")
        texture_name = meta.get("texture")
        if not isinstance(program_name, str) or not isinstance(texture_name, str):
            raise NoteRendererError(f"band {profile} metadata is incomplete")
        shader = self._band_program(program_name)
        if shader is None:
            raise NoteRendererError(f"band {profile} shader is unavailable")
        program, locations = shader
        raw = _band_vertices_as_floats(vertices)
        self._band_buffer.orphan(len(raw))
        self._band_buffer.write(raw)
        vao_key = (program_name, profile)
        vao = self._meshes.get(vao_key)
        if vao is None:
            vao = self.context.vertex_array(
                program,
                [
                    (
                        self._band_buffer,
                        _BAND_FORMAT,
                        *_BAND_ATTRIBUTES,
                    )
                ],
            )
            self._meshes[vao_key] = vao
            self._vaos.append(vao)
        raw_commands = meta.get("commands")
        if raw_commands is None:
            render_state = meta.get("renderState")
            raw_commands = (
                render_state.get("commands", ())
                if isinstance(render_state, Mapping)
                else ()
            )
        commands = _state_commands(raw_commands, f"band {profile}")
        state = self._device_states.get(commands)
        if state is None:
            state = compile_device_state(
                commands,
                f"band {profile}",
            )
            self._device_states[commands] = state
        assert_device_uniforms(state, locations, profile)
        self._state.apply(state, program, locations)
        view_location = locations.get("uViewProjection")
        if (
            view_location is not None
            and self._view_projection_serial.get(id(program)) != self._frame_serial
        ):
            self._view_projection_serial[id(program)] = self._frame_serial
            self._runtime.uniform.uniform_matrix4fv(
                view_location,
                False,
                _column_major_view_projection(view_projection),
            )
        self._runtime.uniform.uniform1f(
            locations.get("uScalar1d4"),
            scalar,
        )
        uniforms = meta.get("uniforms", {})
        if isinstance(uniforms, Mapping):
            apply_program_uniforms(
                self._runtime.uniform,
                self._applied_uniforms,
                program,
                locations,
                uniforms,
                self._uniform_scratch,
            )
        texture = self.textures_by_name.get(texture_name)
        if texture is None:
            raise NoteRendererError(
                f"band {profile} image {texture_name} was not uploaded"
            )
        sampler_record = meta.get("sampler")
        if not isinstance(sampler_record, Mapping):
            raise NoteRendererError(f"band {profile} has no sampler state")
        samplers = tuple(
            slot_samplers(
                self._runtime.sampler,
                self._sampler_cache,
                (sampler_record,),
                1,
                f"band {profile}",
            )
        )
        apply_packed_textures(
            self._runtime.uniform,
            program,
            (0,),
            {0: texture},
            (texture_name,),
            {texture_name: texture},
            samplers,
        )
        vao.render(
            getattr(self.context, "TRIANGLES", 0x0004),
            vertices=len(vertices),
        )
        self._runtime.uniform.bind_sampler(0, None)
        return 1

    def _band_program(
        self,
        name: str,
    ) -> tuple[Any, dict[str, Any]] | None:
        if name in self._band_programs:
            return self._band_programs[name]
        entry = self.pack.entries.get(f"shader/{name}")
        if entry is None:
            self._band_programs[name] = None
            return None
        source = split_shader(self.pack.read(entry.name))
        try:
            compiled = self.context.program(
                vertex_shader=source.vertex,
                fragment_shader=source.fragment,
            )
        except Exception:
            self._band_programs[name] = None
            return None
        uniforms: dict[str, Any] = {}
        for profile, band_entry in self.pack.entries.items():
            if (
                profile.startswith("note/band/")
                and band_entry.meta.get("program") == name
            ):
                raw_uniforms = band_entry.meta.get("uniforms", {})
                if isinstance(raw_uniforms, Mapping):
                    uniforms.update(raw_uniforms)
        locations = resolve_uniforms(
            self._runtime.uniform,
            compiled,
            uniforms,
            ("uViewProjection", "uScalar1d4", *DEVICE_UNIFORMS),
        )
        self._band_programs[name] = (compiled, locations)
        self._buffers.append(compiled)
        return compiled, locations

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._sampler_cache.dispose()
        self._state.invalidate()
        for program in self._programs.values():
            if program is not None:
                clear_packed_texture_cache(program)
        for program in self._band_programs.values():
            if program is not None:
                clear_packed_texture_cache(program[0])
        for vao in self._vaos:
            vao.release()
        for resource in reversed(self._buffers):
            resource.release()
        for resource in reversed(self._owned_framebuffer_resources):
            resource.release()
        self._vaos.clear()
        self._buffers.clear()
        self._owned_framebuffer_resources.clear()
        self._programs.clear()
        self._band_programs.clear()
        self._meshes.clear()


def create_note_renderer(
    gl: Any,
    pack: Pack,
    options: Mapping[str, Any],
    *,
    context: NoteDrawContext | None = None,
) -> NoteRenderer:
    """构造生产 renderer；``context`` 仅用于测试或宿主自定义 GL 适配。"""
    return NoteRenderer(gl, pack, options, context=context)


def _column_major_view_projection(matrix: np.ndarray) -> np.ndarray:
    value = np.asarray(matrix, dtype="f4").reshape(-1)
    if len(value) == 16:
        return np.ascontiguousarray(value.reshape(4, 4).T)
    if len(value) == 12:
        full = np.eye(4, dtype="f4")
        full[:3, :4] = value.reshape(3, 4)
        return np.ascontiguousarray(full.T)
    raise NoteRendererError("A view-projection matrix must have 12 or 16 floats")


def _split_mesh(fields: MeshBindingFields) -> tuple[bytes, bytes]:
    data = bytes(fields.bytes)
    width = 2 if fields.index_type == "u16" else 4
    split = len(data) - fields.index_count * width
    if split < 0:
        raise NoteRendererError("Packed mesh does not contain its index run")
    return data[:split], data[split:]


def _index_count(pack: Pack, mesh_name: str) -> int:
    entry = pack.entries.get(mesh_name)
    if entry is None:
        raise NoteRendererError(f"No packed mesh named {mesh_name}")
    count = entry.meta.get("indexCount")
    if type(count) is not int or count < 0:
        raise NoteRendererError(f"Mesh {mesh_name} has no valid indexCount")
    return count


def _band_vertices_as_floats(vertices: Sequence[bytes]) -> bytes:
    output = bytearray(len(vertices) * 9 * 4)
    for index, raw in enumerate(vertices):
        if len(raw) != HOLD_VERTEX_BYTES:
            raise NoteRendererError(
                f"Band vertex must be {HOLD_VERTEX_BYTES} bytes, got {len(raw)}"
            )
        x, y, z, colour, u, v = struct.unpack("<fffIff", raw)
        values = (
            x,
            y,
            z,
            ((colour >> 0) & 0xFF) / 255.0,
            ((colour >> 8) & 0xFF) / 255.0,
            ((colour >> 16) & 0xFF) / 255.0,
            ((colour >> 24) & 0xFF) / 255.0,
            u,
            v,
        )
        struct.pack_into("<9f", output, index * 36, *values)
    return bytes(output)


__all__ = [
    "DEFAULT_BAND_VERTEX_CAPACITY",
    "DEFAULT_INSTANCE_CAPACITY",
    "MAX_PASSES",
    "ModernglNoteDrawContext",
    "NoteDrawContext",
    "NoteRenderer",
    "NoteRendererError",
    "create_note_renderer",
]
