"""落雪 chart-touch-order.test.ts 中的 MA2 原始记录编号，031dc81。"""


def test_ma2_source_indices():
    from nonebot_plugin_awmc_helper.core.ma2 import parse_ma2_records

    text = """RESOLUTION 384
BPM_DEF 120
NMTHO 0 0 0 384 B 0
NMSTR 0 0 0
NMSI_ 0 0 0 96 96 2
NMTHO 0 0 1 384 B 0
NMTTP 0 0 2 B 0"""
    notes = parse_ma2_records(text, 4)
    assert [n.source_index for n in notes if n.type == "touch-hold-start"] == [0, 3]
    assert next(n.source_index for n in notes if n.type == "touch") == 4
