"""``lxchu/1`` 中二谱面的头部、难度与正文切分。

这里只建立文档级契约。时间轴、音符生命周期和自动判定由后续模块基于
:class:`LxchuDocument` 继续解析，避免解析器一开始就耦合渲染实现。
"""

from __future__ import annotations

import re
import struct
from types import MappingProxyType
from dataclasses import dataclass
from collections.abc import Mapping

from ..enums import ChuDifficulty

_FORMAT_RE = re.compile(r"^&format=lxchu/(\d+)(?:\.(\d+))?$")
_KEYED_RE = re.compile(r"^(chart|tutorial|combo_bpm)_(\d+)$")
_DIFFICULTY_NAMES = {
    ChuDifficulty.BASIC: "BASIC",
    ChuDifficulty.ADVANCED: "ADVANCED",
    ChuDifficulty.EXPERT: "EXPERT",
    ChuDifficulty.MASTER: "MASTER",
    ChuDifficulty.ULTIMA: "ULTIMA",
    ChuDifficulty.WORLDS_END: "WORLD'S END",
}


class LxchuFormatError(ValueError):
    """``lxchu/1`` 文档结构不合法。"""


@dataclass(frozen=True, slots=True)
class LxchuChartInfo:
    """谱面文件中声明的单个难度。"""

    difficulty: ChuDifficulty
    level: str | None
    display_name: str


@dataclass(frozen=True, slots=True)
class LxchuHeader:
    """谱面文件头与可用难度索引。"""

    format_version: str
    values: Mapping[str, str]
    charts: tuple[LxchuChartInfo, ...]
    tutorials: Mapping[int, bool]
    combo_bpms: Mapping[int, float]

    def value(self, key: str) -> str | None:
        """读取原始头字段。"""
        return self.values.get(key)

    @property
    def song_id(self) -> int | None:
        """落雪曲目 id。"""
        value = self.value("id")
        return int(value) if value and value.isdigit() else None

    @property
    def title(self) -> str | None:
        """曲名。"""
        return self.value("title")

    @property
    def artist(self) -> str | None:
        """曲师。"""
        return self.value("artist")

    @property
    def stage(self) -> int | None:
        """谱面舞台 id；关闭 Stage 时仅记录，不加载资源。"""
        value = self.value("stage")
        return int(value) if value and value.isdigit() else None


@dataclass(frozen=True, slots=True)
class LxchuLine:
    """正文中的一条非空非注释行。"""

    number: int
    indent: int
    words: tuple[str, ...]

    @property
    def name(self) -> str:
        """首个 token。"""
        return self.words[0] if self.words else ""


@dataclass(frozen=True, slots=True)
class LxchuDocument:
    """头部与指定难度正文。"""

    header: LxchuHeader
    difficulty: ChuDifficulty
    tutorial: bool
    combo_bpm: float | None
    lines: tuple[LxchuLine, ...]


def _lines(text: str) -> list[str]:
    return text.removeprefix("\ufeff").splitlines()


def _f32(value: float) -> float:
    """与上游 ``Math.fround`` 相同地舍入到 binary32。"""
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _parse_header(
    lines: list[str],
    *,
    selected: ChuDifficulty | None = None,
) -> LxchuHeader:
    if not lines:
        raise LxchuFormatError("谱面文件为空")
    match = _FORMAT_RE.fullmatch(lines[0].rstrip("\r"))
    if not match or int(match.group(1)) != 1:
        raise LxchuFormatError("首行必须是 &format=lxchu/1")
    format_version = match.group(1)
    if match.group(2):
        format_version += f".{match.group(2)}"

    values: dict[str, str] = {}
    chart_keys: dict[ChuDifficulty, str] = {}
    tutorials: dict[int, bool] = {}
    combo_bpms: dict[int, float] = {}
    seen_chart_key = False
    for number, raw in enumerate(lines[1:], start=2):
        line = raw.rstrip("\r")
        if not line.startswith("&"):
            stripped = line.strip()
            if not seen_chart_key and stripped and not stripped.startswith("#"):
                raise LxchuFormatError(f"line {number}: 谱面正文必须在 chart_ 标记之后")
            continue
        if "=" not in line:
            raise LxchuFormatError(f"line {number}: 头字段缺少 '='")
        key, value = line[1:].split("=", 1)
        values.setdefault(key, value)
        keyed = _KEYED_RE.fullmatch(key)
        if keyed:
            kind, raw_difficulty = keyed.groups()
            difficulty_number = int(raw_difficulty)
        else:
            continue
        selected_number = int(selected) if selected is not None else None
        if kind == "chart":
            seen_chart_key = True
            try:
                difficulty = ChuDifficulty(difficulty_number)
            except ValueError:
                continue
            if selected is not None and difficulty is not selected:
                chart_keys.setdefault(difficulty, value)
                continue
            if difficulty in chart_keys:
                raise LxchuFormatError(
                    f"line {number}: chart_{int(difficulty)} 重复声明"
                )
            chart_keys[difficulty] = value
        elif kind == "tutorial":
            if selected_number is not None and difficulty_number != selected_number:
                continue
            if value not in {"0", "1"}:
                raise LxchuFormatError(f"line {number}: tutorial 必须是 0 或 1")
            tutorials[difficulty_number] = value == "1"
        else:
            if selected_number is not None and difficulty_number != selected_number:
                continue
            if not re.fullmatch(r"-?\d+(?:\.\d+)?", value):
                raise LxchuFormatError(f"line {number}: combo_bpm 不是小数")
            try:
                tempo = _f32(float(value))
            except (OverflowError, struct.error) as exc:
                raise LxchuFormatError(f"line {number}: combo_bpm 超出范围") from exc
            if not 0 < tempo < float("inf"):
                raise LxchuFormatError(f"line {number}: combo_bpm 必须为正")
            combo_bpms[difficulty_number] = tempo

    charts: list[LxchuChartInfo] = []
    for difficulty, body in sorted(chart_keys.items()):
        if body and (selected is None or difficulty is selected):
            raise LxchuFormatError(f"chart_{int(difficulty)} 只能在下一行开始正文")
        if difficulty is ChuDifficulty.WORLDS_END:
            level = values.get("we_kanji")
        else:
            level = values.get(f"lv_{int(difficulty)}")
        name = _DIFFICULTY_NAMES[difficulty]
        display = f"{name} {level}" if level else name
        charts.append(
            LxchuChartInfo(
                difficulty=difficulty,
                level=level,
                display_name=display,
            )
        )
    header = LxchuHeader(
        format_version=format_version,
        values=MappingProxyType(values),
        charts=tuple(charts),
        tutorials=MappingProxyType(tutorials),
        combo_bpms=MappingProxyType(combo_bpms),
    )
    return header


def parse_lxchu_header(text: str) -> LxchuHeader:
    """解析谱面文件头；不要求存在任何难度。"""
    return _parse_header(_lines(text))


def is_lxchu(data: bytes | bytearray | memoryview) -> bool:
    """按落雪 ``isLxchu`` 直接检查格式前缀。"""
    prefix = b"&format=lxchu/"
    return bytes(data[: len(prefix)]) == prefix


def parse_lxchu_bytes(
    data: bytes | bytearray | memoryview,
    difficulty: ChuDifficulty,
) -> LxchuDocument:
    """严格按 UTF-8 解码后解析；字节输入错误保持谱面格式错误类别。"""
    try:
        text = bytes(data).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LxchuFormatError("the chart is not UTF-8 text") from exc
    return parse_lxchu(text, difficulty)


def parse_lxchu(text: str, difficulty: ChuDifficulty) -> LxchuDocument:
    """解析头部并取出指定难度的正文行。"""
    source = _lines(text)
    header = _parse_header(source, selected=difficulty)
    marker = f"chart_{int(difficulty)}"
    body: list[LxchuLine] = []
    reading = False
    found = False
    for number, raw in enumerate(source[1:], start=2):
        line = raw.rstrip("\r")
        if line.startswith("&"):
            if reading:
                break
            if line == f"&{marker}=":
                found = True
                reading = True
            continue
        if not reading:
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        tokens = tuple(re.split(r" +", stripped))
        if not tokens:
            continue
        body.append(LxchuLine(number=number, indent=indent, words=tokens))
    if not found:
        raise LxchuFormatError(f"缺少 chart_{int(difficulty)} 正文")
    return LxchuDocument(
        header=header,
        difficulty=difficulty,
        tutorial=header.tutorials.get(int(difficulty), False),
        combo_bpm=header.combo_bpms.get(int(difficulty)),
        lines=tuple(body),
    )


__all__ = [
    "LxchuChartInfo",
    "LxchuDocument",
    "LxchuFormatError",
    "LxchuHeader",
    "LxchuLine",
    "is_lxchu",
    "parse_lxchu",
    "parse_lxchu_bytes",
    "parse_lxchu_header",
]
