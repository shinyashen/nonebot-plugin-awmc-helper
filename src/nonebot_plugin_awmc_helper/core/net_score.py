"""日服 NET 成绩组装：NET 记录 → maimai-py Score（JP 视图映射）→ B50。

不走 maimai-py 的 ``client.bests()``：其曲库映射与 b35/b15 划分都按国服视图
（CN 曲库 + ``current_version``），日服限定曲查不到、国服定数 ≠ 日服定数。
本模块用规范表 JP 视图（``core.songs`` 缓存）按「曲名 + 谱面类型 + 难度」
定位谱面，ra/评级/DX 星与 maimai-py ``MaimaiScores.configure`` 同口径，b35/b15
划分用 ``current_version_jp``（maimai_py 内置 = 日服现行版本）。

NET 记录页无谱面内部 id（曲名即唯一线索，dxrating 同样按标题匹配其曲库）；
数据滞后导致未匹配的记录逐条 log warning 后跳过，不阻塞 B50 组装。
抓取与组装分层：本模块不感知绑定语义与用户文案，冷却检查在 core.score 分派处。
"""

import re
import time
from typing import TypeVar
from dataclasses import dataclass

from nonebot import logger
from maimai_py import (
    Song,
    Score,
    FCType,
    FSType,
    RateType,
    SongType,
    LevelIndex,
    PlayerBests,
    ScoreExtend,
    SongDifficulty,
    SongDifficultyUtage,
    current_version_jp,
)

from . import store
from .calc import build_bests, score_extend, compute_rating
from .songs import song_service, utage_diff_by_kanji
from ..config import plugin_config
from .ext.net import NetPlayer, NetRecord, NetCredentials, MaimaiNetClient
from ..constants import (
    LEVEL_INDEX_BY_EN,
    root_song_id,
    normalize_text,
    b15_cutoff_version,
)

# NET 记录的 fc/fs 字符串（fc/fcp/ap/app、sync/fs/fsp/fsd/fsdp）本就是
# maimai_py 枚举名的小写形式，直接按名转枚举（与上游 providers/lxns.py 同口径）
_FlagT = TypeVar("_FlagT", FCType, FSType)

# 宴谱记录标题的 kanji 前缀（机台库标题形态「[蛸]チルノの…」，ASCII 方括号
# 为主；全角【】一并容忍）。NET 记录页无谱面内部 id，宴谱靠「剥前缀得宿主
# 标题 + kanji 对位」定位
_UTAGE_TITLE_PREFIX = re.compile(r"^[\[【]([^\]】])[\]】]")


def _flag_of(enum_cls: type[_FlagT], value: str | None) -> _FlagT | None:
    """记录 fc/fs 字符串 → 枚举；空值/未知名（官方新增徽章）返回 None。"""
    if not value:
        return None
    try:
        return enum_cls[value.upper()]
    except KeyError:
        return None


# 抓取失败后的短退避（秒）：窗口缓存由成功抓取填充，失败不占窗口，
# 但也不允许立刻重试轰炸官方（凭据错误连续重试是最典型场景）
FETCH_FAIL_BACKOFF_SECONDS = 60


class NetScoreError(Exception):
    """NET 查分业务错误（message 面向用户；score 层统一转 UserScoreError）。"""


@dataclass
class _Chart:
    """NET 记录匹配结果：日服视图谱面及其所属曲。"""

    song: Song
    diff: SongDifficulty


class NetScoreService:
    """日服 NET 查分：抓取 + JP 视图映射 + 组装 + 窗口缓存。

    交互模型（2026-09-26 重设计）：一次抓取拿到全量成绩后，在冷却窗口内
    b50 / minfo 等指令共享同一份组装结果（0 请求秒回）——即冷却语义是
    「两次**抓取**的最小间隔」而非「两次查询的间隔」。进程内存态，重启清零。
    """

    def __init__(self) -> None:
        self._window_cache: dict[
            tuple[str, str], tuple[float, list[ScoreExtend], NetPlayer | None]
        ] = {}
        # (platform, user_id) → (fetched_at, 组装后的全量成绩, 登录时抓到的首页身份)
        # 每绑定一份全量成绩（几百 KB 级），设条目上限防长期运行无界增长
        self._fail_until: dict[tuple[str, str], float] = {}
        # 抓取失败短退避，窗口内重试防轰炸
        self._title_index: tuple[str | None, dict[str, list[Song]]] = (None, {})
        # 标题索引随曲库指纹缓存：(fingerprint, {归一化标题: [Song]})

    _WINDOW_CACHE_MAX = 32
    """窗口缓存条目上限（超出淘汰最旧抓取，量级按活跃绑定数估）."""

    def _window(self) -> int:
        return max(0, plugin_config.awmc_net_cooldown_minutes) * 60

    @staticmethod
    def _key(binding) -> tuple[str, str]:
        return (binding.platform, binding.user_id)

    def needs_fetch(self, binding) -> bool:
        """窗口内是否需要真实抓取（handler 据此先发「正在抓取」提示）。"""
        window = self._window()
        if window <= 0:
            return True
        entry = self._window_cache.get(self._key(binding))
        return entry is None or time.monotonic() - entry[0] >= window

    # -- 抓取与组装 -----------------------------------------------------------

    async def fetch_records(self, binding) -> tuple[list[NetRecord], NetPlayer | None]:
        """按绑定凭据登录 NET 并抓全曲记录 + 首页身份（错误透传 ext 层语义）。

        身份来自登录流的最后一跳 home/ 页（client.player），与成绩同一会话
        零额外请求；页面改版导致身份块缺失时为 None，不阻塞成绩组装。
        """
        creds = NetCredentials(
            sega_id=binding.net_sega_id or "", password=binding.net_password or ""
        )
        client = MaimaiNetClient()
        try:
            await client.login(creds)
            return await client.fetch_music_records(), client.player
        finally:
            await client.aclose()

    def player_of(self, binding) -> NetPlayer | None:
        """窗口内登录时抓到的首页身份（未抓取过/窗口清空返回 None）。"""
        entry = self._window_cache.get(self._key(binding))
        return entry[2] if entry is not None else None

    async def _merge_nameplate(self, binding, player: NetPlayer | None) -> None:
        """装备名牌 URL 持久缓存：抓到自定义即更新，抓不到回填上次结果。

        NET 收藏品区间歇性 302（实测成功率低），不持久化的话名牌会在
        「真实/缺省」间抖动；kv_cache 键按绑定隔离，玩家换名牌后随下一次
        抓取成功自动更新。确认装备「デフォルト」框（is_default 态）时反向
        写空串，防止更早缓存的自定义名牌在默认框时代复活。尽力而为：
        缓存层异常不影响查询主链路。
        """
        if player is None:
            return
        try:
            key = f"net_nameplate:{binding.platform}:{binding.user_id}"
            if player.nameplate_url:
                if await store.kv_get(key) != player.nameplate_url:
                    await store.kv_set(key, player.nameplate_url)
            elif player.nameplate_is_default:
                if await store.kv_get(key):
                    await store.kv_set(key, "")
            else:
                cached = await store.kv_get(key)
                if isinstance(cached, str) and cached:
                    player.nameplate_url = cached
        except Exception as e:
            logger.debug(f"net-score：名牌缓存读写失败（忽略）：{e!r}")

    async def get_scores(self, binding) -> tuple[list[ScoreExtend], bool]:
        """窗口内全量成绩（缓存优先）；返回 (scores, from_cache)。

        缓存未命中时真实抓取：失败进入短退避（NetError 等异常原样透传），
        成功写窗口缓存并清除退避标记。
        """
        key = self._key(binding)
        window = self._window()
        entry = self._window_cache.get(key)
        if window > 0 and entry is not None and time.monotonic() - entry[0] < window:
            return entry[1], True
        until = self._fail_until.get(key)
        if until is not None and time.monotonic() < until:
            remain = int(until - time.monotonic()) + 1
            raise NetScoreError(f"日服 NET 刚刚查询失败，请约 {remain} 秒后再重试")
        try:
            records, player = await self.fetch_records(binding)
        except Exception:
            self._fail_until[key] = time.monotonic() + FETCH_FAIL_BACKOFF_SECONDS
            raise
        await self._merge_nameplate(binding, player)
        scores = await self.assemble(records)
        if window > 0:
            self._window_cache[key] = (time.monotonic(), scores, player)
            while len(self._window_cache) > self._WINDOW_CACHE_MAX:
                # 淘汰最旧抓取（dict 保插入序；命中不续期，最旧即最久未抓）
                oldest = min(self._window_cache, key=lambda k: self._window_cache[k][0])
                del self._window_cache[oldest]
        else:
            self._window_cache.pop(key, None)
        return scores, False

    async def assemble(self, records: list[NetRecord]) -> list[ScoreExtend]:
        """NET 记录 → 组装成绩（JP 视图匹配 + ra/rate/DX 星；未匹配 log warning）。"""
        index = await self._title_index_map()
        unmatched: list[str] = []
        scores: list[ScoreExtend] = []
        for record in records:
            chart = self._resolve_chart(index, record)
            if chart is None:
                unmatched.append(f"{record.title} ({record.type}/{record.difficulty})")
                continue
            scores.append(self._to_score_extend(chart, record))
        if unmatched:
            logger.warning(
                f"net-score：{len(unmatched)} 条 NET 记录未匹配到日服视图"
                f"（数据滞后或官方改名）：{unmatched[:10]}"
                f"{'…' if len(unmatched) > 10 else ''}"
            )
        return scores

    # -- 指令接口（core.score 分派；窗口缓存内 0 请求） ------------------------

    async def get_b50(self, binding) -> PlayerBests:
        """日服 B50（b35 + b15 与总 rating）。"""
        scores, _ = await self.get_scores(binding)
        return self.bests_of(scores)

    async def get_minfo_scores(self, binding, song: Song) -> list[ScoreExtend] | None:
        """该曲全部谱面成绩（未游玩返回 None）；随窗口缓存复用。

        SD/DX 行 Score.id 为根 id（见 _to_score_extend）直接比较；宴行 id 为
        6 位 diff_id（>100000），按 ``root_song_id`` 折根后与宿主根 id 比对
        （% 10000 会误配同号普通曲，constants 单源折根）。
        """
        scores, _ = await self.get_scores(binding)
        hit = [
            s
            for s in scores
            if s.id == song.id
            or (s.type == SongType.UTAGE and root_song_id(s.id) == song.id)
        ]
        return hit or None

    async def build_b50(self, records: list[NetRecord]) -> PlayerBests:
        """NET 记录 → 日服 B50（纯组装，不触发抓取）。

        非指令链路 API：生产路径走 :meth:`get_b50`（窗口缓存 + 抓取）；
        测试直灌入口（跨仓当前无消费方：score-updater 的 B50 走
        render.best50.best50_bytes）。
        """
        return self.bests_of(await self.assemble(records))

    # -- 内部 ---------------------------------------------------------------

    async def _title_index_map(self) -> dict[str, list[Song]]:
        """日服视图标题索引：归一化标题 → Song 列表（随曲库指纹缓存）。

        命中判定必须带「索引非空」：``CURRENT_FINGERPRINT`` 仅在规范表重建
        管线中赋值，重启后到下次重建前为 None——与初始空缓存的键相同，
        无非空保护会把空索引误判为命中（服务器实测 2026-09-26：35 条全部
        未匹配即此因；对齐 songs._jp_songs_map 的 ``and 非空`` 模式）。
        """
        from . import songdb

        fp = songdb.CURRENT_FINGERPRINT
        if self._title_index[1] and self._title_index[0] == fp:
            return self._title_index[1]
        songs = await song_service.jp_all()
        index: dict[str, list[Song]] = {}
        for song in songs:
            index.setdefault(normalize_text(song.title), []).append(song)
        self._title_index = (fp, index)
        return index

    def _title_index_clear(self) -> None:
        """清空日服标题索引（测试用）：索引派生自日服视图、同按规范表指纹
        失效，测试换库后须与 ``song_service._jp_cache_clear`` 一并清。"""
        self._title_index = (None, {})

    def _resolve_chart(
        self, index: dict[str, list[Song]], record: NetRecord
    ) -> _Chart | None:
        """NET 记录 → 日服谱面；同名曲先按谱面类型过滤，唯一命中才有效。

        宴谱记录（type=utage）走 kanji 前缀定位：剥「[X]」前缀得宿主标题 →
        宿主的宴谱组按 kanji 对位（kanji 即官方给同宿主多张宴谱的区分标识）。
        """
        if record.type == "utage":
            return self._resolve_utage_chart(index, record)
        song_type = SongType.DX if record.type == "dx" else SongType.STANDARD
        level_index = LEVEL_INDEX_BY_EN.get(record.difficulty)
        if level_index is None:
            return None
        hits = []
        for song in index.get(normalize_text(record.title), []):
            diff = song.get_difficulty(song_type, level_index)
            if diff is not None:
                hits.append(_Chart(song=song, diff=diff))
        return hits[0] if len(hits) == 1 else None

    @staticmethod
    def _resolve_utage_chart(
        index: dict[str, list[Song]], record: NetRecord
    ) -> _Chart | None:
        """宴谱记录 → 日服宿主曲的该张宴谱（kanji 前缀剥除 + 对位）。

        前缀缺失/宿主无宴谱组/kanji 不配对/多义命中 → None（组装层照常记
        unmatched 警告，不阻塞其余记录）。
        """
        m = _UTAGE_TITLE_PREFIX.match(record.title)
        if m is None:
            return None
        kanji, host_title = m.group(1), normalize_text(record.title[m.end() :])
        hits = []
        for song in index.get(host_title, []):
            diff = utage_diff_by_kanji(song, kanji)
            if diff is not None:
                hits.append(_Chart(song=song, diff=diff))
        return hits[0] if len(hits) == 1 else None

    def _to_score_extend(self, chart: _Chart, record: NetRecord) -> ScoreExtend:
        """日服谱面 + NET 记录 → ScoreExtend（字段约定对齐 maimai_py Score 族）。"""
        song, diff = chart.song, chart.diff
        # 宴谱 diff 收窄到具体类（diff_id / is_buddy 为 Utage 子类字段）
        utage_diff = diff if isinstance(diff, SongDifficultyUtage) else None
        utage = utage_diff is not None
        # Song 本身无 type（SD/DX 折叠在根 id 下，谱面类型从 NET 记录取）
        score_type = (
            SongType.UTAGE
            if utage
            else SongType.DX
            if record.type == "dx"
            else SongType.STANDARD
        )
        # 宴谱不入 rating：RA 仅保持与 CN 源宴行同构（水鱼宴行存 ra），
        # b50/minfo 渲染均不消费；评级 buddy 按合计÷2 查档（SSS+=201 口径）
        fc = _flag_of(FCType, record.fc)
        ra = (
            0
            if utage
            else compute_rating(
                diff.level_value,
                record.achievement,
                fc=fc,
                version=current_version_jp.value,
            )
        )
        rate = (
            RateType._from_achievement(record.achievement / 2)
            if utage_diff is not None and utage_diff.is_buddy
            else RateType._from_achievement(record.achievement)
        )
        # DX 理论分 = 物量合计 × 3（maimai_py 单一事实源，勿手写展开；buddy
        # 宴谱物量列即左右合计，与成绩行 dx_score 的合计口径对齐）
        level_dx_score = diff.level_dx_score
        # Score.id：SD/DX 为根 id（水鱼 _deser_score % 10000、落雪 API 本就根
        # id）；宴谱为 6 位 diff_id 原样保留（对齐 maimai_py 水鱼/落雪两 provider
        # 的宴行约定，minfo 按 diff_id 精确对位成绩行）
        score = Score(
            id=utage_diff.diff_id if utage_diff is not None else song.id,
            level=diff.level,
            level_index=(
                LevelIndex.BASIC if utage else LEVEL_INDEX_BY_EN[record.difficulty]
            ),  # 宴行恒 LevelIndex(0)（maimai_py 反序列化同口径）
            achievements=record.achievement,
            fc=fc,
            fs=_flag_of(FSType, record.fs),
            dx_score=record.dx_score,
            dx_rating=ra,
            play_count=None,
            play_time=None,
            rate=rate,
            type=score_type,
        )
        return score_extend(
            score,
            title=song.title,
            level_value=diff.level_value,
            level_dx_score=level_dx_score,
            version=diff.version,
            dx_score=record.dx_score,
        )

    @staticmethod
    def bests_of(scores: list[ScoreExtend]) -> PlayerBests:
        """按 maimai_py MaimaiScores.configure 同口径组装 b35/b15 与总 rating。

        宴谱先滤（2026-11-30 起抓取含宴谱页 diff=10，此滤即真实生效），
        排序/拆分/求和收敛 core.calc.build_bests（版本侧用日服 B15 下界，
        CiRCLE 起同时包含上一名义版本）。
        """
        return build_bests(
            [s for s in scores if s.type in (SongType.STANDARD, SongType.DX)],
            key=lambda s: (s.dx_rating or 0, s.dx_score or 0, s.achievements or 0),
            latest_version_value=b15_cutoff_version(current_version_jp.value),
        )


net_score_service = NetScoreService()
"""日服 NET 查分服务单例。"""


async def net_best50_card(
    bests,
    binding,
    *,
    sub_of=None,
    flat: bool = False,
    label: str = "",
    layout: str = "b50",
) -> bytes:
    """NET B50 系卡面（主插件 b50/ap50/条件50 共用；业务装配在 core、渲染保持
    纯绘制——原在 render.best50，是 render 目录唯一反向依赖业务层的函数）。

    ``bests`` 为组装好的 b35/b15 结构（PlayerBests 或 MaimaiScores 同构字段）；
    身份取 NET 窗口缓存的玩家资料（缺失回退 SEGA ID），头像/段位认定/
    でらっクラス/名牌素材并发落盘注入。调用方负责抓取提示（needs_fetch）
    与成绩拉取——本函数只做身份装配 + 渲染。``flat=True`` 走条件50 flat 版式；
    ``label`` 为条件50 的称号条口径文案（非空时强制覆盖数据源称号，
    2026-10-01 QoL）；``layout`` 透传拆分版式（b40=收窄版式，2026-10-02）。
    """
    from .render import jp_cover
    from .binding import binding_service
    from ..constants import DEFAULT_THEME
    from .render.best50 import best50_bytes, best50_flat_bytes

    player = net_score_service.player_of(binding)
    identity = await jp_cover.net_player_assets(player)
    # 条件口径（label 非空）覆盖数据源称号（2026-10-01 QoL）
    trophy = label or (player.trophy_name if player else None) or None
    name = (player.name if player else None) or binding.net_sega_id or "maimai NET"
    common = dict(
        player=None,
        qqid=binding_service.qq_of(binding),
        service=binding.service,
        theme=binding.theme or DEFAULT_THEME,
        trophy_name=trophy,
        trophy_color=player.trophy_color if player else None,
        sub_of=sub_of,
        **identity,
    )
    if flat:
        return await best50_flat_bytes(
            name, bests.rating, bests.scores_b35, label=label, **common
        )
    return await best50_bytes(
        name,
        bests.rating,
        bests.rating_b35,
        bests.rating_b15,
        bests.scores_b35,
        bests.scores_b15,
        layout=layout,
        **common,
    )
