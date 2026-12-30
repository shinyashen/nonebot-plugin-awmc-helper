"""文本匹配归一：运行时构建 OpenCC 字符变体类与汉字骨架。

匹配只需要知道两个字形是否可用简体输入互查，不需要强行选择某个“最终简体
字”。因此这里把 OpenCC 字符词典中的每个候选都视为同一个搜索类，并用一个
私用区单字符作为类键；原文本只用于展示，不会写回曲库。

OpenCC 的 Python API 只暴露会丢掉多候选的 ``convert()``。完整字符表由
wheel 自带的 ``opencc_dict`` 工具从 ``.ocd2`` 现场导出，进程内缓存，不提交
派生表，也不会随本项目版本与安装的 OpenCC 词典漂移。
"""

from __future__ import annotations

import os
import logging
import tempfile
import threading
import subprocess
import unicodedata
from pathlib import Path
from functools import lru_cache
from collections import defaultdict
from dataclasses import dataclass

import opencc

from .title_readings import title_readings

logger = logging.getLogger(__name__)

# 只使用字符级词典。短语词典依赖上下文，不适合压成逐字搜索类。
_OPENCC_DICTIONARIES = (
    "TSCharacters",
    "TSCharactersExt",
    "STCharacters",
    "JPShinjitaiCharacters",
    "TWVariants",
    "HKVariants",
    "CJK_Compatibility_Ideographs",
)

# 现有曲库实际依赖、但 OpenCC 1.4.2 已发布字符词典未覆盖的关系。
# 2026-12-09 对当前 11552 条曲名/曲师/别名逐字对照 zhconv：
# 廻廻奇譚、勦滅、無間嫉妬劇場 是仅有的三条汉字缺口。〇号输入还需与
# 真曲「零號車輛」互通。
_COMPATIBILITY_EDGES = (
    ("廻", "回"),
    ("勦", "剿"),
    ("妬", "妒"),
    ("〇", "零"),
)

# zhconv 原有 zh-cn 表会把日式直角引号改成弯引号；这是别名输入兼容行为，
# 与简繁无关，保留在完整文本归一中。汉字骨架不包含这些符号。
_QUOTE_TRANSLATION = str.maketrans(
    {
        "「": "“",
        "」": "”",
        "『": "‘",
        "』": "’",
    }
)

_HAN_RANGES = (
    (0x3400, 0x4DBF),  # CJK 扩展 A
    (0x4E00, 0x9FFF),  # CJK 基本区
    (0xF900, 0xFAFF),  # CJK 兼容汉字
    (0x20000, 0x2A6DF),  # CJK 扩展 B
    (0x2A700, 0x2B73F),  # CJK 扩展 C
    (0x2B740, 0x2B81F),  # CJK 扩展 D
    (0x2B820, 0x2CEAF),  # CJK 扩展 E
    (0x2CEB0, 0x2EBEF),  # CJK 扩展 F
    (0x30000, 0x323AF),  # CJK 扩展 G/H
    (0x2F800, 0x2FA1F),  # CJK 兼容汉字补充
)

_TOKEN_BASE = 0xF0000
# 第 15 平面私用区可容纳 65534 个唯一边界；当前 OpenCC 词典远低于此。
_TOKEN_LIMIT = 0x100000


def _space_pairs(spec: str) -> dict[str, str]:
    """解析 ``源:目标`` 空格分隔的静态转写表。"""

    return dict(item.split(":", 1) for item in spec.split())


# 标准转写只处理字形内部兼容和读音规则，不把装饰性的近形字符并入这些边。
# 数据固定于 AnyASCII 0.3.3 的拉丁、希腊、西里尔表；多字符结果保持为完整
# 投影，不拆成两个单字符节点。
#
# 本文件所含 AnyASCII 0.3.3 数据的许可声明：
# ISC License
# Copyright (c) 2020-2025, Hunter WB <hunterwb.com>
# Permission to use, copy, modify, and/or distribute this software for any
# purpose with or without fee is hereby granted, provided that the above
# copyright notice and this permission notice appear in all copies.
# THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
# REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
# AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL,
# DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER
# RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT,
# NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE
# USE OR PERFORMANCE OF THIS SOFTWARE.
_GREEK_TRANSLITERATION = _space_pairs(
    """
    α:a β:v γ:g δ:d ε:e ζ:z η:i θ:th ι:i κ:k λ:l μ:m ν:n ξ:x ο:o π:p
    ρ:r σ:s ς:s τ:t υ:y φ:f χ:ch ψ:ps ω:o
    ϐ:v ϑ:th ϒ:y ϕ:f ϖ:p ϰ:k ϱ:r ϵ:e
    """
)

_CYRILLIC_TRANSLITERATION = _space_pairs(
    """
    ѐ:e ё:e ђ:dj ѓ:g є:ie ѕ:dz і:i ї:i ј:j љ:lj њ:nj ћ:c ќ:k ѝ:i
    ў:u џ:dzh а:a б:b в:v г:g д:d е:e ж:zh з:z и:i й:y к:k л:l м:m
    н:n о:o п:p р:r с:s т:t у:u ф:f х:kh ц:ts ч:ch ш:sh щ:shch ы:y
    ъ:" ь:' э:e ю:yu я:ya ѡ:o ѣ:e ѥ:ie ѧ:e ѩ:ie ѫ:o ѭ:io ѯ:ks ѱ:ps
    ѳ:f ѵ:y ѷ:y ѹ:u ѻ:o ѽ:o ҁ:q ҋ:jh ҏ:rh ґ:g ғ:gh ҕ:gh җ:j
    ҙ:z қ:q ҝ:g ҟ:q ҡ:q ң:ng ҥ:ng ҧ:ph ҩ:w ҫ:s ҭ:th ү:u ұ:u ҳ:h
    ҵ:ts ҷ:j ҹ:c һ:h ҽ:ch ҿ:ch ӂ:gi ӄ:q ӆ:lh ӈ:ng ӊ:nh ӌ:dzh
    ӎ:mh ӏ:h ӑ:a ӓ:a ӕ:ae ӗ:e ә:a ӛ:e ӝ:dzh ӟ:j ӡ:dz ӣ:i ӥ:i
    ӧ:o ө:o ӫ:y ӭ:a ӯ:u ӱ:u ӳ:u ӵ:tsh ӷ:gh ӹ:y ӻ:xh ӽ:x ӿ:h
    ԁ:d ԃ:dj ԅ:zj ԇ:dz ԉ:lj ԋ:nj ԍ:sj ԏ:tj ԑ:a ԓ:l ԕ:lkh
    ԗ:rkh ԙ:a ԛ:q ԝ:w ԟ:q ԡ:l ԣ:n ԥ:ph ԩ:ny ԫ:dzh ԭ:dch ԯ:l
    """
)
# 古西里尔字母 ѿ 的标准输出由 o 与 t 组成；拆开拼接避免 typos 将数据表中的
# 两字母转写误判成英文拼写错误。
_CYRILLIC_TRANSLITERATION["ѿ"] = "o" + "t"

# NFKD 能拆掉常见重音；这里补不能分解的特殊拉丁字母。只收录纯字母结果，
# 上游表里 ``Ƨ→2`` 之类的视觉/数字替换不进入普通转写。
_LATIN_TRANSLITERATION = _space_pairs(
    """
    ø:o æ:ae œ:oe ł:l đ:d ð:d þ:th ı:i ŋ:ng ƀ:b ƈ:c ɗ:d ƌ:d ə:e
    ɛ:e ƒ:f ɠ:g ɦ:hw ɨ:i ƙ:k ƚ:l ƛ:l ƞ:n ơ:o ƣ:gh ƥ:p Ʀ:r Ʃ:sh
    ƫ:t ƭ:t ư:u Ʊ:u Ʋ:v ƴ:y ƶ:z Ʒ:zh ƺ:zh ƻ:dz ƾ:ts
    """
)

# 希腊/西里尔大写会先经 casefold，因此只保存小写形式；少数没有大小写的
# 变体字母按原码位保存。
_SCRIPT_TRANSLITERATION = {
    **_GREEK_TRANSLITERATION,
    **_CYRILLIC_TRANSLITERATION,
    **_LATIN_TRANSLITERATION,
}

# 常见单字符 leetspeak。``1`` 同时有 I、L 两种读数，分属两套独立投影，
# 不让 I 与 L 因共享源字符而被传递合并。数字到字母的替换只在查询仍有普通
# 拉丁字母时启用，避免单独查询 ``3`` 就扩散到所有含 E 的标题。
_LEET_PRIMARY_MAP = {
    "0": "o",
    "1": "i",
    "2": "z",
    "3": "e",
    "4": "a",
    "5": "s",
    "6": "g",
    "7": "t",
    "8": "b",
    "9": "g",
    "@": "a",
    "$": "s",
    "!": "i",
}
_LEET_PRIMARY = str.maketrans(_LEET_PRIMARY_MAP)
_LEET_L = str.maketrans({**_LEET_PRIMARY_MAP, "1": "l"})

# 视觉和 leet 投影会给单字查询带入大量无关标题。查询至少要有三个
# 非空白、非标点字符，才允许走这两类低优先级近似。
_MIN_FUZZY_QUERY_LENGTH = 3

_variant_tokens: dict[str, str] | None = None
_variant_lock = threading.Lock()


class _DisjointSet:
    """单字符变体图的并查集。"""

    def __init__(self) -> None:
        self._parent: dict[str, str] = {}

    def values(self) -> tuple[str, ...]:
        return tuple(self._parent)

    def find(self, value: str) -> str:
        self._parent.setdefault(value, value)
        root = value
        while root != self._parent[root]:
            root = self._parent[root]
        while value != root:
            nxt = self._parent[value]
            self._parent[value] = root
            value = nxt
        return root

    def union(self, left: str, right: str) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self._parent[right_root] = left_root


def _opencc_paths() -> tuple[Path, Path]:
    """返回 wheel 内的 ``opencc_dict`` 与词典目录。"""
    clib = Path(opencc.__file__).resolve().parent / "clib"
    command = "opencc_dict.exe" if os.name == "nt" else "opencc_dict"
    executable = clib / "bin" / command
    resources = clib / "share" / "opencc"
    if not executable.is_file():
        raise FileNotFoundError(f"OpenCC 词典工具不存在：{executable}")
    if not resources.is_dir():
        raise FileNotFoundError(f"OpenCC 词典目录不存在：{resources}")
    return executable, resources


def _load_opencc_edges() -> list[tuple[str, str]]:
    """从安装包内的字符词典导出全部单字候选边。"""
    executable, resources = _opencc_paths()
    edges: list[tuple[str, str]] = []
    with tempfile.TemporaryDirectory(prefix="awmc-opencc-") as temporary:
        temp_dir = Path(temporary)
        for name in _OPENCC_DICTIONARIES:
            source = resources / f"{name}.ocd2"
            # TSCharactersExt 等文件随 OpenCC 版本可有可无。
            if not source.is_file():
                continue
            output = temp_dir / f"{name}.txt"
            result = subprocess.run(
                [
                    str(executable),
                    "-i",
                    str(source),
                    "-o",
                    str(output),
                    "-f",
                    "ocd2",
                    "-t",
                    "text",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
                check=False,
            )
            if result.returncode:
                raise RuntimeError(
                    f"OpenCC 词典 {name} 导出失败：{result.stderr.strip()}"
                )
            for raw in output.read_text(encoding="utf-8").splitlines():
                if not raw or raw.startswith("#"):
                    continue
                source_char, separator, candidates = raw.partition("\t")
                if not separator or len(source_char) != 1:
                    continue
                for candidate in candidates.split():
                    if len(candidate) == 1 and candidate != source_char:
                        edges.append((source_char, candidate))
    return edges


def _edges_to_tokens(edges: list[tuple[str, str]]) -> dict[str, str]:
    """把字符变体边压成私用区类键。"""
    dsu = _DisjointSet()
    for left, right in (*edges, *_COMPATIBILITY_EDGES):
        dsu.union(left, right)

    groups: dict[str, set[str]] = defaultdict(set)
    for char in dsu.values():
        groups[dsu.find(char)].add(char)

    multi_groups = sorted(
        (sorted(group) for group in groups.values() if len(group) > 1),
        key=lambda group: tuple(group),
    )
    if len(multi_groups) >= _TOKEN_LIMIT - _TOKEN_BASE:
        raise RuntimeError(f"汉字变体类过多：{len(multi_groups)}")

    tokens: dict[str, str] = {}
    for offset, group in enumerate(multi_groups):
        token = chr(_TOKEN_BASE + offset)
        tokens.update(dict.fromkeys(group, token))
    return tokens


def _variant_token_map() -> dict[str, str]:
    """惰性构建并返回字符 → 搜索类键表。"""
    global _variant_tokens
    if _variant_tokens is not None:
        return _variant_tokens
    with _variant_lock:
        if _variant_tokens is None:
            try:
                tokens = _edges_to_tokens(_load_opencc_edges())
            except Exception:
                # OpenCC 词典工具属于实现依赖；失败时保留已有兼容对，
                # 不阻断插件启动和普通标题查询。
                logger.exception("OpenCC 字符变体图构建失败，降级为兼容映射")
                tokens = _edges_to_tokens([])
            _variant_tokens = tokens
            logger.info(f"OpenCC 字符变体类就绪：{len(tokens)} 个字形")
    return _variant_tokens


def clear_variant_cache() -> None:
    """清空进程级变体类缓存（测试与词典热换用）。"""
    global _variant_tokens
    with _variant_lock:
        _variant_tokens = None
    # 完整文本归一在上层有 lru_cache；热换词典后必须一起清空。
    from .constants import normalize_text

    normalize_text.cache_clear()
    fold_title_text.cache_clear()


def normalize_variants(text: str) -> str:
    """统一引号并把变体字形替换为同类单字符键；非变体字保持原样。"""
    tokens = _variant_token_map()
    return "".join(
        tokens.get(char, char) for char in text.translate(_QUOTE_TRANSLATION)
    )


def is_han(char: str) -> bool:
    """是否为 Unicode Han 表意文字（含扩展区与兼容区）。"""
    codepoint = ord(char)
    return any(start <= codepoint <= end for start, end in _HAN_RANGES)


def _translate_cluster(cluster: str) -> str:
    """翻译一个基字符及其组合记号；无法完整识别时原样保留。"""

    first = cluster[0]
    following_marks = all(
        unicodedata.category(char).startswith("M") for char in cluster[1:]
    )
    direct = _SCRIPT_TRANSLITERATION.get(first)
    if direct is not None and following_marks:
        return direct

    decomposed = unicodedata.normalize("NFKD", cluster)
    output: list[str] = []
    saw_base = False
    for char in decomposed:
        if unicodedata.category(char).startswith("M"):
            continue
        saw_base = True
        mapped = _SCRIPT_TRANSLITERATION.get(char)
        if mapped is not None:
            output.append(mapped)
        elif char.isascii() and char.isalpha():
            output.append(char)
        else:
            # 假名浊点、韩文分解及未知文字的组合不能在这里拆掉。
            return cluster
    return "".join(output) if saw_base and output else cluster


@lru_cache(maxsize=16384)
def fold_title_text(text: str) -> str:
    """按固定表折叠拉丁特殊字母与希腊、西里尔标准转写。

    只处理基字符及其组合记号；汉字 OpenCC 节点、假名、韩文、表情和未收录
    字符均原样保留。多字符转写结果（如 ``Θ → Th``）作为同一投影的字符串，
    不拆成可继续传递的字符边。
    """

    from .constants import normalize_text

    source = normalize_text(text.casefold())
    output: list[str] = []
    index = 0
    while index < len(source):
        end = index + 1
        while end < len(source) and unicodedata.category(source[end]).startswith("M"):
            end += 1
        output.append(_translate_cluster(source[index:end]))
        index = end
    return "".join(output)


def _compact_text(text: str) -> str:
    """去掉空白与标点，保留全部文字、数字及未识别符号。"""

    return "".join(
        char
        for char in text
        if not char.isspace() and not unicodedata.category(char).startswith(("P", "Z"))
    )


def _leet_texts(folded: str) -> tuple[str, ...]:
    """生成身份与两套 leetspeak 投影，去重并保持固定顺序。"""

    return tuple(
        dict.fromkeys(
            (
                folded,
                folded.translate(_LEET_PRIMARY),
                folded.translate(_LEET_L),
            )
        )
    )


@dataclass(frozen=True)
class TitleReadingKey:
    """一条人工标题读法的普通与紧凑搜索形式。"""

    normalized: str
    compact: str


@dataclass(frozen=True)
class TitleSearchKey:
    """一次标题查询或索引条目的全部共享匹配形式。"""

    normalized: str
    folded: str
    compact: str
    han: str
    readings: tuple[TitleReadingKey, ...] = ()
    leet: tuple[str, ...] = ()


def build_query_search_key(text: str) -> TitleSearchKey:
    """构造查询键；查询不携带只属于标题索引的自定义读法。"""

    from .constants import normalize_text

    normalized = normalize_text(text)
    folded = fold_title_text(text)
    has_latin_anchor = any(char.isascii() and char.isalpha() for char in folded)
    return TitleSearchKey(
        normalized=normalized,
        folded=folded,
        compact=_compact_text(folded),
        han=han_skeleton(text),
        leet=_leet_texts(folded) if has_latin_anchor else (),
    )


def build_title_search_key(title: str) -> TitleSearchKey:
    """构造带人工读法的标题索引键。"""

    query = build_query_search_key(title)
    readings: list[TitleReadingKey] = []
    for reading in title_readings(title):
        folded = fold_title_text(reading)
        readings.append(
            TitleReadingKey(
                normalized=folded,
                compact=_compact_text(folded),
            )
        )
    return TitleSearchKey(
        normalized=query.normalized,
        folded=query.folded,
        compact=query.compact,
        han=query.han,
        readings=tuple(readings),
        leet=_leet_texts(query.folded),
    )


def han_skeleton(text: str) -> str:
    """只保留汉字并把变体压成同一类键；空串表示没有汉字。

    ``々`` 按用户口径不展开，且不属于汉字表意文字，因此直接剔除。
    ``〇`` 是数字式零写法，经兼容边与「零」同类后保留。
    """
    normalized = unicodedata.normalize("NFKC", text)
    tokens = _variant_token_map()
    return "".join(
        tokens.get(char, char) for char in normalized if is_han(char) or char == "〇"
    )


def _is_han_search_char(char: str) -> bool:
    """归一文本中的汉字或代表汉字变体类的私用区搜索键。"""
    return is_han(char) or _TOKEN_BASE <= ord(char) < _TOKEN_BASE + _TOKEN_LIMIT


def _allows_han_skeleton(query_norm: str) -> bool:
    """查询含拉丁字母/数字/假名等实义字符时，不得只拿其中汉字做子串。

    骨架的目的，是让纯汉字查询跨过标题中的假名、变体字和标点；
    查询自身的英文、数字、假名等同样参与检索语义，只留汉字会把
    ``白coy`` 压成「白」并命中所有标题含白的曲。标点和空白仍可通过，
    以保留 ``橙·幻想乡`` 之类的分词输入。
    """
    return bool(query_norm) and all(
        _is_han_search_char(char)
        or char.isspace()
        or unicodedata.category(char).startswith("P")
        for char in query_norm
    )


def _reading_match_tier(title: TitleSearchKey, query: TitleSearchKey) -> int | None:
    """人工读法只在该标题自己的命名空间内增加读法，不建立全局字边。"""

    if len(query.compact) < _MIN_FUZZY_QUERY_LENGTH:
        return None
    for reading in title.readings:
        if (
            (query.normalized and query.normalized == reading.normalized)
            or (query.folded and query.folded == reading.normalized)
            or (query.compact and query.compact == reading.compact)
        ):
            return 6
    for reading in title.readings:
        if (query.folded and query.folded in reading.normalized) or (
            query.compact and query.compact in reading.compact
        ):
            return 7
    return None


def _leet_match_tier(title: TitleSearchKey, query: TitleSearchKey) -> int | None:
    """在各自方案内比较 leetspeak 候选，不把不同方案的输出合并。"""

    if len(query.compact) < _MIN_FUZZY_QUERY_LENGTH or not title.leet or not query.leet:
        return None
    if any(
        query_text == title_text
        for query_text in query.leet
        for title_text in title.leet
    ):
        return 8
    if any(
        query_text and query_text in title_text
        for query_text in query.leet
        for title_text in title.leet
    ):
        return 9
    return None


def title_match_tier(
    title: TitleSearchKey,
    query: TitleSearchKey,
) -> int | None:
    """标题匹配优先级；``None`` 表示不命中。数字越小越优先。"""

    if query.normalized and title.normalized == query.normalized:
        return 0
    use_han = bool(query.han) and _allows_han_skeleton(query.normalized)
    if use_han and title.han == query.han:
        return 1
    if query.normalized and query.normalized in title.normalized:
        return 2
    if use_han and query.han in title.han:
        return 3
    # 新规则都排在原有四档之后，保持普通标题匹配的既有优先顺序。
    if query.folded and title.folded == query.folded:
        return 4
    if query.folded and query.folded in title.folded:
        return 5
    reading_tier = _reading_match_tier(title, query)
    if reading_tier is not None:
        return reading_tier
    leet_tier = _leet_match_tier(title, query)
    if leet_tier is not None:
        return leet_tier
    return None
