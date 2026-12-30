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
from collections import defaultdict

import opencc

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


def title_match_tier(
    title_norm: str,
    query_norm: str,
    title_han: str,
    query_han: str,
) -> int | None:
    """标题匹配优先级；``None`` 表示不命中。数字越小越优先。"""
    if query_norm and title_norm == query_norm:
        return 0
    use_han = bool(query_han) and _allows_han_skeleton(query_norm)
    if use_han and title_han == query_han:
        return 1
    if query_norm and query_norm in title_norm:
        return 2
    if use_han and query_han in title_han:
        return 3
    return None
