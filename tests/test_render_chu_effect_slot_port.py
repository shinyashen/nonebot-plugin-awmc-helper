"""落雪页面异步 Effect host 槽状态机测试。"""

from __future__ import annotations

import asyncio

import pytest


class _Host:
    def __init__(self) -> None:
        self.inputs: list[object] = []
        self.disposed = 0
        self.entries = ({"pass": 16, "key": 0x8000, "depth": 0.5},)

    def draws(self, input):
        self.inputs.append(input)
        return self.entries

    def dispose(self) -> None:
        self.disposed += 1


def _deferred():
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    return future


async def _settled() -> None:
    await asyncio.sleep(0)
    await asyncio.sleep(0)


async def test_effect_slot_reports_loading_until_host_arrives():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_slot import (  # noqa: E501
        create_effect_slot,
    )

    slot = create_effect_slot(_deferred())
    assert slot.frame({"seconds": 1}) == ()


async def test_effect_slot_draws_once_host_arrives_and_requests_frame():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_slot import (  # noqa: E501
        create_effect_slot,
    )

    pending = _deferred()
    changed: list[None] = []
    slot = create_effect_slot(pending, lambda: changed.append(None))
    host = _Host()
    pending.set_result(host)
    await _settled()
    assert changed == [None]
    value = {"seconds": 1}
    assert slot.frame(value) == host.entries
    assert host.inputs == [value]


async def test_effect_slot_reports_load_failure_on_frame():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_slot import (  # noqa: E501
        create_effect_slot,
    )

    pending = _deferred()
    changed: list[None] = []
    slot = create_effect_slot(pending, lambda: changed.append(None))
    failure = RuntimeError("Effect texture 23:0 HTTP 404")
    pending.set_exception(failure)
    await _settled()
    assert changed == [None]
    with pytest.raises(RuntimeError) as raised:
        slot.frame({"seconds": 1})
    assert raised.value is failure
    with pytest.raises(RuntimeError) as again:
        slot.frame({"seconds": 2})
    assert again.value is failure


async def test_effect_slot_releases_late_host_after_dispose_without_change():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_slot import (  # noqa: E501
        create_effect_slot,
    )

    pending = _deferred()
    changed: list[None] = []
    slot = create_effect_slot(pending, lambda: changed.append(None))
    slot.dispose()
    host = _Host()
    pending.set_result(host)
    await _settled()
    assert host.disposed == 1
    assert changed == []


async def test_effect_slot_disposes_loaded_host():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_slot import (  # noqa: E501
        create_effect_slot,
    )

    pending = _deferred()
    changed: list[None] = []
    slot = create_effect_slot(pending, lambda: changed.append(None))
    host = _Host()
    pending.set_result(host)
    await _settled()
    assert changed == [None]
    slot.dispose()
    assert host.disposed == 1
    slot.dispose()
    assert host.disposed == 1
