"""落雪 ``notes/modelFlags.test.ts`` 的迁移。"""

from __future__ import annotations

from types import SimpleNamespace


def _record(**overrides):
    return SimpleNamespace(
        primary_type=overrides.get("type", 0),
        marker=overrides.get("marker", 0),
        beat=overrides.get("beat", 0.0),
        group=overrides.get("group", 0.0),
        lane=overrides.get("lane", 0),
        width_index=overrides.get("width", 0),
        secondary_type=overrides.get("secondary", -1),
    )


def test_model_flags_plain_and_marked_families():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_model_flags import (  # noqa: E501
        model_flags,
    )

    plain = model_flags((_record(type=0, marker=1),))
    assert (plain.variant[0], plain.alternate[0]) == (0, 0)
    marked = model_flags(
        (
            _record(type=4),
            _record(type=1, marker=1),
            _record(type=2, marker=0),
            _record(type=6, marker=1),
        )
    )
    assert marked.variant == (1, 1, 0, 0)


def test_model_flags_alternate_and_attached_air():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_model_flags import (  # noqa: E501
        model_flags,
        attached_air,
    )

    first = _record(type=4, beat=1, lane=2, width=3)
    same = _record(type=4, beat=1, lane=2, width=3)
    other = _record(type=4, beat=1, lane=5, width=3)
    assert model_flags((first, same, other)).alternate == (0, 1, 0)

    head = _record(type=1, marker=1, beat=2, lane=0, width=1)
    tap = _record(type=4, beat=2, lane=0, width=1)
    assert model_flags((head, tap)).alternate == (0, 1)
    assert attached_air(_record(secondary=3))
    assert attached_air(_record(secondary=5))
    assert attached_air(_record(secondary=8))
    assert not attached_air(_record(secondary=4))
