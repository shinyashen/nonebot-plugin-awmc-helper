"""查分服务门面：b50 / 全量成绩 / minfo / 牌子 / 玩家信息 / RA 排名 统一入口。

方法按绑定的数据源路由到 :mod:`core.sources` 注册表中的适配器：能力门禁
（如 NET 不支持全量成绩）由适配器基类默认实现统一产生「暂不支持」文案，
曲库视图选择经 :meth:`ScoreService.view_of`，本模块不再写任何 service 分支。
异常映射与落雪续期管线同样在 core.sources（规划 §5.4：所有 maimai-py / ext
异常在适配层捕获转用户文案，子插件只收 :class:`UserScoreError`）。

子插件与第三方 b50 变体一律从本模块导入（:data:`__all__`）。
"""

from typing import TYPE_CHECKING, cast

from maimai_py import (
    Song,
    SongType,
    PlayerSong,
    PlayerBests,
    ScoreExtend,
    MaimaiScores,
    current_version,
    current_version_jp,
)

from .calc import build_bests
from .plates import PlatesView
from .songdb import Scope
from .binding import SERVICE_DIVINGFISH, UserBinding
from .sources import (
    Capability,
    UserScoreError,
    DivingFishSource,
    source_of,
    access_denied_hint,
)
from ..constants import b15_cutoff_version
from .score_canonical import canonicalize_scores
from .score_validation import filter_valid_scores

if TYPE_CHECKING:
    from maimai_py import DivingFishPlayer

    from .ext.divingfish import RankUser

__all__ = ["UserScoreError", "access_denied_hint", "build_bests", "score_service"]
"""模块公开面：第三方 b50 变体（pc50 等）从 core.score 一站式导入；自行捕获
maimai-py 异常的第三方（如传分插件）用 :func:`access_denied_hint` 取「未同意用户
协议 / 隐私限制」文案，勿复刻。"""


class ScoreService:
    """查分服务门面：签名与原实现一致，实现按数据源分派到适配器。"""

    @staticmethod
    def _src(binding: UserBinding):
        return source_of(binding.service)

    # ---- 数据源能力 / 视图查询（帮助标注、插件视图切换、抓取提示用） ----

    def view_of(self, service: str) -> Scope:
        """数据源对应的曲库视图：涉及曲库视图的功能统一经此取用。

        迁移后清成空串或未知的 ``service`` 没有可用个人数据源；纯曲库展示
        按未绑定用户的默认国服视图处理。需要个人成绩的操作仍各自经
        :func:`source_of` 严格校验，此处不承担凭据门禁。
        """
        try:
            return source_of(service).view
        except UserScoreError:
            return "cn"

    def supports(self, service: str, cap: "Capability | str") -> bool:
        """数据源是否声明支持某能力域（软降级/文案判断用；硬门禁走方法调用）。

        ``cap`` 接受能力域成员或其 value 字符串（str 混入枚举，二者等值）。
        """
        return cap in source_of(service).capabilities

    def needs_fetch(self, binding: UserBinding) -> bool:
        """查询前是否需要真实抓取（NET 窗口缓存过期等；handler 发提示用）。"""
        return self._src(binding).needs_fetch(binding)

    async def notify_fetch_if_needed(self, binding: UserBinding) -> None:
        """需要真实抓取时先发「正在登录日服 NET 抓取成绩」提示（score_query
        的 minfo/b50/条件50 三处共用单源，守卫口径不再各写一份；窗口缓存
        命中静默——仅 NET 源覆写 needs_fetch，无需再判视图）。"""
        if not self.needs_fetch(binding):
            return
        from nonebot_plugin_alconna.uniseg import UniMessage

        await UniMessage.text(" 正在登录日服 NET 抓取成绩，请稍候…").send(
            at_sender=True
        )

    def player_profile(self, binding: UserBinding):
        """数据源玩家身份（NET 官方资料，供卡面渲染；其余源 None）。"""
        return self._src(binding).player_profile(binding)

    # ---- 查分操作（按数据源路由） ----

    async def get_player(self, binding: UserBinding, notify_slow=None):
        return await self._src(binding).get_player(binding, notify_slow)

    async def get_b50(
        self, binding: UserBinding, notify_slow=None
    ) -> "MaimaiScores | PlayerBests":
        """B50（b35 + b15 与总 rating）；NET 数据源走日服组装链路。

        两个返回类型对渲染层 duck-compatible（rating/b35/b15/scores 字段同构）。
        """
        result = await self._src(binding).get_b50(binding, notify_slow)
        result = await _canonicalize_b50(result, self.view_of(binding.service))
        return _sanitize_bests(result)

    async def get_minfo(
        self,
        song: Song,
        binding: UserBinding | None,
        song_type: SongType | None = None,
        notify_slow=None,
    ) -> PlayerSong | None:
        """单曲成绩。

        已绑定且有凭据但无成绩时返回 None（= 未游玩，对齐 Hoshino 原版按条目
        id 查询的 ``MusicNotPlayError`` →「您未游玩过曲目」语义）；binding 为
        None 的形态（API 容错保留）成绩为空的 PlayerSong 原样返回——minfo
        指令经 ``SessionQueryBinding`` 门禁后必传绑定（未绑定出引导文案，
        2026-11-30 对齐 Hoshino GetUserAndAuth），不再有「未绑定纯谱面卡」
        消费方。

        ``song_type``：本次查询指向的谱面类型（数字 id 形状 / 唯一命中条目的
        类型）。给出时**该类型**无成绩即算未游玩——双谱曲「标准谱有分、DX 谱
        没分」时查 DX 谱应提示未游玩，而不是画一张全「未游玩」的空卡；为 None
        时任一类型有成绩即算玩过（名称命中多条目等场景；宴条目按
        ``SongType.UTAGE`` 收窄，指令层再按 diff_id 精确到成绩行）。
        """
        src = source_of(binding.service if binding is not None else SERVICE_DIVINGFISH)
        result = await src.get_minfo(song, binding, song_type, notify_slow)
        if result is None:
            return None
        scope = self.view_of(
            binding.service if binding is not None else SERVICE_DIVINGFISH
        )
        result.scores = await canonicalize_scores(result.scores, scope, songs=[song])
        result.scores = filter_valid_scores(result.scores, context="单曲成绩")
        # 未绑定容错分支保留历史语义（空 PlayerSong 原样返回）；绑定查询在
        # 异常行被全部剔除后仍按「该谱面类型无有效成绩」返回 None。
        return result if result.scores or binding is None else None

    async def get_scores_all(
        self, binding: UserBinding, notify_slow=None
    ) -> MaimaiScores:
        """全量成绩（牌子 / ap50 / 表格的基础）：凭据按绑定标志确定性路由。"""
        result = await self._src(binding).get_scores_all(binding, notify_slow)
        result = cast(
            MaimaiScores,
            await _canonicalize_full_scores(result, self.view_of(binding.service)),
        )
        return cast(MaimaiScores, _sanitize_bests(result))

    async def get_plates(
        self, binding: UserBinding, plate: str, notify_slow=None
    ) -> PlatesView:
        """牌子进度（判牌语义按数据源：CN 走库对象、NET 走本地判牌，见
        :meth:`core.sources.SourceBase.get_plates`）。"""
        return await self._src(binding).get_plates(binding, plate, notify_slow)

    async def get_my_ranking(
        self, binding: UserBinding, notify_slow=None
    ) -> "tuple[RankUser, int] | None":
        """RA 榜个人定位：返回 (榜内条目, 名次)；未上榜 None（仅水鱼支持）。"""
        return await self._src(binding).get_my_ranking(binding, notify_slow)

    async def get_b50_by_username(
        self, username: str
    ) -> "tuple[DivingFishPlayer, PlayerBests]":
        """水鱼公开代查：b50 <水鱼用户名>（无需绑定）。"""
        src = cast(DivingFishSource, source_of(SERVICE_DIVINGFISH))
        player, bests = await src.get_b50_public(username)
        bests = cast(PlayerBests, await _canonicalize_b50(bests, "cn"))
        return player, bests


score_service = ScoreService()
"""成绩服务单例。"""


async def _canonicalize_full_scores(result: MaimaiScores, scope: Scope) -> MaimaiScores:
    """校准全量及两侧分区成绩；共享原对象身份只替换一次。"""
    sources: list[ScoreExtend] = [
        *result.scores,
        *result.scores_b35,
        *result.scores_b15,
    ]
    normalized = await canonicalize_scores(sources, scope)
    n_all = len(result.scores)
    n_b35 = len(result.scores_b35)
    result.scores = normalized[:n_all]
    result.scores_b35 = normalized[n_all : n_all + n_b35]
    result.scores_b15 = normalized[n_all + n_b35 :]
    return result


async def _canonicalize_b50(
    result: MaimaiScores | PlayerBests, scope: Scope
) -> PlayerBests:
    """统一校准 B50 候选并重排 B35/B15，保留源站 RA。"""
    scores = await canonicalize_scores([*result.scores_b35, *result.scores_b15], scope)
    current = current_version_jp.value if scope == "jp" else current_version.value
    return build_bests(
        scores,
        key=lambda score: (
            score.dx_rating or 0,
            score.dx_score or 0,
            score.achievements or 0,
        ),
        latest_version_value=b15_cutoff_version(current),
    )


def _sanitize_bests(
    result: MaimaiScores | PlayerBests,
) -> MaimaiScores | PlayerBests:
    """过滤 B50/全量成绩，并同步重算受影响的分侧统计。"""
    b35 = filter_valid_scores(result.scores_b35, context="B35 成绩")
    b15 = filter_valid_scores(result.scores_b15, context="B15 成绩")
    result.scores_b35 = b35
    result.scores_b15 = b15
    result.rating_b35 = int(sum(score.dx_rating or 0 for score in b35))
    result.rating_b15 = int(sum(score.dx_rating or 0 for score in b15))
    result.rating = result.rating_b35 + result.rating_b15
    if not isinstance(result, PlayerBests):
        result.scores = filter_valid_scores(result.scores, context="全量成绩")
    return result
