"""core/forward 合并转发发送兜底：协议端黑洞/报错时必须返回 False 交给调用方降级。"""

import asyncio

import pytest


@pytest.mark.asyncio
async def test_forward_send_timeout_assumed_sent(monkeypatch):
    """协议端长时间不回包：宽限期后按已发送处理，避免晚到卡片造成重复。"""
    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")

    started = asyncio.Event()

    async def black_hole(api, **kwargs):
        if api == "send_group_forward_msg":
            started.set()
            await asyncio.sleep(5)
        return {"messages": []}

    monkeypatch.setattr(bot, "call_api", black_hole)
    monkeypatch.setattr(forward_mod, "FORWARD_SEND_TIMEOUT", 0.05)
    monkeypatch.setattr(forward_mod, "FORWARD_SETTLE_TIMEOUT", 0.05)
    monkeypatch.setattr(forward_mod, "FORWARD_VERIFY_INTERVAL", 0.01)
    loop = asyncio.get_running_loop()
    begin = loop.time()
    assert await forward_mod.try_send_forward(bot, ["hi"], group_id=123) is True
    assert started.is_set()
    assert loop.time() - begin < 2


@pytest.mark.asyncio
async def test_forward_send_error_returns_false(monkeypatch):
    """ActionFailed 且历史确认未落地：返回 False 交由调用方降级。"""
    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot.adapters.onebot.v11.exception import ActionFailed

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")

    async def rejected(api, **kwargs):
        # ActionFailed 只收 **kwargs；误传位置字典会先抛 TypeError，
        # 被降级的 except Exception 吞掉，测试将因错误原因而假绿
        if api == "send_group_forward_msg":
            raise ActionFailed(status="failed", retcode=1404)
        return {"messages": []}

    monkeypatch.setattr(bot, "call_api", rejected)
    assert await forward_mod.try_send_forward(bot, ["hi"], group_id=123) is False


@pytest.mark.asyncio
async def test_forward_action_failed_but_landed_no_fallback(monkeypatch):
    """协议端回失败但历史确认卡片已落地：不返回 False，避免重复降级。"""
    import time

    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot.adapters.onebot.v11.exception import ActionFailed

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")
    calls: list[str] = []

    async def failed_but_landed(api, **kwargs):
        calls.append(api)
        if api == "send_group_forward_msg":
            raise ActionFailed(status="failed", retcode=1404)
        return {
            "messages": [
                {
                    "time": time.time(),
                    "sender": {"user_id": bot.self_id},
                    "message": [{"type": "forward"}],
                },
            ]
        }

    monkeypatch.setattr(bot, "call_api", failed_but_landed)
    assert await forward_mod.try_send_forward(bot, ["hi"], group_id=123) is True
    assert calls == ["send_group_forward_msg", "get_group_msg_history"]


@pytest.mark.asyncio
async def test_forward_action_failed_unverifiable_assumed_sent(monkeypatch):
    """ActionFailed 但历史接口不可用：不能证明未落地，按成功处理避免重复。"""
    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot.adapters.onebot.v11.exception import ActionFailed

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")

    async def unknown_history(api, **kwargs):
        if api == "send_group_forward_msg":
            raise ActionFailed(status="failed", retcode=1404)
        raise RuntimeError("history api 暂不可用")

    monkeypatch.setattr(bot, "call_api", unknown_history)
    assert await forward_mod.try_send_forward(bot, ["hi"], group_id=123) is True


@pytest.mark.asyncio
async def test_forward_transport_error_assumed_sent(monkeypatch):
    """发送响应丢失等传输异常可能已落地：按成功处理，避免合并转发后再降级重发。"""
    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot.adapters.onebot.v11.exception import NetworkError

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")
    calls: list[str] = []

    async def lost_response(api, **kwargs):
        calls.append(api)
        raise NetworkError("WebSocket call api send_group_forward_msg timeout")

    monkeypatch.setattr(bot, "call_api", lost_response)
    assert await forward_mod.try_send_forward(bot, ["hi"], group_id=123) is True
    assert calls == ["send_group_forward_msg"]


@pytest.mark.asyncio
async def test_forward_video_node_uri(monkeypatch, tmp_path):
    """视频节点：本地绝对路径转 file:/// URI（谱面预览合并转发用）。"""
    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot_plugin_alconna.uniseg import UniMessage

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")
    video = tmp_path / "preview.mp4"
    video.write_bytes(b"\x00" * 16)
    seen = {}

    async def fake_call(api, **kwargs):
        seen["api"] = api
        seen["nodes"] = kwargs["messages"]
        return {"message_id": 1}

    monkeypatch.setattr(bot, "call_api", fake_call)
    assert await forward_mod.try_send_forward(
        bot, [UniMessage.video(path=str(video)), "信息"], group_id=123
    )
    nodes = seen["nodes"]
    assert [node["data"]["content"][0]["type"] for node in nodes] == ["video", "text"]
    video_seg = nodes[0]["data"]["content"][0]
    assert video_seg["data"]["file"] == video.as_uri()


@pytest.mark.asyncio
async def test_forward_timeout_but_landed_not_duplicated(monkeypatch):
    """超时但历史里已有转发卡片（LLBot ack 慢）→ 返回 True，不降级重复发送。"""
    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")
    calls: list[str] = []

    async def slow_ack(api, **kwargs):
        calls.append(api)
        if api == "send_group_forward_msg":
            await asyncio.sleep(5)
        return {
            "messages": [
                {
                    "time": __import__("time").time(),
                    "sender": {"user_id": bot.self_id},
                    "message": [{"type": "forward"}],
                }
            ]
        }

    monkeypatch.setattr(bot, "call_api", slow_ack)
    monkeypatch.setattr(forward_mod, "FORWARD_SEND_TIMEOUT", 0.05)
    monkeypatch.setattr(forward_mod, "FORWARD_SETTLE_TIMEOUT", 0.5)
    monkeypatch.setattr(forward_mod, "FORWARD_VERIFY_INTERVAL", 0.01)
    assert await forward_mod.try_send_forward(bot, ["hi"], group_id=123) is True
    assert calls == ["send_group_forward_msg", "get_group_msg_history"]


@pytest.mark.asyncio
async def test_forward_timeout_polls_until_card_lands(monkeypatch):
    """首次历史查询尚未看到卡片时继续轮询，稍后落地仍按成功处理。"""
    import time

    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")
    history_calls = 0

    async def delayed_landing(api, **kwargs):
        nonlocal history_calls
        if api == "send_group_forward_msg":
            await asyncio.sleep(5)
        history_calls += 1
        if history_calls == 1:
            return {"messages": []}
        return {
            "messages": [
                {
                    "time": time.time(),
                    "sender": {"user_id": bot.self_id},
                    "message": [{"type": "forward"}],
                },
            ]
        }

    monkeypatch.setattr(bot, "call_api", delayed_landing)
    monkeypatch.setattr(forward_mod, "FORWARD_SEND_TIMEOUT", 0.05)
    monkeypatch.setattr(forward_mod, "FORWARD_SETTLE_TIMEOUT", 0.5)
    monkeypatch.setattr(forward_mod, "FORWARD_VERIFY_INTERVAL", 0.01)
    assert await forward_mod.try_send_forward(bot, ["hi"], group_id=123) is True
    assert history_calls == 2


@pytest.mark.asyncio
async def test_forward_history_ignores_other_sender(monkeypatch):
    """历史中的他人转发卡片不能误判为本次 Bot 发送已落地。"""
    import time

    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")

    async def other_sender(api, **kwargs):
        return {
            "messages": [
                {
                    "time": time.time(),
                    "sender": {"user_id": 987654321},
                    "message": [{"type": "forward"}],
                }
            ]
        }

    monkeypatch.setattr(bot, "call_api", other_sender)
    assert (
        await forward_mod._find_forward_landed(
            bot,
            group_id=123,
            user_id=None,
            since=time.time(),
        )
        is False
    )


@pytest.mark.asyncio
async def test_forward_caller_cancel_cleans_send_task(monkeypatch):
    """调用方被取消时，内部独立 call_api 任务也要取消并收尾。"""
    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")
    started = asyncio.Event()
    cleaned = asyncio.Event()

    async def blocked(api, **kwargs):
        if api == "send_group_forward_msg":
            started.set()
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                cleaned.set()
                raise
        return {"messages": []}

    monkeypatch.setattr(bot, "call_api", blocked)
    caller = asyncio.create_task(
        forward_mod.try_send_forward(bot, ["hi"], group_id=123)
    )
    await asyncio.wait_for(started.wait(), timeout=1)
    caller.cancel()
    with pytest.raises(asyncio.CancelledError):
        await caller
    await asyncio.wait_for(cleaned.wait(), timeout=1)


@pytest.mark.asyncio
async def test_forward_delayed_action_failed_still_falls_back(monkeypatch):
    """超时后协议端明确返回 ActionFailed 且历史为空，仍允许普通消息降级。"""
    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot.adapters.onebot.v11.exception import ActionFailed

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")

    async def delayed_failure(api, **kwargs):
        if api == "send_group_forward_msg":
            await asyncio.sleep(0.08)
            raise ActionFailed(status="failed", retcode=1404)
        return {"messages": []}

    monkeypatch.setattr(bot, "call_api", delayed_failure)
    monkeypatch.setattr(forward_mod, "FORWARD_SEND_TIMEOUT", 0.02)
    monkeypatch.setattr(forward_mod, "FORWARD_SETTLE_TIMEOUT", 0.5)
    monkeypatch.setattr(forward_mod, "FORWARD_VERIFY_INTERVAL", 0.01)
    assert await forward_mod.try_send_forward(bot, ["hi"], group_id=123) is False


@pytest.mark.asyncio
async def test_forward_timeout_unverifiable_assumed_sent(monkeypatch):
    """超时且历史接口不可用（None）→ 按已发送处理，避免重复。"""
    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core import forward as forward_mod

    adapter = nonebot.get_adapter(OnebotV11Adapter)
    bot = Bot(adapter=adapter, self_id="1234567890")

    async def slow_ack(api, **kwargs):
        if api == "send_group_forward_msg":
            await asyncio.sleep(5)
        raise RuntimeError("history api 不支持")

    monkeypatch.setattr(bot, "call_api", slow_ack)
    monkeypatch.setattr(forward_mod, "FORWARD_SEND_TIMEOUT", 0.05)
    monkeypatch.setattr(forward_mod, "FORWARD_SETTLE_TIMEOUT", 0.05)
    monkeypatch.setattr(forward_mod, "FORWARD_VERIFY_INTERVAL", 0.01)
    assert await forward_mod.try_send_forward(bot, ["hi"], group_id=123) is True
