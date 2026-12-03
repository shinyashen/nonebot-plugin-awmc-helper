"""水鱼直连：RA 排行榜 + OAuth 设备码绑定（maimai-py 未覆盖的部分）。"""

import re
from dataclasses import dataclass

from . import (
    ExtError,
    fetch_json,
    ext_request,
    jwt_payload_unverified,
)
from ..cache import TtlCache
from ...config import plugin_config

RANKING_URL = "https://www.diving-fish.com/api/maimaidxprober/rating_ranking"
MUSIC_DATA_URL = "https://www.diving-fish.com/api/maimaidxprober/music_data"
QUERY_PLAYER_URL = "https://www.diving-fish.com/api/maimaidxprober/query/player"
RECORDS_URL = "https://www.diving-fish.com/api/maimaidxprober/player/records"


CHUNITHM_MUSIC_DATA_URL = "https://www.diving-fish.com/api/chunithmprober/music_data"

CHUNITHM_QUERY_PLAYER_URL = (
    "https://www.diving-fish.com/api/chunithmprober/query/player"
)
CHUNITHM_RECORDS_URL = "https://www.diving-fish.com/api/chunithmprober/player/records"


async def query_chunithm_player(
    *,
    qq: int | None = None,
    username: str | None = None,
    access_token: str | None = None,
) -> dict:
    """水鱼中二 ``query/player`` 直连（C2 双源备选；中二无好友码维度）。

    三形态（zh-api-document；Bearer 与公开键不混用——Bearer 请求不接受
    qq/username 参数，查询对象由令牌决定）：

    - ``access_token`` 给定 → Bearer 本人形态（OAuth，含 ``chunithm.records.read``）；
    - 否则 ``username``/``qq`` → 公开形态（零凭据，b50 公开代查主路径）。

    返回原始 dict：``{username, nickname, rating, records: {b30, n20}}``；
    400 抛 :class:`DivingFishUserNotFoundError`（查无此人，含 QQ 未绑水鱼）；
    403「用户协议」抛 :class:`DivingFishAgreementRequired`；其余非 200 抛
    :class:`ExtError`；网络异常经 :func:`ext_request` 包装。
    """
    if access_token:
        payload: dict = {}
    else:
        payload = {}
        if qq is not None:
            payload["qq"] = str(qq)
        if username is not None:
            payload["username"] = username
        if not payload:
            raise ValueError("query_chunithm_player 需要 qq/username/access_token 之一")
    headers = {"Authorization": f"Bearer {access_token}"} if access_token else None
    resp = await ext_request(
        "POST",
        CHUNITHM_QUERY_PLAYER_URL,
        name="水鱼中二查询",
        json=payload,
        headers=headers,
    )
    message = ""
    try:
        data = resp.json()
        message = str(data.get("message") or "")
    except Exception:
        data = None
    if resp.status_code == 400:
        raise DivingFishUserNotFoundError("水鱼查分器查无此人")
    if resp.status_code == 403 and "用户协议" in message:
        raise DivingFishAgreementRequired(message)
    if resp.status_code != 200:
        raise ExtError(f"水鱼中二查询失败（HTTP {resp.status_code}）")
    if not isinstance(data, dict):
        raise ExtError("水鱼中二查询返回了无效数据")
    return data


async def fetch_chunithm_records(
    *,
    access_token: str | None = None,
    import_token: str | None = None,
) -> dict:
    """水鱼中二 ``GET /player/records``（全量成绩：OAuth Bearer 或 Import-Token）。

    Bearer 需 ``chunithm.records.read`` scope；Import-Token 与舞萌账号级通用
    （multigame-architecture §1.14）。返回 ``{username, nickname, rating,
    records: {best: [...], r10: [...]}}``。
    """
    if access_token:
        headers = {"Authorization": f"Bearer {access_token}"}
    elif import_token:
        headers = {"Import-Token": import_token}
    else:
        raise ValueError("fetch_chunithm_records 需要 access_token 或 import_token")
    resp = await ext_request(
        "GET",
        CHUNITHM_RECORDS_URL,
        name="水鱼中二全量成绩",
        network_message="水鱼查分器网络异常，请稍后再试",
        headers=headers,
    )
    message = ""
    try:
        data = resp.json()
        message = str(data.get("message") or "")
    except Exception:
        data = None
    if resp.status_code == 403 and "用户协议" in message:
        raise DivingFishAgreementRequired(message)
    if resp.status_code in (400, 401):
        raise DivingFishUserNotFoundError(message or "水鱼凭据无效或已过期")
    if resp.status_code != 200:
        raise ExtError(f"水鱼中二全量成绩读取失败（HTTP {resp.status_code}）")
    if not isinstance(data, dict):
        raise ExtError("水鱼中二全量成绩返回了无效数据")
    return data


async def fetch_chunithm_music_data() -> list[dict]:
    """直连拉取水鱼中二曲库（CN 对账源，2026-12-03 接入）。

    集合关系实测：水鱼 ⊇ 落雪（1,621 = 落雪 1,466 + 88 历史 WE `[止]` 前缀
    + 67 已删/历史普通曲——**保留历史条目**），故只作定数交叉对账（交集内
    与落雪零差异，2026-12-03 实测），**不做删除确认信号**（永不缺席，Q71）。
    结构脏点见 chunithm-data-source-notes §C：0.0 定数哨兵须滤、WE 索引
    错位（对账只按普通曲难度位取值天然避开）。
    """
    return await fetch_json(CHUNITHM_MUSIC_DATA_URL, name="水鱼中二曲库")


async def fetch_music_data() -> list[dict]:
    """直连拉取水鱼曲库（国服对账源：version_cn/定数互证，song-db-design §7.2）。

    与落雪同为唯二国服源；不得走 MaimaiClient（理由同 lxns.fetch_song_list）。
    """
    return await fetch_json(MUSIC_DATA_URL, name="水鱼曲库")


class DivingFishUserNotFoundError(ExtError):
    """公开查询查无此人（``query/player`` 400）：用户名不存在或 QQ 未绑定
    水鱼账号。供绑定层与「用户名即验证」区分确定性失败与暂时性错误。"""


async def query_player_public(
    *, qq: int | None = None, username: str | None = None
) -> dict:
    """公开 ``query/player`` 直连（maimai-py 公开玩家查询的单跳轻封装）。

    消费方：「绑定水鱼用户名」绑定即验证（2026-11-06，杜绝误绑无效用户名）
    ——只判账号存在性，不需要 MaimaiClient 的缓存与 provider 体系。200 返回
    含 ``username``/``rating`` 的原始 dict；400 抛
    :class:`DivingFishUserNotFoundError`（查无此人，含 QQ 未绑水鱼、账号未同意
    用户协议）；403（隐私关闭「禁止第三方查询」）与其余非 200 抛一般
    :class:`ExtError`；网络异常经 :func:`ext_request` 包装。

    请求体形状对齐 maimai_py ``PlayerIdentifier._as_diving_fish``（qq 序列化
    为字符串）；qq/username 都不给返回 ValueError。
    """
    payload: dict = {}
    if qq is not None:
        payload["qq"] = str(qq)
    if username is not None:
        payload["username"] = username
    if not payload:
        raise ValueError("query_player_public 需要 qq 或 username 之一")
    resp = await ext_request(
        "POST",
        QUERY_PLAYER_URL,
        name="水鱼公开查询",
        json=payload,
    )
    if resp.status_code == 400:
        raise DivingFishUserNotFoundError("水鱼查分器查无此人")
    if resp.status_code != 200:
        raise ExtError(f"水鱼公开查询失败（HTTP {resp.status_code}）")
    try:
        return resp.json()
    except Exception as e:
        raise ExtError("水鱼公开查询返回了无效数据") from e


@dataclass
class RankUser:
    username: str
    ra: int


_RANKING_CACHE = TtlCache(ttl=600.0)
"""RA 排行榜进程内缓存（TTL 600s，:class:`core.cache.TtlCache`）。榜单位于
「查看排名/我的排名」用户指令热路径，TTL 内复用免每次直拉（全服统计态，
短缓存无一致性代价）；缓存期返回共享列表，调用方约定只读不改动。"""
_RANKING_CACHE_KEY = "rating_ranking"


def _ranking_cache_clear() -> None:
    """清空排行榜缓存（测试用）。"""
    _RANKING_CACHE.clear()


async def rating_ranking() -> list[RankUser]:
    """全量 RA 排行（按 RA 从高到低；进程内 TTL 缓存，见 :data:`_RANKING_CACHE`）。"""
    if (users := _RANKING_CACHE.get(_RANKING_CACHE_KEY)) is not None:
        return users
    data = await fetch_json(RANKING_URL, name="水鱼排行榜")
    users = [RankUser(username=u["username"], ra=int(u["ra"])) for u in data]
    users.sort(key=lambda x: x.ra, reverse=True)
    _RANKING_CACHE.set(_RANKING_CACHE_KEY, users)
    return users


# ---------------------------------------------------------------------------
# OAuth 设备码绑定（handoff=code 确认码回填形态，对齐 Hoshino maimaiDX 上游；
# 2026-09-28：水鱼写路径强制 OAuth，导分统一凭据迁移）
# ---------------------------------------------------------------------------

DF_AUTH_BASE = "https://auth.diving-fish.com"
REVOKE_URL = DF_AUTH_BASE + "/apps"
# scope 一次带齐 read+write（divingfish-oauth-sunset.md 定案④：写为
# 导分统一凭据，2026-09-28 已获批）+ chunithm 读（2026-12-03 中二接入，
# 见 chunithm-data-source-notes.md §4.2）。⚠️ 部署时序约束：应用批准集里
# 写 scope 必须已重新获批（2026-12-03 控制台加勾 chunithm 读时把 write
# 批准重置丢失，重新提交审核中）——否则 device_authorization 对含 write
# 的组合 400 invalid_scope，「绑定水鱼」全断；审核通过前部署本值与现状
# 同样不可用（不会更坏），审核通过后部署即一步到位
OAUTH_SCOPE = "prober.records.read prober.records.write chunithm.records.read"

# 确认码字母表：去掉元音（避免随机拼出脏词）与形近字符（0/1/L），用户要在
# 聊天窗口转发，认错一个字符就白跑一趟（同 Hoshino 上游）
_CONFIRMATION_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
_CONFIRMATION_LENGTH = 12
_BODY_PATTERN = re.compile(rf"^[{_CONFIRMATION_ALPHABET}]{{{_CONFIRMATION_LENGTH}}}$")
_PREFIX_PATTERN = re.compile(r"^(?:确认码|授权码)\s*[:：]?\s*(\S+)$")


def extract_confirmation_code(text: str) -> str | None:
    """从整条消息认出确认码并归一化为 ``XXXX-XXXX-XXXX``；不是码返回 None。

    容错小写、连字符/空格丢失、「确认码：/授权码：」前缀（后者是落雪提取器
    的文案，混输场景容错面与之对齐）；只认「整条消息就是一串码」——从句子
    里抠码会把恰好凑够十二个字母的闲聊当码送去兑换（该规则要过每一条群
    消息）。
    """
    value = (text or "").strip()
    prefixed = _PREFIX_PATTERN.fullmatch(value)
    if prefixed:
        value = prefixed.group(1)
    body = re.sub(r"[\s\-—_]", "", value).upper()
    if _BODY_PATTERN.fullmatch(body):
        return f"{body[:4]}-{body[4:8]}-{body[8:]}"
    return None


_IMPORT_TOKEN_PATTERN = re.compile(r"^[0-9a-fA-F]{64,}$")


def looks_like_import_token(text: str) -> bool:
    """参数是否形似 Import-Token（64+ 位连续十六进制）。

    「绑定水鱼 <参数>」曾把参数当用户名落库，误投 token 后 b50 按用户名
    公开查询必败（生产实测 2026-09-28，用户名 = token → 水鱼 400 user not
    exists）；绑定层据此在用户名/确认码入口软引导（token → 「绑定水鱼token」，
    用户名 → 「绑定水鱼用户名」），拒绝输入不落库。真实水鱼用户名为 64+
    位纯十六进制串的情形可忽略不计。
    """
    return bool(_IMPORT_TOKEN_PATTERN.fullmatch((text or "").strip()))


def binding_label(qq: str) -> str:
    """授权页展示的绑定身份遮罩串，用户凭它确认不是在给别人授权。"""
    if len(qq) <= 4:
        return f"QQ {qq}"
    return f"QQ {qq[:2]}{'*' * (len(qq) - 4)}{qq[-2:]}"


def token_subject(access_token: str) -> str | None:
    """读出 access token 的 ``sub``（水鱼用户 ID）。

    **只解不验**：令牌是 bot 刚从水鱼账号服务取回的，仅用于自洽性比对，
    真正的验签由资源服务器做。
    """
    payload = jwt_payload_unverified(access_token)
    return payload.get("sub") if payload else None


def oauth_ready() -> bool:
    """OAuth 机密客户端凭据是否已配置（设备码流程与 subject 换票的前提）。"""
    return bool(
        plugin_config.awmc_divingfish_oauth_client_id
        and plugin_config.awmc_divingfish_oauth_client_secret
    )


class DivingFishSubjectMismatch(ExtError):
    """确认码对应的授权不属于发起绑定的账号（subject_ref 比对失败）。

    供调用方与一般 ExtError 区分：mismatch 是钓鱼/转发场景，要给专项
    文案；其余错误统一兜底即可。
    """


async def _post_form(url: str, data: dict) -> tuple[int, dict]:
    """OAuth 端点公共封装：网络错误经 ext_request 包装、JSON 解析转 ExtError。"""
    resp = await ext_request(
        "POST",
        url,
        name="水鱼授权服务",
        network_message="水鱼授权服务网络异常，请稍后再试",
        data=data,
    )
    try:
        resp_data = resp.json()
    except Exception as e:
        raise ExtError(f"水鱼授权服务响应异常（HTTP {resp.status_code}）") from e
    return resp.status_code, resp_data


async def device_authorize(ref: str, label: str) -> dict:
    """发起水鱼绑定（``handoff=code`` 确认码回填形态）。

    ``handoff=code`` 让 device_code 换不到令牌、改由用户回填确认码收尾——
    发起绑定不需要任何凭据，谁都能拿本 bot 的 client_id 造链接填自己的
    标识转发给别人；确认码只出现在点同意那个人的浏览器里，回填验的就是
    「点同意的人」和「发起绑定的人」是同一个（对齐 Hoshino 上游 oauth.py）。

    返回含 ``verification_uri_complete``（用户码 20 分钟有效窗口内可重复
    进入）等字段的原始响应 dict；OAuth 错误体转 :class:`ExtError`。
    """
    status, data = await _post_form(
        f"{DF_AUTH_BASE}/oauth/device_authorization",
        {
            "client_id": plugin_config.awmc_divingfish_oauth_client_id,
            "client_secret": plugin_config.awmc_divingfish_oauth_client_secret,
            "scope": OAUTH_SCOPE,
            "subject_ref": ref,
            "binding_label": label,
            "handoff": "code",
        },
    )
    if status != 200 or "error" in data:
        detail = data.get("error_description") or data.get("error") or status
        raise ExtError(f"水鱼设备码发起失败：{detail}")
    return data


async def redeem(ref: str, confirmation_code: str) -> dict:
    """用用户回填的确认码兑换令牌（``confirmation-code`` grant）。

    一并送上发起绑定时提交的 ref，让水鱼比对「回填的人」和「发起的人」；
    不匹配时水鱼回 ``invalid_grant`` 且不消费那串码。
    """
    status, data = await _post_form(
        f"{DF_AUTH_BASE}/oauth/token",
        {
            "grant_type": "urn:diving-fish:params:oauth:grant-type:confirmation-code",
            "client_id": plugin_config.awmc_divingfish_oauth_client_id,
            "client_secret": plugin_config.awmc_divingfish_oauth_client_secret,
            "confirmation_code": confirmation_code,
            "subject_ref": ref,
        },
    )
    if status != 200 or "error" in data:
        error = data.get("error", "")
        if error == "subject_mismatch":
            raise DivingFishSubjectMismatch("这串确认码对应的授权不属于发起绑定的账号")
        if error == "invalid_grant":
            raise ExtError("确认码不存在、已过期或已使用")
        detail = data.get("error_description") or error or status
        raise ExtError(f"水鱼确认码兑换失败：{detail}")
    return data


# ---------------------------------------------------------------------------
# OAuth 本人资料（maimai-py 的玩家资料只有公开键形态，补齐 OAuth 形态）
# ---------------------------------------------------------------------------

PROFILE_FIELDS = ("username", "nickname", "rating", "additional_rating", "plate")
"""Bearer ``/player/records`` 响应顶层携带的玩家资料字段（与公开 query/player
同名同义，2026-11-06 生产实测）。"""


class DivingFishAgreementRequired(ExtError):
    """水鱼账号尚未同意查分器用户协议（Bearer 端点 403「该用户未同意用户协议」）。

    水鱼对此类账号屏蔽数据读取——公开查询同时报 user not exists（2026-11-06
    生产实测：OAuth 换票 200、记录 403、公开按 QQ 400），只能用户本人登录
    水鱼查分器网页同意，bot 侧无从代办。
    """


async def exchange_subject_token(subject: str) -> str:
    """on-behalf-of 换票，返回短时 access token（不缓存、不落库）。

    仅供 OAuth 本人资料兜底（:func:`fetch_oauth_profile`）这一低频路径：
    成绩读写的换票与令牌缓存全在 maimai-py provider 内（sunset 决策 2），
    这里另换一张是因为 maimai-py 的玩家资料没有 OAuth 形态、且其令牌缓存
    属 ``client._cache`` 不得触碰；资料兜底每人至多一次（用户名学到后
    走公开键），换票量可忽略。
    """
    status, data = await _post_form(
        f"{DF_AUTH_BASE}/oauth/token",
        {
            "grant_type": "urn:diving-fish:params:oauth:grant-type:on-behalf-of",
            "client_id": plugin_config.awmc_divingfish_oauth_client_id,
            "client_secret": plugin_config.awmc_divingfish_oauth_client_secret,
            "subject": subject,
        },
    )
    if status != 200 or "error" in data or not data.get("access_token"):
        detail = data.get("error_description") or data.get("error") or status
        raise ExtError(f"水鱼授权换票失败：{detail}")
    return data["access_token"]


async def fetch_oauth_profile(access_token: str) -> dict:
    """经 OAuth Bearer ``/player/records`` 读本人水鱼资料（:data:`PROFILE_FIELDS`）。

    公开 ``/query/player`` 只认 QQ/用户名：水鱼账号未绑本 QQ 又没绑用户名的
    OAuth 用户，公开键必查无此人（b50 卡头玩家资料即败）；记录端点响应顶层
    带全套资料字段，是 OAuth 形态唯一可用的资料来源（``/player/profile`` 不收
    Bearer，实测「尚未登录」）。代价是整份记录下载，故只在兜底路径用。

    403「用户协议」抛 :class:`DivingFishAgreementRequired`；其余非 200、
    JSON 解析失败抛 :class:`ExtError`；网络异常经 :func:`ext_request` 包装。
    """
    resp = await ext_request(
        "GET",
        RECORDS_URL,
        name="水鱼成绩记录",
        network_message="水鱼查分器网络异常，请稍后再试",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    try:
        data = resp.json()
    except Exception as e:
        raise ExtError(f"水鱼成绩记录响应异常（HTTP {resp.status_code}）") from e
    if not isinstance(data, dict):
        raise ExtError("水鱼成绩记录返回了无效数据")
    message = str(data.get("message") or "")
    if resp.status_code == 403 and "用户协议" in message:
        raise DivingFishAgreementRequired(message)
    if resp.status_code != 200:
        raise ExtError(f"水鱼成绩记录读取失败（HTTP {resp.status_code}）：{message}")
    return {k: data.get(k) for k in PROFILE_FIELDS}
