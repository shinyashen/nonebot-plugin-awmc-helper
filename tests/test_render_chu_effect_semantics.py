"""Effect request 顺序、horizon 和颜色 LUT 的上游显式 golden。"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
PACKS = SCRATCH / "cache_packs"
GOLDEN = ROOT / "tests/data/chu_effect_semantics_golden.json"


def _signature(packets):
    def bits(values):
        return tuple(
            struct.unpack("<I", struct.pack("<f", value))[0] for value in values
        )

    return tuple(
        (
            type(packet).__name__,
            packet.resource_id,
            bits(packet.world_matrix),
            bits(packet.vertices) if hasattr(packet, "vertices") else None,
            bits(packet.parameters) if hasattr(packet, "parameters") else None,
        )
        for packet in packets
    )


def test_chart_steps_match_upstream_javascript_rounding():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_schedule import (  # noqa: E501
        chart_steps,
    )

    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["chartSteps"]
    for end_ms, expected in golden.items():
        assert chart_steps(float(end_ms)) == expected


def test_same_step_phase_controls_admission_and_eviction():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_schedule import (  # noqa: E501
        END_EVICTED,
        EffectRequest,
        effect_sweep,
    )

    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    expected = golden["admissionEviction"]
    requests = [
        EffectRequest(
            step=step,
            phase=0,
            order=index,
            sequence=0,
            group=expected["group"],
            resource_id=resource,
        )
        for index, (step, resource) in enumerate(((0, 14), (6, 15), (12, 16), (18, 17)))
    ]
    for row in golden["sameStepPhaseOrder"]:
        requests.append(
            EffectRequest(
                step=row["step"],
                phase=row["phase"],
                order=row["order"],
                sequence=row["sequence"],
                group=expected["group"],
                resource_id=row["resource"],
            )
        )

    schedule = effect_sweep(requests, steps=100)
    assert [spec.resource_id for spec in schedule.specs] == expected[
        "acceptedResources"
    ]
    assert schedule.specs[0].end_reason == END_EVICTED
    assert schedule.specs[0].end_step == expected["evictedStep"]
    assert len({spec.creation.instance_id for spec in schedule.specs}) == len(
        schedule.specs
    )


def test_phase_changes_which_effect_consumes_random_stream():
    manifest_path = PACKS / "resources.json"
    metadata_path = PACKS / "effects-metadata.bin"
    if any(not path.exists() for path in (manifest_path, metadata_path)):
        pytest.skip("缺少本地 effect AFB 资源")

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        parse_effect_manifest,
        load_local_effect_bundle,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_schedule import (  # noqa: E501
        EffectRequest,
        effect_sweep,
    )

    manifest = parse_effect_manifest(
        json.loads(manifest_path.read_text(encoding="utf-8"))
    )
    bundle = load_local_effect_bundle(metadata_path)
    resources = {
        resource_id: bundle.effect(manifest, resource_id) for resource_id in (14, 18)
    }

    phase_requests = [
        EffectRequest(0, 2, 0, 0, 0, 14),
        EffectRequest(0, 0, 1, 0, 0, 18),
    ]
    legacy_requests = [
        EffectRequest(0, 0, 0, 0, 0, 14),
        EffectRequest(0, 0, 1, 0, 0, 18),
    ]
    phased = effect_sweep(phase_requests, steps=100)
    legacy = effect_sweep(legacy_requests, steps=100)
    assert [spec.resource_id for spec in phased.specs] == [18, 14]
    assert [spec.resource_id for spec in legacy.specs] == [14, 18]

    # A group-7 interval admits only the first request at one step. Phase ordering
    # therefore changes which resource exists to consume its node birth randomness.
    interval_phase = effect_sweep(
        [
            EffectRequest(0, 2, 0, 0, 7, 14),
            EffectRequest(0, 0, 1, 0, 7, 18),
        ],
        steps=100,
    )
    interval_legacy = effect_sweep(
        [
            EffectRequest(0, 0, 0, 0, 7, 14),
            EffectRequest(0, 0, 1, 0, 7, 18),
        ],
        steps=100,
    )
    assert interval_phase.specs[0].resource_id == 18
    assert interval_legacy.specs[0].resource_id == 14

    runtime = EffectRuntime(resources)
    phased_packets = runtime.packets_at(2, interval_phase.specs)
    legacy_packets = runtime.packets_at(2, interval_legacy.specs)
    assert phased_packets
    assert legacy_packets
    assert _signature(phased_packets) != _signature(legacy_packets)
