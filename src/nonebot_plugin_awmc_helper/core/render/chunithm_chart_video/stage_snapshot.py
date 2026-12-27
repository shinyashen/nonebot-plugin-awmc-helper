"""Stage 场景快照、历史回放与帧间显示插值。

逐函数对应落雪 ``stage/snapshot.ts``。Python 侧保留同一套对象身份、共享
资源与可变缓冲区复用语义；JS 的 WeakMap/ArrayBuffer 分别由 id 表和
``np.ndarray`` 共享根缓冲区表达。
"""

from __future__ import annotations

import math
import time
import inspect
from types import SimpleNamespace
from typing import Any
from dataclasses import fields, dataclass, is_dataclass
from collections.abc import Mapping, Callable, Sequence, MutableMapping

import numpy as np

from .stage_runtime import step_stage_scenes, finish_stage_scenes
from .stage_nodes_model import model_node, instanced_model_node


@dataclass(slots=True)
class StageSharedData:
    objects: set[int]
    buffers: set[int]


_SHARED_BY_OPTIONS: dict[int, tuple[object, StageSharedData]] = {}


def _is_primitive(value: object) -> bool:
    return value is None or isinstance(
        value,
        (
            bool,
            int,
            float,
            complex,
            str,
            bytes,
            np.generic,
        ),
    )


def _field_names(value: object) -> list[str]:
    if isinstance(value, Mapping):
        return []
    if is_dataclass(value) and not isinstance(value, type):
        return [field.name for field in fields(value)]
    result: list[str] = []
    for name in getattr(value, "__dict__", {}):
        if name not in result:
            result.append(name)
    for cls in type(value).__mro__:
        slots = getattr(cls, "__slots__", ())
        if isinstance(slots, str):
            slots = (slots,)
        for name in slots:
            if name not in result and hasattr(value, name):
                result.append(name)
    return result


def _nested_values(value: object) -> list[object]:
    if isinstance(value, Mapping):
        result: list[object] = []
        for key, item in value.items():
            result.append(key)
            result.append(item)
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        return list(value)
    return [getattr(value, name) for name in _field_names(value)]


def _array_root(value: np.ndarray) -> object:
    root: object = value
    while isinstance(root, np.ndarray) and isinstance(root.base, np.ndarray):
        root = root.base
    if isinstance(root, np.ndarray) and root.base is not None:
        return root.base
    return root


def _buffer_key(value: np.ndarray) -> int:
    return id(_array_root(value))


def _mark_shared_buffer(shared: StageSharedData, value: object) -> None:
    if isinstance(value, np.ndarray):
        shared.buffers.add(_buffer_key(value))
    elif isinstance(value, (bytearray, memoryview)):
        shared.buffers.add(id(value))


def retain_shared_stage_resource(scene: Any, resource: object) -> None:
    """Scene 构建后解析出的只读资源登记为共享对象。"""
    shared = shared_stage_data(scene)
    shared.objects.add(id(resource))
    _mark_shared_buffer(shared, resource)


def shared_stage_data(scene: Any) -> StageSharedData:
    """计算 scene options 可达的只读资源集合，不遍历随机流与遍历时钟。"""
    options = scene.options
    cached = _SHARED_BY_OPTIONS.get(id(options))
    if cached is not None and cached[0] is options:
        return cached[1]
    shared = StageSharedData(set(), set())
    stack: list[object] = []
    for name in _field_names(options):
        if name in {"random", "traversal_clock", "traversalClock"}:
            continue
        stack.append(getattr(options, name))
    while stack:
        value = stack.pop()
        if _is_primitive(value) or inspect.isroutine(value):
            continue
        if isinstance(value, type):
            continue
        if isinstance(value, np.ndarray):
            shared.objects.add(id(value))
            _mark_shared_buffer(shared, value)
            continue
        if id(value) in shared.objects:
            continue
        shared.objects.add(id(value))
        if isinstance(value, (bytearray, memoryview)):
            _mark_shared_buffer(shared, value)
            continue
        stack.extend(_nested_values(value))
    _SHARED_BY_OPTIONS[id(options)] = (options, shared)
    return shared


@dataclass(frozen=True, slots=True)
class StageSceneCopy:
    scene: Any
    bytes: int


_KV_COLOR_FIELDS = {
    "color",
    "colour",
    "globalColor",
    "global_color",
    "diffuse",
    "specular",
    "holderColour",
    "holder_colour",
}
_KV_SCALAR_FIELDS = {
    "frame",
    "previousFrame",
    "previous_frame",
    "time",
    "sampledAge",
    "sampled_age",
    "weight",
    "blendWeight",
    "blend_weight",
    "fov",
    "fovDegrees",
    "fov_degrees",
    "aspect",
    "near",
    "far",
    "offsetX",
    "offset_x",
    "offsetY",
    "offset_y",
    "intensity",
    "radius",
    "exposure",
    "strength",
    "threshold",
    "amount",
}


def _numbers_equal(first: object, second: object) -> bool:
    if type(first) is bool or type(second) is bool:
        return first == second
    try:
        return bool(first == second)
    except (TypeError, ValueError):
        return first is second


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float, np.number)):
        converted = float(value)
        return converted if math.isfinite(converted) else None
    return None


def _is_object(value: object) -> bool:
    if value is None or _is_primitive(value):
        return False
    if inspect.isroutine(value) or inspect.ismodule(value) or isinstance(value, type):
        return False
    return True


def _is_node(value: object) -> bool:
    return (
        hasattr(value, "record") and hasattr(value, "birth") and hasattr(value, "scene")
    )


def _is_provider(value: object) -> bool:
    if isinstance(value, Mapping):
        return {"poses", "pose", "playback"} <= set(value)
    return (
        hasattr(value, "poses")
        and hasattr(value, "pose")
        and hasattr(value, "playback")
    )


def _is_controller(value: object) -> bool:
    return hasattr(value, "schedule") and (
        hasattr(value, "killWhenChildrenDone")
        or hasattr(value, "kill_when_children_done")
    )


def _blank_like(value: object, retained: object | None) -> Any:
    if isinstance(value, SimpleNamespace):
        return SimpleNamespace()
    if isinstance(value, Mapping):
        try:
            return type(value)()
        except TypeError:
            return {}
    if is_dataclass(value) and not isinstance(value, type):
        return object.__new__(type(value))
    if isinstance(value, list):
        return retained if isinstance(retained, list) else []
    if isinstance(value, set):
        return retained if isinstance(retained, set) else set()
    if isinstance(value, dict):
        return retained if isinstance(retained, dict) else {}
    if hasattr(value, "__dict__") or any(
        getattr(cls, "__slots__", ()) for cls in type(value).__mro__
    ):
        return object.__new__(type(value))
    return value


def _get_field(value: object, key: str) -> Any:
    if isinstance(value, Mapping):
        return value.get(key)
    if isinstance(value, (list, tuple)) and key.isdigit():
        index = int(key)
        return value[index] if 0 <= index < len(value) else None
    return getattr(value, key, None)


def _set_field(value: object, key: str, item: object) -> None:
    if isinstance(value, MutableMapping):
        value[key] = item
        return
    try:
        setattr(value, key, item)
    except (AttributeError, TypeError):
        object.__setattr__(value, key, item)


def _array_byte_buffer(value: np.ndarray | None) -> bytearray | None:
    if value is None:
        return None
    root: object = value
    while isinstance(root, np.ndarray) and root.base is not None:
        root = root.base
    return root if isinstance(root, bytearray) else None


def _source_bytes(value: object) -> bytes:
    if isinstance(value, np.ndarray):
        root = _array_root(value)
        if isinstance(root, np.ndarray):
            return root.tobytes(order="C")
        if isinstance(root, bytearray):
            return bytes(root)
        if isinstance(root, memoryview):
            return root.tobytes()
        if isinstance(root, bytes):
            return root
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    raise TypeError(f"unsupported buffer source: {type(value)!r}")


def _clone_stage_scenes(
    scenes: Sequence[Any],
    copies: dict[int, Any] | None = None,
    previous: dict[int, Any] | None = None,
    sources: dict[int, tuple[object, object]] | None = None,
) -> list[StageSceneCopy]:
    copies = {} if copies is None else copies
    previous = {} if previous is None else previous
    shared = [shared_stage_data(scene) for scene in scenes]
    shared_objects = set().union(*(data.objects for data in shared))
    shared_buffers = set().union(*(data.buffers for data in shared))
    buffers: dict[int, bytearray] = {}
    bytes_used = 0

    def source_of(value: object) -> object | None:
        assert sources is not None
        entry = sources.get(id(value))
        if entry is None or entry[0] is not value:
            return None
        return entry[1]

    def remember(
        source: object,
        result: object,
        retained: object | None,
    ) -> None:
        copies[id(source)] = result
        if sources is not None and result is not retained:
            sources[id(result)] = (result, source)

    def is_shared(value: object) -> bool:
        if isinstance(value, np.ndarray) and _buffer_key(value) in shared_buffers:
            return True
        return id(value) in shared_objects

    def clone_array(
        value: np.ndarray,
        retained: object | None,
    ) -> np.ndarray:
        nonlocal bytes_used
        root = _array_root(value)
        key = id(root)
        buffer = buffers.get(key)
        if buffer is None:
            candidate = retained if isinstance(retained, np.ndarray) else None
            previous_buffer = _array_byte_buffer(candidate)
            buffer = previous_buffer if previous_buffer is not None else bytearray()
            raw = _source_bytes(root)
            if len(buffer) != len(raw):
                buffer = bytearray(len(raw))
            buffer[:] = raw
            buffers[key] = buffer
            bytes_used += len(buffer)
        if isinstance(root, np.ndarray):
            offset = int(
                value.__array_interface__["data"][0]
                - root.__array_interface__["data"][0]
            )
        elif isinstance(root, bytearray):
            base_pointer = np.frombuffer(root, dtype=np.uint8).__array_interface__[
                "data"
            ][0]
            offset = int(value.__array_interface__["data"][0] - base_pointer)
        else:
            offset = 0
        if (
            isinstance(retained, np.ndarray)
            and _array_byte_buffer(retained) is buffer
            and retained.dtype == value.dtype
            and retained.shape == value.shape
        ):
            result = retained
        else:
            result = np.ndarray(
                shape=value.shape,
                dtype=value.dtype,
                buffer=buffer,
                offset=offset,
                strides=value.strides,
            )
        remember(value, result, retained)
        return result

    def clone(
        value: object,
        presentation: bool = False,
    ) -> Any:
        nonlocal bytes_used
        if value is None:
            return None
        if _is_primitive(value) or inspect.isroutine(value):
            return value
        if isinstance(value, (bytes, str)):
            return value
        if isinstance(value, type) or inspect.ismodule(value):
            return value
        if is_shared(value):
            return value
        existing = copies.get(id(value))
        if existing is not None:
            return existing
        retained = previous.get(id(value))
        if isinstance(value, np.ndarray):
            return clone_array(value, retained)
        if isinstance(value, bytearray):
            result = retained if isinstance(retained, bytearray) else bytearray()
            result[:] = value
            remember(value, result, retained)
            bytes_used += len(value)
            return result
        if isinstance(value, memoryview):
            return value

        node = _is_node(value) if presentation else False
        provider = _is_provider(value) if presentation else False
        controller = _is_controller(value) if presentation else False
        reusable = retained is not None and (node or provider or controller)

        if isinstance(value, list):
            result = retained if isinstance(retained, list) else []
            result.clear()
            remember(value, result, retained)
            bytes_used += 16 + 8 * len(value)
            for item in value:
                result.append(clone(item, presentation))
            return result
        if isinstance(value, tuple):
            result = tuple(clone(item, presentation) for item in value)
            remember(value, result, retained)
            bytes_used += 16 + 8 * len(value)
            return result
        if isinstance(value, set):
            result = retained if isinstance(retained, set) else set()
            result.clear()
            remember(value, result, retained)
            bytes_used += 32 + 16 * len(value)
            for item in value:
                result.add(clone(item, presentation))
            return result
        if isinstance(value, Mapping) and not provider:
            if isinstance(value, MutableMapping):
                result = (
                    retained
                    if isinstance(retained, MutableMapping)
                    else _blank_like(value, None)
                )
                result.clear()
            else:
                result = {}
            remember(value, result, retained)
            bytes_used += 32 + 24 * len(value)
            for key, item in value.items():
                result[clone(key, presentation)] = clone(item, presentation)
            return result

        if provider:
            provider_names = (
                list(value.keys())
                if isinstance(value, Mapping)
                else _field_names(value)
            )
            if isinstance(value, Mapping):
                result = (
                    retained
                    if isinstance(retained, Mapping)
                    else dict.fromkeys(("poses", "pose", "playback"))
                )
                if result is retained and isinstance(result, MutableMapping):
                    result.clear()
                elif not isinstance(result, MutableMapping):
                    result = dict(result)
            else:
                result = retained if retained is not None else _blank_like(value, None)
            remember(value, result, retained)
            bytes_used += 24 + 8 * len(provider_names)
            for name in provider_names:
                item = _get_field(value, name)
                if name == "poses":
                    empty = _get_field(result, name)
                    if isinstance(empty, list):
                        empty.clear()
                    else:
                        _set_field(result, name, [])
                    continue
                if name == "playback":
                    _set_field(result, name, None)
                    continue
                _set_field(result, name, clone(item, True))
            return result

        if controller:
            result = retained if retained is not None else _blank_like(value, None)
            remember(value, result, retained)
            names = _field_names(value)
            if isinstance(result, MutableMapping):
                result.clear()
            elif hasattr(result, "__dict__"):
                present = set(names)
                for key in list(result.__dict__):
                    if key not in present:
                        del result.__dict__[key]
            bytes_used += 24 + 8 * len(names)
            for name in names:
                item = _get_field(value, name)
                if name == "schedule":
                    empty = _get_field(result, name)
                    if isinstance(empty, list):
                        empty.clear()
                    else:
                        _set_field(result, name, [])
                    continue
                _set_field(result, name, clone(item, True))
            return result

        result = retained if reusable else _blank_like(value, retained)
        if reusable:
            if isinstance(result, MutableMapping):
                result.clear()
            elif hasattr(result, "__dict__"):
                present = set(_field_names(value))
                for key in list(result.__dict__):
                    if key not in present:
                        del result.__dict__[key]
        remember(value, result, retained)
        names = _field_names(value)
        bytes_used += 24 + 8 * len(names)

        held = False
        behavior = None
        if node:
            record = getattr(value, "record", None)
            scene = getattr(value, "scene", None)
            options = getattr(scene, "options", None)
            held_states = getattr(options, "held_states", None)
            if (
                record is not None
                and held_states is not None
                and getattr(record, "id", None) in held_states
            ):
                held = True
            nodes = getattr(options, "nodes", None)
            if record is not None and nodes is not None and not held:
                behavior = nodes.get(getattr(record, "type", -1))

        for name in names:
            item = _get_field(value, name)
            if (
                node
                and not held
                and (
                    name
                    in {
                        "before",
                        "stateMotions",
                        "state_motions",
                        "after",
                        "pending",
                        "graveyard",
                    }
                    or (
                        name == "elements"
                        and behavior is not None
                        and (behavior is model_node or behavior is instanced_model_node)
                    )
                )
            ):
                empty = _get_field(result, name)
                if isinstance(empty, list):
                    empty.clear()
                else:
                    _set_field(result, name, [])
                continue
            child_presentation = presentation
            if node and held and name not in {"scene", "parent"}:
                child_presentation = False
            _set_field(result, name, clone(item, child_presentation))
        return result

    result: list[StageSceneCopy] = []
    presentation = sources is not None
    for scene in scenes:
        before = bytes_used
        copied = clone(scene, presentation)
        shared_data = shared[len(result)]
        _SHARED_BY_OPTIONS[id(copied.options)] = (
            copied.options,
            shared_data,
        )
        result.append(StageSceneCopy(copied, bytes_used - before))
    return result


def clone_stage_scene(scene: Any) -> StageSceneCopy:
    """复制一份独立步进的 scene；只读 options 资源仍共享。"""
    return _clone_stage_scenes([scene])[0]


@dataclass(slots=True)
class _ArrayInterpolation:
    constant: bool
    start: np.ndarray
    end: np.ndarray
    out: np.ndarray
    stride: int | None
    start_words: np.ndarray | None
    end_words: np.ndarray | None
    out_words: np.ndarray | None


@dataclass(slots=True)
class _ScalarInterpolation:
    out: Any
    key: str
    start: float
    end: float
    colour: bool


def _blend_colour(first: int, second: int, fraction: float) -> int:
    output = 0
    for shift in range(0, 32, 8):
        low = (first >> shift) & 255
        high = (second >> shift) & 255
        channel = math.floor(low * (1.0 - fraction) + high * fraction + 0.5)
        output |= (channel & 255) << shift
    return output & 0xFFFFFFFF


class _StageInterpolation:
    """仅插值连续显示字段，事件、选择器与随机状态保持当前 tick。"""

    def __init__(self) -> None:
        self.active: list[_ArrayInterpolation] = []
        self.scalars: list[_ScalarInterpolation] = []
        self.paired: set[int] = set()
        self.unpublished: list[object] = []
        self.views: list[tuple[np.ndarray, np.ndarray]] = []
        self.discontinuous: set[int] = set()
        self.packed_vertices: dict[int, int] = {}
        self.packed_records: set[int] = set()

    def clear(self) -> None:
        self.active.clear()
        self.scalars.clear()

    def apply(self, fraction: float) -> None:
        for entry in self.active:
            if entry.constant:
                entry.out[...] = entry.start
                continue
            if (
                entry.stride is not None
                and entry.out_words is not None
                and entry.start_words is not None
                and entry.end_words is not None
            ):
                stride = entry.stride
                words: list[int] = []
                for index in range(entry.start.size):
                    if index % stride == stride - 3:
                        words.append(
                            _blend_colour(
                                int(entry.start_words[index]),
                                int(entry.end_words[index]),
                                fraction,
                            )
                        )
                    else:
                        words.append(0)
                for index in range(entry.start.size):
                    if index % stride == stride - 3:
                        entry.out_words[index] = words[index]
                    else:
                        entry.out.flat[index] = (
                            entry.start.flat[index]
                            + (entry.end.flat[index] - entry.start.flat[index])
                            * fraction
                        )
            else:
                entry.out[...] = entry.start + (entry.end - entry.start) * fraction
        for scalar in self.scalars:
            value = (
                _blend_colour(
                    int(scalar.start),
                    int(scalar.end),
                    fraction,
                )
                if scalar.colour
                else scalar.start + (scalar.end - scalar.start) * fraction
            )
            _set_field(scalar.out, scalar.key, value)

    def prepare(
        self,
        scenes: Sequence[Any],
        sources: dict[int, tuple[object, object]],
    ) -> None:
        self.clear()
        self.paired.clear()
        self.unpublished.clear()
        self.views.clear()
        self.discontinuous.clear()
        self.packed_vertices.clear()
        self.packed_records.clear()

        def source_of(value: object) -> object | None:
            entry = sources.get(id(value))
            if entry is None or entry[0] is not value:
                return None
            return entry[1]

        def transform_changed(node: object) -> bool:
            live = source_of(node)
            if live is None:
                return False
            if getattr(node, "transform_epoch", 0) != getattr(
                live, "transform_epoch", 0
            ):
                return True
            coordinate_parent = getattr(node, "coordinate_parent", None)
            return (
                getattr(node, "coordinate_mode", 0) != 1
                and coordinate_parent is not None
                and transform_changed(coordinate_parent)
            )

        def align(out: object, published: object | None) -> None:
            if not _is_object(out) or out is published:
                return
            if id(out) in self.paired:
                return
            source = source_of(out)
            if source is None:
                return
            if not _is_object(published):
                self.unpublished.append(out)
                return
            self.paired.add(id(out))
            node = _is_node(out)
            future = source if node else published
            if isinstance(out, np.ndarray):
                if isinstance(future, np.ndarray) and out.dtype.kind == "f":
                    self.views.append((out, future))
                else:
                    self.packed_records.add(_buffer_key(out))
                return
            if isinstance(out, list):
                future_list = future if isinstance(future, list) else []
                for index, value in enumerate(out):
                    align(
                        value,
                        future_list[index] if index < len(future_list) else None,
                    )
                return
            if isinstance(out, Mapping):
                future_map = future if isinstance(future, Mapping) else {}
                for key, value in list(out.items()):
                    live_key = source_of(key) if _is_object(key) else key
                    if live_key is None:
                        live_key = key
                    if _is_object(key) and live_key is not None and live_key is not key:
                        self.unpublished.append(key)
                    align(value, future_map.get(live_key))
                return
            if isinstance(out, set):
                for value in out:
                    align(value, None)
                return
            if node and transform_changed(out):
                world = getattr(out, "world", None)
                if world is not None:
                    self.discontinuous.add(id(world))
            vertices = getattr(out, "vertices", None)
            if isinstance(vertices, np.ndarray) and vertices.dtype == np.float32:
                self.packed_vertices[id(vertices)] = 6
            normal = getattr(
                out,
                "normalVertices",
                getattr(out, "normal_vertices", None),
            )
            if isinstance(normal, np.ndarray) and normal.dtype == np.float32:
                self.packed_vertices[id(normal)] = 9
            for key in _field_names(out):
                start = _get_field(out, key)
                end = _get_field(future, key)
                if _is_object(start):
                    align(start, end)
                    continue
                if not _is_object(end) and _numbers_equal(start, end):
                    continue
                start_number = _number(start)
                end_number = _number(end)
                if start_number is None or end_number is None:
                    continue
                colour = key in _KV_COLOR_FIELDS
                if not colour and key not in _KV_SCALAR_FIELDS:
                    continue
                if start_number == end_number:
                    continue
                self.scalars.append(
                    _ScalarInterpolation(
                        out,
                        key,
                        start_number,
                        end_number,
                        colour,
                    )
                )

        for scene in scenes:
            align(scene, source_of(scene))
        index = 0
        while index < len(self.unpublished):
            out = self.unpublished[index]
            align(out, source_of(out))
            index += 1
        self.unpublished.clear()

        for original, future in self.views:
            stride = self.packed_vertices.get(id(original), 0)
            if not stride and _buffer_key(original) in self.packed_records:
                continue
            if not isinstance(future, np.ndarray):
                continue
            if original.size != future.size:
                continue
            hold_transform = id(original) in self.discontinuous
            unchanged = not stride
            if not stride:
                for index in range(original.size):
                    value = original.flat[index]
                    other = future.flat[index]
                    if not _numbers_equal(value, other):
                        unchanged = False
                        break
                    if not math.isfinite(float(value)):
                        unchanged = False
                        break
                    if float(value) == 0.0 and math.copysign(1.0, float(value)) < 0.0:
                        unchanged = False
                        break
            existing = next(
                (entry for entry in self.active if entry.out is original),
                None,
            )
            if (
                existing is not None
                and existing.stride == (stride or None)
                and existing.start.dtype == original.dtype
                and existing.start.shape == original.shape
            ):
                existing.start[...] = original
                existing.end = future
                existing.constant = unchanged or hold_transform
            else:
                start = original.copy()
                word_dtype = np.uint32
                start_words = (
                    start.view(word_dtype).reshape(-1)
                    if stride and start.dtype == np.float32
                    else None
                )
                end_words = (
                    future.view(word_dtype).reshape(-1)
                    if stride and future.dtype == np.float32
                    else None
                )
                out_words = (
                    original.view(word_dtype).reshape(-1)
                    if stride and original.dtype == np.float32
                    else None
                )
                self.active.append(
                    _ArrayInterpolation(
                        unchanged or hold_transform,
                        start,
                        future,
                        original,
                        stride or None,
                        start_words,
                        end_words,
                        out_words,
                    )
                )


@dataclass(slots=True)
class _Kept:
    tick: int
    scenes: list[Any]
    bytes: int


class StageRewind:
    """Stage 场景的 checkpoint、warm、seek 与显示插值状态。"""

    def __init__(
        self,
        build: Callable[[], Sequence[Any]],
        interval: int = 300,
        budget: int = 16 << 20,
        *,
        now: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._build = build
        self._now = now
        self._every = int(interval)
        self._budget = int(budget)
        self._scenes: list[Any] | None = None
        self._warming: list[Any] | None = None
        self._warm_step_ms = 0.0
        self._sampled_tick = -1
        self._sampled: list[Any] = []
        self._interpolation = _StageInterpolation()
        self._display_sources: dict[int, tuple[object, object]] = {}
        self._spare_copies: dict[int, Any] = {}
        self._display_copies: dict[int, Any] = {}
        self._idle_copies: dict[int, Any] = {}
        self._prepared: tuple[int, list[Any], list[Any]] | None = None
        self._kept: list[_Kept] = []
        self._bytes = 0
        self._failure: Exception | None = None

    @property
    def bytes(self) -> int:
        return self._bytes

    @property
    def interval(self) -> int:
        return self._every

    def _raise_failure(self) -> None:
        if self._failure is not None:
            raise self._failure

    def _step(self, live: list[Any], target: int) -> None:
        next_tick = live[0].tick + 1
        defer = (
            next_tick < target - 1
            and next_tick % self._every != 0
            and (next_tick + 1) % self._every != 0
            and all(
                scene.options.nodes.get(instanced_model_node.type)
                is instanced_model_node
                for scene in live
            )
        )
        step_stage_scenes(live, 1.0, defer)
        finish_stage_scenes(live)
        self._keep(live)

    def _keep(self, live: list[Any]) -> None:
        tick = live[0].tick
        if tick % self._every != 0:
            return
        at = len(self._kept)
        while at > 0 and self._kept[at - 1].tick >= tick:
            at -= 1
        if at < len(self._kept) and self._kept[at].tick == tick:
            return
        copies = _clone_stage_scenes(live)
        size = sum(copy.bytes for copy in copies)
        self._kept.insert(
            at,
            _Kept(
                tick,
                [copy.scene for copy in copies],
                size,
            ),
        )
        self._bytes += size
        while self._bytes > self._budget and len(self._kept) > 1:
            self._every *= 2
            self._kept = [copy for copy in self._kept if copy.tick % self._every == 0]
            self._bytes = sum(copy.bytes for copy in self._kept)

    def warm(self, tick: int, deadline: float) -> bool:
        self._raise_failure()
        if self._now() >= deadline:
            return False
        try:
            latest = self._warming
            if self._scenes is not None and (
                latest is None or self._scenes[0].tick > latest[0].tick
            ):
                latest = self._scenes
            if self._kept:
                last = self._kept[-1]
                if latest is None or last.tick > latest[0].tick:
                    latest = last.scenes
            if latest is not None and latest[0].tick >= tick:
                self._warming = None
                return True
            if latest is not self._warming:
                self._warming = (
                    [copy.scene for copy in _clone_stage_scenes(latest)]
                    if latest is not None
                    else list(self._build())
                )
            if self._warming is None:
                self._warming = list(self._build())
            while self._warming[0].tick < tick:
                started = self._now()
                if started + self._warm_step_ms >= deadline:
                    self._warm_step_ms *= 0.9
                    break
                self._step(self._warming, tick)
                self._warm_step_ms = max(
                    self._now() - started,
                    self._warm_step_ms * 0.9,
                )
            if self._warming[0].tick < tick:
                return False
            self._warming = None
            return True
        except Exception as error:
            self._failure = error
            raise

    def prepare_display(self, tick: int) -> None:
        if (
            self._prepared is not None
            or self._scenes is None
            or self._scenes[0].tick != tick
            or self._sampled_tick != tick - 1
        ):
            return
        self._spare_copies.clear()
        display = [
            copy.scene
            for copy in _clone_stage_scenes(
                self._scenes,
                self._spare_copies,
                self._idle_copies,
                self._display_sources,
            )
        ]
        self._prepared = (tick, display, self._scenes)

    def prepareDisplay(self, tick: int) -> None:
        self.prepare_display(tick)

    def sample(
        self,
        tick: int,
        fraction: float,
        presentation_changed: bool = False,
    ) -> list[Any]:
        if presentation_changed:
            self._prepared = None
        if self._sampled_tick == tick:
            self._interpolation.apply(fraction)
            return self._sampled
        upcoming = self._prepared
        live = self.seek(tick)
        if fraction == 0:
            return live
        copies = self._spare_copies
        if upcoming is not None and upcoming[0] == tick and upcoming[2] is live:
            self._sampled = upcoming[1]
            self._spare_copies = self._idle_copies
            self._idle_copies = self._display_copies
        else:
            copies.clear()
            self._sampled = [
                copy.scene
                for copy in _clone_stage_scenes(
                    live,
                    copies,
                    self._display_copies,
                    self._display_sources,
                )
            ]
            self._spare_copies = self._display_copies
        self._spare_copies.clear()
        self._display_copies = copies
        step_stage_scenes(live, 1.0, False)
        finish_stage_scenes(live)
        self._keep(self._scenes if self._scenes is not None else live)
        self._interpolation.prepare(
            self._sampled,
            self._display_sources,
        )
        self._sampled_tick = tick
        self._interpolation.apply(fraction)
        return self._sampled

    def seek(self, tick: int) -> list[Any]:
        self._prepared = None
        self._raise_failure()
        if self._sampled_tick == tick:
            self._interpolation.apply(0.0)
            return self._sampled
        self._sampled_tick = -1
        self._sampled = []
        self._interpolation.clear()
        try:
            from_copy: _Kept | None = None
            for copy in self._kept:
                if copy.tick <= tick:
                    from_copy = copy
            current = (
                self._scenes[0].tick
                if self._scenes is not None and self._scenes[0].tick <= tick
                else -1
            )
            if from_copy is not None and from_copy.tick > current:
                self._scenes = [
                    copy.scene for copy in _clone_stage_scenes(from_copy.scenes)
                ]
            elif current < 0:
                self._scenes = list(self._build())
            if self._scenes is None:
                self._scenes = list(self._build())
            live = self._scenes
            while live[0].tick < tick:
                self._step(live, tick)
            return live
        except Exception as error:
            self._failure = error
            raise


def create_stage_rewind(
    build: Callable[[], Sequence[Any]],
    interval: int = 300,
    budget: int = 16 << 20,
    *,
    now: Callable[[], float] | None = None,
) -> StageRewind:
    """创建共享构建器的 Stage 回放器。"""
    return StageRewind(
        build,
        interval,
        budget,
        now=((lambda: time.perf_counter() * 1000.0) if now is None else now),
    )


__all__ = [
    "StageRewind",
    "StageSceneCopy",
    "StageSharedData",
    "clone_stage_scene",
    "create_stage_rewind",
    "retain_shared_stage_resource",
    "shared_stage_data",
]
