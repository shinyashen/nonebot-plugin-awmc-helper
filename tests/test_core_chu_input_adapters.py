"""落雪控制器报告解码与灯光字节协议测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


def test_yubideck_maps_32_ground_channels_and_six_air_beams():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.input_adapters import (  # noqa: E501
        decode_yubideck,
    )

    data = bytearray(45)
    data[2] = 0xFF
    data[34] = 0xFF
    data[35] = 0xFF
    for index in range(32):
        data[2 + index] = 40
        assert decode_yubideck(0, data).touch == 1 << index
        assert decode_yubideck(0, data).beams == 0
        data[2 + index] = 0
    data[2] = 39
    for index, mask in ((0, 2), (1, 1), (2, 8), (3, 4), (4, 32), (5, 16)):
        data[0] = 0xC0 | (1 << index)
        assert decode_yubideck(0, data).beams == mask
    data[0] = 0
    assert decode_yubideck(0, data).touch == 0
    assert decode_yubideck(0, data).beams == 0


def test_yubideck_rejects_bad_length_numbered_reports_and_prefixed_view():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.input_adapters import (  # noqa: E501
        decode_yubideck,
    )

    for length in (0, 36, 44, 46, 47, 64):
        with pytest.raises(ValueError, match=f"长度: {length}"):
            decode_yubideck(0, bytes(length))
    with pytest.raises(ValueError, match="ID: 1"):
        decode_yubideck(1, bytes(45))

    displayed = bytearray(46)
    displayed[1] = 0x34
    displayed[3] = 0xFF
    displayed[34] = 0xFF
    sample = decode_yubideck(0, memoryview(displayed)[1:])
    assert sample.touch == 0x80000001
    assert sample.beams == 0x38
    with pytest.raises(ValueError, match="长度: 46"):
        decode_yubideck(0, displayed)


def test_tasoller_and_tasoller_plus_decode_touch_air_and_validation():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.input_adapters import (  # noqa: E501
        TasollerDecoder,
        TasollerPlusDecoder,
    )

    tasoller = bytearray(36)
    tasoller[:3] = b"\x44\x42\x54"
    tasoller[3] = 0x3F
    tasoller[4] = 1
    tasoller[35] = 1
    decoder = TasollerDecoder()
    first = decoder(tasoller)
    assert first.touch == (1 | 1 << 31)
    assert first.beams == 0
    assert first.blocked_beams == 0x3F
    tasoller[3] = 0
    assert decoder(tasoller).blocked_beams == 0
    with pytest.raises(ValueError, match="TASOLLER"):
        decoder(bytes(36))

    plus = bytearray(36)
    plus[:3] = b"\x44\x42\x54"
    plus[3] = 1
    plus[4 + 2 * 15] = 20
    plus[5 + 2 * 15] = 19
    sample = TasollerPlusDecoder()(plus)
    assert sample.touch == 1
    assert sample.beams == 1 << 5


def test_chu_pico_decoder_interfaces_and_light_reports():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.input_adapters import (  # noqa: E501
        CHU_PICO_FILTERS,
        decode_chu_pico,
        encode_chu_pico_lights,
        find_chu_pico_interfaces,
    )

    assert len(CHU_PICO_FILTERS) == 2
    assert decode_chu_pico(4, bytes(8)) is None
    raw = bytearray(8)
    raw[0] = 0b00101000
    raw[3:7] = bytes([0x80, 0x80, 0x80, 0x80])
    sample = decode_chu_pico(1, raw)
    assert sample is not None
    assert sample.beams == (1 << 0) | (1 << 5)
    with pytest.raises(ValueError, match="Chu Pico"):
        decode_chu_pico(1, bytes(7))

    device = {
        "vendor_id": 0x0F0D,
        "product_id": 0x0092,
        "collections": [
            {
                "usage_page": 1,
                "usage": 4,
                "input_reports": [{"report_id": 1}],
            },
            {
                "usage_page": 1,
                "usage": 0,
                "output_reports": [{"report_id": 4}, {"report_id": 5}],
            },
        ],
    }
    assert find_chu_pico_interfaces([device]) == (device, device)
    with pytest.raises(ValueError, match="没有 Chu Pico"):
        find_chu_pico_interfaces([SimpleNamespace(vendor_id=0, product_id=0)])

    rgb = bytes(range(93))
    first, second = encode_chu_pico_lights(rgb)
    assert len(first) == 48
    assert len(second) == 45
    assert first[:3] == bytes([rgb[92], rgb[90], rgb[91]])


def test_controller_light_encoders_preserve_panel_order_and_offframes():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.input_adapters import (  # noqa: E501
        encode_tasoller_lights,
        encode_tasoller_plus_lights,
    )

    rgb = bytes(index % 256 for index in range(93))
    tasoller = encode_tasoller_lights(rgb)
    assert tasoller[:2] == b"\x42\x4c"
    assert tasoller[93:96] == bytes([1, 0, 2])
    assert tasoller[3:6] == bytes([91, 90, 92])
    assert encode_tasoller_lights(None)[:2] == b"\x42\x4c"
    plus = encode_tasoller_plus_lights(rgb)
    assert plus[:3] == b"\x44\x4c\x02"
    assert plus[93:96] == rgb[:3]
    assert plus[3:6] == rgb[-3:]
    assert encode_tasoller_plus_lights(None)[:3] == b"\x44\x4c\x02"
