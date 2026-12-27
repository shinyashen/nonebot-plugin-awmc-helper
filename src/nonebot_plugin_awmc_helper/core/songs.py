"""曲库服务：预热/定时刷新/查询代理/随机/别名索引/快照降级。

- 全部查询接口都是异步可等待的（``ensure_loaded`` 之后再读缓存）；
- 别名索引由本服务自维护（柚子别名 + 本地 DB 别名热合并），
  不依赖 maimai-py 内部 aliases 缓存，断网降级时依然可用；
- 每次刷新成功后把曲库+别名快照例行写入 ``kv_cache``（store），
  启动拉取失败时降级为上次快照，不阻塞 bot 启动。
"""

import time
import random as _random
import asyncio
from typing import Any
from datetime import datetime
from dataclasses import asdict, fields

from nonebot import logger, get_driver
from maimai_py import (
    Song,
    Genre,
    SongType,
    LevelIndex,
    MaimaiSongs,
    SongDifficulty,
    DivingFishProvider,
)
from maimai_py.models import SongDifficulties, SongDifficultyUtage
from nonebot_plugin_apscheduler import scheduler

from . import store, utils, songdb
from .client import client, lxns_provider, yuzu_provider
from .songdb import Scope
from ..config import plugin_config
from .provider import (
    ALIAS_SOURCES,
    AwmcSongProvider,
    ListSongProvider,
    AwmcAliasProvider,
    songs_list_digest,
)
from ..constants import (
    DX_ID_OFFSET,
    UTAGE_ID_BASE,
    CHART_TYPE_BY_PREFIX,
    root_song_id,
    normalize_text,
    strip_chart_prefix,
)
from ..text_norm import han_skeleton, title_match_tier

SNAPSHOT_KEY = "songs_snapshot"
CN_POLL_STATE_KEY = "cn_poll_state"

# 重建 warnings 落日志的截断上限（完整清单在 refresh_all 返回值里，日志只提示前几条）
_WARNINGS_LOG_MAX = 20

# 曲库数据源组合（2026-09-22 数据入口统一，设计稿 §5.4）：
# 曲库由规范表构造（CN 列；国服定数按 §5.3 推导、version_cn 为空的组不可见，
# 等价于原落雪 disabled 过滤）；别名走柚子；曲线（拟合定数/分布）走水鱼
# chart_stats。规范表重建后 provider 指纹变化 → maimai_py 自动重建缓存。
_SONG_PROVIDER = AwmcSongProvider(scope="cn")
_ALIAS_PROVIDER = AwmcAliasProvider(yuzu_provider, lxns_provider)
_CURVE_PROVIDER = DivingFishProvider()
"""曲线 provider：上游原生实例（fc_dist 解析已随 1.6.0/PR #64 修复）。曲线是
增强数据，拉取失败由 :meth:`SongService.load` 降级为无曲线重载，不影响曲库
可用性——不在这里包异常，因为曲线与曲表同处 configure 的一个 gather。"""


def _convert_curve_dict(curve: dict[str, Any] | None) -> None:
    """就地转换 asdict 出的 CurveObject：sample 字典的键是 RateType/FCType 枚举。"""
    if curve is None:
        return
    curve["rate_sample_size"] = {
        k.value: v for k, v in curve["rate_sample_size"].items()
    }
    curve["fc_sample_size"] = {k.value: v for k, v in curve["fc_sample_size"].items()}


def song_to_dict(song: Song) -> dict[str, Any]:
    """Song → 可 JSON 序列化的 dict（枚举转值）。"""
    data = asdict(song)
    data["genre"] = song.genre.value
    for diff in data["difficulties"]["standard"] + data["difficulties"]["dx"]:
        diff["type"] = diff["type"].value
        diff["level_index"] = diff["level_index"].value
        _convert_curve_dict(diff["curve"])
    data["difficulties"]["utage"] = []
    for u in song.get_difficulties(SongType.UTAGE):
        ud = asdict(u)
        ud["type"] = u.type.value
        ud["level_index"] = u.level_index.value
        _convert_curve_dict(ud["curve"])
        data["difficulties"]["utage"].append(ud)
    data["aliases"] = song.aliases or []
    return data


def _diff_from_dict(d: dict[str, Any]) -> SongDifficulty:
    cls = SongDifficultyUtage if d["type"] == SongType.UTAGE.value else SongDifficulty
    kwargs = {
        f.name: d[f.name] for f in fields(cls) if f.name in d and f.name != "curve"
    }
    kwargs["type"] = SongType(d["type"])
    kwargs["level_index"] = LevelIndex(d["level_index"])
    kwargs["curve"] = None  # 快照仅用于查询降级，曲线数据不回填
    # 双人谱物量不参与快照回填（仅降级查询用）
    if "buddy_notes" in kwargs:
        kwargs["buddy_notes"] = None
    return cls(**kwargs)


def song_from_dict(d: dict[str, Any]) -> Song:
    """dict → Song（快照反序列化；宴会谱重建为 SongDifficultyUtage）。"""
    diffs = d["difficulties"]
    difficulties = SongDifficulties(
        standard=[_diff_from_dict(x) for x in diffs["standard"]],
        dx=[_diff_from_dict(x) for x in diffs["dx"]],
        utage=[
            x
            for x in (_diff_from_dict(y) for y in diffs["utage"])
            if isinstance(x, SongDifficultyUtage)
        ],
    )
    return Song(
        id=d["id"],
        title=d["title"],
        artist=d["artist"],
        genre=Genre(d["genre"]),
        bpm=d["bpm"],
        map=d.get("map"),
        version=d["version"],
        rights=d.get("rights"),
        aliases=d.get("aliases") or [],
        disabled=d.get("disabled", False),
        difficulties=difficulties,
    )


def prefer_type_from_raw_id(raw_id: int) -> SongType | None:
    """查分器 id 形状 → 卡片主类型：≤4 位 SD、5 位 DX；6 位宴不指定偏好。

    数字查询（minfo/id 指令等）按用户输入的 id 形状推断其指向的谱面类型；
    供 music_query / score_query 共用（原 music_query._prefer_from_raw_id 下沉）。
    ``SongType._from_id`` 的宴分支映射为 None（宴条目按 diff_id 定位，
    无主类型偏好）。
    """
    song_type = SongType._from_id(raw_id)
    return None if song_type == SongType.UTAGE else song_type


def utage_diff_of(song: Song, diff_id: int) -> "SongDifficultyUtage | None":
    """曲目 → 指定 diff_id 的**该张**宴谱（isinstance 口径，未命中 None）。

    按机台内部 id 定位宴谱的单一实现：宿主曲可能挂多张宴谱（复刻活动），
    遍历 ``difficulties.utage`` 以 ``SongDifficultyUtage`` 精确比对 diff_id；
    core（songs/chart_card）与各调用方共用本函数，勿再各写 next/getattr 版本。
    """
    return next(
        (
            d
            for d in song.get_difficulties(SongType.UTAGE)
            if isinstance(d, SongDifficultyUtage) and d.diff_id == diff_id
        ),
        None,
    )


def utage_diff_by_kanji(song: Song, kanji: str) -> "SongDifficultyUtage | None":
    """曲目 → 指定 kanji 的**该张**宴谱（NET 记录 kanji 对位用，未命中 None）。

    kanji 是官方对同宿主多张宴谱的区分标识（记录页无 6 位 diff_id 可入手，
    如 NET 记录「[蛸]チルノの…」）；与 :func:`utage_diff_of` 并列的精确比对
    单源。
    """
    return next(
        (
            d
            for d in song.get_difficulties(SongType.UTAGE)
            if isinstance(d, SongDifficultyUtage) and d.kanji == kanji
        ),
        None,
    )


def _alias_lookup(
    index: dict[str, set[int]], alias: str, extra_prefixes: set[str]
) -> "tuple[set[int], tuple[str, str, str] | None]":
    """别名索引「精确查 → 未命中剥一层谱面前后缀重查」的共用骨架。

    ``index`` 由调用方喂各自视图（CN 运行时索引 / JP 合并库索引）；返回
    ``(命中 id 集, 剥离结果)``——重查未命中时 id 集为空、剥离结果原样返回，
    是否作为 strip_info 交给上层由视图语义决定（CN 侧丢弃、JP 侧保留供
    ``entries_for_name`` 的宴关键词兜底）。
    """
    ids = index.get(normalize_text(alias), set())
    stripped = None if ids else strip_chart_prefix(alias, extra_prefixes=extra_prefixes)
    if stripped:
        ids = index.get(normalize_text(stripped[0]), set())
    return ids, stripped


ChartEntry = tuple[int, Song, "SongType | None"]
"""谱面类型条目：(展示 id, 宿主曲, 卡片主类型偏好)；宴条目偏好为 None。"""


def chart_entries(song: Song) -> list[ChartEntry]:
    """曲目 → 谱面类型条目（NB 双条目语义的单一事实来源）。

    - SD 条目 id = 曲 id、DX 条目 id = 曲 id + 10000（查分器 id 形状）；
    - 宴条目 id = 6 位机台内部 diff_id、主类型偏好 None（按 diff_id 定位该张），
      按 diff_id 升序。

    ``SongService.available_ids`` 与查歌侧条目展开均由本函数派生；曲级展示 id
    （``constants.display_song_id``）与卡片代表 id（``nb_chart._display_card_id``）
    属各自特例，另有单源。
    """
    entries: list[ChartEntry] = []
    if song.difficulties.standard:
        entries.append((song.id, song, SongType.STANDARD))
    if song.difficulties.dx:
        # 根 id + DX_ID_OFFSET 与 maimai_py ``Song.get_divingfish_id`` /
        # constants ``chart_display_id`` 的 DX 值同源；不直调该 API 是因
        # DX 组缺 BASIC 谱时按 LevelIndex(0) 查找会抛 ValueError
        entries.append((song.id + DX_ID_OFFSET, song, SongType.DX))
    entries.extend(
        sorted(
            (
                (d.diff_id, song, None)
                for d in song.get_difficulties(SongType.UTAGE)
                if isinstance(d, SongDifficultyUtage)
            ),
            key=lambda e: e[0],
        )
    )
    return entries


def chart_entries_many(songs: "list[Song]") -> list[ChartEntry]:
    """多曲 → 谱面类型条目平铺：保持曲目顺序，单曲内按 ``chart_entries`` 语义。

    查歌侧条目展开（别名/搜索命中列表）的单一派生入口。
    """
    return [entry for song in songs for entry in chart_entries(song)]


def _prefix_priority_songs(
    songs: "list[Song]", strip_info: "tuple[str, str, str] | None"
) -> "list[Song]":
    """谱面前缀指向性收口：标准/标/DX 前缀 + 候选恰一首双类型曲 → 只留该曲。

    用户写标准/DX 前缀（含 dx/标准 后缀形态）就是为了区分双谱曲
    （2026-12-01 定案，别名层与条目层各查询链共用）：多曲命中里只有一首
    标准/DX 双类型时，前缀只对它有区分意义、必是用户目标，单类型曲不可
    能是前缀目标；无双类型或 ≥2 首双类型（指向不明）时原样返回，维持
    「列 id 让用户指定」流程。宴/汉字前缀由 ``entries_for_name`` 的宴分支
    单独处理，不经本函数。
    """
    if strip_info is None or len(songs) < 2:
        return songs
    if CHART_TYPE_BY_PREFIX.get(strip_info[1].lower()) is None:
        return songs
    dual = [s for s in songs if s.difficulties.standard and s.difficulties.dx]
    return [dual[0]] if len(dual) == 1 else songs


def _exact_first(songs: "list[Song]", kw: str, han_kw: str = "") -> "list[Song]":
    """标题归一全等 > 骨架全等 > 归一子串 > 骨架子串，同档按 id 升序。"""

    def key(song: Song) -> tuple[int, int]:
        tier = title_match_tier(
            normalize_text(song.title),
            kw,
            han_skeleton(song.title),
            han_kw,
        )
        return (4 if tier is None else tier, song.id)

    return sorted(songs, key=key)


def list_jp_note(flags: list[bool]) -> str:
    """多结果列表的日服限定说明：混合列表与全日服列表措辞不同。"""
    if not any(flags):
        return ""
    return "列表中曲目均为日服限定歌曲" if all(flags) else "列表中包含日服限定歌曲"


SINGLE_JP_NOTE = "此歌曲为日服限定"
"""单曲卡面的日服限定标注单源：查歌卡经 chart_card 再导出为 ``JP_ONLY_NOTE``
消费（「是什么歌」系回复），random_song 直连本名；勿再各持一份副本。"""


def chart_of_color(
    song: Song, level_index: "LevelIndex", *, prefer: "SongType" = SongType.DX
):
    """指定难度的谱面对象：优先 ``prefer`` 侧、缺失回退另一侧（查分语境惯例
    DX 优先；提示文案语境传 ``prefer=SongType.STANDARD``）。两侧都无返回
    None。"""
    fallback = SongType.STANDARD if prefer == SongType.DX else SongType.DX
    return song.get_difficulty(prefer, level_index) or song.get_difficulty(
        fallback, level_index
    )


async def cn_song_map(songs: "list[Song]") -> dict[int, Song | None]:
    """根 id → 国服视图曲对象（国服无此曲为 None）：逐曲「日服限定」判定的共用查询。

    同根曲的多个条目（SD/DX）共用一次查询；命中曲回取国服对象用于定数口径/
    封面/B50 一致。查歌列表/日服 fallback 列表/查分 minfo 条目列表的逐曲标注
    与国服回取均由此派生（``flags = [m[s.id] is None for s in songs]``）。
    """
    unique_ids = {s.id for s in songs}
    hits = await asyncio.gather(*(song_service.by_id(i) for i in unique_ids))
    return dict(zip(unique_ids, hits))


def entries_list_text(
    entries: list[ChartEntry],
    flags: list[bool],
    *,
    hint: str,
    limit: int | None = None,
) -> str:
    """谱面条目列表文本（查歌「是什么歌」/ 查分 minfo 的歧义提示共用格式）。

    双谱曲（或关键词命中多曲）无法唯一确定要出哪张谱面卡时列出 id 让用户指定：
    ``hint`` 为末行完整提示句（各指令自填「id xxxxx」/「minfo <ID>」）；
    ``limit`` 截断条目数（超出时表头注明总数），日服限定按 flags 逐条标注。
    """
    shown = entries if limit is None else entries[:limit]
    omitted = "" if len(shown) == len(entries) else f"（以下仅列出前 {len(shown)} 个）"
    lines = [f"找到{len(entries)}个谱面：{omitted}"]
    lines += [
        f"{eid}：{s.title}{'（日服限定）' if f else ''}"
        for (eid, s, _), f in zip(shown, flags)
    ]
    lines.append(hint)
    if note := list_jp_note(flags[: len(shown)]):
        lines.append(note)
    return "\n".join(lines)


async def entries_list_with_flags(
    entries: list[ChartEntry], *, hint: str, limit: int | None = None
) -> str:
    """逐条日服限定标注的列表文本：``cn_song_map`` 建标注 + entries_list_text
    的三行式单源包装（查分 ginfo/minfo、查分线多命中等指令共用——此前各指令
    自建 map/flags 曾与 core 格式漂移）。只收「列表文本」场景；需另用 cn 对象
    或 flags 做后续判定的调用方保持自建。"""
    cn_songs = await cn_song_map([s for _, s, _ in entries])
    flags = [cn_songs[s.id] is None for _, s, _ in entries]
    return entries_list_text(entries, flags, hint=hint, limit=limit)


class SongService:
    """曲库服务单例（见模块级 ``song_service``）。"""

    def __init__(self) -> None:
        self._ready = asyncio.Event()
        # 别名索引：归一化别名 → 曲目 id 集合（三源合并，同名可对应多曲）
        self._alias_index: dict[str, set[int]] = {}
        # 宴谱汉字集（前缀剥离用）：运行时全部宴谱的 kanji 及其简体形态
        self._utage_kanji: set[str] = set()
        # 宴谱 diff_id → 宿主根 id（CN 运行时视图；by_utage_id 定位用）
        self._utage_index: dict[int, int] = {}
        # 日服视图缓存（国服查不到时的 fallback）：根 id → 日服 Song
        self._alias_provider = _ALIAS_PROVIDER
        self._jp_view: dict[int, Song] = {}
        self._jp_fingerprint: str | None = None
        self._jp_alias_cache: tuple[tuple[int, int], dict[str, set[int]]] | None = None
        self._jp_kanji: set[str] = set()
        self._jp_kanji_cache_fp: str | None = None
        self._alias_cache_epoch = 0
        # JP 视图宴谱索引（随日服视图指纹缓存）
        self._jp_utage_index: dict[int, int] = {}
        # 别名索引重建所用的 CN 曲对象；只承载当前运行时视图，不改变 provider 缓存
        self._alias_source_songs: list[Song] = []

    # -- 生命周期 ----------------------------------------------------------

    def is_loaded(self) -> bool:
        """曲库是否已就绪（非阻塞窥探；谱师词注册等「已加载才做」的旁路用）。"""
        return self._ready.is_set()

    async def ensure_loaded(self) -> MaimaiSongs:
        """等待曲库就绪并返回 MaimaiSongs 包装（查询均先调用本方法）。"""
        await self._ready.wait()
        return await client.songs()

    async def load(self) -> bool:
        """加载曲库（规范表构造 + 别名 + 水鱼曲线）。成功后例行写快照；失败降级快照。"""
        started = time.monotonic()
        try:
            try:
                songs = await client.songs(
                    provider=_SONG_PROVIDER,
                    alias_provider=_ALIAS_PROVIDER,
                    curve_provider=_CURVE_PROVIDER,
                )
            except Exception as curve_err:
                # 曲线是增强数据：拉取失败不拖垮曲库加载。曲线与曲表同处
                # configure 的一个 gather，异常会中止整次装载且**不写任何缓存**
                # ——直接无曲线重载即可；带/无曲线是两个缓存键，下轮 load 必然
                # 重试曲线。（重载可能与首轮未完成的别名合并并发一次，幂等无害）
                logger.warning(
                    f"水鱼曲线（chart_stats）拉取失败，本轮降级无曲线加载：{curve_err}"
                )
                songs = await client.songs(
                    provider=_SONG_PROVIDER, alias_provider=_ALIAS_PROVIDER
                )
            all_songs = await songs.get_all()
            if not all_songs:
                # 规范表未初始化（离线首启）等场景：空数据按失败处理走降级
                raise RuntimeError("曲库数据源返回为空")
        except Exception:
            logger.exception(f"曲库拉取失败（{time.monotonic() - started:.1f}s）")
            if not self._ready.is_set():
                if await self._load_snapshot():
                    logger.warning("已降级使用上次曲库快照（仅支持查询类指令）")
                else:
                    logger.error("曲库不可用且无快照，查询类指令将不可用")
            return False
        await self._apply_to_cache(all_songs)
        await self._write_snapshot(all_songs)
        await self._invalidate_stale_plate_templates()
        # 日服视图与国服视图口径并列展示（CN 视图不含仅日服曲目）
        jp_count = len(await self._jp_songs_map())
        logger.info(
            f"曲库加载完成：国服 {len(all_songs)} 首，"
            f"日服 {jp_count} 首（耗时 {time.monotonic() - started:.1f}s）"
        )
        return True

    async def _invalidate_stale_plate_templates(self) -> None:
        """规范表指纹变化即失效日服完成表底图（删档等惰性重建，2026-10-05）。

        底图生成时烙死网格与曲绘：日服曲的 image_url 随快照追加（封面后补）、
        新曲入库都让旧底图过时，而日服底图是查询惰性生成、无预渲染管线覆盖
        ——指纹较上次加载有变化时删掉 ``-jp`` 底图，下次查询带新网格与新封面
        重建。CN 底图由预渲染管线覆盖（外部源变化即重建 + SUPERUSER 更新指
        令），不在此删。kv 缺值按已变化处理（保守失效，一次性惰性重建成本）。
        """
        from .render import table_template

        fp = songdb.CURRENT_FINGERPRINT
        # 指纹缺位（songdb 未装载/降级）无失效依据，不删
        if not fp or await store.kv_get("lib_fingerprint") == fp:
            return
        plate_dir = table_template.plate_table_dir()
        stale = sorted(plate_dir.glob("*-jp.png")) if plate_dir.exists() else []
        for path in stale:
            try:
                path.unlink()
            except OSError:
                logger.exception(f"日服完成表底图删除失败：{path.name}")
        await store.kv_set("lib_fingerprint", fp)
        if stale:
            logger.info(
                f"规范表指纹变化，日服完成表底图已失效 {len(stale)} 张"
                "（查询时惰性重建）"
            )

    async def refresh(self) -> bool:
        """刷新曲库：规范表指纹较上次加载有变化时 maimai_py 自动重建缓存。"""
        return await self.load()

    async def reload_alias_index(self) -> None:
        """别名或同曲挂接变化后重建索引，不重拉曲库。

        原生别名来自曲对象上已合并的 provider 视图；``core.work`` 再批量叠加
        本地别名、跨游戏继承与黑名单。键归一必须与全量重建和查询键一致用
        ``normalize_text``，否则全角/繁体/和制汉字会热更 miss。
        """
        if self._ready.is_set() and self._alias_source_songs:
            await self._rebuild_alias_cache(self._alias_source_songs)
            return
        # 未加载时沿用轻量热更：不拉起整库，但让已存在的局部索引及时看到
        # 新写的本地别名（纯舞萌启动或测试构造均依赖这一幂等行为）。
        for la in await store.get_local_aliases():
            self._alias_index.setdefault(normalize_text(la.alias), set()).add(
                la.song_id
            )

    async def inject(self, songs: list[Song]) -> None:
        """直接注入曲目数据并置就绪（测试注入；不触发网络）。

        经 maimai_py provider 通道走正规 ``client.songs``：``_configure`` 自动
        种子化 ids/tracks/versions 缓存（B35/B15 拆分与牌子进度依赖）。
        下方 stale 单曲键清理是**硬规则 10（禁止手动触碰 client._cache）的
        唯一豁免点**——by_id 直读单曲键，而上游 ``MaimaiSongs._configure``
        在换 provider 时不清 songs/tracks 命名空间残留键（已提请上游讨论，
        未落地），整库替换后 stale 键会让 by_id 命中已移除的曲；仅测试夹具
        调用，生产路径零使用。
        """
        cache = client._cache
        old_ids: list[int] = await cache.get("ids", namespace="songs") or []
        keep = {s.id for s in songs}
        for stale in (i for i in old_ids if i not in keep):
            await cache.delete(str(stale), namespace="songs")
        await client.songs(
            provider=ListSongProvider(songs, songs_list_digest(songs)),
            alias_provider=None,  # 曲对象自带 aliases，无需别名通道
        )
        await self._apply_to_cache(songs)

    async def _apply_to_cache(self, all_songs: list[Song]) -> None:
        await self._rebuild_alias_cache(all_songs)
        utage_kanji: set[str] = set()
        utage_index: dict[int, int] = {}
        for song in all_songs:
            for diff in song.get_difficulties(SongType.UTAGE):
                if isinstance(diff, SongDifficultyUtage):
                    utage_index[diff.diff_id] = song.id
                    if diff.kanji:
                        utage_kanji.add(diff.kanji)
                        utage_kanji.add(normalize_text(diff.kanji))  # 简体形态
        self._utage_kanji = utage_kanji
        self._utage_index = utage_index
        self._ready.set()

    async def _rebuild_alias_cache(self, songs: list[Song]) -> None:
        """由运行时曲对象、本地别名与 ``music_work`` 重建舞萌别名索引。"""
        from . import work

        native = {song.id: list(song.aliases or []) for song in songs}
        groups = await work.alias_groups_many(
            "maimai", list(native), native_override=native
        )
        index: dict[str, set[int]] = {}
        for song_id, (native_aliases, inherited_aliases) in groups.items():
            for alias in (*native_aliases, *inherited_aliases):
                index.setdefault(normalize_text(alias), set()).add(song_id)
        self._alias_index = index
        self._alias_source_songs = list(songs)
        self._alias_cache_epoch += 1

    # -- 快照 --------------------------------------------------------------

    async def _write_snapshot(self, all_songs: list[Song]) -> None:
        try:
            await store.kv_set(
                SNAPSHOT_KEY,
                # 曲对象自带 aliases（song_to_dict 落地），无需单独映射
                {"songs": [song_to_dict(s) for s in all_songs]},
            )
        except Exception:
            logger.exception("曲库快照写入失败（不影响运行）")

    async def _load_snapshot(self) -> bool:
        """快照降级：经内容哈希 provider 走正规 ``client.songs`` 通道。

        maimai_py ``_configure`` 自动种子化 ids/tracks/versions 缓存（缺
        versions 键会让 B35/B15 拆分与牌子进度静默空结果），本项目侧零
        ``client._cache`` 直写。
        """
        try:
            snap = await store.kv_get(SNAPSHOT_KEY)
            if not snap or not snap.get("songs"):
                return False
            all_songs = [song_from_dict(d) for d in snap["songs"]]
            await client.songs(
                provider=ListSongProvider(all_songs, songs_list_digest(all_songs)),
                alias_provider=None,  # 曲对象自带 aliases（快照反序列化）
            )
            await self._apply_to_cache(all_songs)
            return True
        except Exception:
            logger.exception("曲库快照恢复失败")
            return False

    # -- 查询代理 ----------------------------------------------------------

    async def get_all(self, include_disabled: bool = False) -> list[Song]:
        songs = await (await self.ensure_loaded()).get_all()
        return [s for s in songs if include_disabled or not s.disabled]

    async def _songs_of_scope(
        self, scope: Scope, *, include_utage: bool = False
    ) -> list[Song]:
        """scope 视图曲目集：CN 排除 disabled；JP 为完整日服视图（缓存）。

        纯宴曲默认排除（2026-11-14 用户拍板）：查歌族五入口（标题/曲师/BPM/
        定数/谱师）不搜宴谱，对齐 NB/Hoshino 基准（其搜索曲库来自标准库、
        宴谱单列）——宴谱只在专用入口出现（6 位 id 召唤 / 宴关键词召唤 /
        别名宴词条目展开）。宿主曲（普通谱+宴谱）保留，宴谱不随宿主展示。
        ``include_utage=True``：别名流的**标题兜底**保持宴可见（2026-11-14
        追加拍板，恢复排宴前原行为）——曲名未收录为别名时仍可列出宴条目。
        """
        if scope == "jp":
            songs = list((await self._jp_songs_map()).values())
        else:
            songs = await self.get_all()
        if include_utage:
            return songs
        return [
            s
            for s in songs
            if s.difficulties.standard or s.difficulties.dx or not s.difficulties.utage
        ]

    async def by_id(self, song_id: int) -> Song | None:
        return await (await self.ensure_loaded()).by_id(song_id)

    async def by_title_fuzzy(
        self, title: str, scope: Scope = "cn", *, include_utage: bool = False
    ) -> list[Song]:
        """完整标题归一 + 汉字骨架匹配，精确命中置顶、其余按 id 升序。

        完整归一负责原有大小写/NFKC/简繁/异体子串；汉字骨架忽略假名、符号、
        英文和数字，`橙幻想乡音头` 可命中 `橙の幻想郷音頭`。`々` 不展开，
        `〇/零` 同类。匹配域保持 title 单域：别名/曲师/谱师各有独立指令，
        上游的三域匹配不并入。

        查歌族搜索域默认排宴（2026-11-14 拍板）；别名流的标题兜底传
        ``include_utage=True`` 保持宴可见（同日追加拍板）。
        """
        kw = normalize_text(title)
        han_kw = han_skeleton(title)
        return _exact_first(
            [
                s
                for s in await self._songs_of_scope(scope, include_utage=include_utage)
                if title_match_tier(
                    normalize_text(s.title),
                    kw,
                    han_skeleton(s.title),
                    han_kw,
                )
                is not None
            ],
            kw,
            han_kw,
        )

    async def by_alias(self, alias: str) -> list[Song]:
        """按别名查曲（柚子 + 落雪 + MuNET + 本地合并视图）。"""
        songs, _ = await self.by_alias_detail(alias)
        return songs

    async def _jp_songs_map(self) -> dict[int, Song]:
        """日服视图缓存：根 id → 日服 Song（规范表指纹失效时重建）。"""
        fp = songdb.CURRENT_FINGERPRINT
        if self._jp_view and self._jp_fingerprint == fp:
            return self._jp_view
        state = await songdb.State.load()
        self._jp_view = {s.id: s for s in songdb.all_songs(state, "jp")}
        self._jp_utage_index = {
            d.diff_id: s.id
            for s in self._jp_view.values()
            for d in s.get_difficulties(SongType.UTAGE)
            if isinstance(d, SongDifficultyUtage)
        }
        self._jp_fingerprint = fp
        return self._jp_view

    def _jp_cache_clear(self) -> None:
        """清空日服视图及其派生缓存（测试用，恢复到初始空态）。

        这些缓存按规范表指纹 ``songdb.CURRENT_FINGERPRINT`` 失效，而指纹只在
        规范表重建时刷新；测试换库（``store.set_db_file``）不动指纹，上一个库
        建出的视图会被指纹相同的下一个用例原样复用（2026-11-06 偶发失败根因）。
        生产进程内库只经重建变化，无此问题。
        """
        self._jp_view = {}
        self._jp_fingerprint = None
        self._jp_alias_cache = None
        self._jp_kanji = set()
        self._jp_kanji_cache_fp = None
        self._jp_utage_index = {}
        self._alias_cache_epoch = 0
        self._alias_source_songs = []

    async def jp_all(self) -> list[Song]:
        """日服视图全量曲目（日服数据源 NET 记录映射用，随指纹缓存）。"""
        return list((await self._jp_songs_map()).values())

    async def _merged_lib(self) -> dict[int, list[str]]:
        """合并别名库：provider 最近一次合并视图；尚未拉取成功时回退库内快照。

        快照源组合与合并视图一致（柚子+落雪+MuNET；本地别名不落 song_alias 表，
        由调用方按需叠加）。
        """
        lib = getattr(self._alias_provider, "last_merged", None)
        if not lib:
            lib = await store.load_song_aliases(list(ALIAS_SOURCES))
        return lib

    async def jp_by_title_fuzzy(
        self, title: str, *, include_utage: bool = False
    ) -> list[Song]:
        """日服视图标题子串匹配（国服查歌 fallback）。"""
        return await self.by_title_fuzzy(title, "jp", include_utage=include_utage)

    async def jp_by_artist(self, artist: str) -> list[Song]:
        """日服视图曲师查歌。"""
        return await self.by_artist(artist, "jp")

    async def jp_by_bpm(self, minimum: float, maximum: float) -> list[Song]:
        """日服视图 BPM 查歌（闭区间）。"""
        return await self.by_bpm(minimum, maximum, "jp")

    async def jp_by_level_value(self, min_ds: float, max_ds: float) -> list[Song]:
        """日服视图定数查歌（日服定数口径）。"""
        return await self.by_level_value(min_ds, max_ds, "jp")

    async def jp_by_note_designer(self, designer: str) -> list[Song]:
        """日服视图谱师查歌。"""
        return await self.by_note_designer(designer, "jp")

    async def jp_by_alias_detail(
        self, alias: str
    ) -> tuple[list[Song], tuple[str, str, str] | None]:
        """日服视图按别名查曲（国服查不到时的 fallback）。

        别名库用 provider 的完整合并视图（含仅日服条目），匹配语义与国服侧
        一致（归一化 + 单层谱面前后缀剥离，宴谱汉字取日服视图自身）。
        """
        await self.ensure_loaded()
        jp = await self._jp_songs_map()
        if not jp:
            return [], None
        lib = await self._merged_lib()
        cache_key = (id(lib), self._alias_cache_epoch)
        if self._jp_alias_cache is None or self._jp_alias_cache[0] != cache_key:
            # 日服视图不进 CN 运行时 provider；以合并库为原生覆盖，再统一
            # 叠加本地别名与 music_work 跨游戏继承。
            from . import work

            native = {sid: list(lib.get(sid) or []) for sid in jp}
            groups = await work.alias_groups_many(
                "maimai", list(native), native_override=native
            )
            index: dict[str, set[int]] = {}
            for sid, (native_aliases, inherited_aliases) in groups.items():
                for alias_text in (*native_aliases, *inherited_aliases):
                    index.setdefault(normalize_text(alias_text), set()).add(sid)
            self._jp_alias_cache = (cache_key, index)
        index = self._jp_alias_cache[1]
        # 宴 kanji 集随日服视图指纹缓存
        if self._jp_kanji_cache_fp != songdb.CURRENT_FINGERPRINT:
            jp_kanji: set[str] = set()
            for song in jp.values():
                for diff in song.get_difficulties(SongType.UTAGE):
                    if isinstance(diff, SongDifficultyUtage) and diff.kanji:
                        jp_kanji.add(diff.kanji)
                        jp_kanji.add(normalize_text(diff.kanji))
            self._jp_kanji = jp_kanji
            self._jp_kanji_cache_fp = songdb.CURRENT_FINGERPRINT
        jp_kanji = self._jp_kanji
        # 与 CN 侧共用的「精确查 → 剥一层重查」骨架（_alias_lookup）；
        # JP 视图重查未命中时保留剥离信息（交 entries_for_name 宴关键词兜底）
        ids, strip_info = _alias_lookup(index, alias, jp_kanji)
        songs = [jp[i] for i in sorted(ids) if i in jp]
        if ids and strip_info:
            songs = _prefix_priority_songs(songs, strip_info)
        return songs, strip_info

    async def jp_by_id(self, song_id: int) -> Song | None:
        """日服视图按根 id 取曲（id 搜索的 fallback）。"""
        jp = await self._jp_songs_map()
        return jp.get(root_song_id(song_id))

    # -- pending 兜底（id 未收录新曲）---------------------------------

    async def pending_by_title_fuzzy(self, title: str) -> "list[songdb.PendingSong]":
        """pending 曲标题子串匹配（CN/JP 视图与别名全 miss 后的最终兜底）。"""
        return await songdb.pending_search(title=title)

    async def pending_by_level_value(
        self, min_ds: float, max_ds: float
    ) -> "list[songdb.PendingSong]":
        """pending 曲定数查歌（闭区间，新曲在定数揭晓后即可被查到）。"""
        return await songdb.pending_search(ds_range=(min_ds, max_ds))

    async def _utage_jp_only(self, song_id: int, diff_id: int) -> bool:
        """该张宴谱是否日服限定：国服视图无宿主曲，或宿主曲无此 diff_id。

        宿主曲在国服有普通谱不代表宴谱也在国服（悪戯センセーション DX 国服
        21004、宴[奏] 仅日服 26509）——按 diff_id 逐张判定，宿主曲级判定会
        误出日服宴谱的国服卡。
        """
        cn_song = await self.by_id(song_id)
        return cn_song is None or utage_diff_of(cn_song, diff_id) is None

    async def resolve_raw_chart(
        self, raw_id: int
    ) -> "tuple[Song, SongType | None, bool, SongDifficultyUtage | None] | None":
        """数字 id → (曲, 卡片主类型偏好, 仅日服, 宴谱或 None)；未命中 None。

        查分器 id 形状解析的**单源**（music_query 查歌 / 查分 minfo 数字入口
        共用，子插件不互 import 故下沉 core）：6 位宴谱机台 id 按 diff_id 定位
        **该张**宴谱（``by_id`` 取模会错配同号普通曲），渲染走宴会卡；其余按
        查分器 id 形状推断偏好（:func:`prefer_type_from_raw_id`），5 位 DX
        展示 id 回查国服对象定日服标注——CN 视图无此曲（日服限定）时
        ``jp=True`` 且返回日服曲对象。

        追加谱面组回退（2026-10-06 居並ぶ MAGiCAL SD 追加实测）：CN 视图
        （maimai_py 按根 id 合并缓存）对 SD/DX 形状 id 几乎总有命中，但标准/DX
        追加组日服先行时 CN 数据缺该类型谱面——偏好类型 CN 缺而日服视图有
        → 改用日服曲对象并 ``jp=True`` 出卡；两侧皆无时维持 CN 命中原状
        （渲染端 major_diffs 另有组回落口径）。
        """
        if raw_id >= UTAGE_ID_BASE:
            utage_hit = await self.by_utage_id(raw_id)
            if utage_hit is None:
                return None
            ut_host, ut_diff = utage_hit
            # 宴谱可能日服限定（国服宿主曲无此 diff_id）：日服卡渲染口径
            jp = await self._utage_jp_only(ut_host.id, ut_diff.diff_id)
            return ut_host, None, jp, ut_diff
        song = await self.by_id(raw_id) or await self.jp_by_id(raw_id)
        if song is None:
            return None
        prefer = prefer_type_from_raw_id(raw_id)
        # raw_id 可能是 DX 展示 id：按解析出的根 id 回查国服视图定标注
        cn_song = await self.by_id(song.id)
        if (
            cn_song is not None
            and prefer is not None
            and not cn_song.get_difficulties(prefer)
            and (jp_song := await self.jp_by_id(raw_id)) is not None
            and jp_song.get_difficulties(prefer)
        ):
            return jp_song, prefer, True, None
        return cn_song or song, prefer, cn_song is None, None

    async def by_utage_id(
        self, diff_id: int
    ) -> "tuple[Song, SongDifficultyUtage] | None":
        """按宴谱 6 位机台内部 id（diff_id，100363 形状）定位**该张**宴谱。

        一个 diff_id 对应一张宴谱；宿主曲可能挂多张宴谱（复刻活动），
        渲染宴会卡时应只画命中的这一张。maimai_py ``by_id`` 对任意 id
        取模 10000，6 位宴 id 会被错误匹配到同号根 id 的普通曲——宴 id
        必须按 diff_id 在曲库 utage 谱面中定位。宴曲绝大多数为日服限定
        （version_cn=NULL 不在 CN 运行时视图），CN 视图未命中时回退
        JP 视图。

        返回 ``(宿主曲, 宴谱)``；未命中返回 None。CN/JP 视图各自维护
        ``diff_id → 宿主 id`` 索引（随视图缓存重建），免逐曲线性扫描。
        """
        await self.ensure_loaded()

        if host_id := self._utage_index.get(diff_id):
            song = await self.by_id(host_id)
            # get_all 语义排除 disabled（落雪打标下架曲）
            if (
                song is not None
                and not song.disabled
                and (d := utage_diff_of(song, diff_id))
            ):
                return song, d
        # CN 未命中（宴曲多为日服限定）→ JP 视图索引；索引未随视图就绪
        # （测试替换视图等）时退化为线性兜底
        jp = await self._jp_songs_map()
        if host_id := self._jp_utage_index.get(diff_id):
            if (song := jp.get(host_id)) and (d := utage_diff_of(song, diff_id)):
                return song, d
        for song in jp.values():
            if d := utage_diff_of(song, diff_id):
                return song, d
        return None

    async def utage_by_keyword(self, keyword: str) -> list[Song]:
        """在含宴谱的曲中按标题/别名模糊匹配（「宴XX」召唤宴谱用）。

        CN 运行时视图与 JP 视图均参与匹配（宴曲多为日服限定）。
        """
        await self.ensure_loaded()
        kw = normalize_text(keyword)
        result: list[Song] = []
        seen: set[int] = set()

        def match(songs) -> None:
            for song in songs:
                if song.id in seen or not song.get_difficulties(SongType.UTAGE):
                    continue
                if kw in normalize_text(song.title) or any(
                    kw in normalize_text(a) for a in (song.aliases or [])
                ):
                    result.append(song)
                    seen.add(song.id)

        match(await self.get_all())
        match((await self._jp_songs_map()).values())
        return result

    async def by_alias_detail(
        self, alias: str
    ) -> tuple[list[Song], tuple[str, str, str] | None]:
        """按别名查曲并返回剥离信息。

        返回 ``(曲目, (剥离后别名, 命中词, 前缀|"suffix") | None)``。精确未命中时
        剥离**一层**谱面类型前缀/后缀（前缀 dx/标准/标/宴/该曲宴谱汉字含
        [汉字] 括号形式，后缀 dx/标准，简繁归一）重查——别名库已去前缀按根 id
        合并，带前后缀的社区惯用写法（dx圣诞 / 标39 / 协love you / 牛奶猫dx）
        由此兜底命中；带标准/DX 前后缀且候选恰一首双类型曲时收口到该曲
        （前缀指向性，:func:`_prefix_priority_songs`）。
        """
        await self.ensure_loaded()
        # 与 JP 侧共用的「精确查 → 剥一层重查」骨架（_alias_lookup）；
        # CN 视图重查未命中时不返回剥离信息（仅命中时透传给调用方）
        ids, stripped = _alias_lookup(self._alias_index, alias, self._utage_kanji)
        # 前缀指向性收口（ginfo by_alias / 查别名 / 条目链共用，见 helper）
        songs = await self._songs_of(ids)
        if ids and stripped:
            songs = _prefix_priority_songs(songs, stripped)
        return songs, (stripped if ids else None)

    async def _songs_of(self, ids: set[int]) -> list[Song]:
        result: list[Song] = []
        for song_id in sorted(ids):
            if song := await self.by_id(song_id):
                result.append(song)
        return result

    async def _complete_chart_types(self, songs: "list[Song]") -> "list[Song]":
        """定位结果按日服视图补齐缺失谱面组（追加组日服先行的组级并集）。

        CN 视图（maimai_py）元数据滞后于规范表：标准/DX 追加组日服先行期间
        CN 曲对象缺该类型谱面，条目展开（chart_entries）少出对应条目——双谱
        曲退化为单条目直出卡，用户看不到「列出 id 指定」的双条目形态
        （2026-10-06 居並ぶ MAGiCAL SD 追加实测）。日服视图有 CN 缺失的
        类型时换用日服曲对象；出卡层的 CN 对象换回与曲线数据由
        song_lookup_reply / resolve_raw_chart 的偏好回退与绑定路由负责。
        类型级判定（空/非空），不逐张补谱面（宴轮换的逐张差异不经此）。
        """
        if not songs:
            return songs
        jp_map = await self._jp_songs_map()

        def _lacks(cn: Song, jp: Song) -> bool:
            return (
                (not cn.difficulties.standard and bool(jp.difficulties.standard))
                or (not cn.difficulties.dx and bool(jp.difficulties.dx))
                or (not cn.difficulties.utage and bool(jp.difficulties.utage))
            )

        out: list[Song] = []
        for song in songs:
            jp = jp_map.get(song.id)
            out.append(jp if jp is not None and _lacks(song, jp) else song)
        return out

    async def songs_for_name(
        self, name: str, *, scope: Scope = "cn", cn_title: bool = False
    ) -> tuple[list[Song], tuple[str, str, str] | None]:
        """非数字查询键 → 曲目与别名剥离信息，供谱面条目及别名族共用。

        链：``scope="cn"`` 国服别名 → 日服别名 →（``cn_title`` 时）国服标题 →
        日服标题兜底；``scope="jp"`` 只走日服视图——NET 数据源以日服
        口径出卡，混入国服曲对象会带错定数与版本。
        """
        songs: list[Song] = []
        strip_info: tuple[str, str, str] | None = None
        if scope == "cn":
            songs, strip_info = await self.by_alias_detail(name)
        if not songs:
            songs, strip_info = await self.jp_by_alias_detail(name)
        if not songs:
            # 进入标题检索后不再保留别名前后缀命中文案，避免把恰好以 dx/宴
            # 等字符开头的真实曲名误报成别名剥离结果。
            strip_info = None
            if scope == "cn" and cn_title:
                songs = await self.by_title_fuzzy(name, include_utage=True)
            if not songs:
                songs = await self.jp_by_title_fuzzy(name, include_utage=True)
        songs = await self._complete_chart_types(songs)
        # 补齐缺失谱面组后按前缀指向性再收口一次（别名层收口先于此，缺组曲
        # 在彼处判不出双类型）
        return _prefix_priority_songs(songs, strip_info), strip_info

    async def entries_for_name(
        self, name: str, *, scope: Scope = "cn", cn_title: bool = False
    ) -> list[ChartEntry]:
        """非数字查询键（别名/曲名）→ 谱面类型条目（查歌/查分共用的定位链）。

        末尾按谱面前缀（dx/标准/标/宴）把条目收敛到对应类型：双谱曲不带前缀时
        保留 SD/DX 双条目交调用方列出 id 让用户指定，带前缀时直接定位该类型
        （社区惯用写法）；带标准/DX 前缀且候选恰一首双类型曲时进一步直接命中
        该曲（前缀指向性收口，:func:`_prefix_priority_songs`——用户写前缀即
        意在区分双谱，别名层收口在补齐谱面组之前执行，CN 缺组、日服补齐后才
        看得出双类型的曲由此处兜住）。``cn_title`` 供以曲名为主要输入的指令
        （minfo）使用；「是什么歌」按设计不查国服标题（输入是别名，曲名走
        其后的兜底措辞）。

        标题兜底传 ``include_utage=True`` 保持宴可见（2026-11-14 用户拍板）：
        曲名未收录为别名时仍可列出宴条目 id——别名流是宴谱的专用入口之一，
        与查歌族搜索域排宴（DEVELOPMENT_PLAN §4.2）的分界在此。
        """
        songs, strip_info = await self.songs_for_name(
            name, scope=scope, cn_title=cn_title
        )
        entries = chart_entries_many(songs)
        if not strip_info:
            return entries
        hit_word = strip_info[1].lower()
        if (prefer_type := CHART_TYPE_BY_PREFIX.get(hit_word)) is not None:
            typed = [e for e in entries if e[2] == prefer_type]
            return typed or entries
        if strip_info[1] == "宴":
            ut_only = [e for e in entries if e[2] is None]
            if ut_only:
                return ut_only
            # 剥「宴」后命中的曲无宴谱：按关键词在含宴谱的曲中再查
            # （如「宴牛奶」的牛奶是宴曲别名而非普通曲别名）；再查无果时
            # 保留原条目（交调用方按各自兜底措辞处理）
            ut_songs = await self.utage_by_keyword(strip_info[0])
            if ut_songs:
                return [e for e in chart_entries_many(ut_songs) if e[2] is None]
        return entries

    async def by_artist(self, artist: str, scope: Scope = "cn") -> list[Song]:
        """曲师查歌（大小写不敏感精确匹配）。"""
        kw = artist.lower()
        return [s for s in await self._songs_of_scope(scope) if s.artist.lower() == kw]

    async def by_bpm(
        self, minimum: float, maximum: float, scope: Scope = "cn"
    ) -> list[Song]:
        """BPM 查歌（闭区间）。"""
        return [
            s
            for s in await self._songs_of_scope(scope)
            if s.bpm is not None and minimum <= float(s.bpm) <= maximum
        ]

    async def by_level_value(
        self, min_ds: float, max_ds: float, scope: Scope = "cn"
    ) -> list[Song]:
        """定数查歌：任意标准/DX 谱面定数落在 [min, max] 闭区间。

        宴谱不参与匹配（2026-11-14 用户拍板，随搜索域排宴）：宿主曲不因
        宴谱定数落入窗口而进入结果，对齐基准定数搜索只认标准/DX。
        """
        return [
            s
            for s in await self._songs_of_scope(scope)
            if any(
                min_ds <= d.level_value <= max_ds
                for d in (*s.difficulties.standard, *s.difficulties.dx)
            )
        ]

    async def by_note_designer(self, designer: str, scope: Scope = "cn") -> list[Song]:
        """谱师查歌（等价类包含式，designer-alias-notes.md §6.2）。

        查询先过 QUERY_ALIASES 解析（中文昵称/单字，显式语境专用）→ 等价类
        needle 集（本名/別名義/curated 名义串），任一 needle 整串包含于
        note_designer 即命中；精确命中排前。用户可见行为变化：由旧版
        「实名精确相等」扩展为等价类包含式（已定案）。匹配域为标准/DX
        谱面——宴谱谱师不参与（2026-11-14 用户拍板，随搜索域排宴）。
        """
        from .designer import match as _designer_match
        from .designer import build_needles as _build_needles

        needles = _build_needles(designer)
        exact: list[Song] = []
        partial: list[Song] = []
        for s in await self._songs_of_scope(scope):
            names = [
                (d.note_designer or "").strip()
                for d in (*s.difficulties.standard, *s.difficulties.dx)
            ]
            if any(_designer_match(n, needles) for n in names if n and n != "-"):
                if any(n.lower() == designer.lower() for n in names):
                    exact.append(s)
                else:
                    partial.append(s)
        return exact + partial

    async def random(
        self,
        *,
        song_type: SongType | None = None,
        genre: Genre | None = None,
        level: str | None = None,
        level_index: LevelIndex | None = None,
        exclude_utage: bool = True,
        jp: bool = False,
        rng: "_random.Random | None" = None,
    ) -> tuple[Song, SongDifficulty] | None:
        """随机谱面：按类型/分类/等级过滤后随机选择（maimai-py 无随机接口）。

        ``jp=True``：从日服视图（:meth:`jp_all`）抽取，其余过滤语义与 CN 侧
        一致——NET 绑定用户的随机走 JP 池（NET 成绩口径与 CN 视图 B50
        消费侧失配，出卡统一走日服视图）。``rng``：可注入的随机源（fortune
        「同人同日结果稳定」的种子随机），缺省用进程全局随机。
        """
        candidates: list[tuple[Song, SongDifficulty]] = []
        for song in await (self.jp_all() if jp else self.get_all()):
            if genre is not None and song.genre != genre:
                continue
            for diff in song.get_difficulties():
                if diff.type == SongType.UTAGE:
                    if exclude_utage:
                        continue
                elif song_type is not None and diff.type != song_type:
                    continue
                if level is not None and diff.level != level:
                    continue
                if level_index is not None and diff.level_index != level_index:
                    continue
                candidates.append((song, diff))
        return (rng or _random).choice(candidates) if candidates else None

    @staticmethod
    def available_ids(song: Song) -> list[int]:
        """曲目的全部**可用** id（升序），按谱面组实际存在与否决定：

        - SD id（=根 id）：仅有标准谱组时纳入（只有 DX 谱的曲不含根 id）；
        - DX id（根 id+10000）：仅有 DX 谱组时纳入；
        - 宴谱机台 id：逐谱纳入（``SongDifficultyUtage.diff_id``，
          100000 + level_id * 10000 + 根 id）。
        """
        return [eid for eid, _song, _t in chart_entries(song)] or [
            song.id
        ]  # 无任何谱面的异常数据兜底，避免展示空 ID

    async def _alias_groups_for_songs(
        self,
        songs: dict[int, Song],
        *,
        native_override: dict[int, list[str]],
    ) -> dict[int, tuple[list[str], list[str]]]:
        """按 ``work`` 口径批量分组，并去掉与各游戏曲名归一相同的别名。"""
        from . import work

        raw = await work.alias_groups_many(
            "maimai", list(songs), native_override=native_override
        )
        result: dict[int, tuple[list[str], list[str]]] = {}
        for song_id, song in songs.items():
            native, inherited = raw[song_id]
            title_key = normalize_text(song.title)
            result[song_id] = (
                [a for a in native if normalize_text(a) != title_key],
                [a for a in inherited if normalize_text(a) != title_key],
            )
        return result

    async def alias_groups_of_many(
        self, song_ids: list[int]
    ) -> dict[int, tuple[list[str], list[str]] | None]:
        """CN 视图多曲别名，返回 ``(native, inherited)``；不存在为 None。"""
        songs: dict[int, Song] = {}
        for raw_id in song_ids:
            song = await self.by_id(root_song_id(raw_id))
            if song is not None:
                songs[song.id] = song
        groups = await self._alias_groups_for_songs(
            songs,
            native_override={
                song_id: list(song.aliases or []) for song_id, song in songs.items()
            },
        )
        return {raw_id: groups.get(root_song_id(raw_id)) for raw_id in song_ids}

    async def alias_groups_of(self, song_id: int) -> tuple[list[str], list[str]] | None:
        return (await self.alias_groups_of_many([song_id]))[song_id]

    async def aliases_of_many(self, song_ids: list[int]) -> dict[int, list[str] | None]:
        """多曲全部别名（原生在前、跨游戏继承在后）；不存在返回 None。"""
        groups = await self.alias_groups_of_many(song_ids)
        return {
            song_id: (
                group[0] + group[1]
                if (group := groups.get(song_id)) is not None
                else None
            )
            for song_id in song_ids
        }

    async def aliases_of(self, song_id: int) -> list[str] | None:
        """某曲目的全部别名；标题同形项已在分组出口过滤。"""
        return (await self.aliases_of_many([song_id])).get(song_id)

    async def jp_alias_groups_of_many(
        self, song_ids: list[int]
    ) -> dict[int, tuple[list[str], list[str]] | None]:
        """JP 视图多曲别名，返回 ``(native, inherited)``；不存在为 None。"""
        lib = await self._merged_lib()
        jp = await self._jp_songs_map()
        songs = {
            root: jp[root]
            for raw_id in song_ids
            if (root := root_song_id(raw_id)) in jp
        }
        groups = await self._alias_groups_for_songs(
            songs,
            native_override={sid: list(lib.get(sid) or []) for sid in songs},
        )
        return {raw_id: groups.get(root_song_id(raw_id)) for raw_id in song_ids}

    async def jp_alias_groups_of(
        self, song_id: int
    ) -> tuple[list[str], list[str]] | None:
        return (await self.jp_alias_groups_of_many([song_id]))[song_id]

    async def jp_aliases_of_many(
        self, song_ids: list[int]
    ) -> dict[int, list[str] | None]:
        groups = await self.jp_alias_groups_of_many(song_ids)
        return {
            song_id: (
                group[0] + group[1]
                if (group := groups.get(song_id)) is not None
                else None
            )
            for song_id in song_ids
        }

    async def jp_aliases_of(self, song_id: int) -> list[str] | None:
        return (await self.jp_aliases_of_many([song_id])).get(song_id)


song_service = SongService()
"""曲库服务单例，全部子插件共享。"""


@get_driver().on_startup
async def _startup() -> None:
    await store.init_db()
    if not plugin_config.awmc_startup_tasks:
        logger.debug("awmc_startup_tasks=false，跳过曲库预热（测试环境）")
        return
    # 不阻塞启动：后台执行（模块持有强引用防任务被回收）
    global _load_task
    _load_task = asyncio.get_running_loop().create_task(_startup_load())


async def _startup_load() -> None:
    """启动链：空库走完整刷新管线（含补充源），非空库直接加载运行时。"""
    try:
        if await songdb.is_empty():
            logger.info("规范表为空，执行歌曲库冷启动完整刷新（需要几分钟）……")
            await full_refresh()
        else:
            await song_service.load()
    except Exception:
        logger.exception("歌曲库冷启动完整刷新失败（继续尝试加载运行时）")
        await song_service.load()


_load_task: asyncio.Task | None = None


# ---------------------------------------------------------------------------
# 歌曲库调度：国服小时轮询 / 每日全量 / 自动预渲染 / SUPERUSER 通知（song-db-design §7）
# ---------------------------------------------------------------------------


async def prerender_templates() -> str:
    """预渲染全部底图（core 实现，自动触发与 SUPERUSER 指令共用），返回结果描述。"""
    from .render import table_template

    rating_total, rating_failed = await table_template.refresh_all_rating_tables(
        song_service
    )
    plate_total, plate_failed = await table_template.refresh_all_plate_tables(
        song_service
    )
    return (
        f"定数表 {rating_total} 谱面次（失败 {len(rating_failed)}）"
        f"、完成表 {plate_total} 谱面次（失败 {len(plate_failed)}）"
    )


async def _ensure_templates() -> None:
    """底图缺失时的兜底预渲染（首启基线 / 每日兜底，§7.2）。"""
    from .render import table_template

    if not plugin_config.awmc_auto_templates:
        return
    rating_dir, plate_dir = (
        table_template.rating_table_dir(),
        table_template.plate_table_dir(),
    )

    def _empty(path) -> bool:
        return not path.exists() or not any(path.iterdir())

    if _empty(rating_dir) or _empty(plate_dir):
        try:
            await prerender_templates()
        except Exception:
            logger.exception("底图兜底预渲染失败（保留现状，不阻断）")


def _poll_keys(items: list[dict]) -> set[songdb.DetectKey]:
    """轮询检测键：(song_id, kind)。

    - 排除宴：宴轮换频繁，且定数表/完成表底图均不含宴谱，轮换不构成更新事件；
    - 排除禁用条目：落雪对删除/下架曲打 disabled 留在列表，禁用即「在列→消失」。
    """
    keys: set[songdb.DetectKey] = set()
    for s in items:
        if s.get("disabled"):
            continue
        raw_id, base = int(s["id"]), root_song_id(int(s["id"]))
        if raw_id >= UTAGE_ID_BASE:
            continue
        diffs = s.get("difficulties", {})
        if diffs.get("standard"):
            keys.add((base, "sd"))
        if diffs.get("dx"):
            keys.add((base, "dx"))
    return keys


async def _hourly_cn_poll() -> None:
    """国服源小时轮询（§7.2）：ext 直连轻拉双源 → 双源交集判定更新。"""
    from .ext import lxns as ext_lxns
    from .ext import divingfish as ext_df

    light, df = await asyncio.gather(
        ext_lxns.fetch_song_list(notes=False),
        ext_df.fetch_music_data(),
        return_exceptions=True,
    )
    if isinstance(light, BaseException) or isinstance(df, BaseException):
        # 只取异常侧打日志：light 为真值 dict（整个曲库载荷）时不能整包进日志；
        # 双侧同败都记（df 异常也是排障信息）
        err = light if isinstance(light, BaseException) else df
        extra = (
            f"（落雪侧：{df}）"
            if isinstance(light, BaseException) and isinstance(df, BaseException)
            else ""
        )
        logger.warning(f"国服轮询拉取失败，跳过本次检测：{err}{extra}")
        return
    lx_keys = _poll_keys(light.get("songs", []))
    df_keys: set[songdb.DetectKey] = set()
    for d in df:  # id 形状定类型单源 songdb.id_kind_of（宴不触发）
        root, kind = songdb.id_kind_of(int(d["id"]))
        if kind != "utage":
            df_keys.add((root, kind))
    # 通知文案按宿主根 id 取曲名：跳过宴条目——宴 id 数值恒更大，dict
    # 后者覆盖会让 titles[根 id] 变成 [X] 前缀的宴标题而非宿主曲名
    titles = {
        root_song_id(int(s["id"])): s.get("title", "")
        for s in light.get("songs", [])
        if int(s["id"]) < UTAGE_ID_BASE
    }
    known = {
        (int(sid), kind)
        for sid, kind in (await store.kv_get(CN_POLL_STATE_KEY) or {}).get("known", [])
    }
    detected = songdb.detect_cn_update(known, lx_keys, df_keys)
    await store.kv_set(
        CN_POLL_STATE_KEY,
        {
            "known": sorted([sid, kind] for sid, kind in lx_keys | df_keys),
            "last_poll": datetime.now().isoformat(timespec="seconds"),
        },
    )
    if detected is None:
        await _ensure_templates()  # 首启仅建基线；底图缺失时顺带预渲染一次
        return
    added, removed = detected
    logger.info(f"检测到国服曲库更新：新增 {sorted(added)}，下架 {sorted(removed)}")
    await _on_cn_update({sid for sid, _ in added}, {sid for sid, _ in removed}, titles)


async def _on_cn_update(
    added: set[int], removed: set[int], titles: dict[int, str]
) -> None:
    """更新确认后的串行动作（§7.3）：回填规范表 → 刷运行时 → 预渲染 → 通知。"""
    try:
        result = await songdb.refresh_all(include_cn=True, include_jp=False)
    except Exception:
        logger.exception("规范表国服回填失败（继续后续动作）")
        result = {}
    for warning in result.get("warnings", [])[:_WARNINGS_LOG_MAX]:
        logger.warning(f"songdb: {warning}")
    if not await song_service.refresh():
        logger.error("国服更新后运行时曲库刷新失败（保留旧运行时）")
    template_msg = "已跳过（awmc_auto_templates=false）"
    if plugin_config.awmc_auto_templates:
        try:
            template_msg = await prerender_templates()
        except Exception:
            logger.exception("国服更新自动预渲染失败（保留旧底图，不阻断曲库刷新）")
            template_msg = "失败（保留旧底图）"
    if plugin_config.awmc_update_notify:
        new_names = "、".join(f"「{titles.get(i, i)}」" for i in sorted(added)) or "无"
        gone_names = (
            "、".join(f"「{titles.get(i, i)}」" for i in sorted(removed)) or "无"
        )
        await utils.notify_superusers(
            f"检测到国服曲库更新：新增 {len(added)} 首（{new_names}），"
            f"下架 {len(removed)} 首（{gone_names}）；底图重建：{template_msg}"
        )


async def full_refresh() -> dict:
    """歌曲库全量管线：四源重建 → 外部源 → MuNET → SaltMeta → pending →
    底图/运行时刷新。每日任务与 SUPERUSER 手动刷新共用。"""
    extra: dict = {}
    result: dict = {}
    captured: dict[str, Any] = {}
    try:
        result = await songdb.refresh_all(
            include_cn=True,
            include_jp=True,
            capture=captured,
            flush_pending_after=False,
        )
        logger.info(
            f"歌曲库全量刷新完成：{result['songs']} 曲 / {result['groups']} 组 / "
            f"{result['charts']} 谱面 / {result['level_points']} 定数变化点，"
            f"删除 {result['removed']} 曲，国服当前版本 {result['cn_current_version']}"
        )
        for warning in result.get("warnings", [])[:_WARNINGS_LOG_MAX]:
            logger.warning(f"songdb: {warning}")
        extra = result.get("extra") or {}
    except Exception:
        logger.exception("歌曲库全量刷新失败（不影响曲库运行时）")
    if plugin_config.awmc_munet_batch:
        # MuNET current_jp 版本批次补充（fill + 创建缺失曲）：在重建后执行，
        # 新建曲随下方底图重建/运行时刷新自然生效
        try:
            from .ext import munet

            batch = await munet.run_batch_supplement()
            if batch.get("status") == "batch":
                extra["changed"] = True
                result["munet_batch"] = batch
        except Exception:
            logger.exception("MuNET 版本批次补充失败（不影响规范表管线）")
    if plugin_config.awmc_saltmeta_fill:
        # SaltMeta 严格后置于 MuNET：只补数字 id 与当前字段，不抢常规新曲，
        # 并覆盖 MuNET 不收录的宴谱；候选沿用本轮 otoge + pending。
        try:
            from .ext import saltmeta

            fill = await saltmeta.run_fill(
                otoge_entries=captured.get("otoge_db"),
                excluded_ids=set(result.get("removed_ids") or ()),
            )
            if result:
                result["saltmeta_fill"] = fill
            if fill.get("changed"):
                extra["changed"] = True
        except Exception:
            logger.exception("SaltMeta 日服曲库补充失败（不影响规范表管线）")
    if result or extra.get("changed"):
        # pending 收尾必须放在全部补充源之后：同轮新建曲即可清掉暂存行，
        # 避免“曲已入库但 pending 还要再等一轮”。
        try:
            merged = await songdb.flush_pending()
            if result:
                result["pending_merged"] = merged
        except Exception:
            logger.exception("songdb: 补充完成后 pending 清理失败")
    if extra.get("changed"):
        # 外部源已在 refresh_all 内应用（含新曲创建），此处只负责底图重建
        logger.info(f"外部补充源有变化，重建底图（{extra}）")
        try:
            await prerender_templates()
        except Exception:
            logger.exception("外部补充源触发的预渲染失败（保留旧底图，不阻塞）")
    if result:
        result["extra"] = extra
    await _ensure_templates()
    # 规范表已可能变化：指纹较上次加载不同时 maimai_py 自动重建运行时缓存
    await song_service.refresh()
    # 段位歌单随管线刷新（join 依赖最新规范表；失败不阻塞曲库管线）
    try:
        from . import dan

        dan_result = await dan.refresh()
        logger.info(f"dan: 段位歌单随曲库管线刷新：{dan_result}")
    except Exception:
        logger.exception("dan: 段位歌单随曲库管线刷新失败（不影响曲库）")
    # 跨游戏枢纽轻量重算挂接（D14：后台执行，失败不阻塞曲库管线）
    try:
        from . import work

        work.schedule_rebuild()
    except Exception:
        logger.exception("music_work 重算触发失败（不影响曲库管线）")
    return result


async def _daily_songdb() -> None:
    """每日 4 点歌曲库全量（§7.1 ⑥⑦⑧）：日侧源 + CN 回填 + 外部源 + 底图兜底。"""
    await full_refresh()


async def _munet_alias_walk() -> None:
    """MuNET 别名全量走查（断点续走，间隔由 awmc_munet_alias_days 控制）。"""
    from .ext import munet

    try:
        await munet.refresh_aliases_full()
    except Exception:
        logger.exception("MuNET 别名走查失败（下次任务从断点继续）")


scheduler.add_job(_daily_songdb, "cron", hour=4, minute=5)
"""每日 4:05 执行歌曲库全量管线（四源重建 → 运行时刷新 → 外部源 → 底图兜底）。"""

if plugin_config.awmc_munet_alias_days > 0:
    scheduler.add_job(
        _munet_alias_walk, "cron", hour=5, minute=30, id="awmc_munet_alias"
    )
    """每日 5:30 MuNET 别名走查（间隔 awmc_munet_alias_days，未到期自动跳过）。"""

if plugin_config.awmc_cn_poll_minutes > 0:
    scheduler.add_job(
        _hourly_cn_poll,
        "interval",
        minutes=plugin_config.awmc_cn_poll_minutes,
        id="awmc_cn_poll",
    )
    """国服源小时轮询（awmc_cn_poll_minutes=0 时禁用）。"""
