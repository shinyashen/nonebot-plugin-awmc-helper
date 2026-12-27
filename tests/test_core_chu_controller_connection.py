"""落雪控制器连接、灯光关闭与 HID/USB 路由合同测试。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest


class _HidDevice:
    def __init__(
        self,
        *,
        vendor_id: int,
        product_id: int,
        collections,
    ) -> None:
        self.vendor_id = vendor_id
        self.product_id = product_id
        self.collections = collections
        self.opened = False
        self.open_calls = 0
        self.close_calls = 0
        self.sent_reports: list[tuple[int, bytes]] = []

    async def open(self) -> None:
        self.open_calls += 1
        self.opened = True

    async def close(self) -> None:
        self.close_calls += 1
        self.opened = False

    async def send_report(self, report_id: int, data: bytes) -> None:
        self.sent_reports.append((report_id, bytes(data)))


class _HidBackend:
    def __init__(self, devices) -> None:
        self.devices = list(devices)
        self.filters = None
        self.inputs: dict[int, list] = {}
        self.disconnects: list = []

    async def request_device(self, filters):
        self.filters = filters
        return self.devices

    def subscribe_input(self, device, _signal, callback, _on_error):
        self.inputs.setdefault(id(device), []).append(callback)

        def remove() -> None:
            callbacks = self.inputs.get(id(device), [])
            if callback in callbacks:
                callbacks.remove(callback)

        return remove

    def subscribe_disconnect(self, _signal, callback):
        self.disconnects.append(callback)

        def remove() -> None:
            if callback in self.disconnects:
                self.disconnects.remove(callback)

        return remove

    def emit(self, device, report_id: int, data: bytes, at: float) -> None:
        for callback in tuple(self.inputs.get(id(device), ())):
            callback(report_id, data, at)


@pytest.mark.parametrize(
    ("devices", "message"),
    [
        (
            [
                _HidDevice(
                    vendor_id=0x1973,
                    product_id=0x2001,
                    collections=[{"input_reports": [{"report_id": 7}]}],
                )
            ],
            "未找到大四手台",
        ),
        (
            [
                _HidDevice(
                    vendor_id=0x1973,
                    product_id=0x2001,
                    collections=[{"children": [{"input_reports": [{"report_id": 0}]}]}],
                ),
                _HidDevice(
                    vendor_id=0x1973,
                    product_id=0x2001,
                    collections=[{"children": [{"input_reports": [{"report_id": 0}]}]}],
                ),
            ],
            "多个大四手台",
        ),
    ],
)
async def test_hid_request_rejects_missing_or_ambiguous_yubideck_before_open(
    devices,
    message,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.controller_connection import (  # noqa: E501
        request_hid_controller,
    )

    controller = AbortController()
    backend = _HidBackend(devices)
    with pytest.raises(RuntimeError, match=message):
        await request_hid_controller(controller.signal, backend)
    assert all(device.open_calls == 0 for device in devices)


async def test_hid_read_controller_opens_yubideck_and_closes_types_without_output():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.controller_connection import (  # noqa: E501
        ControllerConnection,
        read_controller,
    )

    device = _HidDevice(
        vendor_id=0x1973,
        product_id=0x2001,
        collections=[{"children": [{"input_reports": [{"report_id": 0}]}]}],
    )
    backend = _HidBackend([device])
    controller = AbortController()
    inputs = []
    connections: list[ControllerConnection | None] = []

    task = asyncio.create_task(
        read_controller(
            "hid",
            controller.signal,
            lambda sample, timestamp: inputs.append((sample, timestamp)),
            connections.append,
            hid_backend=backend,
        )
    )
    for _ in range(20):
        if connections:
            break
        await asyncio.sleep(0)
    assert connections[0] is not None
    assert connections[0].name == "大四 (YubiDeck)"
    assert connections[0].write_lights is None

    backend.emit(device, 7, bytes(8), 0.5)
    down = bytearray(45)
    down[2] = 40
    down[0] = 2
    backend.emit(device, 0, down, 1.0)
    backend.emit(device, 0, bytes(45), 2.0)
    for _ in range(10):
        if len(inputs) == 2:
            break
        await asyncio.sleep(0)
    assert [(sample.touch, sample.beams) for sample, _ in inputs] == [
        (1, 1),
        (0, 0),
    ]
    controller.abort()
    await task
    assert connections[1] is None
    assert device.close_calls == 1
    assert device.sent_reports == []


class _UsbDevice:
    def __init__(self) -> None:
        self.vendor_id = 0x1CCF
        self.product_id = 0x2333
        self.configuration = SimpleNamespace(configuration_value=1)
        self.opened = False
        self.select_calls = 0
        self.claim_calls = 0
        self.close_calls = 0
        self.transfer_out_calls: list[tuple[int, bytes]] = []
        report = bytearray(36)
        report[:3] = b"\x44\x42\x54"
        self.report = bytes(report)
        self.transfer_in_calls = 0

    async def open(self) -> None:
        self.opened = True

    async def close(self) -> None:
        self.close_calls += 1
        self.opened = False

    async def select_configuration(self, value: int) -> None:
        self.select_calls += 1

    async def claim_interface(self, interface: int) -> None:
        self.claim_calls += 1

    async def transfer_in(self, _endpoint: int, _length: int):
        self.transfer_in_calls += 1
        if self.transfer_in_calls == 1:
            return SimpleNamespace(status="ok", data=self.report)
        await asyncio.Future()

    async def transfer_out(self, endpoint: int, data: bytes):
        self.transfer_out_calls.append((endpoint, bytes(data)))
        return SimpleNamespace(status="ok", bytes_written=len(data))


class _UsbBackend:
    def __init__(self, device) -> None:
        self.device = device
        self.filters = None

    async def request_device(self, filters):
        self.filters = filters
        return self.device


async def test_usb_read_controller_sends_tasoller_off_frame_and_closes():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.controller_connection import (  # noqa: E501
        ControllerConnection,
        read_controller,
    )

    device = _UsbDevice()
    backend = _UsbBackend(device)
    controller = AbortController()
    connections: list[ControllerConnection | None] = []
    inputs = []

    def on_input(sample, timestamp) -> None:
        inputs.append((sample, timestamp))
        controller.abort()

    await read_controller(
        "usb",
        controller.signal,
        on_input,
        connections.append,
        usb_backend=backend,
    )
    assert len(inputs) == 1
    assert connections[0] is not None
    assert connections[0].name == "TASOLLER"
    assert callable(connections[0].write_lights)
    assert connections[1] is None
    assert device.close_calls == 1
    assert device.transfer_out_calls == [(3, bytes([0x42, 0x4C]) + bytes(238))]
    assert device.transfer_in_calls == 1
