"""core/utils 通用异常兜底测试。"""

import pytest
from nonebot.exception import NetworkError


@pytest.mark.asyncio
async def test_handle_errors_network_error_skips_false_failure_reply():
    """OneBot send_msg 超时不回写“生成失败”，避免图已送达后文案误报。"""
    from nonebot_plugin_awmc_helper.core.utils import handle_errors

    @handle_errors("生成表格失败")
    async def send_failed() -> None:
        raise NetworkError("WebSocket call api send_msg timeout")

    assert await send_failed() is None
