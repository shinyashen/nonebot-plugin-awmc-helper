"""落雪公开 abort scope 合同测试。"""

from __future__ import annotations

import pytest


def test_abort_controller_reason_and_scope_disposal():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortError,
        AbortController,
        throw_if_aborted,
        create_abort_scope,
    )

    controller = AbortController()
    throw_if_aborted(controller.signal)
    controller.abort()
    with pytest.raises(AbortError) as default:
        throw_if_aborted(controller.signal)
    assert default.value.name == "AbortError"

    custom = AbortController()
    reason = RuntimeError("deadline")
    custom.abort(reason)
    with pytest.raises(RuntimeError) as explicit:
        throw_if_aborted(custom.signal)
    assert explicit.value is reason

    first = AbortController()
    second = AbortController()
    scope = create_abort_scope([first.signal, second.signal])
    first.abort(RuntimeError("first"))
    assert scope.signal.aborted
    with pytest.raises(RuntimeError, match="first"):
        throw_if_aborted(scope.signal)

    third = AbortController()
    disposable = create_abort_scope([third.signal])
    disposable.dispose()
    third.abort()
    assert disposable.signal.aborted is False

    already = AbortController()
    already.abort(RuntimeError("already"))
    immediate = create_abort_scope([already.signal])
    assert immediate.signal.aborted
