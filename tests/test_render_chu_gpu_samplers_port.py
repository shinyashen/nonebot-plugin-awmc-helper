"""落雪 ``gpu/samplers.test.ts`` 的语义移植。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

STATE = {
    "addressU": 1,
    "addressV": 3,
    "minFilter": 3,
    "magFilter": 2,
    "mipFilter": 1,
    "maxMipLevel": 0,
    "maxAnisotropy": 16,
}


class SamplerFake:
    REPEAT = 1
    MIRRORED_REPEAT = 2
    CLAMP_TO_EDGE = 3
    NEAREST = 4
    LINEAR = 5
    NEAREST_MIPMAP_NEAREST = 6
    NEAREST_MIPMAP_LINEAR = 7
    LINEAR_MIPMAP_NEAREST = 8
    LINEAR_MIPMAP_LINEAR = 9
    TEXTURE_WRAP_S = 10
    TEXTURE_WRAP_T = 11
    TEXTURE_MIN_FILTER = 12
    TEXTURE_MAG_FILTER = 13

    def __init__(self, limit: int | None) -> None:
        self.limit = limit
        self.ext = SimpleNamespace(
            TEXTURE_MAX_ANISOTROPY_EXT=20,
            MAX_TEXTURE_MAX_ANISOTROPY_EXT=21,
        )
        self.created: list[object] = []
        self.extension_calls = 0
        self.parameter_calls = 0
        self.calls: list[tuple[str, int, int | float]] = []
        self.deleted: list[object] = []

    def get_extension(self, name: str):
        self.extension_calls += 1
        if self.limit is None:
            return None
        return self.ext

    def get_parameter(self, name: int):
        self.parameter_calls += 1
        return self.limit

    def create_sampler(self):
        sampler = object()
        self.created.append(sampler)
        return sampler

    def sampler_parameteri(self, sampler, name: int, value: int):
        self.calls.append(("i", name, value))

    def sampler_parameterf(self, sampler, name: int, value: float):
        self.calls.append(("f", name, value))

    def delete_sampler(self, sampler):
        self.deleted.append(sampler)


def test_stage_anisotropy_cache_parameters_extension_and_dispose():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_samplers import (  # noqa: E501
        create_sampler_cache,
        stage_sampler_parameters,
    )

    target = SamplerFake(16)
    cache = create_sampler_cache(target)
    parameters = stage_sampler_parameters(target, STATE, "Stage material")
    assert (
        parameters.wrap_s,
        parameters.wrap_t,
        parameters.min,
        parameters.mag,
        parameters.anisotropy,
    ) == (
        target.REPEAT,
        target.CLAMP_TO_EDGE,
        target.LINEAR_MIPMAP_NEAREST,
        target.LINEAR,
        16.0,
    )
    first = cache.sampler_for(parameters, "Stage material")
    assert cache.sampler_for(parameters) is first
    second = cache.sampler_for(
        type(parameters)(
            wrap_s=parameters.wrap_s,
            wrap_t=parameters.wrap_t,
            min=parameters.min,
            mag=parameters.mag,
            anisotropy=4.0,
        )
    )
    assert second is not first
    assert ("i", target.TEXTURE_MIN_FILTER, parameters.min) in target.calls
    assert ("f", target.ext.TEXTURE_MAX_ANISOTROPY_EXT, 16.0) in target.calls
    assert target.extension_calls == 1
    cache.dispose()
    assert len(target.deleted) == 2
    for sampler in target.created:
        assert sampler in target.deleted


def test_anisotropy_device_failures_and_note_contract_rejections():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_samplers import (  # noqa: E501
        sampler_parameters,
        create_sampler_cache,
        stage_sampler_parameters,
    )

    for limit, message in (
        (None, "without the extension"),
        (8, "device anisotropy limit"),
    ):
        target = SamplerFake(limit)
        cache = create_sampler_cache(target)
        parameters = stage_sampler_parameters(target, STATE, "Stage material")
        with pytest.raises((RuntimeError, ValueError), match=message):
            cache.sampler_for(parameters, "Stage material")
        assert target.created == []

    target = SamplerFake(16)
    with pytest.raises(ValueError, match="anisotropic"):
        sampler_parameters(target, STATE, "note")
    with pytest.raises(ValueError, match="invalid anisotropy"):
        stage_sampler_parameters(
            target,
            {**STATE, "maxAnisotropy": 0},
            "Stage",
        )
    assert (
        stage_sampler_parameters(
            target,
            {**STATE, "minFilter": 2},
            "Stage",
        ).anisotropy
        is None
    )


def test_stage_sampler_state_inheritance_invalid_update_and_clear():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_samplers import (  # noqa: E501
        create_stage_sampler_state,
    )

    target = SamplerFake(16)
    bindings = create_stage_sampler_state()
    first = {**STATE, "magFilter": 1, "lodBias": 0}
    bindings.synchronize(target, "shared", first, "first")
    original = bindings.current(target, "shared", "first")
    bindings.synchronize(
        target,
        "shared",
        {**first, "magFilter": None},
        "inherited",
    )
    assert (
        bindings.current(target, "shared", "inherited").parameters.mag == target.NEAREST
    )
    bindings.synchronize(
        target,
        "shared",
        {**first, "magFilter": 2, "lodBias": 1},
        "second",
    )
    bindings.synchronize(
        target,
        "shared",
        {**first, "magFilter": None},
        "inherited",
    )
    assert (
        bindings.current(target, "shared", "inherited").parameters.mag == target.LINEAR
    )
    assert original.parameters.mag == target.NEAREST
    with pytest.raises(ValueError, match="filters"):
        bindings.synchronize(
            target,
            "shared",
            {**first, "mipFilter": 9},
            "invalid",
        )
    assert (
        bindings.current(target, "shared", "after failure").parameters.mag
        == target.LINEAR
    )
    bindings.clear()
    bindings.synchronize(
        target,
        "shared",
        {**first, "magFilter": None},
        "reset",
    )
    assert bindings.current(target, "shared", "reset").parameters.mag == target.LINEAR


def test_slot_samplers_count_validation_and_reuse():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_samplers import (  # noqa: E501
        slot_samplers,
        create_sampler_cache,
    )

    target = SamplerFake(1)
    cache = create_sampler_cache(target)
    plain = {
        "addressU": 1,
        "addressV": 1,
        "minFilter": 1,
        "magFilter": 1,
        "mipFilter": 0,
        "maxMipLevel": 0,
        "maxAnisotropy": 1,
    }
    assert slot_samplers(target, cache, [], 0, "material") == []
    samplers = slot_samplers(target, cache, [plain, plain], 2, "material")
    assert len(samplers) == 2
    assert samplers[0] is samplers[1]
    with pytest.raises(ValueError, match="no sampler state"):
        slot_samplers(target, cache, [plain], 2, "material")
