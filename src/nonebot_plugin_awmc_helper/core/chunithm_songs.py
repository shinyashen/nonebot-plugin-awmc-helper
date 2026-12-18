"""中二查歌族服务（C1）：CN/JP 双视图 + 别名索引（指纹失效驱动）。

对标舞萌 ``core.songs.SongService`` 的组织，但领域模型是表行中间结构
:class:`~core.games.chunithm.fusion.ChuSongData`（CN/JP 双轨字段并存，
D12 区服独立建模）——CN 视图 = ``is_cn`` 行、JP 视图 = ``is_jp`` 行，
两视图都直接消费 :func:`core.games.chunithm.fusion` 的并集产物，不做
第二层物化（``to_cn_view`` 的落雪 API 形态留给 C2 查分链路）。

- **指纹失效**：缓存随 ``chunithm_db.CURRENT_CHU_FINGERPRINT`` 重建
  （规范表整表替换后自动失效）；本地别名变更走 :meth:`reload_aliases`
  热更新（对齐舞萌 ``song_service.reload_alias_index``）；
- **搜索域排 WE**（对齐舞萌排宴谱先例，multigame-architecture §3.2）：
  「WE-only 独立行」（宿主已删/从未以非 WE 形态在役）不进标题/曲师/BPM/
  定数/谱师/别名搜索域，仅 id 直查可达（宿主行的 WE 谱面随宿主展示）；
- **别名读时继承**：定位与展示共用 :func:`core.work.aliases_of` 的
  ``(native, inherited)``——索引 = native + inherited 全量（中二别名仅
  落雪单源，经 music_work 继承舞萌别名补交集曲覆盖，D7）。
"""

import random as _random
import asyncio

from nonebot import logger

from . import store
from ..constants import normalize_text, strip_chart_prefix
from ..text_norm import han_skeleton, title_match_tier
from .games.protocol import GAME_MAIMAI, GAME_CHUNITHM, GameId, SongBrief
from .games.chunithm.enums import ChuDifficulty, cn_version_name
from .games.chunithm.fusion import ChuSongData, ChuChartData

CHU_DIFF_DISPLAY: dict[ChuDifficulty, str] = {
    ChuDifficulty.BASIC: "BASIC",
    ChuDifficulty.ADVANCED: "ADVANCED",
    ChuDifficulty.EXPERT: "EXPERT",
    ChuDifficulty.MASTER: "MASTER",
    ChuDifficulty.ULTIMA: "ULTIMA",
    ChuDifficulty.WORLDS_END: "WE",
}
"""中二难度 → 展示名（查歌详情/列表文本单源；WE 谱另行附 kanji+star）。"""


def chu_entries_list_text(
    rows: "list[ChuSongData]",
    flags: "list[bool]",
    *,
    hint: str,
    limit: "int | None" = None,
    header: "str | None" = None,
) -> str:
    """中二曲目列表文本（「是什么歌」多条目 / 查分 minfo 歧义提示共用格式，
    对齐舞萌 ``songs.entries_list_text``）。

    关键词命中多曲无法唯一确定时列出 id 让用户指定：``hint`` 为末行完整
    提示句（各指令自填）；``limit`` 截断条目数（超出时表头注明）；日服限定
    按 ``flags`` 逐条标注 + 列表级说明（措辞与舞萌同源 ``list_jp_note``）。
    中二条目 = 曲目（一曲一套谱面，无舞萌 SD/DX 双类型之分），计数单位
    用「首曲目」。``header`` 可覆写首行（相似标题兜底的前缀形态）。
    """
    from .songs import list_jp_note  # 延迟导入：songs 模块带 maimai_py 重依赖

    shown = rows if limit is None else rows[:limit]
    omitted = "" if len(shown) == len(rows) else f"（以下仅列出前 {len(shown)} 个）"
    lines = [header or f"找到{len(rows)}首曲目：{omitted}"]
    lines += [
        f"{r.id}：{r.title}{'（日服限定）' if f else ''}" for r, f in zip(shown, flags)
    ]
    lines.append(hint)
    if note := list_jp_note([bool(f) for f in flags[: len(shown)]]):
        lines.append(note)
    return "\n".join(lines)


def is_we_only(row: ChuSongData) -> bool:
    """是否 WE-only 独立行（全部谱面均为 WE；对齐舞萌「纯宴曲」判定）。"""
    return bool(row.charts) and all(c.is_we for c in row.charts)


def chart_line(chart) -> str:
    """谱面 → 单行展示（``MASTER 14+（14.6）`` / ``WE 狂☆5``）。

    bas/adv 官方不公布定数（恒 None）、WE 无定数——只显示标级；WE 以
    kanji+star 标识（Random 类无固定标级，level 空如实不显示）。
    """
    name = CHU_DIFF_DISPLAY[chart.difficulty]
    if chart.difficulty == ChuDifficulty.WORLDS_END:
        star = f"☆{chart.star}" if chart.star is not None else ""
        return f"{name} {chart.we_kanji}{star}".strip()
    if chart.level_value is not None:
        return f"{name} {chart.level}（{chart.level_value:.1f}）"
    return f"{name} {chart.level}".strip() if chart.level else name


def version_display(row: ChuSongData) -> str:
    """行 → 版本显示串（CN 批次名 / JP 代名；两轨独立显示，不做换算）。"""
    if row.is_cn and (name := cn_version_name(row.version_cn)) is not None:
        return name
    if row.is_jp:
        return row.version_jp or ""
    return str(row.version_cn or "")


def category_display(row: ChuSongData) -> str:
    """行 → 分类显示（CN 中文译名优先，JP-only 显示日文 catname）。"""
    return row.genre_cn or row.genre_jp or "-"


def level_summary(row: ChuSongData) -> str:
    """行 → 推荐曲标级摘要（非 WE 谱 chart_line 连接；纯 WE 行如实展示 WE
    谱——今日运势对齐舞萌「含宴谱」口径时可随到 WE-only 行）。"""
    lines = [chart_line(c) for c in row.charts if not c.is_we]
    if not lines:
        lines = [chart_line(c) for c in row.charts]
    return "/".join(lines)


def brief_of_row(row: ChuSongData) -> SongBrief:
    """行 → 跨游戏查歌条目（GameAdapter 出口）。"""
    return SongBrief(
        game=GAME_CHUNITHM,
        song_id=row.id,
        title=row.title,
        artist=row.artist,
        category=category_display(row),
        version=version_display(row),
        cover_key=f"chunithm/{row.image}" if row.image else None,
    )


class ChunithmSongService:
    """中二查歌族服务单例（见模块级 ``chu_song_service``）。"""

    def __init__(self) -> None:
        self._ready = asyncio.Event()
        # 并集 catalog（指纹失效重建；None = 尚未加载）
        self._catalog: dict[int, ChuSongData] | None = None
        self._fingerprint: str | None = None
        # 别名索引：归一化别名 → 曲 id 集（native + inherited 合并）
        self._alias_index: dict[str, set[int]] = {}
        # 归一化标题缓存（曲 id → normalize_text(title)）：标题搜索走归一，
        # 否则日文汉字标题（如「神鳴」）对简体输入（「神鸣」）恒 miss，
        # 且此类别名因「与曲名归一相同」被索引去重后无路可查（2026-12-04
        # 线上实测「中二查歌 神鸣」NOT_FOUND）
        self._title_norm: dict[int, str] = {}
        # 汉字骨架缓存：去除非汉字后只用于搜索。
        self._title_han: dict[int, str] = {}

    # -- 生命周期 ----------------------------------------------------------

    def is_loaded(self) -> bool:
        """曲库是否已就绪（谱师词表注入等非阻塞窥探用；不触发加载）。"""
        return self._ready.is_set() and self._catalog is not None

    async def ensure_loaded(self) -> dict[int, ChuSongData]:
        """等待曲库就绪并返回并集 catalog（指纹失效时重建）。"""
        fp = self._current_fingerprint()
        if self._catalog is not None and self._fingerprint == fp:
            return self._catalog
        await self._load()
        return self._catalog or {}

    def _current_fingerprint(self) -> str | None:
        from . import chunithm_db

        return chunithm_db.CURRENT_CHU_FINGERPRINT

    async def _load(self) -> None:
        """库读 → catalog + 别名索引（空库置空视图，不阻塞查询路径）。"""
        from . import chunithm_db

        song_rows, chart_rows = await store.load_chu_catalog()
        catalog = chunithm_db._rows_to_catalog(song_rows, chart_rows)
        index = await self._build_alias_index(catalog)
        self._catalog = catalog
        self._alias_index = index
        self._title_norm = {i: normalize_text(r.title) for i, r in catalog.items()}
        self._title_han = {i: han_skeleton(r.title) for i, r in catalog.items()}
        self._fingerprint = self._current_fingerprint()
        if not self._ready.is_set():
            logger.info(f"中二查歌视图就绪：{len(catalog)} 曲")
        self._ready.set()

    async def reload_aliases(self) -> None:
        """本地别名变更后热更新（只重建索引，不动 catalog）。"""
        await self.ensure_loaded()
        if self._catalog is not None:
            self._alias_index = await self._build_alias_index(self._catalog)

    async def inject(self, catalog: dict[int, ChuSongData]) -> None:
        """直接注入 catalog 并置就绪（测试注入；指纹置 None 防库读覆盖，
        索引随之重建）。"""
        self._catalog = catalog
        self._fingerprint = None
        self._alias_index = await self._build_alias_index(catalog)
        self._title_norm = {i: normalize_text(r.title) for i, r in catalog.items()}
        self._title_han = {i: han_skeleton(r.title) for i, r in catalog.items()}
        self._ready.set()

    # -- 视图与搜索域 ------------------------------------------------------

    async def _view(self, view: str) -> "list[ChuSongData]":
        """视图曲目集（搜索域）：CN = is_cn；JP = is_jp（完整日服视图）。

        WE-only 独立行排除出搜索域（对齐舞萌「纯宴曲不入查歌族搜索域」），
        仅 id 直查可达。
        """
        catalog = await self.ensure_loaded()
        return [
            row
            for row in catalog.values()
            if (row.is_cn if view == "cn" else row.is_jp) and not is_we_only(row)
        ]

    async def jp_rows(self) -> "list[ChuSongData]":
        """日服视图曲行（制霸领先代预览等 JP 口径消费；WE-only 独立行不入）。"""
        return await self._view("jp")

    async def cn_rows(self) -> "list[ChuSongData]":
        """CN 视图曲行（猜歌池等娱乐指令消费；WE-only 独立行不入——
        与 :meth:`jp_rows` 对称的公开出口）。"""
        return await self._view("cn")

    async def random(
        self,
        *,
        difficulty: "ChuDifficulty | None" = None,
        level: "str | None" = None,
        genre_group: "str | None" = None,
        include_we: bool = False,
        rng: "_random.Random | None" = None,
    ) -> "tuple[ChuSongData, ChuChartData] | None":
        """随机谱面（CN 视图，组织对齐舞萌 ``SongService.random``）：

        - 按谱面均匀（(曲, 谱面) 对等权抽取），``rng`` 可注入（今日运势
          「同人同日结果稳定」的种子随机，缺省进程全局随机）；
        - ``include_we=False``（默认）排 WE 谱——对齐舞萌随机排宴谱口径，
          WE-only 独立行随之不入池；``True`` 全谱面参与（今日运势对齐舞萌
          「含宴谱」口径用，WE-only 行随之可入）；
        - ``genre_group``：combo 分类组名（词表解析在调用方，公开词表
          ``combo.GENRE_WORDS``）；匹配 = norm(genre_cn or genre_jp) ∈ 组
          值集，与条件组合查询同源。
        """
        from .games.chunithm import combo as chu_combo

        members = chu_combo.genre_group_members(genre_group) if genre_group else None
        catalog = await self.ensure_loaded()
        candidates: "list[tuple[ChuSongData, ChuChartData]]" = []
        for row in catalog.values():
            if not row.is_cn:
                continue
            if (
                members is not None
                and chu_combo.norm_text(row.genre_cn or row.genre_jp or "")
                not in members
            ):
                continue
            for chart in row.charts:
                if chart.is_we and not include_we:
                    continue
                if difficulty is not None and chart.difficulty != difficulty:
                    continue
                if level is not None and chart.level != level:
                    continue
                candidates.append((row, chart))
        return (rng or _random).choice(candidates) if candidates else None

    # -- 查询 ----------------------------------------------------------

    async def by_id(self, song_id: int, view: str = "cn") -> "ChuSongData | None":
        """按 id 取行（限定视图）；不存在返回 None。"""
        catalog = await self.ensure_loaded()
        row = catalog.get(song_id)
        if row is None:
            return None
        return row if (row.is_cn if view == "cn" else row.is_jp) else None

    async def resolve_id(self, song_id: int) -> "tuple[ChuSongData, bool] | None":
        """数字 id → (行, 仅日服)：CN 优先、JP 兜底并打标（日服 fallback）。

        对齐舞萌 ``resolve_raw_chart`` 的「CN miss → JP + 标注」口径；中二
        id 无 DX 偏移/宴 6 位段——普通曲目直接查。"""
        catalog = await self.ensure_loaded()
        row = catalog.get(song_id)
        if row is None:
            return None
        if row.is_cn:
            return row, False
        if row.is_jp:
            return row, True
        return None

    async def preview_candidates(self, query: str) -> "list[tuple[ChuSongData, bool]]":
        """静态谱面预览查询键 → 候选曲目 (行, 是否日服限定)。

        与查歌族保持同一定位链：数字 id 直查；非数字先别名（CN→JP），再无
        视图标题搜索（CN→JP）。多命中由调用方列 id 让用户消歧，不擅自选首条。
        """
        key = query.strip()
        if not key:
            return []
        if key.isdigit():
            hit = await self.resolve_id(int(key))
            return [hit] if hit is not None else []
        for view in ("cn", "jp"):
            rows, _ = await self.by_alias_detail(key, view)
            if rows:
                return [(row, view == "jp" and not row.is_cn) for row in rows]
        for view in ("cn", "jp"):
            rows = await self.search_title(key, view)
            if rows:
                return [(row, view == "jp" and not row.is_cn) for row in rows]
        return []

    async def find_we_chart(
        self, we_id: int
    ) -> "tuple[ChuSongData, ChuChartData, bool] | None":
        """按 WE 条目官方 id 定位谱面（直接解析 ``WE+<id>``，可及 WE-only）。"""
        catalog = await self.ensure_loaded()
        for row in sorted(catalog.values(), key=lambda item: item.id):
            for chart in row.charts:
                if chart.is_we and chart.we_id == we_id:
                    return row, chart, not row.is_cn
        return None

    async def search_title(self, keyword: str, view: str = "cn") -> "list[ChuSongData]":
        """完整标题归一 + 汉字骨架匹配；精确命中置顶、id 升序。

        完整归一覆盖大小写/全半角/简繁/和制汉字；骨架忽略假名、符号、英文
        和数字，`橙幻想乡音头` 可命中 `橙の幻想郷音頭`。`々` 不展开，
        `〇/零` 同类。

        归一为必需而非增强：日文汉字标题（「神鳴」）对简体输入（「神鸣」）
        原始 lower 子串恒 miss，而该别名因与曲名归一相同被别名索引去重
        ——不归一则无任何路径可查（2026-12-04 线上实测）。
        """
        await self.ensure_loaded()
        kw = normalize_text(keyword)
        han_kw = han_skeleton(keyword)
        rows: list[tuple[int, ChuSongData]] = []
        for row in await self._view(view):
            tier = title_match_tier(
                self._title_norm.get(row.id, ""),
                kw,
                self._title_han.get(row.id, ""),
                han_kw,
            )
            if tier is not None:
                rows.append((tier, row))
        return [row for _, row in sorted(rows, key=lambda item: (item[0], item[1].id))]

    async def search_artist(self, artist: str, view: str = "cn") -> "list[ChuSongData]":
        """曲师查歌（大小写不敏感精确匹配）。"""
        kw = artist.lower()
        return [r for r in await self._view(view) if r.artist.lower() == kw]

    async def search_bpm(
        self, minimum: float, maximum: float, view: str = "cn"
    ) -> "list[ChuSongData]":
        """BPM 查歌（闭区间；bpm 空/非数值行跳过）。"""
        hits = []
        for row in await self._view(view):
            try:
                bpm = float(row.bpm)
            except (TypeError, ValueError):
                continue
            if minimum <= bpm <= maximum:
                hits.append(row)
        return hits

    async def search_level_value(
        self, min_ds: float, max_ds: float, view: str = "cn"
    ) -> "list[ChuSongData]":
        """定数查歌（闭区间）：非 WE 谱面任一定数落入即命中（WE 无定数）。"""
        return [
            row
            for row in await self._view(view)
            if any(
                c.level_value is not None
                and not c.is_we
                and min_ds <= c.level_value <= max_ds
                for c in row.charts
            )
        ]

    async def search_designer(
        self, designer: str, view: str = "cn"
    ) -> "list[ChuSongData]":
        """谱师查歌（等价类包含式，精确命中置前——对齐舞萌 ``by_note_designer``）。

        查询名经 :func:`core.designer.build_needles` 取等价类 needle 集（本名 +
        假名折叠变体 + 查询别名/別名義图/curated 名义串），任一 needle 整串
        包含于归一后的 ``note_designer`` 即命中——谱师匹配原语与舞萌谱师查歌、
        随心配 S-10 单源（2026-12-05 用户定案，此前为裸 lower 子串、无排序）；
        谱面署名与查询全等（忽略大小写）的曲排前。匹配域 = 非 WE 谱面。
        """
        from .designer import match as designer_match
        from .designer import build_needles

        needles = build_needles(designer)
        want = designer.lower()
        exact: "list[ChuSongData]" = []
        partial: "list[ChuSongData]" = []
        for row in await self._view(view):
            names = [
                (c.note_designer or "").strip()
                for c in row.charts
                if not c.is_we and c.note_designer
            ]
            if any(designer_match(n, needles) for n in names if n != "-"):
                # 别名查询（昵称永不出现于署名）恒走包含式，全部落在 partial
                (exact if any(n.lower() == want for n in names) else partial).append(
                    row
                )
        return exact + partial

    async def by_alias_detail(
        self, alias: str, view: str = "cn"
    ) -> "tuple[list[ChuSongData], tuple[str, str, str] | None]":
        """按别名定位（``view`` 视图内命中）：别名索引 → 行列表。

        索引含 native + inherited 全量；精确未命中剥一层谱面前后缀重查
        （继承别名入库时已剥，此处兜底用户手写前缀形态；剥离信息透传供
        展示层提示）。CN 视图未命中时由调用方转 JP 兜底。
        """
        await self.ensure_loaded()
        ids, stripped = self._alias_lookup(alias)
        rows = [
            row
            for sid in sorted(ids)
            if (row := (self._catalog or {}).get(sid)) is not None
            and (row.is_cn if view == "cn" else row.is_jp)
            and not is_we_only(row)
        ]
        return rows, (stripped if ids else None)

    def _alias_lookup(
        self, alias: str
    ) -> "tuple[set[int], tuple[str, str, str] | None]":
        """「精确查 → 未命中剥一层重查」骨架（与舞萌 ``_alias_lookup`` 同构）。"""
        ids = self._alias_index.get(normalize_text(alias), set())
        stripped = None if ids else strip_chart_prefix(alias)
        if stripped:
            ids = self._alias_index.get(normalize_text(stripped[0]), set())
        return ids, stripped

    # -- 别名 ------------------------------------------------------------

    async def aliases_of(self, song_id: int) -> "tuple[list[str], list[str]]":
        """曲目别名 ``(native, inherited)``（core.work 读时继承单源）。"""
        from . import work

        native, inherited = await work.aliases_of(GAME_CHUNITHM, song_id)
        return native, inherited

    async def _build_alias_index(
        self, catalog: dict[int, ChuSongData]
    ) -> dict[str, set[int]]:
        """全量别名索引：native（chu_alias + 本地）+ inherited（跨游戏继承）。

        **批量读**（2026-12-03 真机反馈：逐曲调 work.aliases_of 在生产库
        1715 曲上是数千次查询往返，首次查询秒级卡顿）——6 次全表读 +
        纯内存循环，语义与 :func:`core.work.aliases_of` 逐曲口径逐条等价：
        native = chu_alias 快照 + 本地别名（chunithm）；inherited = 同
        music_work 其他游戏成员的别名经 ``strip_chart_prefix`` 剥一层谱面
        类型前后缀（含宿主曲宴汉字动态集）→ 归一 → 黑名单 → 去重。WE-only
        行不进索引（别名挂宿主——C0 融合层已把别名对齐到宿主 id，此处仅
        防御）。
        """
        from . import store
        from .provider import ALIAS_SOURCES
        from ..constants import strip_chart_prefix

        # native：中二远端快照 + 本地（一次全量）
        native_by_song = await store.load_chu_aliases(["lxns"])
        for la in await store.get_local_aliases(GAME_CHUNITHM):
            native_by_song.setdefault(la.song_id, []).append(la.alias)
        # 继承源：舞萌侧原生别名（合并库一次 + 舞萌本地一次）与挂接表
        mai_native = await store.load_song_aliases(list(ALIAS_SOURCES))
        for la in await store.get_local_aliases(GAME_MAIMAI):
            mai_native.setdefault(la.song_id, []).append(la.alias)
        peers_of: dict[tuple[str, int], list[tuple[str, int]]] = {}
        members = await store.load_music_work_members()
        by_work: dict[int, list[store.MusicWorkMember]] = {}
        for m in members:
            by_work.setdefault(m.work_id, []).append(m)
        for group in by_work.values():
            for m in group:
                peers_of[(m.game, m.song_id)] = [
                    (o.game, o.song_id) for o in group if o is not m
                ]
        excludes = await store.load_alias_excludes(GAME_CHUNITHM)
        utage_kanji = await store.get_utage_kanji()

        index: dict[str, set[int]] = {}
        for song_id, row in catalog.items():
            if is_we_only(row):
                continue
            seen = {normalize_text(a) for a in native_by_song.get(song_id, [])}
            title_key = normalize_text(row.title)
            aliases = list(native_by_song.get(song_id, []))
            for peer_game, peer_id in peers_of.get((GAME_CHUNITHM, song_id), []):
                peer_aliases = (
                    mai_native.get(peer_id, [])
                    if peer_game == GAME_MAIMAI
                    else native_by_song.get(peer_id, [])
                )
                extra = utage_kanji.get(peer_id, set())
                for alias in peer_aliases:
                    stripped = strip_chart_prefix(alias, extra_prefixes=extra)
                    text = stripped[0] if stripped else alias
                    norm = normalize_text(text)
                    if not norm or norm in seen or norm in excludes.get(song_id, set()):
                        continue
                    seen.add(norm)
                    aliases.append(text)
            for alias in aliases:
                if alias and normalize_text(alias) != title_key:
                    index.setdefault(normalize_text(alias), set()).add(song_id)
        return index


chu_song_service = ChunithmSongService()
"""中二查歌族服务单例，查歌族/别名族中二分派共享。"""


class ChunithmAdapter:
    """中二节奏适配器：:class:`~core.games.protocol.GameAdapter` 协议实现。

    查询域 CN 视图（国服为主、日服兜底的既定口径）；JP fallback 是
    ``resolve_id``/查歌链的调用方职责，协议面保持与舞萌对称的最小交集。
    """

    game: GameId = GAME_CHUNITHM
    zh_name = "中二节奏"

    async def brief_of(self, song_id: int) -> "SongBrief | None":
        row = await chu_song_service.by_id(song_id, "cn")
        if row is None:
            row = await chu_song_service.by_id(song_id, "jp")
        return brief_of_row(row) if row is not None else None

    async def briefs_by_title(self, keyword: str) -> "list[SongBrief]":
        rows = await chu_song_service.search_title(keyword)
        return [brief_of_row(r) for r in rows]

    async def briefs_by_artist(self, artist: str) -> "list[SongBrief]":
        rows = await chu_song_service.search_artist(artist)
        return [brief_of_row(r) for r in rows]

    async def briefs_by_bpm(self, minimum: float, maximum: float) -> "list[SongBrief]":
        rows = await chu_song_service.search_bpm(minimum, maximum)
        return [brief_of_row(r) for r in rows]

    async def briefs_by_level_value(
        self, min_ds: float, max_ds: float
    ) -> "list[SongBrief]":
        rows = await chu_song_service.search_level_value(min_ds, max_ds)
        return [brief_of_row(r) for r in rows]

    async def briefs_for_name(self, name: str) -> "list[SongBrief]":
        if name.isdigit():
            hit = await chu_song_service.resolve_id(int(name))
            return [brief_of_row(hit[0])] if hit else []
        rows, _ = await chu_song_service.by_alias_detail(name)
        if not rows:
            rows, _ = await chu_song_service.by_alias_detail(name, "jp")
        return [brief_of_row(r) for r in rows]

    async def aliases_of(self, song_id: int) -> "tuple[list[str], list[str]]":
        return await chu_song_service.aliases_of(song_id)
