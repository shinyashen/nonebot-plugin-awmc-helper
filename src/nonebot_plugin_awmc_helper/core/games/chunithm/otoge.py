"""otoge-db 中二曲库（``chunithm/data/``）日服基线解析（纯函数，无网络）。

文件口径（zvuc/otoge-db，2026-12-03 实测）：

- ``music-ex.json``：日服现役 1,790 条目 × 71 字段——**id 是字符串数字**（官方
  id，与落雪同空间）；``version`` = 曲初登场代名（22 代）；``lev_*`` 五难度
  标级 / ``lev_*_i`` 定数（**bas/adv 官方不公布，恒空**）/ ``lev_*_designer``
  谱师 / ``lev_*_notes*`` 全难度物量；WE 是**独立条目**（``we_kanji``/``we_star``
  + ``lev_we_*``，id 不与普通条目冲突，同曲多 WE 靠 kanji/star 区分）；
- ``music-ex-intl.json``：国际服在位表（同构，用于 ``intl`` 在位集）；
- ``music-ex-deleted.json``：历下架记录（含 ``deleted_date``；当前删除 =
  记录集 ∖ 现役集）。

「WE 归原曲」（C0 定案）：otoge WE 独立条目经 norm_title 匹配同表非 WE 条目
得宿主 id（融合层挂 :class:`OtogeData.host_of`）；匹配不到宿主的 4 例（宿主
已删或从未以非 WE 形态在役，如 ``GEMINI -M-``）由融合层独立建行。WE 谱身份
键 = otoge（id + we_kanji + we_star），落雪侧经 ``origin_id`` 对齐同宿主。
"""

import re
import unicodedata
from dataclasses import field, dataclass

from .enums import ChuDifficulty
from .models import ChuNotes


def norm_title(title: str) -> str:
    """标题归一（与舞萌侧 ``songdb.norm_title`` 同规则：NFKC + 去空白 + 小写）。

    本包自带同构实现（D1 拆包边界：不 import core 主模块）。
    """
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", title)).lower()


_DIFF_KEYS = ("bas", "adv", "exp", "mas", "ult")
_NOTE_PARTS = ("tap", "hold", "slide", "air", "flick")


def _int_or_none(value) -> int | None:
    if value in (None, "", "-"):
        return None
    try:
        return int(str(value))
    except ValueError:
        return None


def _float_or_none(value) -> float | None:
    if value in (None, "", "-"):
        return None
    try:
        return float(str(value))
    except ValueError:
        return None


@dataclass
class OtogeChart:
    """otoge 谱面（``lev_*`` 字段族解析产物）。"""

    difficulty: ChuDifficulty
    level: str
    """标级串（空串 = 该难度无谱面，调用方跳过）。"""
    level_value: float | None = None
    """定数（bas/adv 恒 None——官方不公布）。"""
    designer: str | None = None
    notes: ChuNotes | None = None
    chart_link: str | None = None
    """sdvx.in 相对谱面路径（``{folder}/{sdvx_id}{diff}``；缺档为 None）。"""


@dataclass
class OtogeEntry:
    """otoge 条目（普通曲或 WE 独立条目）。"""

    id: int
    title: str
    artist: str = ""
    catname: str = ""
    """日文分类（POPS & ANIME / niconico / 東方Project / イロドリミドリ /
    ゲキマイ / ORIGINAL / VARIETY 七类）。"""
    bpm: str = ""
    image: str | None = None
    """官方曲绘哈希名。"""
    version: str = ""
    """初登场代名（``JP_VERSION_ORDER`` 值域）。"""
    date_added: int | None = None
    """日服初收录日 YYYYMMDD。"""
    date_intl_added: int | None = None
    is_new: bool = False
    intl: bool = False
    we_kanji: str | None = None
    we_star: int | None = None
    """WE 条目专属：汉字 + 星级（WE 谱身份键组成部分）。"""
    charts: list[OtogeChart] = field(default_factory=list)

    @property
    def is_we(self) -> bool:
        return bool(self.we_kanji)


@dataclass
class OtogeData:
    """otoge 三文件解析产物（融合层输入）。"""

    entries: dict[int, OtogeEntry]
    """现役条目（含 WE 独立条目）by id。"""
    deleted_ids: set[int]
    """当前删除集（历下架记录 ∖ 现役）。"""
    intl_ids: set[int]
    """国际服在位集（intl 文件条目 id）。"""
    _host_index: dict[str, int] = field(default_factory=dict, repr=False)
    """非 WE 条目 norm_title → id（WE 宿主匹配索引）。"""

    def host_of(self, title: str) -> int | None:
        """WE 条目标题 → 宿主原曲 id（norm_title 精确匹配）；无宿主返回 None。"""
        return self._host_index.get(norm_title(title))


def _parse_charts(item: dict) -> list[OtogeChart]:
    charts: list[OtogeChart] = []
    for idx, key in enumerate(_DIFF_KEYS):
        level = str(item.get(f"lev_{key}") or "")
        if not level:
            continue  # 该难度无谱面（含 Ultima 未实装）
        parts = {
            "total": _int_or_none(item.get(f"lev_{key}_notes")),
            **{
                part: _int_or_none(item.get(f"lev_{key}_notes_{part}"))
                for part in _NOTE_PARTS
            },
        }
        notes = None
        if parts["total"] is not None:
            notes = ChuNotes(
                total=parts["total"],
                **{part: (parts[part] or 0) for part in _NOTE_PARTS},
            )
        charts.append(
            OtogeChart(
                difficulty=ChuDifficulty(idx),
                level=level,
                level_value=_float_or_none(item.get(f"lev_{key}_i")),
                designer=(item.get(f"lev_{key}_designer") or None) or None,
                notes=notes,
                chart_link=(item.get(f"lev_{key}_chart_link") or None) or None,
            )
        )
    # WE 谱（WE 独立条目携带 we_kanji）：判据 = we_kanji 非空而非 lev_we
    # 非空——Random 类 WE 无固定标级（lev_we 缺失），物量字段仍在
    # （2026-12-03 实测 8244-8249），标级空串如实保留
    if item.get("we_kanji"):
        parts = {
            "total": _int_or_none(item.get("lev_we_notes")),
            **{
                part: _int_or_none(item.get(f"lev_we_notes_{part}"))
                for part in _NOTE_PARTS
            },
        }
        notes = None
        if parts["total"] is not None:
            notes = ChuNotes(
                total=parts["total"],
                **{part: (parts[part] or 0) for part in _NOTE_PARTS},
            )
        charts.append(
            OtogeChart(
                difficulty=ChuDifficulty.WORLDS_END,
                level=str(item.get("lev_we") or ""),
                level_value=None,  # WE 无定数（lev_we_i 不存在）
                designer=(item.get("lev_we_designer") or None) or None,
                notes=notes,
                chart_link=(item.get("lev_we_chart_link") or None) or None,
            )
        )
    return charts


def _parse_entry(item: dict) -> OtogeEntry:
    return OtogeEntry(
        id=int(item["id"]),
        title=item.get("title", ""),
        artist=item.get("artist", ""),
        catname=item.get("catname", ""),
        bpm=str(item.get("bpm") or ""),
        image=(item.get("image") or None) or None,
        version=item.get("version", ""),
        date_added=_int_or_none(item.get("date_added")),
        date_intl_added=_int_or_none(item.get("date_intl_added")),
        is_new=item.get("newflag") == "1",
        intl=item.get("intl") == "1",
        we_kanji=(item.get("we_kanji") or None) or None,
        we_star=_int_or_none(item.get("we_star")),
        charts=_parse_charts(item),
    )


def parse_music_ex(
    live: list[dict], intl: list[dict] | None = None, deleted: list[dict] | None = None
) -> OtogeData:
    """三文件解析：现役表 + 国际服在位集 + 删除集。

    任一文件为 None（拉取失败）按空档处理——融合层以「JP 侧本轮缺档」跳过
    JP 字段写入，不回填已有值。
    """
    entries = {entry.id: entry for entry in map(_parse_entry, live or [])}
    host_index = {
        norm_title(entry.title): entry.id
        for entry in entries.values()
        if not entry.is_we and entry.title
    }
    intl_ids = set()
    if intl is not None:
        intl_ids = {int(item["id"]) for item in intl}
    deleted_ids: set[int] = set()
    if deleted is not None:
        # 当前删除 = 历下架记录 ∖ 现役（记录含复活曲，重叠 id 不算已删）
        deleted_ids = {int(item["id"]) for item in deleted} - set(entries)
    return OtogeData(
        entries=entries,
        deleted_ids=deleted_ids,
        intl_ids=intl_ids,
        _host_index=host_index,
    )
