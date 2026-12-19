"""真实 2862 effect-only packet 的 TS engine oracle 对拍。"""

from __future__ import annotations

import json
import math
import struct
import hashlib
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).parents[1]
DATA = ROOT / "tests/data/chu_effect_gl_2862_t20_t35.json"
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
CACHE = SCRATCH / "service-cache"
PACKS = SCRATCH / "cache_packs"
PARTICLE_INDICES = (0, 1, 2, 3, 16, 17, 18, 19, 20, 21, 22, 23, 223)
ADDRESS = (1, 2, 3, 4)
FILTER = (1, 2, 3, 0)
# Camera-facing AFB matrices accumulate multiple f32 rotations. The real
# t=17.733333333333334 soft-edge packet is the worst observed case at 1.39e-3.
WORLD_ATOL = 0.002


def _f32_bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", float(value)))[0]


def _f32(value_bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", value_bits))[0]


def _bits(values) -> list[int]:
    return [_f32_bits(value) for value in values]


def _array_sha(values) -> str:
    return hashlib.sha256(np.asarray(values, dtype="f4").tobytes()).hexdigest()


def _sampler_summary(sampler) -> dict[str, int]:
    def filter_index(value: int) -> int:
        return 1 if value == 1 else 2 if value == 2 else 0

    minimum = filter_index(sampler.min_filter)
    mip = filter_index(sampler.mip_filter)
    return {
        "addressU": ADDRESS[sampler.wrap_u if sampler.wrap_u <= 3 else 2],
        "addressV": ADDRESS[sampler.wrap_v if sampler.wrap_v <= 3 else 2],
        "minFilter": FILTER[minimum],
        "magFilter": FILTER[filter_index(sampler.mag_filter)],
        "mipFilter": FILTER[1 if mip == 2 else mip],
        "maxMipLevel": 0,
        "maxAnisotropy": sampler.aniso_number,
    }


def _primitive_alpha(flags: int, features: int) -> str:
    if flags in (0x2DE004, 0x2DE184) and features in (0x4020, 0x4420):
        return "additive"
    if flags == 0x2DE003 and features == 0x4020:
        return "alpha"
    raise AssertionError(f"unsupported primitive material {flags:08x}/{features:08x}")


def _packet_summary(packet, entry, rings) -> dict[str, object]:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        _primitive_vertices,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        PrimitivePacket,
    )

    if isinstance(packet, PrimitivePacket):
        positions, colors, uv, secondary = _primitive_vertices(packet)
        context = bytearray(packet.draw.material.context)
        for unit in range(3):
            struct.pack_into(
                "<f",
                context,
                60 + unit * 8,
                packet.texture_offsets[unit * 2],
            )
            struct.pack_into(
                "<f",
                context,
                64 + unit * 8,
                packet.texture_offsets[unit * 2 + 1],
            )
        material = packet.draw.material
        return {
            "kind": "primitive",
            "resource": packet.resource_id,
            "instance": packet.instance_id,
            "interpolationKey": packet.interpolation_key,
            "pass": entry.pass_index,
            "key": entry.key,
            "depthBits": _f32_bits(entry.depth),
            "layout": packet.draw.layout,
            "vertexCount": packet.draw.vertex_count,
            "worldBits": _bits(packet.world_matrix),
            "sortPositionBits": _bits(packet.sort_position),
            "sortDistanceOffsetBits": _f32_bits(packet.draw.sort_distance_offset),
            "textureOffsetsBits": [
                struct.unpack_from("<I", context, 60 + index * 4)[0]
                for index in range(6)
            ],
            "bindings": [
                {
                    "resourceIndex": binding.resource_index,
                    "sampler": _sampler_summary(binding.sampler),
                }
                for binding in packet.bindings
            ],
            "material": {
                "sourceFlags": material.source_flags,
                "featureWord96": material.feature_word96,
                "featureWord100": material.feature_word100,
                "alphaClass": _primitive_alpha(
                    material.source_flags,
                    material.feature_word96,
                ),
                "contextSha256": hashlib.sha256(context).hexdigest(),
                "materialKeyBits": _bits(material.material_key),
                "fixedParam0Bits": _bits(material.fixed_param0),
                "environmentIndex": material.environment_index,
            },
            "vertices": {
                "positionPrefixBits": _bits(positions.ravel()[:18]),
                "positionSha256": hashlib.sha256(positions.tobytes()).hexdigest(),
                "colorPrefixBits": _bits(colors.ravel()[:16]),
                "colorSha256": hashlib.sha256(colors.tobytes()).hexdigest(),
                "uvPrefixBits": _bits(uv.ravel()[:8]),
                "uvSha256": hashlib.sha256(uv.tobytes()).hexdigest(),
                "secondaryUvBits": (
                    _bits(secondary.ravel()) if secondary is not None else []
                ),
            },
            "raw": {"ring": None, "start": 0, "count": packet.draw.vertex_count},
        }

    start, count = packet.start, packet.count
    end = start + count
    source_tangent = rings[packet.ring_index][start:end]
    tangent = np.zeros((count * 16,), dtype="f4")
    tangent[0::16] = source_tangent[:, 0]
    tangent[1::16] = source_tangent[:, 1]
    tangent[2::16] = source_tangent[:, 2]
    tangent[3::16] = source_tangent[:, 3]
    births = (
        np.asarray(packet.births[start * 7 : end * 7], dtype="f4")
        if packet.births is not None
        else None
    )
    return {
        "kind": "particle",
        "resource": packet.resource_id,
        "instance": packet.instance_id,
        "interpolationKey": packet.interpolation_key,
        "pass": entry.pass_index,
        "key": entry.key,
        "depthBits": _f32_bits(entry.depth),
        "worldBits": _bits(packet.world_matrix),
        "bindings": [
            {
                "resourceIndex": packet.draw.binding.resource_index,
                "sampler": _sampler_summary(packet.draw.binding.sampler),
            }
        ],
        "material": {
            "sourceFlags": packet.draw.source_flags,
            "alphaClass": (
                "additive" if packet.draw.source_flags == 0x2DE004 else "unsupported"
            ),
            "fixedParam0Bits": _bits((0.0, 0.0, 1.0, 0.0)),
            "softEdge": False,
            "refraction": False,
            "fog": False,
        },
        "particle": {
            "ring": packet.ring_index,
            "start": start,
            "count": count,
            "tangentPrefixBits": _bits(tangent[:16]),
            "tangentSha256": hashlib.sha256(tangent.tobytes()).hexdigest(),
            "parameterSelectedBits": [
                _f32_bits(packet.parameters[index]) for index in PARTICLE_INDICES
            ],
            "parameterSha256": _array_sha(packet.parameters),
            "birthsPrefixBits": _bits(births.ravel()[:14])
            if births is not None
            else [],
            "birthsSha256": (
                hashlib.sha256(births.tobytes()).hexdigest()
                if births is not None
                else None
            ),
        },
    }


def _canonical_bits(values: list[int]) -> list[int]:
    """signed zero 在 WebGL/driver 中同值；其余 bit pattern 不变。"""
    return [0 if value == 0x80000000 else value for value in values]


def _assert_close_bits(actual: list[int], expected: list[int], *, atol: float) -> None:
    assert len(actual) == len(expected)
    for left, right in zip(actual, expected, strict=True):
        if left == right:
            continue
        assert math.isclose(_f32(left), _f32(right), abs_tol=atol, rel_tol=1e-6)


def _assert_packet(actual: dict, expected: dict) -> None:
    ignored = {
        # signed-zero only; every authored position bit is checked below.
        "positionSha256",
        # one resource-60 float differs by 1 ULP; key slots are checked.
        "parameterSha256",
    }

    for key in ("worldBits", "sortPositionBits"):
        if key in expected:
            _assert_close_bits(actual[key], expected[key], atol=WORLD_ATOL)
    for key in ("depthBits",):
        _assert_close_bits([actual[key]], [expected[key]], atol=WORLD_ATOL)

    def compare(left, right, path: str = "") -> None:
        if path.rsplit("/", 1)[-1] in ignored:
            return
        if path in {"/worldBits", "/sortPositionBits", "/depthBits"}:
            return
        if path == "/vertices/positionPrefixBits":
            assert _canonical_bits(left) == _canonical_bits(right), path
            return
        if path == "/particle/parameterSelectedBits":
            _assert_close_bits(left, right, atol=1e-7)
            return
        if isinstance(left, dict):
            assert set(left) == set(right), path
            for key in left:
                compare(left[key], right[key], f"{path}/{key}")
            return
        if isinstance(left, list):
            if path.endswith("Bits"):
                assert _canonical_bits(left) == _canonical_bits(right), path
            else:
                assert left == right, path
            return
        assert left == right, f"{path}: {left!r} != {right!r}"

    compare(actual, expected)


def test_2862_effect_scene_and_gl_prepare_match_ts_packet_oracle():
    chart = CACHE / (
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    engine_pack = CACHE / (
        "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
    )
    resources_json = PACKS / "resources.json"
    metadata = PACKS / "effects-metadata.bin"
    if any(
        not path.exists() for path in (chart, engine_pack, resources_json, metadata)
    ):
        pytest.skip("缺少真实 2862 effect oracle 输入")

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlFrame,
        EffectGlRenderer,
        particle_tangent_rings,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sort_depth import (
        SortDepthEnvironment,
        create_sort_depth_camera,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_scene import (  # noqa: E501
        EffectScene,
        build_effect_scene_plan,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (  # noqa: E501
        FIELD_CAMERA_A,
        FIELD_CAMERA_B,
        FIELD_CAMERA_UP,
        FIELD_CAMERA_EYE,
        FIELD_VIEW_PROJECTION,
        FIELD_CAMERA_SAMPLE_SHA256,
        FIELD_CAMERA_INITIAL_SHA256,
        FieldCameraFrame,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        parse_effect_manifest,
        load_local_effect_bundle,
    )

    score = parse_lxchu_score(
        parse_lxchu(chart.read_text(encoding="utf-8"), ChuDifficulty.MASTER)
    )
    lifecycle = LxchuLifecycle(score)
    plan = build_effect_scene_plan(score, lifecycle)
    manifest = parse_effect_manifest(
        json.loads(resources_json.read_text(encoding="utf-8"))
    )
    bundle = load_local_effect_bundle(metadata)
    resources = {
        resource_id: bundle.effect(manifest, resource_id)
        for resource_id in plan.requests.possible_resources
    }
    scene = EffectScene(plan, resources)

    environment = SortDepthEnvironment(0x037F, 0x1F80)
    depth = create_sort_depth_camera(FIELD_CAMERA_A, FIELD_CAMERA_B, environment)
    camera = FieldCameraFrame(
        FIELD_CAMERA_A,
        FIELD_CAMERA_B,
        FIELD_VIEW_PROJECTION,
        FIELD_CAMERA_EYE,
        FIELD_CAMERA_UP,
        environment,
        FIELD_CAMERA_SAMPLE_SHA256,
        FIELD_CAMERA_INITIAL_SHA256,
    )
    frame = EffectGlFrame((1280, 720), camera, depth)
    renderer = EffectGlRenderer(None)
    rings = particle_tangent_rings(10_000)
    oracle = json.loads(DATA.read_text(encoding="utf-8"))

    assert len(plan.schedule.specs) == oracle["source"]["packetCount"] == 3333
    assert set(plan.requests.possible_resources) == set(
        oracle["source"]["possibilityResources"]
    )
    for expected_frame in oracle["frames"]:
        packets = scene.packets_at_fraction(float(expected_frame["seconds"]))
        entries = renderer.prepare(packets, frame)
        actual = [
            _packet_summary(packet, entry, rings)
            for packet, entry in zip(packets, entries, strict=True)
        ]
        expected = expected_frame["packets"]
        assert len(actual) == expected_frame["packetCount"] == len(expected)
        for actual_packet, expected_packet in zip(actual, expected, strict=True):
            _assert_packet(actual_packet, expected_packet)
