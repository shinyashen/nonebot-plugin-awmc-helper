"""star50（2fRATE）——DX 分数☆驱动的自制 rating（社区 dxscore-tools v3 口径）。

上游 n4f1316/dxscore-tools（本地克隆 ``local/repos/dxscore-tools/``，调研与
口径定案见 ``local/reference/dxscore-tools-notes.md``）。与官方 DX Rating
（达成率驱动、b35+15 配额）不同，本体系用でらっくスコア（DX 分数）取得率
分档驱动：每音符判定给点（CP=3/P=2/G=1，上限=物量×3），衡量全音符精度；
**无新旧谱配额**，纯 top50 平均。仅参考其算法独立实现——上游程序/设计/名称
有版权声明，不搬运其代码与素材。

口径定案（2026-11-29，用户逐项拍板）：

- 三档标准：``5star50``（☆5 まで，默认，``star50`` 为其别名）/``6star50``/
  ``7star50``——超过档位的 ☆ 一律按档位平值计；
- 希少ボーナス（日服全国 DX 分数排行 top100 达成稀缺加成）不适用：国服无
  该统计的数据源；
- 定数用绑定视图口径（国服视图=国服定数，NET=日服定数）；dx_max 由
  maimai_py ``_get_extended`` 填的 ``level_dx_score``（物量五元组×3）给出；
- 段位牌统一 circle 主题 DXRating 色阶牌（LEGEND 12 / RAINBOW 11 / PLATINUM
  10 / GOLD 09 / SILVER 08 / BRONZE 07 / WAKABA 06，每族含 PLUS 共用一号，
  PLUS 加「+」角标）；金(09)以上牌面右缘贴官方星章表示带内位置
  （0-25%→★1 … ≥75%→★4，带宽 0.5，LEGEND 封顶 ★4）；
- 行内 DX 星图标用 0-7 刻度（``stars_of``）：官方素材只有 1-5（游戏口径，
  ``maimai_py._calcuate_dx_star``），☆6/☆7 由渲染层合成「N⭐」（仅 star50 卡，
  其余卡面 dx_star 仍为游戏 1-5 口径不变）；
- dxScore 缺失（None/0）的谱面不参与计算（≠按 0 分摊）、宴谱无 DX 分数天然
  排除、dxScore 超过物量上限的数据不一致行跳过、不足 50 张也 ÷50。
"""

from dataclasses import dataclass

from maimai_py import SongType, ScoreExtend

from ..constants import SERVICE_2FRATE

TOP_N = 50
"""平均参与张数：不足 50 张也 ÷50（防少量高值虚高，上游同款）。"""

STAR_THRESHOLDS = ((7, 100), (6, 99), (5, 97), (4, 95), (3, 93), (2, 90), (1, 85))
"""DX 分数取得率(%) → ☆（上到下判定）。<85% 记 0 不参与计算。"""

RATE_DIVISOR = 100
FRACTION_WEIGHT = 0.5
MAX_BONUS = 0.1
"""单曲 rate＝(定数²×☆整数部＋定数²×☆小数部×0.5)÷100＋上限达成 0.1（v3）。"""

RANKS = (
    ("LEGEND", 12.0),
    ("RAINBOW PLUS", 11.5),
    ("RAINBOW", 11.0),
    ("PLATINUM PLUS", 10.5),
    ("PLATINUM", 10.0),
    ("GOLD PLUS", 9.5),
    ("GOLD", 9.0),
    ("SILVER PLUS", 8.5),
    ("SILVER", 8.0),
    ("BRONZE PLUS", 7.5),
    ("BRONZE", 7.0),
    ("WAKABA", float("-inf")),
)
"""段位表：☆7まで 基准下缘（min 及以上为该段）。段位判定按显示值四舍五入
到小数 3 位（上游口径，与显示对齐）。"""

SHIFT = {5: 1.5, 6: 0.5, 7: 0.0}
"""各档段位阈值相对基准的偏移：☆5 まで 全线 -1.5、☆6 まで -0.5。"""

RANK_BAND_WIDTH = 0.5
"""段位带宽（0.5 一档）：星档按带内位置四分（每 0.125 一星）。"""

LEGEND_STAR_STEP = 0.25
"""LEGEND 星档固定步进（★1 ≥段位下缘、★4 ≥下缘+0.75）。

LEGEND 上方到理论分（cap7 15.85）远超人类可达范围，不按带宽四分；固定
0.25 步进（2026-11-29 用户拍板，NET スコア排行榜 top100 数据佐证见
dxscore-tools-notes.md §6.1）。"""

RANK_PLATES = {
    # 段位 → circle 主题 DXRating 牌相对 mai/pic 路径（09 起金以上牌面右缘有
    # 官方星位，贴 ``UI_CMN_DXRating_Star_NN`` 表示带内位置）。纯色阶梯：
    # LEGEND 12 / RAINBOW 11 / PLATINUM 10 / GOLD 09 / SILVER 08 / BRONZE 07 /
    # WAKABA 06，每族含 PLUS 共用一号——PLUS 仅内部区分（阈值与星档不同），
    # 渲染不加角标（2026-11-29 用户拍板）。
    "LEGEND": "circle/UI_CMN_DXRating_12.png",
    "RAINBOW PLUS": "circle/UI_CMN_DXRating_11.png",
    "RAINBOW": "circle/UI_CMN_DXRating_11.png",
    "PLATINUM PLUS": "circle/UI_CMN_DXRating_10.png",
    "PLATINUM": "circle/UI_CMN_DXRating_10.png",
    "GOLD PLUS": "circle/UI_CMN_DXRating_09.png",
    "GOLD": "circle/UI_CMN_DXRating_09.png",
    "SILVER PLUS": "circle/UI_CMN_DXRating_08.png",
    "SILVER": "circle/UI_CMN_DXRating_08.png",
    "BRONZE PLUS": "circle/UI_CMN_DXRating_07.png",
    "BRONZE": "circle/UI_CMN_DXRating_07.png",
    "WAKABA": "circle/UI_CMN_DXRating_06.png",
}
"""纯色阶梯（12 号仅 circle 目录有，跨主题取图）；09 起（金以上）牌面右缘
有官方星位，贴 ``UI_CMN_DXRating_Star_NN`` 表示带内位置。"""

CAPS = (5, 6, 7)
"""三档标准（☆N まで）。5 为默认（``star50`` = ``5star50`` 别名）。"""


def stars_of(dx_score: int, dx_max: int) -> int:
    """取得率 → ☆（0-7 刻度）。整数乘法比较防浮点误差（上游同款）。"""
    for s, pct in STAR_THRESHOLDS:
        if dx_score * 100 >= dx_max * pct:
            return s
    return 0


def tenths_of(dx_score: int, dx_max: int) -> int:
    """计算用 ☆×10 整数：档内进度 10 段向下取整（☆6 区间 99.48%→64）。"""
    s = stars_of(dx_score, dx_max)
    if s == 0:
        return 0
    pct = dict(STAR_THRESHOLDS)
    hi = pct.get(s + 1)
    if hi is None:  # 最高档（☆7）：无上邻阈值
        return s * 10
    lo = pct[s]
    return s * 10 + (dx_score * 100 - dx_max * lo) * 10 // (dx_max * (hi - lo))


def rate_of(const: float, tenths: int, cap: int) -> float:
    """单曲 rate＝(定数²×整数部＋定数²×小数部×0.5)÷100＋上限达成 0.1。

    ``tenths`` 超过档位上限（cap×10）先截断——cap5/cap6 的「☆7 一律按平值」
    就发生在这一步。
    """
    t = min(tenths, cap * 10)
    whole, frac = divmod(t, 10)
    v = (
        const * const * whole + const * const * (frac / 10) * FRACTION_WEIGHT
    ) / RATE_DIVISOR
    return v + (MAX_BONUS if t >= cap * 10 else 0)


def rank_of(rating: float, cap: int) -> tuple[str, float]:
    """(段名, 段位带下缘)。判定用显示值（四舍五入到小数 3 位，上游口径）。"""
    v = round(rating * 1000) / 1000
    for name, mn in RANKS:
        if v >= mn - SHIFT[cap]:
            return name, mn - SHIFT[cap]
    return "WAKABA", float("-inf")


def star_tier_of(rating: float, band_min: float, *, legend: bool = False) -> int:
    """段位带内位置 → 星档 1-4。

    普通段位：带宽 0.5 四分位（0-25%→★1 … ≥75%→★4）；LEGEND（顶端开放）：
    固定 ``LEGEND_STAR_STEP`` 步进，超过 ★4 区间一律钳 ★4。
    """
    if legend:
        frac = max(0.0, rating - band_min)
        return min(1 + int(frac / LEGEND_STAR_STEP), 4)
    frac = max(0.0, min((rating - band_min) / RANK_BAND_WIDTH, 0.999))
    return 1 + int(frac / 0.25)


@dataclass
class Star50Result:
    """单档 star50 计算结果（``top`` 为入选 ScoreExtend，原行对象）。"""

    cap: int
    rating: float
    rank: str
    band_min: float
    top: list


def compute_star50(scores, cap: int) -> Star50Result:
    """全量成绩行 → 单档 star50（top ``TOP_N`` 平均，不足也 ÷ ``TOP_N``）。

    参与条件：非宴谱、dxScore 非空非零、物量上限非零、dxScore ≤ 上限
    （数据不一致行跳过，上游 cn_test 同款）、定数非空。返回行按 rate 降序。
    """
    if cap not in SHIFT:
        raise ValueError(f"未知 star50 档位：{cap}")
    values = []
    for s in scores:
        if s.type == SongType.UTAGE:
            continue
        if not s.dx_score or not s.level_dx_score or s.level_value is None:
            continue
        if s.dx_score > s.level_dx_score:
            continue
        values.append(
            (rate_of(s.level_value, tenths_of(s.dx_score, s.level_dx_score), cap), s)
        )
    values.sort(key=lambda pair: -pair[0])
    top_pairs = values[:TOP_N]
    rating = sum(v for v, _ in top_pairs) / TOP_N
    rank, band_min = rank_of(rating, cap)
    return Star50Result(
        cap=cap,
        rating=rating,
        rank=rank,
        band_min=band_min,
        top=[s for _, s in top_pairs],
    )


async def star50_card(
    scores,
    cap: int,
    *,
    player_name: str,
    player=None,
    qqid: int | None = None,
    service: str | None = None,
    theme: str,
    view_ids: set[int] | None = None,
) -> bytes:
    """star50 大图装配（业务编排；渲染纯绘制在 ``render.best50``）。

    三档同算（头部主数字=``cap`` 档，称号条=另两档）；入选行的 DX 星改写为
    0-7 刻度（``stars_of``）供 6★/7★ 合成图标——行对象为本次抓取的临时
    数据，不改全局口径（其余卡面 dx_star 仍为游戏 1-5）。

    ``view_ids``：绑定视图规范表的曲目 id 集——成绩行（数据源自带曲库，含
    已删除曲）按视图剔除国服已删曲等不在册条目（与 b50/条件卡同口径）。
    """
    from .render.best50 import star50_bytes

    if view_ids is not None:
        scores = [s for s in scores if s.id in view_ids]
    results = {c: compute_star50(scores, c) for c in SHIFT}
    res = results[cap]
    for s in res.top:
        if s.dx_score and s.level_dx_score:
            s.dx_star = stars_of(s.dx_score, s.level_dx_score) or None
    rate_map = {
        id(s): rate_of(s.level_value, tenths_of(s.dx_score, s.level_dx_score), cap)
        for s in res.top
    }
    label = f"☆6まで {results[6].rating:.2f} + ☆7まで {results[7].rating:.2f}"
    return await star50_bytes(
        player_name,
        res.top,
        star_meta=StarMeta(rating=res.rating, rank=res.rank, band_min=res.band_min),
        label=label,
        player=player,
        qqid=qqid,
        service=service,
        theme=theme,
        sub_of=lambda s: f"{s.level_value:.1f} -> {rate_map[id(s)]:.2f}",
    )


@dataclass
class StarMeta:
    """star50 头部段位牌渲染元数据（渲染层只消费这三个值）。"""

    rating: float
    rank: str
    band_min: float


# ---------------------------------------------------------------------------
# 2fRATE 排行榜查询（ranking.html，2026-12-06 拍板定案见
# dxscore-tools-notes.md §8.3；数据链 = ext.2frate → 本装配层 → 渲染）
# ---------------------------------------------------------------------------


@dataclass
class RankRow(ScoreExtend):
    """排行榜帧行：ScoreExtend 子类 + 渲染临时属性槽。

    帧数据服务端已按公式算完（star/value/rare/estimated），消费方零复算；
    ``rare_bonus`` 希少 chip、``star_est`` 定数缺失星号、``plain_slots``
    无连击/Sync 的灰圆擦除底图标记均为渲染层消费。``rate_value`` 为该行
    单曲 rate——**必须逐行携带**：同一曲的白谱/紫谱可同时入帧（实测
    "Can Do" ST MASTER 13.4 与 Re:MASTER 13.7 同在 top50），按曲名查表会
    互相覆盖（2026-12-06 用户实测白谱行显示成紫谱 rate）。
    """

    __slots__ = ["plain_slots", "rare_bonus", "rate_value", "star_est"]


@dataclass
class RankBoard:
    """榜单视图：过滤后按所选档降序 + 站上位次（竞争排名，同分并列同位次、
    后续跳号——与站上 ranking.html 渲染口径一致）。"""

    cap: int
    entries: list  # [ext.two_frate.RankEntry]（该档有值者，降序）
    positions: list  # 与 entries 等长的站上位次（1 起）


_RATE_ATTR = {5: "rate_cap5", 6: "rate_cap6", 7: "rate_full"}
"""档位 → RankEntry 的 rate 字段（榜单三列，各自独立成榜）。"""


def entry_rate(entry, cap: int) -> float | None:
    """榜单条目在所选档的 rate 值（未登记该档为 None）。"""
    return getattr(entry, _RATE_ATTR[cap])


def board_of(entries, cap: int) -> RankBoard:
    """榜单 → 视图：formulaVersion 取在场最大、constVersion 取最多数（站上
    页面默认视图同款——旧公式/异定数表登记不可比，不混排）→ 按档降序 +
    竞争排名位次。"""
    formula = max((e.raw.get("formulaVersion", "") for e in entries), default="")
    versions: dict[str, int] = {}
    for e in entries:
        v = e.raw.get("constVersion")
        if v:
            versions[v] = versions.get(v, 0) + 1
    version = max(versions, key=lambda k: versions[k]) if versions else None
    attr = _RATE_ATTR[cap]
    rows = [
        e
        for e in entries
        if e.raw.get("formulaVersion") == formula
        and (version is None or e.raw.get("constVersion") == version)
        and isinstance(getattr(e, attr), int | float)
    ]
    rows.sort(key=lambda e: -getattr(e, attr))
    positions = []
    for i, e in enumerate(rows):
        prev = rows[i - 1] if i else None
        tie = prev is not None and getattr(prev, attr) == getattr(e, attr)
        positions.append(positions[-1] if tie else i + 1)
    return RankBoard(cap=cap, entries=rows, positions=positions)


_DIFF_INDEX = {"MASTER": 3, "Re:MASTER": 4}  # 帧侧 diff → song_chart_level.level_id
_DB_KIND = {"ST": "sd", "DX": "dx"}


async def _rank_chart_index() -> dict:
    """规范表 JP 视图曲名索引：``(标题/归一标题, kind, level_id) → [(song_id, 定数)]``。

    dan._song_index 同款 JP 视图口径（SongSheetGroup.version 非空行），额外
    带定数供同名异曲消歧（帧侧 const ±0.6 内命中；帧只给曲名+谱面形状）。
    """
    from sqlmodel import select

    from . import store
    from .songdb import norm_title

    async with store.session() as db:
        songs = {
            row.id: row.title for row in (await db.exec(select(store.SongRow))).all()
        }
        jp_ids = {
            row.song_id
            for row in (await db.exec(select(store.SongSheetGroup))).all()
            if row.version is not None
        }
        levels: dict[tuple, list] = {}
        for row in (await db.exec(select(store.SongChartLevel))).all():
            if row.kind in ("sd", "dx"):
                levels.setdefault((row.song_id, row.kind, row.level_id), []).append(
                    row.level_value
                )
    index: dict[tuple, list] = {}
    for sid, title in songs.items():
        if sid not in jp_ids:
            continue
        for kind in ("sd", "dx"):
            for lid in range(5):
                vals = levels.get((sid, kind, lid))
                if vals:
                    key = (title, kind, lid)
                    index.setdefault(key, []).extend((sid, v) for v in vals)
                    nkey = (norm_title(title), kind, lid)
                    index.setdefault(nkey, []).extend((sid, v) for v in vals)
    return index


async def rank_frame_rows(frame: list[dict], index: dict) -> list[RankRow]:
    """排行榜帧 → 渲染行：曲名+谱面形状+定数解析规范表 id（JP 视图）。

    未命中 id 置 0（封面落占位灰图链）；大数字槽放 **DX 分取得率**
    （API 无官方达成率且不可由 DX 分反推，图前文案由指令层固定说明）；
    ``dx_star`` 取帧 star 截整（与 :func:`stars_of` 同口径，供 6★/7★ 合成）。
    """
    from maimai_py import LevelIndex

    from .songdb import norm_title

    def _resolve(t: dict) -> int:
        kind = _DB_KIND[t["kind"]]
        lid = _DIFF_INDEX.get(t["diff"])
        if lid is None:
            return 0
        for key in ((t["name"], kind, lid), (norm_title(t["name"]), kind, lid)):
            for sid, ds in index.get(key, ()):
                if abs(ds - t["const"]) <= 0.6:
                    return sid
        return 0

    rows = []
    for t in frame:
        row = RankRow(
            id=_resolve(t),
            level=t.get("level") or "",
            level_index=LevelIndex.MASTER
            if t["diff"] == "MASTER"
            else LevelIndex.ReMASTER,
            achievements=round(t["score"] / t["max"] * 100, 4) if t["max"] else None,
            fc=None,
            fs=None,
            dx_score=t["score"],
            dx_rating=None,
            play_count=None,
            play_time=None,
            # 帧无官方档位，评级徽章槽留空（不伪造档位）；模型标注非 Optional
            # 但运行时容忍 None（Score._compare 判 None 同款），渲染按 None 跳过
            rate=None,  # type: ignore[reportArgumentType]
            type=SongType.DX if t["kind"] == "DX" else SongType.STANDARD,
            title=t["name"],
            level_value=t["const"],
            level_dx_score=t["max"],
            dx_star=int(t["star"]) if t.get("star") is not None else None,
            version=25500,
        )
        row.rare_bonus = t.get("rare") or 0
        row.star_est = bool(t.get("estimated"))
        row.plain_slots = True
        row.rate_value = t["value"]
        rows.append(row)
    return rows


async def rank50_card(
    entry,
    frame: list[dict],
    cap: int,
    pos: int,
    *,
    tied: bool = False,
    theme: str,
) -> bytes:
    """排行榜卡装配（渲染预览轮逐项拍板，2026-12-06）。

    ``entry`` 为榜单条目、``frame`` 为其三帧中与 ``cap`` 对应的那一帧、
    ``pos`` 为站上位次。称号条「☆Nまで 第X位」（只放榜别名次）+并列标注；
    头像取榜单 icon（NET 官方直链，失败落默认素材链）；官方段位/クラス
    徽章槽留空（plain_header）；页脚 Data from 2fRATE（service=2frate）。
    """
    from .ext import two_frate
    from .render.best50 import star50_bytes

    if cap not in SHIFT:
        raise ValueError(f"未知 star50 档位：{cap}")
    rating = getattr(entry, _RATE_ATTR[cap])
    rank, band_min = rank_of(rating, cap)
    rows = await rank_frame_rows(frame, await _rank_chart_index())

    def sub_of(s: RankRow) -> str:
        # 单曲 rate 两位小数：自有 star50 卡定稿口径（三位怼上右侧 DX 分）
        return f"{s.level_value:.1f}{'*' if s.star_est else ''} -> {s.rate_value:.2f}"

    return await star50_bytes(
        entry.name,
        rows,
        star_meta=StarMeta(rating=rating, rank=rank, band_min=band_min),
        label=f"☆{cap}まで 第{pos}位" + ("（并列）" if tied else ""),
        icon_image=await two_frate.fetch_player_icon(entry.icon or ""),
        service=SERVICE_2FRATE,
        theme=theme,
        sub_of=sub_of,
        plain_header=True,
    )
