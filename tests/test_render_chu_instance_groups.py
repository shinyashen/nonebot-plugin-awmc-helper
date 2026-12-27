"""落雪 ``notes/instanceGroups.ts`` 的实例距离排序合同。"""

from __future__ import annotations

import numpy as np
import pytest


def test_member_distance_transforms_bounds_and_orders_nearest_first():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.instance_groups import (  # noqa: E501
        PROBE_STEP,
        InstanceGroup,
        member_distance,
    )

    identity = np.array(np.eye(3, 4).reshape(-1), dtype="f4")
    group = InstanceGroup((1.0, 2.0, 3.0, 2.0), 4)
    distance = member_distance(identity, group, (0.0, 0.0, 0.0))
    scale = np.float32(np.sqrt(np.float32(3.0 * PROBE_STEP * PROBE_STEP)))
    expected = np.float32(
        np.sqrt(np.float32(1 * 1 + 2 * 2 + 3 * 3)) - np.float32(scale * 2)
    )
    assert distance == pytest.approx(float(expected), abs=1e-6)

    translated = identity.copy()
    translated[[3, 7, 11]] = (10, 0, 0)
    assert member_distance(translated, group, (0, 0, 0)) > distance
    near = member_distance(translated, group, (11, 2, 3))
    far = member_distance(translated, group, (0, 0, 0))
    assert near < far


def test_member_distance_rejects_wrong_matrix_shapes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.instance_groups import (  # noqa: E501
        InstanceGroup,
        member_distance,
    )

    with pytest.raises(ValueError, match="placement"):
        member_distance((1,), InstanceGroup((0, 0, 0, 1), 1), (0, 0, 0))
    with pytest.raises(ValueError, match="camera"):
        member_distance(
            np.eye(3, 4).reshape(-1),
            InstanceGroup((0, 0, 0, 1), 1),
            (0, 0),
        )
