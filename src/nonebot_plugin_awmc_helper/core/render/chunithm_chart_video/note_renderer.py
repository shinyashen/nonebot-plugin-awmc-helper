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
from dataclasses import replace, dataclass
from collections.abc import Mapping, Sequence, MutableMapping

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
from .gpu_samplers import (
    SamplerCache,
    slot_samplers,
    sampler_parameters,
    create_sampler_cache,
)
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
    NoteMaterialUnusableError,
    read_note_model_materials,
)
from .note_programs import (
    INSTANCED_ATTRIBUTES,
    split_shader,
    instanced_shader,
    declares_uv_transform,
)
from .render_buffers import (
    INSTANCE_BYTES,
    HOLD_VERTEX_BYTES,
    BandBuffer,
    InstanceBuffer,
    create_band_buffer,
    write_instance_world,
    create_instance_buffer,
)
from .instance_layout import instance_attribute_layout
from .gpu_device_state import (
    DEVICE_UNIFORMS,
    DeviceState,
    DeviceStateSet,
    create_device_state,
    compile_device_state,
    assert_device_uniforms,
)
from .gpu_mesh_binding import MESH_LAYOUTS, MeshBindingFields, mesh_binding_of
from .note_gl_bindings import NoteGlBinding, build_note_gl_binding
from .note_binding_adapter import (
    selected_frame,
    runtime_instance_for,
    pack_material_resolver,
)

MAX_PASSES = 64
DEFAULT_INSTANCE_CAPACITY = 32768
DEFAULT_BAND_VERTEX_CAPACITY = 65536
# GPU 缓冲按 four vec3 分开上传；布局直接取自公开的实例属性合同。
_INSTANCE_FORMAT = (
    " ".join(f"{attribute.size}f" for attribute in instance_attribute_layout()) + "/i"
)
_BAND_FORMAT = "3f 4f 2f"
_BAND_ATTRIBUTES = ("aPosition", "aColor", "aUv0")


class NoteRendererError(ValueError):
    """Notes renderer 的容量、排序、状态或生命周期契约失败。"""


class NoteDrawContext(Protocol):
    """GL 提交边界；renderer 的排序与生命周期不依赖具体上下文。"""

    def ensure_models(self, models: set[str]) -> None: ...

    def supports_model(self, model: str) -> bool: ...

    def unusable_reason(self, model: str) -> str | None: ...

    def begin_frame(self, serial: int) -> None: ...

    def invalidate_state(self) -> None: ...

    def draw_binding(
        self,
        binding: NoteGlBinding,
        packets: Sequence[NoteInstance],
        view_projection: np.ndarray,
    ) -> int: ...

    def upload_bands(self, data: bytes) -> None: ...

    def draw_band(
        self,
        profile: str,
        first: int,
        vertices: int,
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


@dataclass(frozen=True, slots=True)
class _MaterialGl:
    program: Any
    vao: Any
    locations: dict[str, Any]
    state: DeviceStateSet
    samplers: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class _BandGl:
    program: Any
    vao: Any
    locations: dict[str, Any]
    state: DeviceStateSet
    sampler: Any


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


def _option(
    options: Mapping[str, Any],
    snake: str,
    camel: str | None = None,
    default: Any = None,
) -> Any:
    if snake in options:
        return options[snake]
    if camel is not None and camel in options:
        return options[camel]
    return default


def _attribute_locations(program: Any) -> dict[str, int]:
    locations = getattr(program, "_attribute_locations", None)
    if not isinstance(locations, Mapping):
        return {}
    return {
        str(name): int(location)
        for name, location in locations.items()
        if type(location) is int and location >= 0
    }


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
        self.options = options
        self.instance_capacity = int(
            _option(
                options,
                "instance_capacity",
                "instanceCapacity",
                DEFAULT_INSTANCE_CAPACITY,
            )
        )
        self.band_vertex_capacity = int(
            _option(
                options,
                "band_vertex_capacity",
                "bandVertexCapacity",
                DEFAULT_BAND_VERTEX_CAPACITY,
            )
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
            for key, value in dict(
                _option(options, "pass_sort_modes", "passSortModes", {})
            ).items()
        }
        view_projection = _option(options, "view_projection", "viewProjection")
        self._view_projection = (
            np.asarray(view_projection, dtype="f4").reshape(-1).copy()
            if view_projection is not None
            else np.zeros(16, dtype="f4")
        )
        base_resolve = pack_material_resolver(pack)
        pass_of_mesh = {
            key: _integer_value(value, f"pass override {key}")
            for key, value in dict(
                _option(options, "pass_of_mesh", "passOfMesh", {})
            ).items()
        }

        def resolve_material(model: str, mesh: str) -> Any:
            material = base_resolve(model, mesh)
            override = pass_of_mesh.get(f"{model}|{mesh}")
            if override is None:
                return material
            if not 0 <= override < MAX_PASSES:
                raise NoteRendererError(
                    f"Pass override for {model}|{mesh} is outside 0..{MAX_PASSES - 1}"
                )
            return replace(material, pass_index=override)

        self._resolve_material = resolve_material
        self._source = object()
        self._preparation = 0
        self._frame_serial = 0
        self._last_epoch: Any = None
        self._disposed = False
        self._required_models = frozenset(
            _option(options, "required_models", "requiredModels", ()) or ()
        )
        self._per_note_only: set[str] = set()
        self._view_projection_override = False
        draw_context: NoteDrawContext | None = None
        try:
            draw_context = context or self._create_context(gl, pack, options)
            self._draw_context = draw_context
            models = _option(options, "models")
            if models is None:
                models = {
                    name for name in pack.entries if name.startswith("note/model/")
                }
            self.ensure_models(set(models))
            ensure_bands = getattr(draw_context, "ensure_bands", None)
            if callable(ensure_bands):
                ensure_bands()
            for name, entry in pack.entries.items():
                if not name.startswith("note/band/"):
                    continue
                pass_index = _integer_value(
                    entry.meta.get("pass"),
                    f"Band {name} pass",
                )
                mode = self._sort_modes.get(pass_index, "keyAscending")
                if mode != "keyAscending":
                    raise NoteRendererError(
                        f"Band {name} is in pass {pass_index}, which sorts by {mode}"
                    )
        except BaseException:
            self._disposed = True
            if draw_context is not None:
                draw_context.dispose()
            raise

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
            textures=_option(options, "textures"),
            textures_by_name=_option(
                options,
                "textures_by_name",
                "texturesByName",
            ),
            instance_capacity=int(
                _option(
                    options,
                    "instance_capacity",
                    "instanceCapacity",
                    DEFAULT_INSTANCE_CAPACITY,
                )
            ),
            band_vertex_capacity=int(
                _option(
                    options,
                    "band_vertex_capacity",
                    "bandVertexCapacity",
                    DEFAULT_BAND_VERTEX_CAPACITY,
                )
            ),
        )

    def ensure_models(self, models: set[str]) -> None:
        if self._disposed:
            raise NoteRendererError("The note renderer has been disposed")
        for model in sorted(models):
            self._draw_context.ensure_models({model})
            if not self._draw_context.supports_model(model):
                self._per_note_only.add(model)
        for model in self._required_models:
            if not self._draw_context.supports_model(model):
                reason_getter = getattr(
                    self._draw_context,
                    "unusable_reason",
                    None,
                )
                reason = reason_getter(model) if callable(reason_getter) else None
                raise NoteRendererError(
                    f"Required model {model} has no usable GL binding"
                    + (f": {reason}" if reason else "")
                )

    def set_view_projection(self, matrix: np.ndarray) -> None:
        if self._disposed:
            raise NoteRendererError("The note renderer has been disposed")
        value = np.asarray(matrix, dtype="f4").reshape(-1).copy()
        self._view_projection = value
        self._view_projection_override = True
        if isinstance(self.options, MutableMapping):
            if "viewProjection" in self.options:
                self.options["viewProjection"] = value
            else:
                self.options["view_projection"] = value

    def _current_view_projection(self) -> np.ndarray:
        if not self._view_projection_override:
            configured = _option(
                self.options,
                "view_projection",
                "viewProjection",
            )
            if configured is not None:
                return np.asarray(configured, dtype="f4").reshape(-1)
        return self._view_projection

    def instances(self) -> InstanceBuffer:
        return self._instance_buffer

    def bands(self) -> BandBuffer:
        return self._band_buffer

    def per_note_only(self) -> frozenset[str]:
        return frozenset(self._per_note_only)

    def _resolve_frame(
        self,
        frame: FrameInput,
        *,
        reject_unusable: bool,
        validate_band_write: bool = True,
    ) -> tuple[list[_Resolved | None], list[_BandResolved]]:
        if len(frame.instances) > self.instance_capacity:
            raise NoteRendererError(
                f"Frame has {len(frame.instances)} instances, "
                f"capacity {self.instance_capacity}"
            )
        max_bands = max(1, self.band_vertex_capacity // 3)
        if len(frame.bands) > max_bands:
            raise NoteRendererError(
                f"Frame has {len(frame.bands)} bands, capacity {max_bands}"
            )
        resolved: list[_Resolved | None] = []
        for evaluated in frame.instances:
            if not self._draw_context.supports_model(evaluated.model):
                if reject_unusable:
                    raise NoteRendererError(
                        f"Model {evaluated.model} has no usable material "
                        f"for mesh {evaluated.mesh}"
                    )
                resolved.append(None)
                continue
            material = self._resolve_material(evaluated.model, evaluated.mesh)
            uv_frame = selected_frame(evaluated, material, frame)
            if (
                material.uv is not None
                and uv_frame is not None
                and not math.isfinite(uv_frame)
            ):
                raise NoteRendererError(
                    f"{evaluated.model} {evaluated.mesh} "
                    "has a non-finite animation frame"
                )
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
                or (
                    validate_band_write and first + vertices > self._band_buffer.count()
                )
            ):
                if validate_band_write:
                    raise NoteRendererError(
                        f"Prepared band {profile} lies outside the written "
                        "vertex buffer"
                    )
                raise NoteRendererError(f"Band {profile} has a negative range")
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
        passes: list[list[_Resolved]] = []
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
                if len(span) > 2:
                    indices = np.arange(len(span), dtype="i4")
                    rebatched: list[_Resolved] = []
                    cursor = 0
                    while cursor < len(span):
                        model = span[cursor].instance.model
                        depth = span[cursor].depth
                        stop = cursor + 1
                        while (
                            stop < len(span)
                            and span[stop].instance.model == model
                            and span[stop].depth == depth
                        ):
                            stop += 1
                        segment = indices[cursor:stop] - indices[cursor]
                        segment_target = np.empty_like(segment)
                        count, changed = rebatch_by_mesh(
                            segment,
                            0,
                            len(segment),
                            lambda slot, start=cursor: (
                                span[start + slot].instance.model
                            ),
                            lambda slot, start=cursor: span[start + slot].depth,
                            lambda slot, start=cursor: span[start + slot].mesh_order,
                            segment_target,
                        )
                        if changed:
                            rebatched.extend(
                                span[cursor + int(slot)]
                                for slot in segment_target[:count]
                            )
                        else:
                            rebatched.extend(span[cursor:stop])
                        cursor = stop
                    span = rebatched
                ordered[first:end] = span
            passes.append(ordered)
        return passes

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
            offset = material.sort_distance_offset
            if (
                isinstance(offset, bool)
                or not isinstance(offset, (int, float))
                or not math.isfinite(float(offset))
                or float(np.float32(float(offset))) != float(offset)
            ):
                raise NoteRendererError(
                    f"{item.instance.model} mesh {item.instance.mesh} "
                    f"has no finite float32 sort distance offset"
                )
            depth = _finite_depth(
                float(
                    order.model_depth(
                        item.instance.sort_joint,
                        float(offset),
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
            self._current_view_projection(),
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
        draws = self._draw_context.draw_band(
            band.profile,
            band.first,
            band.vertices,
            band.scalar,
            self._current_view_projection(),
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
        resolved, bands = self._resolve_frame(
            frame,
            reject_unusable=True,
        )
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
                    timing=bool(
                        _option(self.options, "time_draws", "timeDraws", False)
                    ),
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
                    self._current_view_projection(),
                    timing=bool(
                        _option(self.options, "time_draws", "timeDraws", False)
                    ),
                )

            append_entry(
                item.pass_index,
                item.key,
                item.depth,
                submit,
                get_covered=lambda run=run: run_drawn[run],
            )
        if bands:
            self._draw_context.upload_bands(
                bytes(
                    self._band_buffer.bytes()[
                        : self._band_buffer.count() * HOLD_VERTEX_BYTES
                    ]
                )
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
        resolved, bands = self._resolve_frame(
            frame,
            reject_unusable=False,
            validate_band_write=False,
        )
        ordered_passes = self._ordered_instances(resolved)
        ordered_by_pass = {item[0].pass_index: item for item in ordered_passes if item}
        if bands:
            self._draw_context.upload_bands(
                bytes(
                    self._band_buffer.bytes()[
                        : self._band_buffer.count() * HOLD_VERTEX_BYTES
                    ]
                )
            )
        stats = DrawStats()
        timing = bool(_option(self.options, "time_draws", "timeDraws", False))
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
                    self._current_view_projection(),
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

    ensureModels = ensure_models
    setViewProjection = set_view_projection
    perNoteOnly = per_note_only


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
        self._owned_framebuffer_resources: list[Any] = []
        self._buffers: list[Any] = []
        self._vaos: list[Any] = []
        self._disposed = False
        try:
            framebuffer = getattr(gl, "fbo", None) or getattr(gl, "screen", None)
            if framebuffer is None and hasattr(gl, "framebuffer"):
                colour = gl.texture((1, 1), components=4)
                self._owned_framebuffer_resources.append(colour)
                depth = gl.depth_texture((1, 1))
                self._owned_framebuffer_resources.append(depth)
                framebuffer = gl.framebuffer(
                    color_attachments=[colour],
                    depth_attachment=depth,
                )
                self._owned_framebuffer_resources.insert(0, framebuffer)
                framebuffer.use()
            self._runtime = ModernglGpuRuntime(
                gl,
                framebuffer,
                native_gl=getattr(gl, "native_gl", None),
            )
            self._instance_buffer = gl.buffer(
                reserve=max(INSTANCE_BYTES, instance_capacity * INSTANCE_BYTES)
            )
            if self._instance_buffer is None:
                raise NoteRendererError("An instance buffer is required")
            self._buffers.append(self._instance_buffer)
            self._band_buffer = gl.buffer(
                reserve=max(1, band_vertex_capacity * HOLD_VERTEX_BYTES * 9 // 6)
            )
            if self._band_buffer is None:
                raise NoteRendererError("A band buffer is required")
            self._buffers.append(self._band_buffer)
        except BaseException:
            self.dispose()
            raise
        self._state: DeviceState = create_device_state(self._runtime.device)
        self._sampler_cache: SamplerCache = create_sampler_cache(self._runtime.sampler)
        self._uniform_scratch = create_uniform_scratch()
        self._applied_uniforms: AppliedUniforms = {}
        self._programs: dict[str, Any] = {}
        self._program_scrolls_uv: dict[str, bool] = {}
        self._band_programs: dict[str, Any] = {}
        self._meshes: dict[Any, Any] = {}
        self._geometry: dict[str, tuple[MeshBindingFields, tuple[Any, Any]]] = {}
        self._material_bindings: dict[tuple[str, str], _MaterialGl] = {}
        self._band_bindings: dict[str, _BandGl] = {}
        self._band_prepared = False
        self._supported: set[str] = set()
        self._per_note_only: set[str] = set()
        self._unusable_reasons: dict[str, str] = {}
        self._frame_serial = 0
        self._view_projection_serial: dict[int, int] = {}

    def begin_frame(self, serial: int) -> None:
        self._frame_serial = serial

    def invalidate_state(self) -> None:
        self._state.invalidate()

    def ensure_models(self, models: set[str]) -> None:
        if self._disposed:
            raise NoteRendererError("The modern GL note context has been disposed")
        for model in sorted(models):
            if model in self._supported or model in self._per_note_only:
                continue
            entry = self.pack.entries.get(model)
            if entry is None or entry.kind != "table":
                self._per_note_only.add(model)
                self._unusable_reasons[model] = "not in the pack"
                continue
            try:
                materials = read_note_model_materials(self.pack, model)
            except NoteMaterialUnusableError as exc:
                self._per_note_only.add(model)
                self._unusable_reasons[model] = str(exc)
                continue
            staged: list[tuple[str, _MaterialGl]] = []
            unusable: str | None = None
            for material in materials.materials:
                program = self._program_for(material.program)
                if program is None:
                    unusable = f"mesh {material.mesh} shader is unusable"
                    break
                if (
                    self._program_scrolls_uv.get(material.program, False)
                    and material.uv is None
                    and "uUvOffsetScale" not in material.uniforms
                ):
                    unusable = (
                        f"mesh {material.mesh} scrolls its UV with neither a UV "
                        "binding nor a packed transform"
                    )
                    break
                try:
                    vao = self._mesh_vao(
                        program,
                        material.program,
                        material.mesh,
                    )
                except NoteRendererError as exc:
                    if "vertex attribute" in str(exc):
                        unusable = str(exc)
                        break
                    raise
                locations = resolve_uniforms(
                    self._runtime.uniform,
                    program,
                    material.uniforms,
                    (
                        "uViewProjection",
                        "uUvOffsetScale",
                        *DEVICE_UNIFORMS,
                    ),
                )
                state = compile_device_state(
                    material.commands,
                    f"{model} part {material.order}",
                )
                assert_device_uniforms(
                    state,
                    locations,
                    f"{model} part {material.order}",
                )
                try:
                    samplers = tuple(
                        slot_samplers(
                            self._runtime.sampler,
                            self._sampler_cache,
                            material.samplers,
                            len(material.units),
                            f"Model {model} part {material.order}",
                        )
                    )
                except (TypeError, ValueError) as exc:
                    unusable = str(exc)
                    break
                staged.append(
                    (
                        material.mesh,
                        _MaterialGl(
                            program=program,
                            vao=vao,
                            locations=locations,
                            state=state,
                            samplers=samplers,
                        ),
                    )
                )
            if unusable is not None:
                self._per_note_only.add(model)
                self._unusable_reasons[model] = unusable
                continue
            self._supported.add(model)
            self._material_bindings.update(
                {(model, mesh): binding for mesh, binding in staged}
            )

    def supports_model(self, model: str) -> bool:
        return model in self._supported

    def unusable_reason(self, model: str) -> str | None:
        return self._unusable_reasons.get(model)

    def _program_for(self, name: str) -> Any | None:
        if name in self._programs:
            return self._programs[name]
        entry = self.pack.entries.get(f"shader/{name}")
        if entry is None or entry.kind != "shader":
            self._programs[name] = None
            return None
        source = split_shader(self.pack.read(entry.name))
        rewritten = instanced_shader(source.vertex, source.fragment)
        if rewritten is None:
            self._programs[name] = None
            return None
        program = self.context.program(
            vertex_shader=rewritten.vertex,
            fragment_shader=rewritten.fragment,
        )
        if program is None:
            raise NoteRendererError(f"Program allocation failed for shader/{name}")
        self._programs[name] = program
        self._program_scrolls_uv[name] = declares_uv_transform(source.fragment)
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
        layout = MESH_LAYOUTS.get(fields.layout)
        if layout is None:
            raise NoteRendererError(f"Unknown packed mesh layout {fields.layout}")
        if layout.stride != fields.stride:
            raise NoteRendererError(
                f"Mesh {mesh_name} records stride {fields.stride} but layout "
                f"{fields.layout} is {layout.stride}"
            )
        locations = _attribute_locations(program)
        missing_instanced = [
            name for name in INSTANCED_ATTRIBUTES if name not in locations
        ]
        if missing_instanced:
            raise NoteRendererError(
                f"Program {program_name} lost a vertex attribute {missing_instanced[0]}"
            )
        known_geometry = self._geometry.get(mesh_name)
        if known_geometry is None:
            vertex_bytes, index_bytes = _split_mesh(fields)
            if len(vertex_bytes) != fields.vertex_count * layout.stride:
                raise NoteRendererError(
                    f"Mesh {mesh_name} vertex run is {len(vertex_bytes)} bytes, "
                    f"expected {fields.vertex_count * layout.stride}"
                )
            vertex_buffer = self.context.buffer(vertex_bytes)
            if vertex_buffer is None:
                raise NoteRendererError("A mesh vertex buffer is required")
            self._buffers.append(vertex_buffer)
            index_buffer = self.context.buffer(index_bytes)
            if index_buffer is None:
                raise NoteRendererError("A mesh index buffer is required")
            self._buffers.append(index_buffer)
            known_geometry = (fields, (vertex_buffer, index_buffer))
            self._geometry[mesh_name] = known_geometry
        else:
            fields, (vertex_buffer, index_buffer) = known_geometry
        content = [
            (
                self._instance_buffer,
                _INSTANCE_FORMAT,
                *INSTANCED_ATTRIBUTES,
            )
        ]
        try:
            vao = self.context.vertex_array(
                program,
                content,
                index_buffer=index_buffer,
                index_element_size=2 if fields.index_type == "u16" else 4,
            )
        except Exception as exc:
            raise NoteRendererError(
                f"Program {program_name} cannot bind mesh {mesh_name}: {exc}"
            ) from exc
        if vao is None:
            raise NoteRendererError(f"A vertex array is required for mesh {mesh_name}")
        self._bind_mesh_attributes(vao, layout, vertex_buffer, locations)
        self._meshes[cache_key] = vao
        self._vaos.append(vao)
        return vao

    def _bind_mesh_attributes(
        self,
        vao: Any,
        layout: Any,
        vertex_buffer: Any,
        locations: Mapping[str, int],
    ) -> None:
        """按 packed layout 原生设置 mesh 属性，保留 normalized RGBA8 语义。"""
        native = self._runtime._native.get()
        native.bind_vertex_array(int(getattr(vao, "glo", 0)))
        native.bind_buffer(0x8892, int(getattr(vertex_buffer, "glo", 0)))
        try:
            for name, attribute in layout.attributes.items():
                location = locations.get(name)
                if location is None or location < 0:
                    continue
                native.vertex_attrib_pointer(
                    location,
                    attribute.size,
                    0x1401 if attribute.normalized else 0x1406,
                    attribute.normalized,
                    layout.stride,
                    attribute.offset,
                )
                native.enable_vertex_attrib_array(location)
        finally:
            native.bind_vertex_array(0)

    def _binding_state(
        self,
        binding: NoteGlBinding,
    ) -> _MaterialGl | None:
        return self._material_bindings.get((binding.model, binding.mesh))

    def draw_binding(
        self,
        binding: NoteGlBinding,
        packets: Sequence[NoteInstance],
        view_projection: np.ndarray,
    ) -> int:
        if self._disposed:
            raise NoteRendererError("The modern GL note context has been disposed")
        material = self._binding_state(binding)
        if material is None:
            return 0
        program = material.program
        vao = material.vao
        locations = material.locations
        state = material.state
        samplers = material.samplers
        floats = np.empty(len(packets) * 12, dtype="f4")
        for index, packet in enumerate(packets):
            write_instance_world(floats, index * 12, packet.world)
        raw = floats.astype("<f4", copy=False).tobytes()
        try:
            self._state.apply(state, program, locations)
            view_location = locations.get("uViewProjection")
            if (
                view_location is not None
                and self._view_projection_serial.get(id(program)) != self._frame_serial
            ):
                matrix = _column_major_view_projection(view_projection)
                self._runtime.uniform.uniform_matrix4fv(
                    view_location,
                    False,
                    matrix,
                )
                self._view_projection_serial[id(program)] = self._frame_serial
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
                apply_packed_textures(
                    self._runtime.uniform,
                    program,
                    binding.units,
                    self.textures,
                    binding.texture_names,
                    self.textures_by_name,
                    samplers,
                )
            self._instance_buffer.orphan(len(raw))
            self._instance_buffer.write(raw)
            vao.render(
                getattr(self.context, "TRIANGLES", 0x0004),
                vertices=_index_count(self.pack, binding.mesh),
                instances=len(packets),
            )
        finally:
            for slot in range(len(samplers)):
                self._runtime.uniform.bind_sampler(slot, None)
            _bind_null_vertex_array(self._runtime)
        return 1

    def upload_bands(self, data: bytes) -> None:
        if self._disposed:
            raise NoteRendererError("The modern GL note context has been disposed")
        raw = _band_vertices_as_floats_bytes(data)
        self._band_buffer.orphan(len(raw))
        self._band_buffer.write(raw)

    def ensure_bands(self) -> None:
        if self._band_prepared:
            return
        if self._disposed:
            raise NoteRendererError("The modern GL note context has been disposed")
        for name, entry in self.pack.entries.items():
            if not name.startswith("note/band/") or entry.kind != "table":
                continue
            meta = entry.meta
            program_name = meta.get("program")
            if not isinstance(program_name, str):
                raise NoteRendererError(f"Band {name} names no program")
            texture_name = meta.get("texture")
            if not isinstance(texture_name, str):
                raise NoteRendererError(f"Band {name} names no image")
            raw_commands = meta.get("commands")
            if raw_commands is None:
                render_state = meta.get("renderState")
                raw_commands = (
                    render_state.get("commands")
                    if isinstance(render_state, Mapping)
                    else None
                )
            if not isinstance(raw_commands, list):
                raise NoteRendererError(
                    f"Band {name} carries no compiled render state; rebuild the pack"
                )
            pass_value = meta.get("pass")
            layer = meta.get("layer")
            if type(pass_value) is not int or type(layer) is not int:
                raise NoteRendererError(
                    f"Band {name} records no draw pass or layer; rebuild the pack"
                )
            program = self._band_program(program_name)
            vao = self._band_vao(program, program_name)
            uniforms = meta.get("uniforms", {})
            if not isinstance(uniforms, Mapping):
                raise NoteRendererError(f"Band {name} uniforms are invalid")
            locations = resolve_uniforms(
                self._runtime.uniform,
                program,
                uniforms,
                ("uViewProjection", "uScalar1d4", *DEVICE_UNIFORMS),
            )
            commands = _state_commands(raw_commands, name)
            state = compile_device_state(commands, name)
            assert_device_uniforms(state, locations, name)
            sampler = self._sampler_cache.sampler_for(
                sampler_parameters(
                    self._runtime.sampler,
                    meta.get("sampler"),
                    f"Band {name}",
                )
            )
            self._band_bindings[name] = _BandGl(
                program=program,
                vao=vao,
                locations=locations,
                state=state,
                sampler=sampler,
            )
        self._band_prepared = True

    def draw_band(
        self,
        profile: str,
        first: int,
        vertices: int,
        scalar: float,
        view_projection: np.ndarray,
    ) -> int:
        if self._disposed:
            raise NoteRendererError("The modern GL note context has been disposed")
        binding = self._band_bindings.get(profile)
        if binding is None:
            raise NoteRendererError(f"The pack carries no band {profile}")
        if vertices == 0:
            return 0
        entry = self.pack.entries[profile]
        meta = entry.meta
        program = binding.program
        locations = binding.locations
        self._state.apply(binding.state, program, locations)
        view_location = locations.get("uViewProjection")
        if (
            view_location is not None
            and self._view_projection_serial.get(id(program)) != self._frame_serial
        ):
            matrix = _column_major_view_projection(view_projection)
            self._runtime.uniform.uniform_matrix4fv(
                view_location,
                False,
                matrix,
            )
            self._view_projection_serial[id(program)] = self._frame_serial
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
        texture_name = str(meta["texture"])
        apply_packed_textures(
            self._runtime.uniform,
            program,
            (0,),
            {},
            (texture_name,),
            self.textures_by_name,
            (binding.sampler,),
        )
        try:
            binding.vao.render(
                getattr(self.context, "TRIANGLES", 0x0004),
                first=first,
                vertices=vertices,
            )
        finally:
            self._runtime.uniform.bind_sampler(0, None)
            _bind_null_vertex_array(self._runtime)
        return 1

    def _band_program(self, name: str) -> Any:
        if name in self._band_programs:
            return self._band_programs[name]
        entry = self.pack.entries.get(f"shader/{name}")
        if entry is None:
            raise NoteRendererError(f"Band program {name} is not in the pack")
        source = split_shader(self.pack.read(entry.name))
        compiled = self.context.program(
            vertex_shader=source.vertex,
            fragment_shader=source.fragment,
        )
        if compiled is None:
            raise NoteRendererError(f"Program allocation failed for band {name}")
        self._band_programs[name] = compiled
        self._buffers.append(compiled)
        return compiled

    def _band_vao(self, program: Any, program_name: str) -> Any:
        key = ("band", program_name)
        known = self._meshes.get(key)
        if known is not None:
            return known
        locations = _attribute_locations(program)
        missing = [name for name in _BAND_ATTRIBUTES if name not in locations]
        if missing:
            raise NoteRendererError(
                f"Band program {program_name} lost a vertex attribute {missing[0]}"
            )
        try:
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
        except Exception as exc:
            text = str(exc)
            if any(attribute in text for attribute in ("attribute", *_BAND_ATTRIBUTES)):
                raise NoteRendererError(
                    f"Band program {program_name} lost a vertex attribute: {exc}"
                ) from exc
            raise
        if vao is None:
            raise NoteRendererError(
                f"Band program {program_name} lost a vertex attribute"
            )
        self._meshes[key] = vao
        self._vaos.append(vao)
        return vao

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        sampler_cache = getattr(self, "_sampler_cache", None)
        if sampler_cache is not None:
            sampler_cache.dispose()
        state = getattr(self, "_state", None)
        if state is not None:
            state.invalidate()
        for program in getattr(self, "_programs", {}).values():
            if program is not None:
                clear_packed_texture_cache(program)
        for program in getattr(self, "_band_programs", {}).values():
            if program is not None:
                clear_packed_texture_cache(program)
        for vao in getattr(self, "_vaos", ()):
            vao.release()
        for resource in reversed(getattr(self, "_buffers", ())):
            resource.release()
        for resource in getattr(self, "_owned_framebuffer_resources", ()):
            resource.release()
        for collection in (
            getattr(self, "_vaos", None),
            getattr(self, "_buffers", None),
            getattr(self, "_owned_framebuffer_resources", None),
            getattr(self, "_programs", None),
            getattr(self, "_band_programs", None),
            getattr(self, "_meshes", None),
            getattr(self, "_geometry", None),
            getattr(self, "_material_bindings", None),
            getattr(self, "_band_bindings", None),
        ):
            if isinstance(collection, (dict, list)):
                collection.clear()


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
    raise NoteRendererError(
        "A view-projection matrix must have twelve or sixteen floats"
    )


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


def _band_vertices_as_floats_bytes(data: bytes) -> bytes:
    if len(data) % HOLD_VERTEX_BYTES:
        raise NoteRendererError(
            "Band vertex data must contain complete 24-byte vertices"
        )
    vertices = tuple(
        data[offset : offset + HOLD_VERTEX_BYTES]
        for offset in range(0, len(data), HOLD_VERTEX_BYTES)
    )
    return _band_vertices_as_floats(vertices)


def _bind_null_vertex_array(runtime: ModernglGpuRuntime) -> None:
    """保证 draw 抛错或交错时不会把 Notes VAO 留给后续 Stage/Effect。"""
    runtime._native.get().bind_vertex_array(0)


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
