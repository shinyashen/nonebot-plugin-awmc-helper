"""落雪页面控制器连接、灯光与 AIR 防抖语义。

浏览器 WebHID/WebUSB 由后端协议注入；Python 侧保留设备筛选、打开/关闭顺序、
输入报告路由、灯光刷新和取消传播，不依赖具体平台的设备对象。
"""

from __future__ import annotations

import time
import asyncio
from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Callable, Awaitable

from .abort import AbortSignal, AbortController, throw_if_aborted
from .input_adapters import (
    YUBIDECK_NAME,
    AIR_BEAM_COUNT,
    TASOLLER_FILTER,
    YUBIDECK_FILTER,
    CHU_PICO_FILTERS,
    TASOLLER_PLUS_FILTER,
    SurfaceSample,
    TasollerDecoder,
    TasollerPlusDecoder,
    decode_chu_pico,
    decode_yubideck,
    send_chu_pico_lights,
    encode_tasoller_lights,
    find_chu_pico_interfaces,
    has_unnumbered_hid_input,
    encode_tasoller_plus_lights,
)

LIGHTS_REFRESH_SECONDS = 1 / 30
LIGHTS_CLOSE_TIMEOUT_SECONDS = 0.25
AIR_GAP_MS = 20
AIR_CHATTER_MS = 100


class ControllerInput(Protocol):
    def __call__(self, sample: SurfaceSample, received_at: float) -> None: ...


@dataclass(frozen=True, slots=True)
class ControllerConnection:
    name: str
    write_lights: Callable[[bytes | bytearray | None], None] | None


@dataclass(slots=True)
class ControllerDevice:
    name: str
    _listen: Callable[
        [AbortSignal, ControllerInput, Callable[[BaseException], None]],
        None,
    ]
    _send_lights: Callable[[bytes | bytearray], Awaitable[None]] | None
    _close: Callable[[], Awaitable[None]]

    def listen(
        self,
        signal: AbortSignal,
        on_input: ControllerInput,
        on_error: Callable[[BaseException], None],
    ) -> None:
        self._listen(signal, on_input, on_error)

    async def send_lights(self, rgb: bytes | bytearray) -> None:
        if self._send_lights is None:
            raise RuntimeError(f"{self.name} has no lights")
        await self._send_lights(rgb)

    async def close(self) -> None:
        await self._close()


def _attr(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


async def request_hid_controller(
    signal: AbortSignal,
    backend: Any,
) -> ControllerDevice | None:
    """按 WebHID 规则选择并打开 YubiDeck 或 Chu Pico。"""
    devices = await backend.request_device([*CHU_PICO_FILTERS, YUBIDECK_FILTER])
    if signal.aborted or not devices:
        return None
    yubideck_devices = [
        device
        for device in devices
        if _attr(device, "vendor_id", "vendorId", default=None)
        == YUBIDECK_FILTER["vendor_id"]
        and _attr(device, "product_id", "productId", default=None)
        == YUBIDECK_FILTER["product_id"]
    ]
    yubideck_inputs = [
        device
        for device in yubideck_devices
        if any(
            has_unnumbered_hid_input(collection)
            for collection in (_attr(device, "collections", default=()) or ())
        )
    ]
    if yubideck_devices and not yubideck_inputs:
        raise RuntimeError("未找到大四手台的 WebHID 输入接口")
    if len(yubideck_inputs) > 1:
        raise RuntimeError("检测到多个大四手台输入接口，无法确定要连接的接口")
    yubideck = yubideck_inputs[0] if yubideck_inputs else None
    if yubideck is not None:
        input_device, lights_device = yubideck, None
        name = YUBIDECK_NAME
    else:
        input_device, lights_device = find_chu_pico_interfaces(devices)
        name = "Chu Pico"

    async def close() -> None:
        try:
            if (
                lights_device is not None
                and lights_device is not input_device
                and bool(_attr(lights_device, "opened", default=False))
            ):
                await lights_device.close()
        finally:
            if bool(_attr(input_device, "opened", default=False)):
                await input_device.close()

    try:
        await input_device.open()
        throw_if_aborted(signal)
        if lights_device is not None and lights_device is not input_device:
            await lights_device.open()
    except BaseException:
        await close()
        raise

    def listen(
        active_signal: AbortSignal,
        on_input: ControllerInput,
        on_error: Callable[[BaseException], None],
    ) -> None:
        def receive(report_id: int, data: Any, timestamp: float) -> None:
            if yubideck is not None and report_id != 0:
                return
            try:
                sample = (
                    decode_yubideck(report_id, data)
                    if yubideck is not None
                    else decode_chu_pico(report_id, data)
                )
                if sample is not None:
                    on_input(sample, timestamp)
            except BaseException as error:
                on_error(error)

        backend.subscribe_input(input_device, active_signal, receive, on_error)

        def disconnected(device: Any) -> None:
            if device is input_device or device is lights_device:
                on_error(RuntimeError(f"{name} 已断开连接"))

        backend.subscribe_disconnect(active_signal, disconnected)

    return ControllerDevice(
        name=name,
        _listen=listen,
        _send_lights=(
            (lambda rgb: send_chu_pico_lights(lights_device, rgb))
            if lights_device is not None
            else None
        ),
        _close=close,
    )


@dataclass(frozen=True, slots=True)
class _UsbAdapter:
    name: str
    filter: dict[str, int]
    configuration: int
    interface_number: int
    input_endpoint: int
    transfer_length: int
    create_decoder: Callable[[], Callable[[Any], SurfaceSample]]
    lights_endpoint: int | None
    lights_encode: Callable[[bytes | bytearray | None], bytes] | None


_USB_ADAPTERS = (
    _UsbAdapter(
        "TASOLLER",
        TASOLLER_FILTER,
        1,
        0,
        4,
        64,
        TasollerDecoder,
        3,
        encode_tasoller_lights,
    ),
    _UsbAdapter(
        "TASOLLER Plus",
        TASOLLER_PLUS_FILTER,
        1,
        0,
        4,
        36,
        TasollerPlusDecoder,
        3,
        encode_tasoller_plus_lights,
    ),
)


async def request_usb_controller(
    signal: AbortSignal,
    backend: Any,
) -> ControllerDevice | None:
    """按 USB 适配器完成设备选择、配置、接口 claim 与输入轮询。"""
    try:
        device = await backend.request_device(
            [adapter.filter for adapter in _USB_ADAPTERS]
        )
    except BaseException as error:
        if getattr(error, "name", None) == "NotFoundError":
            return None
        raise
    if signal.aborted:
        return None
    vendor = _attr(device, "vendor_id", "vendorId", default=None)
    product = _attr(device, "product_id", "productId", default=None)
    adapter = next(
        (
            item
            for item in _USB_ADAPTERS
            if item.filter["vendor_id"] == vendor
            and item.filter["product_id"] == product
        ),
        None,
    )
    if adapter is None:
        raise RuntimeError("暂不支持此控制器")
    await device.open()
    try:
        throw_if_aborted(signal)
        configuration = _attr(device, "configuration", default=None)
        configuration_value = _attr(
            configuration,
            "configuration_value",
            "configurationValue",
            default=None,
        )
        if configuration_value != adapter.configuration:
            await device.select_configuration(adapter.configuration)
        throw_if_aborted(signal)
        await device.claim_interface(adapter.interface_number)
    except BaseException:
        await device.close()
        raise

    decoder = adapter.create_decoder()
    light_report = (
        adapter.lights_encode(None) if adapter.lights_encode is not None else None
    )

    def listen(
        active_signal: AbortSignal,
        on_input: ControllerInput,
        on_error: Callable[[BaseException], None],
    ) -> None:
        async def read() -> None:
            while not active_signal.aborted:
                result = await device.transfer_in(
                    adapter.input_endpoint,
                    adapter.transfer_length,
                )
                received_at = time.monotonic() * 1000
                if active_signal.aborted:
                    return
                status = _attr(result, "status", default=None)
                data = _attr(result, "data", default=None)
                if status != "ok" or data is None:
                    raise RuntimeError(f"读取 {adapter.name} 输入失败")
                on_input(decoder(data), received_at)

        task = asyncio.create_task(read())

        def finished(done: asyncio.Task[None]) -> None:
            if done.cancelled():
                return
            error = done.exception()
            if error is not None and not active_signal.aborted:
                on_error(error)

        task.add_done_callback(finished)

    async def send_lights(rgb: bytes | bytearray) -> None:
        assert adapter.lights_encode is not None
        assert adapter.lights_endpoint is not None
        # 每次发送使用独立 report，避免并发写共享缓冲区。
        report = bytearray(adapter.lights_encode(None))
        report[:] = adapter.lights_encode(rgb)
        result = await device.transfer_out(adapter.lights_endpoint, report)
        status = _attr(result, "status", default=None)
        written = _attr(
            result,
            "bytes_written",
            "bytesWritten",
            default=None,
        )
        if status != "ok" or written != len(report):
            raise RuntimeError(f"写入 {adapter.name} 灯光失败")

    return ControllerDevice(
        name=adapter.name,
        _listen=listen,
        _send_lights=send_lights if light_report is not None else None,
        _close=device.close,
    )


@dataclass(slots=True)
class _AirChannel:
    active: bool = False
    last_edge: float = float("-inf")
    started: float = 0.0
    chattering: bool = False


def create_air_debounce(
    signal: AbortSignal,
    on_input: ControllerInput,
    *,
    now: Callable[[], float] | None = None,
) -> ControllerInput:
    """桥接小于 20ms 的 AIR 抖动，地面变化和正常边沿立即透传。"""
    channels = [_AirChannel() for _ in range(AIR_BEAM_COUNT)]
    latest: SurfaceSample | None = None
    previous: SurfaceSample | None = None
    timer: asyncio.TimerHandle | None = None
    clock = now or (lambda: time.monotonic() * 1000)

    def clear_timer() -> None:
        nonlocal timer
        if timer is not None:
            timer.cancel()
            timer = None

    signal.add_callback(clear_timer)

    def receive(sample: SurfaceSample, received_at: float) -> None:
        nonlocal latest, previous, timer
        latest = sample
        filtered = sample.beams
        release_at = float("inf")
        for index, channel in enumerate(channels):
            bit = 1 << index
            active = (sample.beams & bit) != 0
            elapsed = received_at - channel.last_edge
            if active != channel.active:
                if elapsed >= AIR_GAP_MS and not (
                    channel.chattering and channel.active
                ):
                    channel.started = received_at
                    channel.chattering = False
                elif received_at - channel.started >= AIR_CHATTER_MS:
                    channel.chattering = True
                channel.last_edge = received_at
                channel.active = active
            if (
                not active
                and channel.chattering
                and received_at - channel.last_edge < AIR_GAP_MS
            ):
                filtered |= bit
                release_at = min(release_at, channel.last_edge + AIR_GAP_MS)
        if release_at != float("inf") and timer is None:
            delay = max(0.0, release_at - clock())
            loop = asyncio.get_running_loop()

            def release() -> None:
                nonlocal timer
                timer = None
                if latest is not None:
                    receive(latest, clock())

            timer = loop.call_later(delay / 1000, release)
        if (
            previous is not None
            and previous.touch == sample.touch
            and previous.beams == filtered
            and previous.blocked_beams == sample.blocked_beams
        ):
            return
        previous = sample
        if filtered != sample.beams:
            previous = SurfaceSample(
                touch=sample.touch,
                beams=filtered,
                blocked_beams=sample.blocked_beams,
            )
        on_input(previous, received_at)

    return receive


class _LightOutput:
    """按 30Hz 合并 RGB 输出，并在 close 时确保发送一帧全灭。"""

    def __init__(
        self,
        send: Callable[[bytes], Awaitable[None]],
        on_error: Callable[[BaseException], None],
    ) -> None:
        self._send = send
        self._on_error = on_error
        self._latest = bytearray(31 * 3)
        self._in_flight = bytearray(31 * 3)
        self._active: bool | None = None
        self._pending = False
        self._failed = False
        self._refresh: asyncio.Task[None] | None = None
        self._writing: asyncio.Task[None] | None = None

    async def _drain(self) -> None:
        try:
            while self._pending:
                self._pending = False
                self._in_flight[:] = self._latest
                await self._send(bytes(self._in_flight))
        except asyncio.CancelledError:
            raise
        except BaseException as error:
            self._failed = True
            self._on_error(error)
        finally:
            self._writing = None

    async def _refresh_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(LIGHTS_REFRESH_SECONDS)
                if self._writing is None:
                    self.enqueue()
        except asyncio.CancelledError:
            return

    def enqueue(self) -> asyncio.Task[None]:
        self._pending = True
        if self._writing is None:
            self._writing = asyncio.create_task(self._drain())
        return self._writing

    def write(self, rgb: bytes | bytearray | None) -> asyncio.Task[None] | None:
        if rgb is not None:
            colors = bytes(rgb)
            if len(colors) != len(self._latest):
                raise ValueError("Controller lights require 31 RGB entries")
            self._latest[:] = colors
        else:
            if self._active is False:
                return self._writing
            self._latest[:] = b"\x00" * len(self._latest)
        active = rgb is not None
        if active != self._active:
            self._active = active
            if active:
                self._refresh = asyncio.create_task(self._refresh_loop())
            elif self._refresh is not None:
                self._refresh.cancel()
                self._refresh = None
        return self.enqueue()

    async def close(self) -> None:
        if self._refresh is not None:
            self._refresh.cancel()
            self._refresh = None
        if self._failed:
            return
        off = self.write(None)
        if off is None:
            return
        done, _ = await asyncio.wait({off}, timeout=LIGHTS_CLOSE_TIMEOUT_SECONDS)
        self._pending = False
        if off in done:
            off.result()


async def read_controller(
    transport: str,
    signal: AbortSignal,
    on_input: ControllerInput,
    on_connection: Callable[[ControllerConnection | None], None],
    *,
    hid_backend: Any = None,
    usb_backend: Any = None,
) -> None:
    """连接控制器、转发输入和灯光，直到来源取消或设备断开。"""
    if signal.aborted:
        return
    if transport == "usb":
        device = await request_usb_controller(signal, usb_backend)
    elif transport == "hid":
        device = await request_hid_controller(signal, hid_backend)
    else:
        raise ValueError(f"Unknown controller transport: {transport}")
    if device is None:
        return
    lifetime = AbortController()
    failure: BaseException | None = None

    def fail(error: BaseException) -> None:
        nonlocal failure
        if not lifetime.signal.aborted:
            failure = error
            lifetime.abort()

    lights = (
        _LightOutput(device.send_lights, fail)
        if device._send_lights is not None
        else None
    )

    def stop() -> None:
        lifetime.abort()

    def write_lights(rgb: bytes | bytearray | None) -> None:
        if lights is not None and not lifetime.signal.aborted:
            lights.write(rgb)

    remove_source: Callable[[], None] | None = None
    ended = asyncio.Event()
    lifetime.signal.add_callback(ended.set)
    try:
        if signal.aborted:
            return
        remove_source = signal.add_callback(stop)
        wrapped = create_air_debounce(lifetime.signal, on_input)
        device.listen(lifetime.signal, wrapped, fail)
        on_connection(
            ControllerConnection(
                name=device.name,
                write_lights=write_lights if lights is not None else None,
            )
        )
        await ended.wait()
        if failure is not None:
            raise failure
    finally:
        if remove_source is not None:
            remove_source()
        lifetime.abort()
        try:
            on_connection(None)
            if lights is not None:
                await lights.close()
        finally:
            await device.close()


__all__ = [
    "AIR_CHATTER_MS",
    "AIR_GAP_MS",
    "LIGHTS_CLOSE_TIMEOUT_SECONDS",
    "LIGHTS_REFRESH_SECONDS",
    "ControllerConnection",
    "ControllerDevice",
    "ControllerInput",
    "create_air_debounce",
    "read_controller",
    "request_hid_controller",
    "request_usb_controller",
]
