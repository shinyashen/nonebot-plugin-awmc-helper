"""落雪 ``gpu/uniforms.test.ts`` 的语义移植。"""

from __future__ import annotations

from typing import Any

import pytest


class UniformFake:
    FLOAT = 0x1406
    INT = 0x1404
    BOOL = 0x8B56

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.locations: dict[str, Any] = {}

    def get_uniform_location(self, program: Any, name: str):
        if name not in self.locations:
            self.locations[name] = {"name": name}
        return self.locations[name]

    def uniform1f(self, location, value):
        self.calls.append(("f", location["name"], value))

    def uniform1i(self, location, value):
        self.calls.append(("i", location["name"], value))

    def uniform2fv(self, location, value):
        self.calls.append(("2fv", location["name"], list(value)))

    def uniform3fv(self, location, value):
        self.calls.append(("3fv", location["name"], list(value)))

    def uniform4fv(self, location, value):
        self.calls.append(("4fv", location["name"], list(value)))

    def uniform_matrix4fv(self, location, transpose, value):
        self.calls.append(("m4", location["name"], list(value)))


def test_components_and_packed_uniform_type_dispatch():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_uniforms import (  # noqa: E501
        PackedUniform,
        components_of,
        resolve_uniforms,
        apply_packed_uniforms,
        create_uniform_scratch,
    )

    assert components_of("vec2") == 2
    assert components_of("vec3") == 3
    assert components_of("vec4") == 4
    for kind in ("float", "mat4", "ivec4", "vec5"):
        assert components_of(kind) is None

    target = UniformFake()
    uniforms = {
        "uLodBias": PackedUniform("float", -1.5),
        "uTexture0": PackedUniform("int", 0),
        "uAlphaTestEnabled": PackedUniform("bool", True),
        "uIncandescenceBase": PackedUniform("vec3", [0, 0, 0]),
        "uDiffuse": PackedUniform("vec4", [1, 1, 1, 1]),
    }
    locations = resolve_uniforms(target, object(), uniforms)
    apply_packed_uniforms(
        target,
        locations,
        uniforms,
        create_uniform_scratch(),
    )
    assert target.calls == [
        ("f", "uLodBias", -1.5),
        ("i", "uTexture0", 0),
        ("i", "uAlphaTestEnabled", 1),
        ("3fv", "uIncandescenceBase", [0.0, 0.0, 0.0]),
        ("4fv", "uDiffuse", [1.0, 1.0, 1.0, 1.0]),
    ]


def test_bool_vector_scalar_and_unknown_type_contracts():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_uniforms import (  # noqa: E501
        PackedUniform,
        resolve_uniforms,
        apply_packed_uniforms,
        create_uniform_scratch,
    )

    target = UniformFake()
    scratch = create_uniform_scratch()
    locations = resolve_uniforms(
        target,
        object(),
        {"uFlag": PackedUniform("bool", False)},
    )
    apply_packed_uniforms(
        target,
        locations,
        {"uFlag": PackedUniform("bool", False)},
        scratch,
    )
    assert target.calls == [("i", "uFlag", 0)]

    target.calls.clear()
    uniform = {"uVec3": PackedUniform("vec3", [1, 2, 3])}
    apply_packed_uniforms(
        target,
        resolve_uniforms(target, object(), uniform),
        uniform,
        scratch,
    )
    assert target.calls[0][0] == "3fv"
    assert target.calls[0][2] == [1.0, 2.0, 3.0]

    target.calls.clear()
    apply_packed_uniforms(
        target,
        {"uUnused": None},
        {"uUnused": PackedUniform("float", 1)},
        scratch,
    )
    assert target.calls == []

    bad_vector = {"uTooShort": {"type": "vec4", "value": [1, 1, 1]}}
    with pytest.raises(ValueError, match="needs 4 values, got 3"):
        apply_packed_uniforms(
            target,
            resolve_uniforms(target, object(), bad_vector),
            bad_vector,
            scratch,
        )
    bad_scalar = {"uScalar": {"type": "float", "value": [1]}}
    with pytest.raises(ValueError, match="needs a number"):
        apply_packed_uniforms(
            target,
            resolve_uniforms(target, object(), bad_scalar),
            bad_scalar,
            scratch,
        )
    bad_type = {"uMat": {"type": "mat4", "value": 1}}
    with pytest.raises(ValueError, match="no upload path"):
        apply_packed_uniforms(
            target,
            resolve_uniforms(target, object(), bad_type),
            bad_type,
            scratch,
        )


def test_program_uniforms_caches_identity_and_extra_locations():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_uniforms import (  # noqa: E501
        PackedUniform,
        resolve_uniforms,
        apply_program_uniforms,
        create_uniform_scratch,
    )

    target = UniformFake()
    first = {"uScale": PackedUniform("float", 2)}
    second = {"uScale": PackedUniform("float", 4)}
    extra = resolve_uniforms(target, object(), first, ("uExtra",))
    assert "uExtra" in extra
    locations = resolve_uniforms(target, object(), first)
    applied: dict[int, Any] = {}
    program = object()
    scratch = create_uniform_scratch()
    apply_program_uniforms(target, applied, program, locations, first, scratch)
    apply_program_uniforms(target, applied, program, locations, first, scratch)
    assert len(target.calls) == 1
    apply_program_uniforms(target, applied, program, locations, second, scratch)
    apply_program_uniforms(target, applied, program, locations, first, scratch)
    assert [call[2] for call in target.calls] == [2.0, 4.0, 2.0]
    apply_program_uniforms(target, applied, object(), locations, first, scratch)
    assert len(target.calls) == 4


def test_vec4_setter_compares_cached_values_and_skips_null():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_uniforms import (  # noqa: E501
        create_vec4_setter,
    )

    target = UniformFake()
    setter = create_vec4_setter(target)
    location = {"name": "uColor"}
    setter(None, [1, 1, 1, 1])
    setter(location, [1, 1, 1, 1])
    setter(location, [1, 1, 1, 1])
    assert len(target.calls) == 1
    setter(location, [1, 1, 1, 0])
    assert len(target.calls) == 2
    assert target.calls[-1][2] == [1.0, 1.0, 1.0, 0.0]


class TextureFake:
    TEXTURE_2D = 0x0DE1
    TEXTURE0 = 0x84C0

    def __init__(self) -> None:
        self.bound: list[Any] = []
        self.samplers: list[tuple[str, int]] = []
        self.sampler_bindings: dict[int, Any | None] = {}
        self.lookups: list[str] = []

    def get_uniform_location(self, program, name):
        self.lookups.append(name)
        return {"name": name}

    def uniform1i(self, location, value):
        self.samplers.append((location["name"], value))

    def active_texture(self, unit):
        pass

    def bind_texture(self, target, texture):
        self.bound.append(texture)

    def bind_sampler(self, unit, sampler):
        self.sampler_bindings[unit] = sampler


def test_packed_texture_slots_clear_inheritance_cache_locations_and_names():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_uniforms import (  # noqa: E501
        apply_packed_textures,
    )

    target = TextureFake()
    inherited = object()
    target.sampler_bindings.update({0: inherited, 1: inherited, 2: inherited})
    textures = {0: object(), 1: object()}
    apply_packed_textures(target, object(), (0, 1), textures)
    assert target.sampler_bindings == {0: None, 1: None, 2: inherited}
    assert target.samplers == [("uTexture0", 0), ("uTexture1", 1)]

    target = TextureFake()
    own = object()
    apply_packed_textures(
        target,
        object(),
        (0, 1),
        {0: object(), 1: object()},
        samplers=(own,),
    )
    assert target.sampler_bindings == {0: own, 1: None}

    target = TextureFake()
    program = object()
    textures = {0: object(), 1: object()}
    apply_packed_textures(target, program, (0, 1), textures)
    apply_packed_textures(target, program, (0, 1), textures)
    assert target.lookups == ["uTexture0", "uTexture1"]

    with pytest.raises(ValueError, match="not uploaded"):
        apply_packed_textures(target, object(), (0, 1), {0: object()})

    target = TextureFake()
    body = object()
    effect = object()
    apply_packed_textures(
        target,
        object(),
        (0,),
        {0: object()},
        names=("ntt_ahact_01",),
        by_name={"ntt_ahact_01": body, "ntt_ahact_eff": effect},
    )
    assert target.bound == [body]

    target = TextureFake()
    apply_packed_textures(
        target,
        object(),
        (0, 1),
        {},
        names=("ntt_airlad_effEx", "ntt_airlad_add"),
        by_name={
            "ntt_airlad_effEx": effect,
            "ntt_airlad_add": body,
        },
    )
    assert target.bound == [effect, body]

    with pytest.raises(ValueError, match=r"image a\.dds"):
        apply_packed_textures(
            target,
            object(),
            (0,),
            {0: object()},
            names=("a.dds",),
        )
    with pytest.raises(ValueError, match="image ntt_ahact_01"):
        apply_packed_textures(
            target,
            object(),
            (0,),
            {},
            names=("ntt_ahact_01",),
            by_name={"ntt_ahact_eff": effect},
        )
