"""packed shader uniforms 与 texture slot 绑定。

逐项移植落雪 ``gpu/uniforms.ts``。上传严格按 pack 记录的标量/向量类型选择
GL 入口，避免 vec3 污染第 4 分量，并缓存 per-program location、重复 uniform
块和 texture sampler uniform。
"""

from __future__ import annotations

from typing import Any, Protocol, TypeAlias
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

import numpy as np

UniformScalar: TypeAlias = int | float | bool
UniformValue: TypeAlias = UniformScalar | Sequence[int | float]


@dataclass(frozen=True, slots=True)
class PackedUniform:
    """pack 中一项声明的类型和值。"""

    type: str
    value: UniformValue


class UniformTarget(Protocol):
    FLOAT: int
    INT: int
    BOOL: int

    def get_uniform_location(self, program: Any, name: str) -> Any | None: ...

    def uniform1f(self, location: Any | None, value: float) -> None: ...

    def uniform1i(self, location: Any | None, value: int) -> None: ...

    def uniform2fv(self, location: Any | None, value: Any) -> None: ...

    def uniform3fv(self, location: Any | None, value: Any) -> None: ...

    def uniform4fv(self, location: Any | None, value: Any) -> None: ...

    def uniform_matrix4fv(
        self,
        location: Any | None,
        transpose: bool,
        value: Any,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class UniformScratch:
    """跳过 per-draw 分配的 16-float scratch 及 vec2/3/4 视口。"""

    f32: np.ndarray
    vectors: tuple[np.ndarray, np.ndarray, np.ndarray]


UniformLocations: TypeAlias = Mapping[str, Any | None]
AppliedUniforms: TypeAlias = dict[int, tuple[Any, Any]]


def create_uniform_scratch() -> UniformScratch:
    f32 = np.zeros(16, dtype="f4")
    return UniformScratch(
        f32=f32,
        vectors=(f32[:2], f32[:3], f32[:4]),
    )


def create_vec4_setter(target: UniformTarget):
    """返回带值比较缓存的 ``(location, vec4) -> None`` setter。"""
    cache: dict[int, tuple[Any, tuple[float, float, float, float]]] = {}

    def set_vec4(location: Any | None, value: Sequence[float]) -> None:
        if location is None:
            return
        if len(value) != 4:
            raise ValueError("vec4 uniform 必须包含 4 项")
        current = (
            float(value[0]),
            float(value[1]),
            float(value[2]),
            float(value[3]),
        )
        key = id(location)
        previous = cache.get(key)
        if previous is not None and previous[0] is location:
            if previous[1] == current:
                return
            cache[key] = (location, current)
        else:
            cache[key] = (location, current)
        target.uniform4fv(location, np.asarray(current, dtype="f4"))

    return set_vec4


def _field(record: Any, name: str) -> Any:
    if isinstance(record, Mapping):
        return record.get(name)
    return getattr(record, name, None)


def components_of(kind: str) -> int | None:
    if kind == "vec2":
        return 2
    if kind == "vec3":
        return 3
    if kind == "vec4":
        return 4
    return None


def resolve_uniforms(
    target: UniformTarget,
    program: Any,
    uniforms: Mapping[str, Any],
    extra: Sequence[str] = (),
) -> dict[str, Any | None]:
    """构造每字符号名到 location 的映射；缺失 uniform 保存 None。"""
    locations: dict[str, Any | None] = {}
    for name in uniforms:
        locations[name] = target.get_uniform_location(program, name)
    for name in extra:
        if name not in locations:
            locations[name] = target.get_uniform_location(program, name)
    return locations


def _as_number(value: Any, kind: str) -> float:
    if type(value) not in (int, float):
        raise ValueError(f"A scalar uniform needs a number, got {type(value).__name__}")
    return float(value)


def _as_vector(value: Any, components: int, kind: str) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(
        value, (list, tuple, np.ndarray)
    ):
        raise ValueError(f"A {kind} uniform needs {components} values")
    if len(value) != components:
        raise ValueError(
            f"A {kind} uniform needs {components} values, got {len(value)}"
        )
    return tuple(value)


def _upload_uniform(
    target: UniformTarget,
    location: Any,
    uniform: Any,
    scratch: UniformScratch,
) -> None:
    kind = _field(uniform, "type")
    value = _field(uniform, "value")
    if kind == "float":
        target.uniform1f(location, _as_number(value, kind))
        return
    if kind in {"int", "bool"}:
        scalar = (1 if value else 0) if kind == "bool" else _as_number(value, kind)
        target.uniform1i(location, int(scalar))
        return
    components = components_of(str(kind))
    if components is None:
        raise ValueError(f"Unpacked uniform type {kind} has no upload path")
    values = _as_vector(value, components, str(kind))
    scratch.f32[:components] = np.asarray(values, dtype="f4")
    view = scratch.vectors[components - 2]
    if components == 2:
        target.uniform2fv(location, view)
    elif components == 3:
        target.uniform3fv(location, view)
    else:
        target.uniform4fv(location, view)


def apply_packed_uniforms(
    target: UniformTarget,
    locations: Mapping[str, Any | None],
    uniforms: Mapping[str, Any],
    scratch: UniformScratch,
) -> None:
    """按 shader 声明类型上传一个 uniform block；优化掉的 NULL 项跳过。"""
    for name, uniform in uniforms.items():
        location = locations.get(name)
        if location is None:
            continue
        _upload_uniform(target, location, uniform, scratch)


def apply_program_uniforms(
    target: UniformTarget,
    applied: dict[int, Any],
    program: Any,
    locations: Mapping[str, Any | None],
    uniforms: Mapping[str, Any],
    scratch: UniformScratch,
) -> None:
    """同一 program 的同一 packed block 只上传一次，换 block 后再上传。"""
    key = id(program)
    previous = applied.get(key)
    if previous is not None and previous[0] is program and previous[1] is uniforms:
        return
    applied[key] = (program, uniforms)
    apply_packed_uniforms(target, locations, uniforms, scratch)


class PackedTextureTarget(Protocol):
    TEXTURE_2D: int
    TEXTURE0: int

    def get_uniform_location(self, program: Any, name: str) -> Any | None: ...

    def uniform1i(self, location: Any | None, value: int) -> None: ...

    def active_texture(self, unit: int) -> None: ...

    def bind_texture(self, target: int, texture: Any | None) -> None: ...

    def bind_sampler(self, unit: int, sampler: Any | None) -> None: ...


_texture_records: dict[
    int,
    tuple[Any, dict[int, Any | None], set[int]],
] = {}


def apply_packed_textures(
    target: PackedTextureTarget,
    program: Any,
    units: Sequence[int],
    textures: Mapping[int, Any],
    names: Sequence[str | None] = (),
    by_name: Mapping[str, Any] | None = None,
    samplers: Sequence[Any | None] = (),
) -> None:
    """按 material slot 顺序绑定纹理并清掉未声明的继承 sampler。"""
    record = _texture_records.get(id(program))
    if record is None or record[0] is not program:
        record = (program, {}, set())
        _texture_records[id(program)] = record
    locations, pointed = record[1], record[2]
    for slot, unit in enumerate(units):
        name = names[slot] if slot < len(names) else None
        texture = (
            by_name.get(name)
            if name is not None and by_name is not None
            else None
            if name is not None
            else textures.get(unit)
        )
        if texture is None:
            if name is not None:
                raise ValueError(
                    f"Material samples image {name}, which was not uploaded"
                )
            raise ValueError(
                f"Model entry declares texture unit {unit}, which was not uploaded"
            )
        target.active_texture(target.TEXTURE0 + slot)
        target.bind_texture(target.TEXTURE_2D, texture)
        sampler = samplers[slot] if slot < len(samplers) else None
        target.bind_sampler(slot, sampler)
        if slot not in locations:
            locations[slot] = target.get_uniform_location(program, f"uTexture{slot}")
        location = locations[slot]
        if location is not None and slot not in pointed:
            target.uniform1i(location, slot)
            pointed.add(slot)


def clear_packed_texture_cache(program: Any) -> None:
    """释放 renderer 关闭 program 时由该 program 持有的纹理位置缓存。"""
    key = id(program)
    record = _texture_records.get(key)
    if record is not None and record[0] is program:
        _texture_records.pop(key, None)


__all__ = [
    "AppliedUniforms",
    "PackedTextureTarget",
    "PackedUniform",
    "UniformLocations",
    "UniformScratch",
    "UniformTarget",
    "apply_packed_textures",
    "apply_packed_uniforms",
    "apply_program_uniforms",
    "clear_packed_texture_cache",
    "components_of",
    "create_uniform_scratch",
    "create_vec4_setter",
    "resolve_uniforms",
]
