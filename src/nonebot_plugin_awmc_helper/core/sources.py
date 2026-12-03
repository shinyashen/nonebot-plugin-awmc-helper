"""数据源适配层：能力域（Capability）+ 按源适配器注册表。

三个查分数据源（水鱼 / 落雪 / 日服 NET）统一在此注册。「某数据源支持什么」
的唯一事实是适配器**覆写了哪些方法**——未覆写的能力走 :class:`SourceBase`
默认实现，统一给「暂不支持」的用户文案，门禁无需在调用侧散写 service 判断
（原 ``ScoreService._guard_cn`` 由此退役）。

- :class:`Capability`：查分能力域，一个成员 = 查分门面的一个操作。帮助适用
  性标注（core/help）、绑定成功提示的「支持指令」清单（plugins/bind）均经
  :func:`support_note` / :func:`command_hints` 从注册表派生，不手写副本；
- ``view``：数据源对应的曲库视图（``Scope``）——涉及曲库视图的功能（NET 出
  卡换日服谱面对象、随机曲池、minfo JP 解析）统一经 ``ScoreService.view_of``
  取用；**群娱乐功能（猜歌/今日运势）刻意不跟随个人绑定的视图**（2026-09-29
  定案：与个人数据源解耦，维持国服口径）；
- 查询管线（异常映射、落雪续期阶梯、全量凭据确定性路由）为本模块共享助手，
  水鱼/落雪适配器共用；NET 适配器走 core.net_score 的官方站直连组装链路。

新增数据源：实现一个 :class:`SourceBase` 子类（覆写它支持的能力方法、声明
``view`` 与 ``capabilities``）→ :data:`SOURCES` 注册一行 → 绑定/凭据装配挂进
core.binding。能力门禁、拦截文案、帮助标注、能力清单随之自动生效；想临时
下线某能力，把对应方法改回抛 :meth:`SourceBase.unsupported` 即可。
"""

import asyncio
from enum import Enum
from typing import TYPE_CHECKING, Any, ClassVar

import httpx
from maimai_py import (
    Song,
    Player,
    SongType,
    PlayerSong,
    PlayerBests,
    MaimaiScores,
    MaimaiPyError,
    RateLimitError,
    DivingFishPlayer,
    PlayerIdentifier,
    InvalidPlateError,
    PrivacyLimitationError,
    PlayerNotAuthorizedError,
    InvalidDeveloperTokenError,
    InvalidPlayerIdentifierError,
)
from nonebot.log import logger

from .ext import ExtError
from .ext import divingfish as df_ext
from .songs import song_service
from .client import (
    client,
    divingfish_provider,
    divingfish_public_provider,
)
from .plates import PlatesView, build_local_plates
from .songdb import Scope
from .binding import (
    SERVICE_NET,
    SERVICE_LXNS,
    SERVICE_DIVINGFISH,
    UserBinding,
    BindingError,
    binding_service,
)
from .ext.net import NET_ERROR_MESSAGES, NetError
from .net_score import NetScoreError, net_score_service
from .plate_source import filter_cn_plates
from .games.protocol import GAME_MAIMAI

if TYPE_CHECKING:
    from maimai_py import ScoreExtend


__all__ = [
    "DF_AGREEMENT_HINT",
    "SOURCES",
    "Capability",
    "SourceBase",
    "UserScoreError",
    "access_denied_hint",
    "command_hints",
    "source_of",
    "support_note",
]


class UserScoreError(Exception):
    """查分业务错误，message 为面向用户的文案。

    原定义在 core.score；随适配层下沉（适配器直接抛），core.score re-export
    保持子插件与第三方的导入面不变。
    """


_DF_OAUTH_HINT = (
    "该水鱼账号未授权本 bot 查询成绩：\n请发送「绑定水鱼」完成授权（推荐，约 1 分钟）"
)
"""全量路径**未授权**（consent_required）收口文案：subject 路径的失败形态
（oauth=1 用户 consent 被撤、或无 token 档的公开键 subject 尝试未命中快照）。"""

_DF_TOKEN_HINT = (
    "水鱼 Import-Token 已失效（可能已在水鱼侧重置）：\n"
    "请发送「绑定水鱼token <新token>」换绑\n"
    "（获取：水鱼个人页 → 设置 → Import-Token），\n"
    "或发送「绑定水鱼」改用授权绑定（推荐，全功能可用）"
)
"""全量路径 **token 失效**（400「导入token有误」）收口文案：路由到 token 的
绑定专属——两类失败凭路由天然可分，各自给最直接的行动指引。"""

# ------------------------------------------- 数据站拒绝访问（协议 / 隐私，子插件共用）

DF_AGREEMENT_HINT = (
    "该水鱼账号尚未同意水鱼查分器的用户协议，水鱼拒绝了本次访问：\n"
    "请登录水鱼查分器网页（https://www.diving-fish.com/maimaidx/prober/）"
    "同意用户协议后再试"
)
"""水鱼账号未同意用户协议的处置文案（Bearer 端点 403「该用户未同意用户协议」，
公开查询同时报查无此人；2026-11-06 生产实况）。措辞不分读写——查分、导分、
授权完成提示同源引用。"""

_LX_AGREEMENT_HINT = (
    "该落雪账号尚未同意落雪查分器的相关协议，落雪拒绝了本次访问：\n"
    "请登录落雪查分器（https://maimai.lxns.net/）按页面提示同意后再试"
)

_DF_PRIVACY_HINT = (
    "该玩家在水鱼查分器设置了隐私限制，水鱼拒绝了本次访问：\n"
    "请到 水鱼查分器个人页 → 隐私设置 关闭「禁止第三方查询」后再试"
)

_LX_PRIVACY_HINT = (
    "该玩家在落雪查分器设置了隐私限制，落雪拒绝了本次访问：\n"
    "请在 落雪查分器 → 隐私设置 中允许通过好友码查询后再试"
)

_PRIVACY_HINT_ANY = (
    "该玩家未授权第三方查询数据：\n"
    "水鱼请到 个人页 → 隐私设置 关闭「禁止第三方查询」；\n"
    "落雪请在 落雪查分器 → 隐私设置 中允许通过好友码查询"
)
"""数据源不明时的隐私文案（两站指引合并）。"""

_AGREEMENT_HINTS = {
    SERVICE_DIVINGFISH: DF_AGREEMENT_HINT,
    SERVICE_LXNS: _LX_AGREEMENT_HINT,
}
_PRIVACY_HINTS = {
    SERVICE_DIVINGFISH: _DF_PRIVACY_HINT,
    SERVICE_LXNS: _LX_PRIVACY_HINT,
}


def access_denied_hint(exc: BaseException, service: str | None = None) -> str | None:
    """数据站拒绝访问的用户文案：「未同意用户协议」与「隐私限制」分开给；
    非此类异常返回 None。

    maimai-py 把两类拒绝一律抛 ``PrivacyLimitationError``（水鱼 Bearer 端点非
    缺权限的 403、落雪 ``code`` 403），只带服务端原话、库层不分类；两者处置却
    完全不同——前者本人登录网页同意协议，后者改隐私开关，混用会把人指错方向。
    按原话分类：含「协议」即未同意用户协议（水鱼实测原话「该用户未同意用户
    协议」，2026-11-06），否则按隐私限制。ext 资料兜底的
    ``DivingFishAgreementRequired`` 同归水鱼协议类。

    ``service``：数据源键（``SERVICE_DIVINGFISH`` / ``SERVICE_LXNS``），决定文案
    指向哪个站；不明（``None``）时协议类按水鱼（唯一实测来源），隐私类给两站
    合并指引。主插件查分映射与第三方子插件（传分插件导分失败文案等）共用本
    函数——消费侧勿自行 isinstance 判断或复刻文案。
    """
    if isinstance(exc, df_ext.DivingFishAgreementRequired):
        return DF_AGREEMENT_HINT
    if not isinstance(exc, PrivacyLimitationError):
        return None
    if "协议" in str(exc):
        return _AGREEMENT_HINTS.get(service or SERVICE_DIVINGFISH, DF_AGREEMENT_HINT)
    return _PRIVACY_HINTS.get(service or "", _PRIVACY_HINT_ANY)


class Capability(str, Enum):
    """查分能力域：一个成员 = 查分门面的一个操作，各数据源按域声明支持。

    ``str`` 混入（而非 3.11+ 的 StrEnum）：包声明 ``requires-python >=3.10``，
    成员即其 value 字符串（``"b50" == Capability.B50``），字符串字面量可直接
    参与比较/查表；注意 ``str(成员)`` 是「Capability.B50」形态，面向用户的
    文案一律走 CAP_LABELS / 成员 .value。
    """

    B50 = "b50"  # b50 大图 / 推分推荐 / mai什么加分
    MINFO = "minfo"  # 单曲成绩卡
    SCORES_ALL = "scores_all"  # 全量成绩：ap50 / 完成表 / 进度 / 分数列表
    PLATES = "plates"  # 牌子完成表 / 牌子进度
    PLAYER = "players"  # 查分器玩家资料（b50 卡头 / 排名的前置）
    MY_RANKING = "my_ranking"  # 水鱼 RA 榜个人排名


CAP_LABELS: dict[Capability, str] = {
    Capability.B50: "b50",
    Capability.MINFO: "单曲成绩",
    Capability.SCORES_ALL: "全量成绩",
    Capability.PLATES: "牌子进度",
    Capability.PLAYER: "玩家信息",
    Capability.MY_RANKING: "RA 排名",
}
"""能力域 → 中文标签（拦截文案用；b50 本身即指令名不译）。"""

CAP_COMMAND_HINTS: dict[Capability, str] = {
    Capability.B50: "b50",
    Capability.MINFO: "minfo",
    Capability.SCORES_ALL: "ap50",
}
"""能力域 → 代表指令名（绑定成功提示「支持指令：…」的拼装源）。

只收**用户可直接发起**的能力：PLAYER 等纯内部前置不进清单。某能力域对新
数据源开放为用户指令时，在此补一行即可（command_hints 自动跟进）。
"""


# ---------------------------------------------------------------- 共享查询管线


def _has_scores(
    scores: "list[ScoreExtend] | None", song_type: SongType | None = None
) -> bool:
    """成绩是否覆盖目标谱面类型：``song_type=None`` 时任一类型有成绩即可。

    双谱曲的成绩来自同一曲（SD/DX 同根 id），「未游玩」判定必须能按类型收窄
    ——否则标准谱有分而 DX 谱没分的曲会画出全「未游玩」的空卡。
    """
    if not scores:
        return False
    return any(s.type == song_type for s in scores) if song_type else True


def _map_error(e: Exception, service: str | None = None) -> UserScoreError:
    """maimai-py / ext 异常 → 用户文案（统一映射表，含已知坑）。

    ``service``：数据源键，数据站拒绝访问类按站给文案（:func:`access_denied_hint`）；
    该判断须先于 ExtError 分支——ext 的 ``DivingFishAgreementRequired`` 也是
    ExtError，后判会把水鱼原话直接甩给用户。
    """
    if (hint := access_denied_hint(e, service)) is not None:
        return UserScoreError(hint)
    if isinstance(e, NetError):
        return UserScoreError(NET_ERROR_MESSAGES.get(e.code, str(e)))
    if isinstance(e, ExtError):
        return UserScoreError(str(e))
    if isinstance(e, PlayerNotAuthorizedError):
        # 水鱼 OAuth 未授权（consent_required 与「用户不存在」服务端有意不可区分）；
        # scores/plates 层有单条文案收口，b50 有公开键回退，此处是漏网兜底
        return UserScoreError(_DF_OAUTH_HINT)
    if isinstance(e, RateLimitError):
        return UserScoreError("水鱼今日查询配额已用完（按 UTC 日重置），请明天再试")
    if isinstance(e, InvalidPlayerIdentifierError):
        return UserScoreError(
            "没有找到这个玩家，请确认绑定信息（水鱼用户名/QQ、落雪好友码或个人 Token）"
        )
    if isinstance(e, InvalidDeveloperTokenError):
        # 1.6.0 起 dev 端点及其 410 映射已从库中删除，此异常只剩 OAuth 应用凭据
        # 缺失/无效（换票被拒、scope 未获批）一类部署问题
        return UserScoreError("水鱼 OAuth 应用凭据无效或缺失，请联系管理员检查部署配置")
    if isinstance(e, InvalidPlateError):
        return UserScoreError(
            # 示例须为本插件牌单真实存在的牌：真无将（初代整代无牌）、
            # 舞舞牌全名「舞舞舞」
            "牌子名称有误，请检查版本与牌种（如：樱将 / 真极 / 舞舞舞）"
        )
    if isinstance(e, httpx.RequestError):
        return UserScoreError("查分器网络异常，请稍后再试")
    if isinstance(e, MaimaiPyError):
        return UserScoreError(f"查询失败：{e}")
    return UserScoreError("查询失败，请稍后再试")


async def _run(
    binding: UserBinding | None,
    make_coro,
    notify_slow=None,
    *,
    propagate_identifier_error: bool = False,
):
    """统一执行 maimai-py 查询：异常映射 + 落雪 token 过期自动续期重试。

    ``make_coro`` 是无参协程工厂，重试时重新装配 identifier（token 已刷新）。
    ``propagate_identifier_error``：401 合流异常（InvalidPlayerIdentifierError，
    水鱼即 token 已重置/凭据身份不存在）不做映射直接上抛，由调用方单条文案
    收口——仅对**非落雪**绑定生效，落雪恒走续期阶梯。
    入口先做落雪 token 预检（JWT exp 已过/临近则先续期，省掉必败首跳；
    best-effort 不上抛）。续期成功后走 :func:`_retry_after_refresh` 阶梯
    （落雪对新令牌的生效有短延迟：实测通常 ≤10s、偶发长至数分钟）；
    ``notify_slow`` 在等待超过预期时被调用一次（handler 传发送回调，供
    用户侧提示）。
    """
    if binding is not None:
        await binding_service.preflight_lxns(binding)
    try:
        return await make_coro()
    except BindingError as e:
        raise UserScoreError(str(e)) from e
    except PlayerNotAuthorizedError:
        # 水鱼 OAuth 未授权：不在 _run 内吃掉——它常意味着换一条凭据路径
        # 仍有戏（b50 回退公开键），由调用方决定回退或映射文案
        raise
    except (MaimaiPyError, httpx.RequestError) as e:
        if binding is None:
            raise _map_error(e) from e
        if not isinstance(e, InvalidPlayerIdentifierError):
            raise _map_error(e, binding.service) from e
        if propagate_identifier_error and binding.service != SERVICE_LXNS:
            raise
        status = await binding_service.refresh_lxns(binding)
        if status == "refreshed":
            return await _retry_after_refresh(make_coro, e, notify_slow)
        if status == "dead":
            raise UserScoreError("落雪授权已过期，请重新「绑定落雪」") from e
        raise _map_error(e, binding.service) from e


async def _retry_after_refresh(make_coro, first: Exception, notify_slow=None):
    """续期成功后的阶梯重试：落雪侧新令牌生效有短延迟（实测通常 ≤10s、
    偶发长至数分钟），立即 → 5s → 10s 三级覆盖绝大多数窗口。

    仅对 401 合流异常（InvalidPlayerIdentifierError）继续阶梯——续期成功
    后玩家身份不会变，再次 401 即生效延迟；其余异常立即映射。等待进入
    10s 一档时经 ``notify_slow`` 提示一次（超过预期）；最终仍失败给非
    技术兜底文案（不向用户暴露令牌/续期细节，技术细节进日志）。
    """
    last = first
    notified = False
    for delay in (0, 5, 10):
        if delay >= 10 and notify_slow is not None and not notified:
            notified = True
            try:
                await notify_slow()
            except Exception:
                logger.debug("慢查询提示发送失败（不影响查询）")
        if delay:
            await asyncio.sleep(delay)
        try:
            return await make_coro()
        except InvalidPlayerIdentifierError as e:
            last = e
        except (MaimaiPyError, httpx.RequestError) as e2:
            raise _map_error(e2, SERVICE_LXNS) from e2  # 续期阶梯只服务落雪
    logger.warning(f"落雪续期后阶梯重试（0/5/10s）仍 401：{last!r}")
    raise UserScoreError("落雪查分器暂时无法访问，请一分钟后再试") from last


async def _run_full(binding: UserBinding, make, notify_slow=None):
    """全量成绩路径收口（get_scores_all/get_plates 共用）：完整凭据一跳。

    ``make(get_ident)`` 收到的是标识**装配函数**而非实例：工厂每次调用
    重新装配 identifier，401 续期后的阶梯重试才能用上新 token（预检救活
    首跳，生效延迟窗口内的重试靠这里保证不拿旧凭据硬撞）。

    10-01 后定稿：全量成绩没有公开键形态（developer 端点已从库中
    删除，``full_identifier`` 又按绑定标志确定性路由 subject/token），故
    不做任何跨凭据/公开键回落——失败按异常类型区分收口：未授权
    （PlayerNotAuthorizedError）与 token 已重置（「导入token有误」400）各自
    给最直接的行动指引。单曲查询无公开键形态也无需凭据回退（get_minfo
    自带专项文案）。
    """
    try:
        return await _run(
            binding,
            make(lambda: binding_service.full_identifier(binding)),
            notify_slow,
            propagate_identifier_error=True,
        )
    except PlayerNotAuthorizedError as e:
        raise UserScoreError(_DF_OAUTH_HINT) from e
    except InvalidPlayerIdentifierError as e:
        if binding.service != SERVICE_DIVINGFISH:
            # 落雪：维持「没有找到」既有语义
            raise _map_error(e, binding.service) from e
        # 路由到 token 的绑定 401 合流＝token 已在水鱼侧重置（授权缺失走
        # PlayerNotAuthorizedError 分支，两类失败凭路由天然可分）
        raise UserScoreError(_DF_TOKEN_HINT) from e


async def _net_call(coro):
    """NET 抓取层调用 → 统一映射 NetError/NetScoreError 为用户文案。

    NetError 是凭据错误/维护等抓取层语义（映射表转专项文案）；只捕
    NetScoreError 会让 handler 的通用兜底吃掉专项提示。
    """
    try:
        return await coro
    except NetError as e:
        # 与 _map_error 的 NetError 分支同款（映射表转专项文案），单点委托
        raise _map_error(e) from e
    except NetScoreError as e:
        # NetScoreError 非 ExtError 子类、_map_error 无其分支，保留本地映射
        raise UserScoreError(str(e)) from e


# ---------------------------------------------------------------- 适配器


class SourceBase:
    """数据源适配器基类：能力默认全部「暂不支持」，支持者覆写对应方法。

    ``capabilities`` 显式声明支持域（供帮助标注/绑定文案查询，免实例探测）；
    与「覆写了哪些方法」的一致性由 test_core_sources 守护——覆写漏声明或
    声明漏覆写都会在测试期暴露。
    """

    key: ClassVar[str] = ""
    zh_name: ClassVar[str] = ""
    # 拦截文案用全名 / 帮助标注用短名（如「日服数据源（NET）」/「日服 NET」）
    short_zh: ClassVar[str] = ""
    # 所属游戏（D5 二维注册：注册表键 = (game, key)；本期仅舞萌三源，
    # 中二查分源随 C2 落位）
    game: ClassVar[str] = GAME_MAIMAI
    view: ClassVar[Scope] = "cn"
    capabilities: ClassVar[frozenset[Capability]] = frozenset()

    def unsupported(self, cap: Capability) -> UserScoreError:
        """能力未开放的用户文案（模板单源；数据源可覆写给专项措辞）。"""
        return UserScoreError(
            f"{self.zh_name}暂不支持{CAP_LABELS[cap]}，敬请期待后续版本"
        )

    # ---- 可选能力（默认实现一律拒绝；签名与查分门面方法一致） ----

    async def get_b50(
        self, binding: UserBinding, notify_slow=None
    ) -> "MaimaiScores | PlayerBests":
        raise self.unsupported(Capability.B50)

    async def get_minfo(
        self,
        song: Song,
        binding: UserBinding | None,
        song_type: SongType | None = None,
        notify_slow=None,
    ) -> PlayerSong | None:
        raise self.unsupported(Capability.MINFO)

    async def get_scores_all(
        self, binding: UserBinding, notify_slow=None
    ) -> MaimaiScores:
        raise self.unsupported(Capability.SCORES_ALL)

    async def get_plates(
        self, binding: UserBinding, plate: str, notify_slow=None
    ) -> PlatesView:
        """牌子进度：CN 源返回库 ``MaimaiPlates``，日服源返回本地判牌
        :class:`~core.plates.LocalPlates`（库只认 CN 口径）；二者对消费方
        duck-compatible（get_cleared/get_remained）。"""
        raise self.unsupported(Capability.PLATES)

    async def get_player(
        self, binding: UserBinding, notify_slow=None
    ) -> "Player | None":
        raise self.unsupported(Capability.PLAYER)

    async def get_my_ranking(
        self, binding: UserBinding, notify_slow=None
    ) -> "tuple[df_ext.RankUser, int] | None":
        """RA 榜个人定位：返回 (榜内条目, 名次)；未上榜 None。"""
        raise self.unsupported(Capability.MY_RANKING)

    # ---- 附属钩子（抓取提示 / 卡面身份，默认空实现） ----

    def needs_fetch(self, binding: UserBinding) -> bool:
        """查询前是否需要真实抓取（handler 据此先发「正在抓取」提示）。"""
        return False

    def player_profile(self, binding: UserBinding) -> Any:
        """卡面渲染用的数据源玩家身份（NET 官方资料等；默认无）。"""
        return None


class ProberSource(SourceBase):
    """水鱼/落雪共享基座：maimai_py 查询管线（公开键 + 全量凭据确定性路由）。

    b50 的未授权公开键回退（无凭据 provider）对落雪绑定实际不可达（落雪
    隐私限制走 PrivacyLimitationError 映射），保留在基座属行为等价迁移。
    """

    async def get_player(
        self,
        binding: UserBinding,
        notify_slow=None,
        *,
        propagate_identifier_error: bool = False,
    ):
        await song_service.ensure_loaded()
        return await _run(
            binding,
            lambda: client.players(
                binding_service.identifier(binding),
                provider=binding_service.provider(binding),
            ),
            notify_slow,
            propagate_identifier_error=propagate_identifier_error,
        )

    async def get_b50(
        self, binding: UserBinding, notify_slow=None
    ) -> "MaimaiScores | PlayerBests":
        await song_service.ensure_loaded()

        def make(get_ident, get_provider):
            return lambda: client.bests(get_ident(), provider=get_provider())

        try:
            return await _run(
                binding,
                make(
                    lambda: binding_service.identifier(binding),
                    lambda: binding_service.provider(binding),
                ),
                notify_slow,
            )
        except PlayerNotAuthorizedError:
            # 1.6.0 起 subject 走 Bearer b50（公开 /query/player 不收 subject）：
            # 未授权用户回退公开键 + 无凭据 provider——无凭据是必须的，否则裸
            # username 会被拼成 username: subject 再走 Bearer，回退必败
            return await _run(
                binding,
                make(
                    lambda: binding_service.identifier(binding, with_oauth=False),
                    lambda: divingfish_public_provider,
                ),
                notify_slow,
            )

    async def get_minfo(
        self,
        song: Song,
        binding: UserBinding | None,
        song_type: SongType | None = None,
        notify_slow=None,
    ) -> PlayerSong | None:
        await song_service.ensure_loaded()

        # 有无公开键只用于结果过滤（装配期判定，凭据刷新不改变有无）；
        # 工厂内每次尝试重新装配 ident，401 续期后阶梯重试才用得上新 token
        has_ident = (
            binding_service.identifier_or_none(binding) is not None
            if binding is not None
            else False
        )

        def factory():
            ident = (
                binding_service.identifier_or_none(binding)
                if binding is not None
                else None
            )
            if ident is None or binding is None:
                # 公开键（无凭据）一律走水鱼公开 provider
                provider = divingfish_provider
            else:
                provider = binding_service.provider(binding)
            return client.minfo(song, ident, provider=provider)

        try:
            result = await _run(binding, factory, notify_slow)
        except PlayerNotAuthorizedError as e:
            # 单曲只有 OAuth Bearer 形态，无回退路径：未覆盖用户给专项文案
            # （minfo 变体 = 收口常量把「查询成绩」替换为「查询单曲成绩」）
            raise UserScoreError(
                _DF_OAUTH_HINT.replace("查询成绩", "查询单曲成绩")
            ) from e
        if not has_ident or result is None:
            return result
        return result if _has_scores(result.scores, song_type) else None

    async def get_scores_all(
        self, binding: UserBinding, notify_slow=None
    ) -> MaimaiScores:
        """全量成绩（牌子 / ap50 / 表格的基础）：凭据按绑定标志确定性路由。"""
        await song_service.ensure_loaded()

        def make(get_ident):
            def factory():
                return client.scores(
                    get_ident(), provider=binding_service.provider(binding)
                )

            return factory

        return await _run_full(binding, make, notify_slow)

    async def get_plates(
        self, binding: UserBinding, plate: str, notify_slow=None
    ) -> PlatesView:
        """牌子进度（判牌语义在 maimai-py 内置）：全量成绩，凭据按绑定标志路由。

        出口过柚子牌单（查询时过筛定案，见 song-db-design.md 牌单过筛节）：
        库按版本区间匹配（含「日服已删・国服在列」
        曲），包一层白名单过滤视图（舞/霸 ReM 槽同按舞ReMASTER 名单收口）；
        牌单不可用原样返回。"""
        await song_service.ensure_loaded()

        def make(get_ident):
            return lambda: client.plates(
                get_ident(), plate, provider=binding_service.provider(binding)
            )

        plates = await _run_full(binding, make, notify_slow)
        return await filter_cn_plates(plate, plates)


class DivingFishSource(ProberSource):
    """水鱼适配器：全能力 + RA 榜定位 + 公开代查 + OAuth 资料兜底。"""

    key = SERVICE_DIVINGFISH
    zh_name = "水鱼数据源"
    short_zh = "水鱼"
    capabilities = frozenset(Capability)

    async def get_player(
        self,
        binding: UserBinding,
        notify_slow=None,
        *,
        propagate_identifier_error: bool = True,
    ):
        """玩家资料：公开键查无此人且已 OAuth 授权时，改经 OAuth 记录端点取。

        公开 ``/query/player`` 只认 QQ/用户名（maimai-py 资料无 OAuth 形态）：
        水鱼账号未绑本 QQ 又没绑用户名、或绑定用户名有误的授权用户，公开键
        必 400——b50 卡头先取资料，整条指令即败（2026-11-06 生产实况：OAuth
        换票与成绩读写均正常，只有这一步失败）。此时走
        :meth:`_player_via_oauth`。装配与基座同源（``propagate_identifier_error``
        让查无此人裸穿上抛，水鱼绑定不走落雪续期阶梯，供此处区分确定性失败）。
        """
        await song_service.ensure_loaded()
        try:
            return await super().get_player(
                binding,
                notify_slow,
                propagate_identifier_error=propagate_identifier_error,
            )
        except InvalidPlayerIdentifierError as e:
            return await self._player_via_oauth(binding, e)

    async def _player_via_oauth(
        self, binding: UserBinding, original: InvalidPlayerIdentifierError
    ) -> DivingFishPlayer:
        """OAuth 资料兜底：换票读 Bearer 记录端点顶层资料，并把授权账号用户名
        记为公开查询键（:meth:`binding.BindingService.learn_divingfish_username`，
        内部先冻结 subject），此后走回廉价的公开键查询——兜底每人至多一次。

        未授权/无 subject、换票或读取失败均按原「查无此人」收口；账号未同意
        水鱼用户协议给专项处置文案（公开查询的 400 其实也是它，原文案会把人
        指错方向）。@代查同样适用：改的是目标本人已授权行的公开键、不新建行，
        不违背代查「不给对方建行」的口径。
        """
        subject = (
            binding_service.divingfish_subject(binding)
            if binding.divingfish_oauth
            else None
        )
        if subject is None:
            raise _map_error(original, SERVICE_DIVINGFISH) from original
        try:
            token = await df_ext.exchange_subject_token(subject)
            profile = await df_ext.fetch_oauth_profile(token)
        except df_ext.DivingFishAgreementRequired as e:
            raise _map_error(e, SERVICE_DIVINGFISH) from e  # 协议类专项文案
        except ExtError as e:
            logger.info(f"水鱼 OAuth 资料兜底失败，按原错误收口：{e}")
            raise _map_error(original, SERVICE_DIVINGFISH) from original
        username = profile.get("username")
        if not username:
            raise _map_error(original, SERVICE_DIVINGFISH) from original
        await binding_service.learn_divingfish_username(binding, str(username))
        return DivingFishPlayer(
            name=str(username),
            rating=int(profile.get("rating") or 0),
            nickname=profile.get("nickname") or "",
            plate=profile.get("plate") or "",
            additional_rating=int(profile.get("additional_rating") or 0),
        )

    async def get_b50_public(
        self, username: str
    ) -> "tuple[DivingFishPlayer, MaimaiScores]":
        """水鱼公开代查：b50 <水鱼用户名>（无需绑定）。

        必须用无凭据 provider（:data:`divingfish_public_provider`）：1.6.0 起
        配了 client 凭据的 provider 会把裸 username 拼成 ``username:`` subject
        走 Bearer，对未授权的陌生人必然 consent_required。
        """
        ident = PlayerIdentifier(username=username)
        player, bests = await asyncio.gather(
            _run(
                None,
                lambda: client.players(ident, provider=divingfish_public_provider),
            ),
            _run(
                None,
                lambda: client.bests(ident, provider=divingfish_public_provider),
            ),
        )
        return player, bests

    async def get_my_ranking(
        self, binding: UserBinding, notify_slow=None
    ) -> "tuple[df_ext.RankUser, int] | None":
        ident = binding_service.identifier_or_none(binding)
        if ident is None or (ident.username is None and ident.qq is None):
            raise UserScoreError("请先绑定水鱼查分器后再查询排名")
        # query/player 响应含 username（DivingFishPlayer.name），qq 查询同样可用
        player = await self.get_player(binding, notify_slow=notify_slow)
        try:
            users = await df_ext.rating_ranking()
        except ExtError as e:
            # 榜单拉取属 ext 层：ExtError 不经 _run/_map_error，须显式映射，
            # 否则裸穿到 handler 通用兜底（丢「水鱼排行榜网络异常」专项文案）
            raise UserScoreError(str(e)) from e
        for i, u in enumerate(users):
            if u.username.lower() == player.name.lower():
                return u, i + 1
        return None


class LxnsSource(ProberSource):
    """落雪适配器：全能力（RA 榜为水鱼侧榜单，不声明 MY_RANKING）。"""

    key = SERVICE_LXNS
    zh_name = "落雪数据源"
    short_zh = "落雪"
    capabilities = frozenset(
        {
            Capability.B50,
            Capability.MINFO,
            Capability.SCORES_ALL,
            Capability.PLATES,
            Capability.PLAYER,
        }
    )


class NetSource(SourceBase):
    """日服 NET 适配器：官方站直连（core.ext.net 抓取 + core.net_score 组装）。

    一次抓取的全量成绩在冷却窗口内被 b50/minfo/全量/牌子共享（0 请求秒回）；
    b35/b15 划分用日服现行版本（``current_version_jp``），成绩与曲库口径
    均为日服，故 ``view = "jp"``。

    全量成绩（SCORES_ALL）已接入（2026-09-30）：ap50 / 完成表 / 进度 /
    分数列表等曲库消费方维持**国服视图网格**——日服限定曲不在国服网格、
    自然缺席，共享曲定数显示国服口径（插件「国服为主、日服补充」既定口径）。
    牌子（PLATES）已开放（2026-10-04，丸/廻牌框入素材增量包）：日服牌单
    （≤ CiRCLE PLUS）走 core.plates jp 口径**本地判牌**——库 ``MaimaiPlates``
    只认 CN 版本映射与国服曲库版本缓存；完成表渲染在 sheet 侧同口径本地图。
    玩家信息（PLAYER）保持门禁：无 maimai_py Player 形态、卡面身份走
    needs_fetch/player_profile 注入链路。
    """

    key = SERVICE_NET
    zh_name = "日服数据源（NET）"
    short_zh = "日服 NET"
    view = "jp"
    capabilities = frozenset(
        {Capability.B50, Capability.MINFO, Capability.SCORES_ALL, Capability.PLATES}
    )

    async def get_b50(
        self, binding: UserBinding, notify_slow=None
    ) -> "MaimaiScores | PlayerBests":
        return await _net_call(net_score_service.get_b50(binding))

    async def get_minfo(
        self,
        song: Song,
        binding: UserBinding | None,
        song_type: SongType | None = None,
        notify_slow=None,
    ) -> PlayerSong | None:
        """NET 窗口缓存过滤组装 PlayerSong（未游玩 None）。

        ``binding`` 恒非 None（门面把无绑定请求路由到水鱼公开路径）；
        ``song_type`` 见 :class:`ProberSource.get_minfo`。
        """
        hit = await _net_call(net_score_service.get_minfo_scores(binding, song))
        if hit is None or not _has_scores(hit, song_type):
            return None
        return PlayerSong(song=song, scores=hit)

    async def get_scores_all(
        self, binding: UserBinding, notify_slow=None
    ) -> MaimaiScores:
        """日服全量成绩：窗口缓存组装成绩 → MaimaiScores 同构包装。

        字段手工装配镜像 maimai_py ``MaimaiScores.configure`` 的字段契约——
        不走 configure 本体：其 b35/b15 划分按国服版本缓存（CN 视图），
        NET 侧拆分已在 :meth:`net_score.NetScoreService.bests_of` 用日服
        现行版本完成。
        """
        scores, _ = await _net_call(net_score_service.get_scores(binding))
        bests = net_score_service.bests_of(scores)
        ms = MaimaiScores(client)
        ms.scores = scores
        ms.scores_b35 = bests.scores_b35
        ms.scores_b15 = bests.scores_b15
        ms.rating = bests.rating
        ms.rating_b35 = bests.rating_b35
        ms.rating_b15 = bests.rating_b15
        return ms

    async def get_plates(
        self, binding: UserBinding, plate: str, notify_slow=None
    ) -> PlatesView:
        """日服牌子（本地判牌，2026-10-04 开放）：库 ``MaimaiPlates`` 只认
        CN 口径，这里按日服牌单区间（core.plates jp 口径）+ 日服视图曲集 +
        NET 窗口成绩本地复算，产出 get_cleared/get_remained 同构结果
        （进度总览零改动消费；完成表不经此，sheet 侧同口径本地算）。"""
        scores, _ = await _net_call(net_score_service.get_scores(binding))
        songs = await song_service.jp_all()
        return build_local_plates(plate[0], plate[1:], songs, scores)

    def needs_fetch(self, binding: UserBinding) -> bool:
        return net_score_service.needs_fetch(binding)

    def player_profile(self, binding: UserBinding):
        return net_score_service.player_of(binding)


SOURCES: dict[tuple[str, str], SourceBase] = {
    (s.game, s.key): s for s in (DivingFishSource(), LxnsSource(), NetSource())
}
"""数据源适配器注册表（进程单例）：键 = ``(game, service)`` 二维（D5）——
每个游戏独立记住用户默认数据源是常态前提（双修玩家舞萌用 NET/水鱼、中二
用落雪，共用一个 service 字段必然冲突）。game 维度与 core.games.protocol
的 ``GAME_*`` 同值；``service`` 维度与 core.binding 的 SERVICE_* 一致。
本期仅舞萌三源，中二源随 C2 落位（注册一行即接入全部门禁/文案派生）。"""


def source_of(service: str) -> SourceBase:
    """service 键 → 舞萌面适配器（D13 兼容层：签名与语义不变）。

    未知键回落水鱼（与 binding_service.provider 同口径）。兄弟仓
    score-updater 与第三方经 require 消费本函数，勿改签名；跨游戏查表走
    :func:`source_for`。
    """
    return (
        SOURCES.get((GAME_MAIMAI, service))
        or SOURCES[(GAME_MAIMAI, SERVICE_DIVINGFISH)]
    )


def source_for(game: str, service: str) -> "SourceBase | None":
    """(game, service) 二维查表（D5 新面）；该游戏下无此 service 返回 None。

    C2 中二查分源（落雪/水鱼 chunithm）经本函数接入；调用方按 None 自行
    收口「该游戏未绑定此源」文案，不做跨游戏回落（跨游戏回落是绑定层的
    语义，不是注册表的）。
    """
    return SOURCES.get((game, service))


def command_hints(service: str) -> str:
    """数据源支持的用户指令清单文案（如「b50、minfo」），声明序输出。"""
    src = source_of(service)
    return "、".join(
        hint for cap, hint in CAP_COMMAND_HINTS.items() if cap in src.capabilities
    )


def support_note(cap: Capability) -> "str | None":
    """能力域 → 帮助适用性标注；全源支持时 None。

    单源支持标「仅水鱼数据源」；部分源缺失标「日服 NET 暂不支持」
    （第三方声明未知的 capability 值由调用方忽略，不在此校验）。
    """
    supported = [s for s in SOURCES.values() if cap in s.capabilities]
    if len(supported) == len(SOURCES):
        return None
    if len(supported) == 1:
        return f"仅{supported[0].short_zh}数据源"
    missing = "、".join(
        s.short_zh for s in SOURCES.values() if cap not in s.capabilities
    )
    return f"{missing} 暂不支持"
