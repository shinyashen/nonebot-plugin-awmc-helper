"""落雪页面控制器报告解码与灯帧编码的无平台依赖部分。

WebHID/WebUSB 的设备选择与连接生命周期不在本轮伪造；这里保留可独立测试的
报告校验、坐标解码、AIR 阻塞语义和灯帧字节布局。
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable

from .play_input import LANE_COUNT, AIR_BEAM_COUNT, SurfaceSample

PRESSURE_THRESHOLD = 40
TASOLLER_PLUS_THRESHOLD = 20


def _bytes(data: bytes | bytearray | memoryview) -> bytes:
    if isinstance(data, memoryview):
        return data.tobytes()
    return bytes(data)


@dataclass(frozen=True, slots=True)
class ControllerFilter:
    vendor_id: int
    product_id: int


@dataclass(frozen=True, slots=True)
class ControllerLights:
    endpoint: int
    encode: Callable[[bytes | bytearray | None, bytearray | None], bytearray]


@dataclass(frozen=True, slots=True)
class ControllerAdapter:
    name: str
    filter: ControllerFilter
    configuration: int
    interface_number: int
    input_endpoint: int
    transfer_length: int
    lights: ControllerLights
    create_decoder: Callable[[], Callable[[bytes], SurfaceSample]]


def decode_yubideck(
    report_id: int,
    data: bytes | bytearray | memoryview,
) -> SurfaceSample:
    payload = _bytes(data)
    if report_id != 0 or len(payload) != 45:
        raise ValueError(
            f"暂不支持此大四输入报告（ID: {report_id}，长度: {len(payload)}）"
        )
    touch = 0
    for index in range(2 * LANE_COUNT):
        if payload[2 + index] >= PRESSURE_THRESHOLD:
            touch |= 1 << index
    air = payload[0]
    beams = 0
    for index in range(AIR_BEAM_COUNT):
        if air & (1 << index):
            beams |= 1 << (index ^ 1)
    return SurfaceSample(touch=touch, beams=beams)


def _valid_tasoller_report(data: bytes) -> None:
    if len(data) != 36 or data[0] != 0x44 or data[1] != 0x42 or data[2] != 0x54:
        raise ValueError("当前 TASOLLER 固件的输入报告格式尚不支持")


def _tasoller_encode(
    rgb: bytes | bytearray | None,
    report: bytearray | None = None,
) -> bytearray:
    output = bytearray(240) if report is None else report
    output[:] = bytes(len(output))
    output[0] = 0x42
    output[1] = 0x4C
    if rgb is not None:
        source = 0
        target = 93
        while target >= 3:
            output[target] = rgb[source + 1]
            output[target + 1] = rgb[source]
            output[target + 2] = rgb[source + 2]
            source += 3
            target -= 3
    return output


def _tasoller_plus_encode(
    rgb: bytes | bytearray | None,
    report: bytearray | None = None,
) -> bytearray:
    output = bytearray(114) if report is None else report
    output[:] = bytes(len(output))
    output[0] = 0x44
    output[1] = 0x4C
    output[2] = 0x02
    if rgb is not None:
        source = 0
        target = 93
        while target >= 3:
            output[target] = rgb[source]
            output[target + 1] = rgb[source + 1]
            output[target + 2] = rgb[source + 2]
            source += 3
            target -= 3
    return output


def _tasoller_decoder():
    neutral_air: int | None = None

    def decode(data: bytes | bytearray | memoryview) -> SurfaceSample:
        nonlocal neutral_air
        payload = _bytes(data)
        _valid_tasoller_report(payload)
        air = payload[3] & 0x3F
        neutral_air = (neutral_air if neutral_air is not None else air) & air
        touch = 0
        for index in range(32):
            if payload[index + 4]:
                touch |= 1 << index
        return SurfaceSample(
            touch=touch,
            beams=air & ~neutral_air,
            blocked_beams=neutral_air,
        )

    return decode


def _tasoller_plus_decoder():
    def decode(data: bytes | bytearray | memoryview) -> SurfaceSample:
        payload = _bytes(data)
        _valid_tasoller_report(payload)
        touch = 0
        for lane in range(LANE_COUNT):
            pressure = 4 + 2 * (LANE_COUNT - 1 - lane)
            if payload[pressure] >= TASOLLER_PLUS_THRESHOLD:
                touch |= 1 << (2 * lane)
            if payload[pressure + 1] >= TASOLLER_PLUS_THRESHOLD:
                touch |= 1 << (2 * lane + 1)
        air = payload[3]
        beams = 0
        for beam in range(AIR_BEAM_COUNT):
            if air & (1 << (AIR_BEAM_COUNT - 1 - beam)):
                beams |= 1 << beam
        return SurfaceSample(touch=touch, beams=beams)

    return decode


YUBIDECK_FILTER = ControllerFilter(0x1973, 0x2001)
YUBIDECK_NAME = "大四 (YubiDeck)"
TASOLLER_ADAPTER = ControllerAdapter(
    name="TASOLLER",
    filter=ControllerFilter(0x1CCF, 0x2333),
    configuration=1,
    interface_number=0,
    input_endpoint=4,
    transfer_length=64,
    lights=ControllerLights(endpoint=3, encode=_tasoller_encode),
    create_decoder=_tasoller_decoder,
)
TASOLLER_PLUS_ADAPTER = ControllerAdapter(
    name="TASOLLER Plus",
    filter=ControllerFilter(0x0E8F, 0x1231),
    configuration=1,
    interface_number=0,
    input_endpoint=4,
    transfer_length=36,
    lights=ControllerLights(endpoint=3, encode=_tasoller_plus_encode),
    create_decoder=_tasoller_plus_decoder,
)


__all__ = [
    "TASOLLER_ADAPTER",
    "TASOLLER_PLUS_ADAPTER",
    "YUBIDECK_FILTER",
    "YUBIDECK_NAME",
    "ControllerAdapter",
    "ControllerFilter",
    "ControllerLights",
    "decode_yubideck",
]
