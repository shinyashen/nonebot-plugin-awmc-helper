"""跨游戏同曲匹配纯算法（枢纽层 ``music_work`` 的匹配内核，架构定案 D7）。

规则（宁可漏合、绝不误合）：自动挂接要求 ``norm_title`` 相等 **且** 曲师归一
有交集（双条件缺一不可）；同名不同曲（ALIVE、东方同名同人曲、原曲 vs Remix）
靠人工覆写 ``locked=True`` 兜底，禁止仅凭标题归并。

曲师归一口径：中二曲师常带「」出处署名（如 ``ClariS「リコリス・リコイル」``），
比对前剥除全部 ``「…」`` 段；剩余按 ``/``、``feat.``、``vs`` 等常见分隔切分为
署名单元集合，两侧集合交集非空即视为「有交集」（单一署名曲两侧各为单元素集，
交集即精确相等）。``norm_title`` 与 :mod:`.otoge` 同构（NFKC + 去空白 + 小写）。
"""

import re
import unicodedata
from dataclasses import dataclass

# 同曲匹配方式（music_work_member.match_method 值域）
MATCH_AUTO = "auto"
"""双条件自动挂接（locked=False，重算可撤销）。"""
MATCH_MANUAL = "manual"
"""人工挂接/覆写（locked=True，重算永不撤销）。"""

_ARTICLE_SPLIT_RE = re.compile(r"[/／、,，]|feat\.?\s*|vs\.?\s*", re.IGNORECASE)


def norm_title(title: str) -> str:
    """标题归一（NFKC + 去空白 + 小写；与舞萌侧 ``songdb.norm_title`` 同规则）。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", title)).lower()


def normalize_artist(artist: str) -> frozenset[str]:
    """曲师署名归一：剥「」出处段 → 分隔切分 → 逐单元归一 → 集合。

    ``ClariS「リコリス・リコイル」`` → ``{"claris"}``；``A / B`` → ``{a, b}``；
    空结果（署名全在「」内等）返回空集——空集与任何集合无交集（保守：宁可
    漏合）。
    """
    stripped = re.sub(r"「[^」]*」", "", unicodedata.normalize("NFKC", artist))
    units = {u.strip().lower() for u in _ARTICLE_SPLIT_RE.split(stripped) if u.strip()}
    return frozenset(units)


def artist_overlap(artist_a: str, artist_b: str) -> bool:
    """两侧曲师归一集合是否相交（任一署名单元相等即算）。"""
    return bool(normalize_artist(artist_a) & normalize_artist(artist_b))


@dataclass(frozen=True)
class WorkCandidate:
    """参与同曲匹配的曲条目（跨游戏通用：舞萌/中二各自从库行构造）。"""

    game: str
    """游戏标识（``maimai`` / ``chunithm``）。"""
    song_id: int
    """游戏内曲目 id（舞萌根 id / 中二官方 id）。"""
    title: str
    artist: str = ""


def match_pairs(
    left: list[WorkCandidate], right: list[WorkCandidate]
) -> set[tuple[WorkCandidate, WorkCandidate]]:
    """同曲自动匹配：norm_title 相等且曲师归一交集非空的跨侧对（D7 双条件）。

    纯内存计算（dict join，两侧合计数千条毫秒级）；同名多曲自然产出多对——
    由调用方（core.work 重算）处理已锁定成员的冲突裁剪。
    """
    index: dict[str, list[WorkCandidate]] = {}
    for cand in right:
        if cand.title:
            index.setdefault(norm_title(cand.title), []).append(cand)
    pairs: set[tuple[WorkCandidate, WorkCandidate]] = set()
    for cand in left:
        if not cand.title:
            continue
        for other in index.get(norm_title(cand.title), ()):
            if artist_overlap(cand.artist, other.artist):
                pairs.add((cand, other))
    return pairs
