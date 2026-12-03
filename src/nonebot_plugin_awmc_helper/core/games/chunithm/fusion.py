"""中二规范表融合管线（纯函数，无网络/无存储）：落雪 CN 主源 ∪ otoge-db JP 基线。

对标舞萌侧 ``core/songdb`` 的组织，但按 D12 **区服独立建模**：

- 表集存**并集**：CN 视图（落雪 1,466 曲）∪ JP 基线（otoge 现役 1,790 条目），
  JP-only 曲以 ``version_cn=None`` 入表（对标舞萌「null = 国服未上线」）；
- **CN/JP 版本双轨**：``version_cn`` = 落雪数字批次码、``version_jp`` = otoge
  初登场代名——不推导、不换算（两轨独立推进，2026-12-03 对拍实证）；
- **WE 归原曲**：落雪 WE 谱天然挂原曲条目（``origin_id``）；otoge WE 独立
  条目经宿主匹配（norm_title）挂宿主 id，同 kanji 已有落雪行时跳过（CN 主源
  数据为准），无宿主的独立成行；
- **单源失败跳过该源贡献**：``lxns=None``（CN 主源缺档）整轮放弃（主源缺席
  无法保证表完整性）；``otoge=None`` 仅跳过 JP 字段，CN 行照常重建——JP 字段
  保留库内旧值（快照降级语义，对标舞萌「只让列从空变满」）。

产物 :class:`ChuSongData`/`ChuChartData` 为**表行中间结构**（字段 = store 表
列语义），core 侧胶水逐字段转 SQLModel 行；API 形态视图（CN）经
:func:`to_cn_view` 物化。
"""

import json
import hashlib
from dataclasses import field, dataclass

from .enums import ChuDifficulty
from .otoge import OtogeData, OtogeEntry
from .models import ChuSong, ChuChart, ChuNotes


@dataclass
class ChuChartData:
    """``chu_chart`` 表行中间结构（谱面级）。

    PK = ``(song_id, difficulty, we_kanji)``：``we_kanji`` 参与主键以区分同宿主
    多张 WE 谱（otoge 实测 random×6 等同曲多 WE），非 WE 谱恒空串。
    """

    song_id: int
    difficulty: ChuDifficulty
    we_kanji: str = ""
    level: str = ""
    level_value: float | None = None
    note_designer: str | None = None
    version_cn: int | None = None
    """CN 批次版本码（落雪谱面级 ``version``；JP 来源行 None）。"""
    release_date_cn: int | None = None
    """国服上线日 YYYYMMDD（落雪谱面级 ``release_date``）。"""
    notes: ChuNotes | None = None
    star: int | None = None
    """WE 星级。"""
    origin_id: int | None = None
    """WE 归原曲展示的原曲 id（落雪 ``origin_id``；otoge 侧经宿主匹配同值）。"""


@dataclass
class ChuSongData:
    """``chu_song`` 表行中间结构（曲级，CN/JP 双轨字段并存）。"""

    id: int
    title: str
    artist: str
    bpm: str = ""
    genre_cn: str | None = None
    """分类（CN 口径 = 落雪中文译名；JP-only 行 None）。"""
    genre_jp: str | None = None
    """分类（JP 口径 = otoge catname 日文原值）。"""
    image: str | None = None
    """官方曲绘哈希名（otoge）。"""
    version_cn: int | None = None
    """CN 批次版本码；None = 国服未收录（JP-only）。"""
    version_jp: str | None = None
    """JP 初登场代名；None = 日服已删/otoge 缺档。"""
    date_cn: int | None = None
    """国服上线日 YYYYMMDD。"""
    date_jp: int | None = None
    """日服初收录日 YYYYMMDD（otoge ``date_added``）。"""
    is_new: bool = False
    """otoge ``newflag``（日服当前版本新曲标记）。"""
    intl: bool = False
    """国际服在位（otoge）。"""
    locked: bool = False
    """落雪 locked（B50 不可入）。"""
    rights: str | None = None
    map: str | None = None
    charts: list[ChuChartData] = field(default_factory=list)

    @property
    def is_cn(self) -> bool:
        return self.version_cn is not None

    @property
    def is_jp(self) -> bool:
        return self.version_jp is not None


def _date_int(value: str | None) -> int | None:
    """落雪 ``YYYY-MM-DD`` → YYYYMMDD int（None/非规形态返回 None）。"""
    if not value:
        return None
    parts = value.split("-")
    if len(parts) != 3:
        return None
    try:
        return int("".join(parts))
    except ValueError:
        return None


def _chart_from_lxns(chart: ChuChart) -> ChuChartData:
    return ChuChartData(
        song_id=0,  # 占位（fuse 内统一改写为曲 id）
        difficulty=chart.difficulty,
        we_kanji=chart.kanji or "",
        level=chart.level,
        level_value=chart.level_value or None,
        note_designer=chart.note_designer or None,
        version_cn=chart.version,
        release_date_cn=_date_int(chart.release_date),
        notes=chart.notes,
        star=chart.star,
        origin_id=chart.origin_id,
    )


def fuse(lxns: list[ChuSong] | None, otoge: OtogeData | None) -> dict[int, ChuSongData]:
    """融合入口：CN 主源（落雪）+ JP 基线（otoge）→ ``{song_id: ChuSongData}``。

    - ``lxns=None``：CN 主源缺档，整体返回 ``{}``（无法保证表完整性，调用方
      保留库内现状＝快照降级）；
    - ``otoge=None``：JP 侧本轮缺档，只重建 CN 行（JP 字段留空待下次补齐——
      调用方不该在缺档时用本产物整表覆盖，见 ``core.chunithm_db`` 写库策略）。
    """
    catalog: dict[int, ChuSongData] = {}
    if lxns is None:
        return catalog
    # 第一遍：普通条目建行（普通谱 difficulty 0–4 归条目自身 id）
    we_items: list[ChuSong] = []
    for song in lxns:
        normal = [c for c in song.difficulties if not c.is_we]
        if normal:
            row = ChuSongData(
                id=song.id,
                title=song.title,
                artist=song.artist,
                bpm=str(song.bpm),
                genre_cn=song.genre,
                version_cn=song.version,
                date_cn=_date_int(song.release_date),
                locked=song.locked,
                rights=song.rights,
                map=song.map,
            )
            for chart in normal:
                data = _chart_from_lxns(chart)
                data.song_id = song.id
                row.charts.append(data)
            catalog[song.id] = row
        # WE 谱延后归挂（第二遍，需先建好全部原曲行）
        if any(c.is_we for c in song.difficulties):
            we_items.append(song)
    for song in we_items:
        _attach_lxns_we(catalog, song)

    if otoge is not None:
        _apply_otoge(catalog, otoge)
    return catalog


def _attach_lxns_we(catalog: dict[int, ChuSongData], song: ChuSong) -> None:
    """落雪 WE 条目（id≥8000 独立条目、恒单张 WE 谱）归挂原曲。

    WE 的定位 = 中二的「宴谱」（用户口径 2026-12-03）：独立 id 段 ↔ 舞萌 6 位
    diff_id、归宿主展示 ↔ 宴折基曲、kanji+star ↔ 宴汉字标级；行为语义（搜索
    域排除、不计 rating、别名挂宿主、轮换快照口径）在 C1+ 按舞萌宴谱先例对齐。

    ``origin_id`` 即原曲 id（52/52 实测全带）：原曲行已在（普通条目先建）
    则挂上；原曲未收录国服（4/52 实测，如 id 242）→ 以 WE 条目元数据建原曲
    行（title/artist/genre/bpm 与原曲一致，落雪实测无独立变形）。WE 条目自身
    id（8xxx）不建行——谱面已归原曲，条目无独立信息。
    """
    for chart in song.difficulties:
        if not chart.is_we:
            continue
        target_id = chart.origin_id if chart.origin_id is not None else song.id
        row = catalog.get(target_id)
        if row is None:
            # 原曲未收录国服：WE 条目元数据即原曲元数据（落雪口径）
            row = ChuSongData(
                id=target_id,
                title=song.title,
                artist=song.artist,
                bpm=str(song.bpm),
                genre_cn=song.genre,
                version_cn=song.version,
                date_cn=_date_int(song.release_date),
            )
            catalog[target_id] = row
        kanji = chart.kanji or ""
        if any(
            c.difficulty == ChuDifficulty.WORLDS_END and c.we_kanji == kanji
            for c in row.charts
        ):
            continue
        data = _chart_from_lxns(chart)
        data.song_id = target_id
        row.charts.append(data)


def _apply_otoge(catalog: dict[int, ChuSongData], otoge: OtogeData) -> None:
    """otoge JP 基线并入：交集回填 JP 字段、独有建 JP 行、WE 归宿主。"""
    for entry in otoge.entries.values():
        if entry.is_we:
            _apply_otoge_we(catalog, otoge, entry)
            continue
        row = catalog.get(entry.id)
        if row is None:
            # JP-only 曲（国服未收录）：建行，CN 列全 None
            row = ChuSongData(
                id=entry.id,
                title=entry.title,
                artist=entry.artist,
                bpm=entry.bpm,
                genre_jp=entry.catname or None,
                image=entry.image,
                version_jp=entry.version or None,
                date_jp=entry.date_added,
                is_new=entry.is_new,
                intl=entry.intl,
            )
            for chart in entry.charts:
                row.charts.append(
                    ChuChartData(
                        song_id=row.id,
                        difficulty=chart.difficulty,
                        level=chart.level,
                        level_value=chart.level_value,
                        note_designer=chart.designer,
                        notes=chart.notes,
                    )
                )
            catalog[entry.id] = row
        else:
            # 交集曲：只回填 JP 字段，CN 数据不动（只让列从空变满）
            row.genre_jp = row.genre_jp or (entry.catname or None)
            row.image = row.image or entry.image
            row.version_jp = row.version_jp or (entry.version or None)
            row.date_jp = row.date_jp or entry.date_added
            row.is_new = row.is_new or entry.is_new
            row.intl = row.intl or entry.intl
            # JP 谱面行（落雪没有的难度，如 otoge 有 Ultima 而落雪未同步）：
            # 按 (difficulty) 补 CN 缺席的谱面；已有难度以 CN 数据为准不覆盖
            present = {c.difficulty for c in row.charts}
            for chart in entry.charts:
                if chart.difficulty in present:
                    continue
                row.charts.append(
                    ChuChartData(
                        song_id=row.id,
                        difficulty=chart.difficulty,
                        level=chart.level,
                        level_value=chart.level_value,
                        note_designer=chart.designer,
                        notes=chart.notes,
                    )
                )


def _apply_otoge_we(
    catalog: dict[int, ChuSongData], otoge: OtogeData, entry: OtogeEntry
) -> None:
    """otoge WE 独立条目 → 宿主匹配归原曲；无宿主独立成行。"""
    kanji = entry.we_kanji or ""
    host_id = otoge.host_of(entry.title)
    if host_id is not None:
        row = catalog.get(host_id)
        if row is not None and any(
            c.difficulty == ChuDifficulty.WORLDS_END and c.we_kanji == kanji
            for c in row.charts
        ):
            return  # 同宿主同 kanji 已有（落雪 CN 主源数据为准）
    elif any(
        c.difficulty == ChuDifficulty.WORLDS_END and c.we_kanji == kanji
        for r in catalog.values()
        for c in r.charts
    ):
        # 宿主匹配失败但落雪已将该 kanji 的 WE 归挂（落雪 origin_id 直接指原曲，
        # 宿主索引缺失不代表谱面缺失）→ 以 CN 数据为准，不重复建行
        return
    if host_id is None:
        # 宿主缺失且 CN 侧亦无此谱（宿主已删/从未以非 WE 形态在役，实测 4 例）：
        # 独立建 JP 行，song_id = WE 条目自身 id（身份键 otoge id+kanji+star
        # 仍可定位）
        row = ChuSongData(
            id=entry.id,
            title=entry.title,
            artist=entry.artist,
            bpm=entry.bpm,
            genre_jp=entry.catname or None,
            image=entry.image,
            version_jp=entry.version or None,
            date_jp=entry.date_added,
            intl=entry.intl,
        )
        row.charts.extend(
            ChuChartData(
                song_id=row.id,
                difficulty=chart.difficulty,
                we_kanji=kanji,
                level=chart.level,
                level_value=chart.level_value,
                note_designer=chart.designer,
                notes=chart.notes,
                star=entry.we_star,
                origin_id=None,
            )
            for chart in entry.charts
        )
        catalog[entry.id] = row
        return
    row = catalog.get(host_id)
    if row is None:
        # 宿主仅 JP 在役（JP-only）：建宿主行再挂 WE（谱面数据来自 otoge）
        host = otoge.entries[host_id]
        row = ChuSongData(
            id=host.id,
            title=host.title,
            artist=host.artist,
            bpm=host.bpm,
            genre_jp=host.catname or None,
            image=host.image,
            version_jp=host.version or None,
            date_jp=host.date_added,
            is_new=host.is_new,
            intl=host.intl,
        )
        for chart in host.charts:
            row.charts.append(
                ChuChartData(
                    song_id=row.id,
                    difficulty=chart.difficulty,
                    level=chart.level,
                    level_value=chart.level_value,
                    note_designer=chart.designer,
                    notes=chart.notes,
                )
            )
        catalog[host_id] = row
    we_chart = next(
        (c for c in entry.charts if c.difficulty == ChuDifficulty.WORLDS_END), None
    )
    if we_chart is None:
        return
    row.charts.append(
        ChuChartData(
            song_id=host_id,
            difficulty=ChuDifficulty.WORLDS_END,
            we_kanji=kanji,
            level=we_chart.level,
            level_value=we_chart.level_value,
            note_designer=we_chart.designer,
            notes=we_chart.notes,
            star=entry.we_star,
            origin_id=host_id,
        )
    )


# ---------------------------------------------------------------------------
# 视图物化与指纹
# ---------------------------------------------------------------------------


def _date_str(value: int | None) -> str | None:
    """YYYYMMDD int → 落雪 ``YYYY-MM-DD`` 形态（视图物化用）。"""
    if not value:
        return None
    text = str(value)
    if len(text) != 8:
        return None
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def to_cn_view(catalog: dict[int, ChuSongData]) -> list[ChuSong]:
    """CN 运行时视图物化（``version_cn`` 非空的曲 → 落雪口径 ``ChuSong``）。

    谱面只取 ``version_cn`` 非空的行（otoge 先发谱面不混入 CN 视图）；JP-only
    曲不物化（C1 日服 fallback 走 JP 视图，届时另立物化函数）。
    """
    songs: list[ChuSong] = []
    for row in sorted(catalog.values(), key=lambda r: r.id):
        if not row.is_cn:
            continue
        charts = [
            ChuChart(
                difficulty=c.difficulty,
                level=c.level,
                level_value=c.level_value or 0.0,
                note_designer=c.note_designer or "",
                version=c.version_cn or 0,
                release_date=_date_str(c.release_date_cn),
                notes=c.notes,
                origin_id=c.origin_id,
                kanji=c.we_kanji or None,
                star=c.star,
            )
            for c in row.charts
            if c.version_cn is not None
        ]
        songs.append(
            ChuSong(
                id=row.id,
                title=row.title,
                artist=row.artist,
                genre=row.genre_cn or "",
                bpm=row.bpm,
                version=row.version_cn or 0,
                release_date=_date_str(row.date_cn),
                locked=row.locked,
                rights=row.rights,
                map=row.map,
                difficulties=charts,
            )
        )
    return songs


def fingerprint(catalog: dict[int, ChuSongData]) -> str:
    """规范表内容指纹（重建失效键；dataclass 全量递归序列化，ChuNotes 经
    ``default`` 兜底——pydantic 模型不参与 ``asdict`` 递归）。"""
    from dataclasses import asdict

    payload = json.dumps(
        [asdict(row) for row in sorted(catalog.values(), key=lambda r: r.id)],
        ensure_ascii=False,
        sort_keys=True,
        default=_json_default,
    )
    return hashlib.md5(payload.encode()).hexdigest()


def _json_default(obj):
    if isinstance(obj, ChuNotes):
        return obj.model_dump()
    raise TypeError(f"不可序列化类型：{type(obj)!r}")
