"""落雪 CHUNITHM 外接控制器的报告解码与灯光编码。

这些协议由页面 WebHID/WebUSB 控制器共用；本模块保持纯字节语义，不依赖浏览器
设备对象，供 Python 交互播放与测试宿主直接复用。
"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass
from collections.abc import Sequence

LANE_COUNT = 16
AIR_BEAM_COUNT = 6
_YUBIDECK_THRESHOLD = 40
_TASOLLER_PLUS_THRESHOLD = 20

YUBIDECK_FILTER = {"vendor_id": 0x1973, "product_id": 0x2001}
YUBIDECK_NAME = "大四 (YubiDeck)"
TASOLLER_FILTER = {"vendor_id": 0x1CCF, "product_id": 0x2333}
TASOLLER_PLUS_FILTER = {"vendor_id": 0x0E8F, "product_id": 0x1231}
CHU_PICO_ID = {"vendor_id": 0x0F0D, "product_id": 0x0092}
CHU_PICO_FILTERS = (
    {**CHU_PICO_ID, "usage_page": 1, "usage": 4},
    {**CHU_PICO_ID, "usage_page": 1, "usage": 0},
)


@dataclass(frozen=True, slots=True)
class SurfaceSample:
    """触摸面板与 AIR 光束的位图报告。"""

    touch: int
    beams: int
    blocked_beams: int = 0


def _bytes(data: Any) -> bytes:
    return bytes(data)


def decode_yubideck(report_id: int, data: Any) -> SurfaceSample:
    """解码 YubiDeck firmware 3.0 的 45 字节报告。"""
    raw = _bytes(data)
    if report_id != 0 or len(raw) != 45:
        raise ValueError(f"暂不支持此大四输入报告（ID: {report_id}，长度: {len(raw)}）")
    touch = 0
    for index in range(2 * LANE_COUNT):
        if raw[2 + index] >= _YUBIDECK_THRESHOLD:
            touch |= 1 << index
    air = raw[0]
    beams = 0
    for index in range(AIR_BEAM_COUNT):
        if air & (1 << index):
            beams |= 1 << (index ^ 1)
    return SurfaceSample(touch, beams)


def _tasoller_header(raw: bytes, name: str) -> None:
    if len(raw) != 36 or raw[0] != 0x44 or (raw[1] << 8 | raw[2]) != 0x4254:
        raise ValueError(f"当前 {name} 固件的输入报告格式尚不支持")


class TasollerDecoder:
    """保存一条连接的中性 AIR 校准，返回相对 AIR 边沿。"""

    def __init__(self) -> None:
        self.neutral_air: int | None = None

    def __call__(self, data: Any) -> SurfaceSample:
        raw = _bytes(data)
        _tasoller_header(raw, "TASOLLER")
        air = raw[3] & 0x3F
        neutral = air if self.neutral_air is None else self.neutral_air
        neutral &= air
        self.neutral_air = neutral
        touch = 0
        for index in range(32):
            if raw[index + 4]:
                touch |= 1 << index
        return SurfaceSample(touch, air & ~neutral, neutral)


class TasollerPlusDecoder:
    """解码 TASOLLER Plus 的 16 双压感通道与反转 AIR 位序。"""

    def __call__(self, data: Any) -> SurfaceSample:
        raw = _bytes(data)
        _tasoller_header(raw, "TASOLLER Plus")
        touch = 0
        for lane in range(LANE_COUNT):
            pressure = 4 + 2 * (LANE_COUNT - 1 - lane)
            if raw[pressure] >= _TASOLLER_PLUS_THRESHOLD:
                touch |= 1 << (2 * lane)
            if raw[pressure + 1] >= _TASOLLER_PLUS_THRESHOLD:
                touch |= 1 << (2 * lane + 1)
        air = raw[3]
        beams = 0
        for beam in range(AIR_BEAM_COUNT):
            if air & (1 << (AIR_BEAM_COUNT - 1 - beam)):
                beams |= 1 << beam
        return SurfaceSample(touch, beams)


def decode_chu_pico(report_id: int, data: Any) -> SurfaceSample | None:
    """解码 Chu Pico 手柄报告；非 joystick report 返回 ``None``。"""
    if report_id != 1:
        return None
    raw = _bytes(data)
    if len(raw) != 8:
        raise ValueError("当前 Chu Pico 固件的输入报告格式尚不支持")
    buttons = raw[0] | raw[1] << 8
    beams = ((buttons >> 3) & 1) | ((buttons & 7) << 1) | (buttons & 0x30)
    axes = (raw[3] | raw[4] << 8 | raw[5] << 16 | raw[6] << 24) ^ 0x80808080
    touch = 0
    for bit in range(0, 32, 2):
        touch |= ((axes >> (30 - bit)) & 3) << bit
    return SurfaceSample(touch, beams)


def encode_tasoller_lights(
    rgb: bytes | bytearray | None,
    report: bytearray | None = None,
) -> bytes:
    """把 31 路 RGB 编码为 DBT 固件 GRB 灯框。"""
    output = bytearray(240) if report is None else report
    if len(output) != 240:
        raise ValueError("TASOLLER lights report must contain 240 bytes")
    output[:] = b"\x00" * len(output)
    output[0] = 0x42
    output[1] = 0x4C
    if rgb is not None:
        colors = _bytes(rgb)
        if len(colors) % 3:
            raise ValueError("RGB frame length must be divisible by three")
        for source, target in zip(
            range(0, len(colors) - 2, 3),
            range(93, 2, -3),
            strict=True,
        ):
            output[target] = colors[source + 1]
            output[target + 1] = colors[source]
            output[target + 2] = colors[source + 2]
    return bytes(output)


def encode_tasoller_plus_lights(
    rgb: bytes | bytearray | None,
    report: bytearray | None = None,
) -> bytes:
    """把 31 路 RGB 编码为 TASOLLER Plus 夹具灯光帧。"""
    output = bytearray(114) if report is None else report
    if len(output) != 114:
        raise ValueError("TASOLLER Plus lights report must contain 114 bytes")
    output[:] = b"\x00" * len(output)
    output[:3] = b"\x44\x4c\x02"
    if rgb is not None:
        colors = _bytes(rgb)
        if len(colors) % 3:
            raise ValueError("RGB frame length must be divisible by three")
        for source, target in zip(
            range(0, len(colors) - 2, 3),
            range(93, 2, -3),
            strict=True,
        ):
            output[target : target + 3] = colors[source : source + 3]
    return bytes(output)


def encode_chu_pico_lights(rgb: bytes | bytearray) -> tuple[bytes, bytes]:
    """把 31 路 RGB 逆序并转 BRG，拆为 report 4/5 两帧。"""
    colors = _bytes(rgb)
    if len(colors) != 93:
        raise ValueError("Chu Pico lights require 31 RGB entries")
    brg = bytearray(len(colors))
    target = 0
    for source in range(len(colors) - 3, -1, -3):
        brg[target] = colors[source + 2]
        brg[target + 1] = colors[source]
        brg[target + 2] = colors[source + 1]
        target += 3
    return bytes(brg[:48]), bytes(brg[48:])


async def send_chu_pico_lights(device: Any, rgb: bytes | bytearray) -> None:
    """按原顺序向 Chu Pico 的 report 4/5 发送灯光。"""
    first, remaining = encode_chu_pico_lights(rgb)
    await device.send_report(4, first)
    await device.send_report(5, remaining)


def has_unnumbered_hid_input(collection: Any) -> bool:
    """递归判断 HID collection 是否含 report id 0 输入。"""
    reports = _attr(collection, "input_reports", "inputReports", default=()) or ()
    if any(
        _attr(report, "report_id", "reportId", default=None) == 0 for report in reports
    ):
        return True
    children = _attr(collection, "children", default=()) or ()
    return any(has_unnumbered_hid_input(child) for child in children)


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


def find_chu_pico_interfaces(devices: Sequence[Any]) -> tuple[Any, Any]:
    """选出 Chu Pico 的 joystick 与 lights 两个 HID 接口。"""
    input_device: Any = None
    lights_device: Any = None
    for device in devices:
        vendor = _attr(device, "vendor_id", "vendorId", default=None)
        product = _attr(device, "product_id", "productId", default=None)
        if vendor != CHU_PICO_ID["vendor_id"] or product != CHU_PICO_ID["product_id"]:
            continue
        for collection in _attr(device, "collections", default=()) or ():
            if _attr(collection, "usage_page", "usagePage", default=None) != 1:
                continue
            usage = _attr(collection, "usage", default=None)
            inputs = (
                _attr(collection, "input_reports", "inputReports", default=()) or ()
            )
            outputs = (
                _attr(
                    collection,
                    "output_reports",
                    "outputReports",
                    default=(),
                )
                or ()
            )
            if usage == 4 and any(
                _attr(report, "report_id", "reportId", default=None) == 1
                for report in inputs
            ):
                input_device = device
            if (
                usage == 0
                and any(
                    _attr(report, "report_id", "reportId", default=None) == 4
                    for report in outputs
                )
                and any(
                    _attr(report, "report_id", "reportId", default=None) == 5
                    for report in outputs
                )
            ):
                lights_device = device
    if input_device is None or lights_device is None:
        raise ValueError("所选设备没有 Chu Pico 的手柄和灯光接口")
    return input_device, lights_device


__all__ = [
    "AIR_BEAM_COUNT",
    "CHU_PICO_FILTERS",
    "CHU_PICO_ID",
    "LANE_COUNT",
    "TASOLLER_FILTER",
    "TASOLLER_PLUS_FILTER",
    "YUBIDECK_FILTER",
    "YUBIDECK_NAME",
    "SurfaceSample",
    "TasollerDecoder",
    "TasollerPlusDecoder",
    "decode_chu_pico",
    "decode_yubideck",
    "encode_chu_pico_lights",
    "encode_tasoller_lights",
    "encode_tasoller_plus_lights",
    "find_chu_pico_interfaces",
    "has_unnumbered_hid_input",
    "send_chu_pico_lights",
]
