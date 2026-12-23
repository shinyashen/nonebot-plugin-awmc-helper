"""Effect request 顺序、horizon 和颜色 LUT 的上游显式 golden。"""

from __future__ import annotations

import json
import struct
from pathlib import Path

ROOT = Path(__file__).parents[1]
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
