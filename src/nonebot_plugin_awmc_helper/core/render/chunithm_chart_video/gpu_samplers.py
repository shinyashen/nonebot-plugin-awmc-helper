"""pack 记录状态到 GL sampler object 的翻译与缓存。

逐项移植落雪 ``gpu/samplers.ts``。Notes 路径拒绝 anisotropy；Stage 路径允许
anisotropic minification，并保留共享 image 上继承的 magFilter 与 lodBias 状态。
"""

from __future__ import annotations

from typing import Any, Protocol, TypeAlias
from dataclasses import dataclass
from collections.abc import Mapping

RecordedSampler: TypeAlias = Mapping[str, Any] | Any


class SamplerTarget(Protocol):
    REPEAT: int
    MIRRORED_REPEAT: int
    CLAMP_TO_EDGE: int
    NEAREST: int
    LINEAR: int
    NEAREST_MIPMAP_NEAREST: int
    NEAREST_MIPMAP_LINEAR: int
    LINEAR_MIPMAP_NEAREST: int
    LINEAR_MIPMAP_LINEAR: int
    TEXTURE_WRAP_S: int
    TEXTURE_WRAP_T: int
    TEXTURE_MIN_FILTER: int
    TEXTURE_MAG_FILTER: int

    def get_extension(self, name: str) -> Any | None: ...

    def get_parameter(self, name: int) -> Any: ...

    def create_sampler(self) -> Any | None: ...

    def sampler_parameteri(self, sampler: Any, name: int, value: int) -> None: ...

    def sampler_parameterf(self, sampler: Any, name: int, value: float) -> None: ...

    def delete_sampler(self, sampler: Any) -> None: ...


@dataclass(frozen=True, slots=True)
class SamplerParameters:
    wrap_s: int
    wrap_t: int
    min: int
    mag: int
    anisotropy: float | None


def _field(record: RecordedSampler, *names: str) -> Any:
    if isinstance(record, Mapping):
        for name in names:
            if name in record:
                return record[name]
        return None
    for name in names:
        if hasattr(record, name):
            return getattr(record, name)
    return None


def _recorded_state(recorded: Any, owner: str) -> dict[str, int]:
    if not isinstance(recorded, (Mapping, object)):
        raise ValueError(f"{owner} records no sampler state; rebuild the pack")
    fields = (
        ("address_u", "addressU"),
        ("address_v", "addressV"),
        ("min_filter", "minFilter"),
        ("mag_filter", "magFilter"),
        ("mip_filter", "mipFilter"),
        ("max_mip_level", "maxMipLevel"),
        ("max_anisotropy", "maxAnisotropy"),
    )
    result: dict[str, int] = {}
    for canonical, external in fields:
        value = _field(recorded, canonical, external)
        if type(value) is not int:
            raise ValueError(f"{owner} records no sampler state; rebuild the pack")
        result[canonical] = value
    return result


def _sampler_parameters(
    target: SamplerTarget,
    recorded: Any,
    owner: str,
    *,
    allow_anisotropy: bool,
) -> SamplerParameters:
    state = _recorded_state(recorded, owner)
    min_filter = state["min_filter"]
    mag_filter = state["mag_filter"]
    mip_filter = state["mip_filter"]
    if not allow_anisotropy and (min_filter == 3 or state["max_anisotropy"] != 1):
        raise ValueError(
            f"{owner} samples anisotropically, which the note renderer does not support"
        )
    if min_filter == 3 and state["max_anisotropy"] < 1:
        raise ValueError(
            f"{owner} records invalid anisotropy {state['max_anisotropy']}"
        )
    if state["max_mip_level"] != 0:
        raise ValueError(
            f"{owner} samples from mip level {state['max_mip_level']}; "
            "uploaded images start at level 0"
        )

    def address(mode: int) -> int:
        wrappers = (
            target.REPEAT,
            target.MIRRORED_REPEAT,
            target.CLAMP_TO_EDGE,
        )
        if not 1 <= mode <= 3:
            raise ValueError(
                f"{owner} samples with address mode {mode}, which has no GL equivalent"
            )
        return wrappers[mode - 1]

    if (
        not (min_filter in {1, 2} or (allow_anisotropy and min_filter == 3))
        or mag_filter not in {1, 2}
        or mip_filter not in {0, 1, 2}
    ):
        raise ValueError(
            f"{owner} samples with filters {min_filter}/{mag_filter}/{mip_filter}, "
            "which have no GL equivalent"
        )
    gl_min = min_filter if min_filter != 3 else 2
    if mip_filter == 0:
        minimum = (target.NEAREST, target.LINEAR)[gl_min - 1]
    else:
        minimum = (
            (
                target.NEAREST_MIPMAP_NEAREST,
                target.NEAREST_MIPMAP_LINEAR,
            ),
            (
                target.LINEAR_MIPMAP_NEAREST,
                target.LINEAR_MIPMAP_LINEAR,
            ),
        )[gl_min - 1][mip_filter - 1]
    return SamplerParameters(
        wrap_s=address(state["address_u"]),
        wrap_t=address(state["address_v"]),
        min=minimum,
        mag=target.NEAREST if mag_filter == 1 else target.LINEAR,
        anisotropy=(float(state["max_anisotropy"]) if min_filter == 3 else None),
    )


def sampler_parameters(
    target: SamplerTarget,
    recorded: Any,
    owner: str,
) -> SamplerParameters:
    """Notes/material sampler 路径，不接受 anisotropy。"""
    return _sampler_parameters(
        target,
        recorded,
        owner,
        allow_anisotropy=False,
    )


def stage_sampler_parameters(
    target: SamplerTarget,
    recorded: Any,
    owner: str,
) -> SamplerParameters:
    """Stage 路径允许 anisotropic minification。"""
    return _sampler_parameters(
        target,
        recorded,
        owner,
        allow_anisotropy=True,
    )


class SamplerCache:
    """按 immutable SamplerParameters 共享并释放 GL sampler 对象。"""

    def __init__(self, target: SamplerTarget) -> None:
        self._target = target
        self._samplers: dict[str, Any] = {}
        self._resolved: dict[SamplerParameters, Any] = {}
        self._anisotropy_query = False
        self._anisotropy: Any | None = None

    def sampler_for(
        self,
        parameters: SamplerParameters,
        owner: str = "Sampler",
    ) -> Any:
        cached = self._resolved.get(parameters)
        if cached is not None:
            return cached
        key = (
            f"{parameters.wrap_s},{parameters.wrap_t},{parameters.min},"
            f"{parameters.mag},{parameters.anisotropy}"
        )
        known = self._samplers.get(key)
        if known is not None:
            self._resolved[parameters] = known
            return known
        target = self._target
        if parameters.anisotropy is not None:
            if not self._anisotropy_query:
                self._anisotropy_query = True
                self._anisotropy = target.get_extension(
                    "EXT_texture_filter_anisotropic"
                )
            if self._anisotropy is None:
                raise RuntimeError(
                    f"{owner} samples anisotropically without the extension"
                )
            limit = target.get_parameter(
                self._anisotropy.MAX_TEXTURE_MAX_ANISOTROPY_EXT
            )
            if not isinstance(limit, (int, float)) or parameters.anisotropy > limit:
                raise ValueError(f"{owner} exceeds the device anisotropy limit")
        sampler = target.create_sampler()
        if sampler is None:
            raise RuntimeError("A sampler object is required for note drawing")
        self._samplers[key] = sampler
        self._resolved[parameters] = sampler
        target.sampler_parameteri(sampler, target.TEXTURE_WRAP_S, parameters.wrap_s)
        target.sampler_parameteri(sampler, target.TEXTURE_WRAP_T, parameters.wrap_t)
        target.sampler_parameteri(sampler, target.TEXTURE_MIN_FILTER, parameters.min)
        target.sampler_parameteri(sampler, target.TEXTURE_MAG_FILTER, parameters.mag)
        if parameters.anisotropy is not None and self._anisotropy is not None:
            target.sampler_parameterf(
                sampler,
                self._anisotropy.TEXTURE_MAX_ANISOTROPY_EXT,
                parameters.anisotropy,
            )
        return sampler

    def dispose(self) -> None:
        for sampler in self._samplers.values():
            self._target.delete_sampler(sampler)
        self._samplers.clear()
        self._resolved.clear()


def create_sampler_cache(target: SamplerTarget) -> SamplerCache:
    return SamplerCache(target)


@dataclass(frozen=True, slots=True)
class StageSamplerBinding:
    parameters: SamplerParameters
    lod_bias: float
    state: dict[str, Any]


class StageSamplerState:
    """共享 backing image 的 Stage material bind 顺序状态。"""

    def __init__(self, target: SamplerTarget | None = None) -> None:
        self._target = target
        self._states: dict[str, StageSamplerBinding] = {}

    def synchronize(
        self,
        target: SamplerTarget | None,
        image: str,
        recorded: Any,
        owner: str,
    ) -> None:
        actual = target or self._target
        if actual is None:
            raise RuntimeError("Stage sampler state 缺少 GL target")
        previous = self._states.get(image)
        recorded_mag = _field(recorded, "mag_filter", "magFilter")
        previous_mag = previous.state["mag_filter"] if previous is not None else None
        mag_filter = (
            recorded_mag
            if recorded_mag is not None
            else previous_mag
            if previous_mag is not None
            else 2
        )
        if previous is not None:
            old = previous.state
            if (
                _field(recorded, "address_u", "addressU") == old["address_u"]
                and _field(recorded, "address_v", "addressV") == old["address_v"]
                and _field(recorded, "min_filter", "minFilter") == old["min_filter"]
                and mag_filter == old["mag_filter"]
                and _field(recorded, "mip_filter", "mipFilter") == old["mip_filter"]
                and _field(recorded, "max_mip_level", "maxMipLevel")
                == old["max_mip_level"]
                and _field(recorded, "max_anisotropy", "maxAnisotropy")
                == old["max_anisotropy"]
                and _field(recorded, "lod_bias", "lodBias") == old["lod_bias"]
            ):
                return
        state = {
            "address_u": _field(recorded, "address_u", "addressU"),
            "address_v": _field(recorded, "address_v", "addressV"),
            "min_filter": _field(recorded, "min_filter", "minFilter"),
            "mag_filter": mag_filter,
            "mip_filter": _field(recorded, "mip_filter", "mipFilter"),
            "max_mip_level": _field(recorded, "max_mip_level", "maxMipLevel"),
            "max_anisotropy": _field(recorded, "max_anisotropy", "maxAnisotropy"),
            "lod_bias": _field(recorded, "lod_bias", "lodBias"),
        }
        parameters = stage_sampler_parameters(actual, state, owner)
        self._states[image] = StageSamplerBinding(
            parameters=parameters,
            lod_bias=float(state["lod_bias"]),
            state=state,
        )

    def current(
        self,
        target: SamplerTarget | None,
        image: str,
        owner: str,
    ) -> StageSamplerBinding:
        state = self._states.get(image)
        if state is None:
            raise RuntimeError(f"{owner} has no synchronized sampler state")
        return state

    def clear(self) -> None:
        self._states.clear()


def create_stage_sampler_state(
    target: SamplerTarget | None = None,
) -> StageSamplerState:
    return StageSamplerState(target)


def slot_samplers(
    target: SamplerTarget,
    cache: SamplerCache,
    recorded: Any,
    count: int,
    owner: str,
) -> list[Any]:
    """为一个 material 的 count 个 slot 逐一构造/复用 sampler。"""
    if count == 0:
        return []
    if not isinstance(recorded, (list, tuple)) or len(recorded) != count:
        plural = "" if count == 1 else "s"
        raise ValueError(
            f"{owner} records no sampler state for its {count} sampled slot{plural}; "
            "rebuild the pack"
        )
    return [
        cache.sampler_for(
            sampler_parameters(target, state, f"{owner} slot {slot}"),
        )
        for slot, state in enumerate(recorded)
    ]


__all__ = [
    "RecordedSampler",
    "SamplerCache",
    "SamplerParameters",
    "SamplerTarget",
    "StageSamplerBinding",
    "StageSamplerState",
    "create_sampler_cache",
    "create_stage_sampler_state",
    "sampler_parameters",
    "slot_samplers",
    "stage_sampler_parameters",
]
