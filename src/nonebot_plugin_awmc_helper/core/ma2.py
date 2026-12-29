"""MA2 音符记录索引，供谱面分析和 TOUCH 绘制确定原始顺序。"""

from dataclasses import dataclass

_SLIDES = frozenset(
    "SI_ SCR SCL SXR SXL SUL SUR SV_ SVP SF_ SWF SSL SSR SLL SLR".split()
)
_KINDS = {
    "TAP": "tap",
    "HLD": "hold-start",
    "STR": "star",
    "TTP": "touch",
    "THO": "touch-hold-start",
}


@dataclass(frozen=True, slots=True)
class Ma2Record:
    type: str
    source_index: int
    bar: int
    tick: int
    lane: int


def parse_ma2_records(text: str, difficulty: int) -> list[Ma2Record]:
    """按文件顺序读取单难度原始音符，合并星头下的路径，不给合成长押尾计号。"""
    if difficulty < 0:
        raise ValueError("难度不能为负数")
    result = []
    heads = set()
    index = 0
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        cmd = fields[0][2:]
        if cmd not in _KINDS and cmd not in _SLIDES:
            continue
        try:
            bar, tick, lane = map(int, fields[1:4])
        except ValueError:
            continue
        key = (bar, tick, lane)
        if cmd == "STR":
            heads.add(key)
        if cmd not in _SLIDES or key not in heads:
            result.append(Ma2Record(_KINDS.get(cmd, "slide"), index, bar, tick, lane))
        index += 1
    return result
