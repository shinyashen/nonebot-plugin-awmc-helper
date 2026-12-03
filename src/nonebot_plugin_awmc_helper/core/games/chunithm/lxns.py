"""落雪咖啡屋（LXNS）CHUNITHM 直连客户端（纯库层，零框架依赖）。

端点基座 ``https://maimai.lxns.net/api/v0/chunithm``。公开端点（曲库/别名/
收藏品列表）免鉴权（2026-12-03 实测全 200）；玩家族端点两套鉴权（数据源
笔记 §4.1）：

- **开发者 API** ``player/{friend_code}[...]``：头 ``Authorization: <开发者
  token>``（无 Bearer 前缀），受玩家中二侧隐私开关 ``allow_third_party_fetch_*``
  控制（与舞萌侧开关独立）——好友码代查他人唯一路径；
- **个人 API** ``user/chunithm/player[...]``：头 ``Authorization: Bearer
  <OAuth token>``（scope 游戏无关，Q67 生产实测零改造）——自己查自己唯一
  路径；404 = 该用户未在落雪同步中二数据（认证通过，非权限问题）。

响应包装统一 ``{"success", "code", "message"?, "data"}``：非 200 / success=false
抛 :class:`LxnsError`（401/403 → :class:`LxnsAuthError`、404 →
:class:`LxnsNotFoundError`），网络异常抛 :class:`LxnsNetworkError`。

客户端注入约定：构造时可传入外部 ``httpx.AsyncClient``（core 侧胶水用智能
代理 client 注入，maimai.lxns.net 属国内直连域）；缺省裸建。注入的 client
生命周期归调用方（本类不 ``aclose()``）。
"""

import asyncio
from typing import Any

import httpx
from pydantic import ValidationError

from .models import (
    ChuIcon,
    ChuSong,
    ChuBests,
    ChuPlate,
    ChuScore,
    ChuPlayer,
    ChuTrophy,
    ChuCharacter,
    ChuRatingTrend,
)

DEFAULT_TIMEOUT = httpx.Timeout(connect=10, read=30, write=10, pool=10)
# 幂等 GET 列表端点的额外重试次数（共 3 次尝试；对标 core/ext fetch_json 口径）
_RETRIES = 2
_RETRY_BACKOFF = 0.5


class LxnsError(Exception):
    """落雪接口业务错误（非 200 / success=false / 响应体不合法）。

    ``status_code``：HTTP 状态码（响应包装失败时 None）；适配层据此分派
    专项文案（401 token 失效 / 403 隐私限制 / 404 未同步中二数据）。
    """

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class LxnsAuthError(LxnsError):
    """落雪鉴权/授权类失败（401 token 无效或过期；403 隐私限制拒绝）。"""


class LxnsNotFoundError(LxnsError):
    """落雪资源不存在（404）：个人 API 语义 = 该账号未同步中二数据。"""


class LxnsNetworkError(LxnsError):
    """落雪接口网络异常（重试耗尽后包装）。"""


class ChunithmLxnsClient:
    """落雪 CHUNITHM API 客户端（曲库/别名/收藏品 + 开发者/个人玩家族）。"""

    BASE_URL = "https://maimai.lxns.net/api/v0/chunithm"
    USER_BASE_URL = "https://maimai.lxns.net/api/v0/user/chunithm"

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        developer_token: str | None = None,
    ) -> None:
        self._client = client
        """注入的外部 client；None 时首次请求时裸建（懒创建，测试可 respx 拦截）。"""
        self._owns_client = client is None
        self.developer_token = developer_token
        """开发者 token（公开端点可省；开发者玩家族端点鉴权用）。"""

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=DEFAULT_TIMEOUT, headers=self._headers()
            )
        return self._client

    def _headers(self) -> dict[str, str]:
        if not self.developer_token:
            return {}
        # 落雪开发者 API 的 Authorization 头**不带 Bearer 前缀**（个人 API 才是
        # Bearer；数据源笔记 §4.1）
        return {"Authorization": self.developer_token}

    async def aclose(self) -> None:
        """关闭自建 client（注入 client 不受影响）。"""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _get(
        self,
        path: str,
        *,
        name: str,
        headers: "dict[str, str] | None" = None,
        base_url: "str | None" = None,
    ) -> Any:
        """GET + 响应包装解包：返回 ``data`` 字段；非 200/success=false 抛错。

        ``headers``：按请求覆盖（传 Bearer 头时不混入开发者 token）；
        ``base_url``：个人 API 传 :attr:`USER_BASE_URL`（路径在
        ``/api/v0/user/chunithm`` 而非 ``/api/v0/chunithm`` 下）。
        401/403 → :class:`LxnsAuthError`、404 → :class:`LxnsNotFoundError`。
        """
        req_headers = headers if headers is not None else self._headers()
        root = base_url or self.BASE_URL
        last_error: httpx.RequestError | None = None
        for attempt in range(1 + _RETRIES):
            if attempt:
                await asyncio.sleep(_RETRY_BACKOFF * attempt)
            try:
                resp = await self.client.get(
                    f"{root}{path}", headers=req_headers or None
                )
                break
            except httpx.RequestError as e:
                last_error = e
        else:
            raise LxnsNetworkError(f"落雪 {name} 网络异常") from last_error
        if resp.status_code != 200:
            message = f"落雪 {name} 拉取失败（HTTP {resp.status_code}）"
            if resp.status_code in (401, 403):
                raise LxnsAuthError(message, status_code=resp.status_code)
            if resp.status_code == 404:
                raise LxnsNotFoundError(message, status_code=404)
            raise LxnsError(message, status_code=resp.status_code)
        body = resp.json()
        # 响应双形态兼容（2026-12-03 部署实勘）：chunithm 公开端点为**裸数据
        # 直出**（{"songs": [...]}，无包装——本机快照与服务器 curl 双确认）；
        # success 包装形态（Rikka/KarenBot 口径，maimai 系端点及玩家族端点）
        # 保留兼容——带 success 键即按包装校验解包，并把业务 code 映射为同构异常。
        if isinstance(body, dict) and "success" in body:
            if not body.get("success"):
                code = body.get("code")
                msg = (
                    f"落雪 {name} 返回失败（{body.get('message') or 'success=false'}）"
                )
                if code in (401, 403):
                    raise LxnsAuthError(msg, status_code=int(code))
                if code == 404:
                    raise LxnsNotFoundError(msg, status_code=404)
                raise LxnsError(
                    msg, status_code=int(code) if isinstance(code, int) else None
                )
            return body.get("data")
        return body

    # -- 曲库 ----------------------------------------------------------------

    async def song_list(self, *, notes: bool = True) -> list[ChuSong]:
        """全量曲库（``notes=true`` 携带物量，融合管线口径；payload ≈1.5MB）。"""
        notes_text = str(notes).lower()
        data = await self._get(f"/song/list?notes={notes_text}", name="song/list")
        try:
            return [ChuSong.model_validate(item) for item in data["songs"]]
        except (KeyError, TypeError, ValidationError) as e:
            raise LxnsError("落雪 song/list 返回了不合法的曲目结构") from e

    async def alias_list(self) -> dict[int, list[str]]:
        """社区别名库（``{song_id: [别名…]}``；807 曲单源，覆盖缺口经枢纽继承）。"""
        data = await self._get("/alias/list", name="alias/list")
        try:
            return {
                int(item["song_id"]): list(item["aliases"]) for item in data["aliases"]
            }
        except (KeyError, TypeError, ValidationError) as e:
            raise LxnsError("落雪 alias/list 返回了不合法的别名结构") from e

    # -- 收藏品列表（称号条件判定 C5 消费；C0 先入快照存档） ------------------

    async def trophy_list(self) -> list[ChuTrophy]:
        """称号列表（5,620 个，含结构化 required 条件）。"""
        data = await self._get("/trophy/list", name="trophy/list")
        return self._parse_items(data, "trophies", ChuTrophy, "trophy/list")

    async def character_list(self) -> list[ChuCharacter]:
        """角色列表。"""
        data = await self._get("/character/list", name="character/list")
        return self._parse_items(data, "characters", ChuCharacter, "character/list")

    async def plate_list(self) -> list[ChuPlate]:
        """名牌列表。"""
        data = await self._get("/plate/list", name="plate/list")
        return self._parse_items(data, "plates", ChuPlate, "plate/list")

    async def icon_list(self) -> list[ChuIcon]:
        """地图图标列表。"""
        data = await self._get("/icon/list", name="icon/list")
        return self._parse_items(data, "icons", ChuIcon, "icon/list")

    @staticmethod
    def _parse_items(data: Any, key: str, model: type, name: str) -> list:
        try:
            return [model.model_validate(item) for item in data[key]]
        except (KeyError, TypeError, ValidationError) as e:
            raise LxnsError(f"落雪 {name} 返回了不合法的结构") from e

    # -- 玩家族（C2 查分链路）------------------------------------------------
    # 开发者 API：好友码（@ 代查他人唯一路径）；个人 API：OAuth Bearer
    # （自己查自己唯一路径）。端点路径对照 Rikka providers/lxns.py 与
    # KarenBot api/LXNS.kt（2026-12-03 实测口径），勿自造。

    @staticmethod
    def _bearer(token: str) -> dict[str, str]:
        # 个人 API 的 Authorization 带 Bearer 前缀（开发者 API 不带）
        return {"Authorization": f"Bearer {token}"}

    async def _player_from(self, data: Any, name: str) -> ChuPlayer:
        try:
            return ChuPlayer.model_validate(data)
        except (ValidationError, TypeError) as e:
            raise LxnsError(f"落雪 {name} 返回了不合法的玩家结构") from e

    async def _bests_from(self, data: Any, name: str) -> ChuBests:
        try:
            return ChuBests.model_validate(
                {
                    "bests": data.get("bests", []),
                    "selections": data.get("selections", []),
                    "new_bests": data.get("new_bests", []),
                }
            )
        except (ValidationError, TypeError) as e:
            raise LxnsError(f"落雪 {name} 返回了不合法的 bests 结构") from e

    # 开发者 API（Authorization: <开发者 token>，无 Bearer）

    async def player(self, friend_code: int) -> ChuPlayer:
        """玩家信息（好友码开发者 API；受对方中二侧隐私开关控制）。"""
        data = await self._get(f"/player/{friend_code}", name="player（好友码）")
        return await self._player_from(data, "player")

    async def player_by_qq(self, qq: str) -> ChuPlayer:
        """玩家信息（QQ 开发者 API 形态：落雪侧绑定过 QQ 时可用）。"""
        data = await self._get(f"/player/qq/{qq}", name="player（QQ）")
        return await self._player_from(data, "player（QQ）")

    async def bests(self, friend_code: int) -> ChuBests:
        """Rating 构成（好友码开发者 API）：Best 30 + Selection 10 + New 20。"""
        data = await self._get(f"/player/{friend_code}/bests", name="bests")
        return await self._bests_from(data, "bests")

    async def scores(self, friend_code: int) -> list[ChuScore]:
        """全量成绩（好友码开发者 API）。"""
        data = await self._get(f"/player/{friend_code}/scores", name="scores")
        return self._parse_score_list(data, "scores")

    async def trend(
        self, friend_code: int, *, version: int | None = None
    ) -> list[ChuRatingTrend]:
        """Rating 趋势（好友码开发者 API；version = CN 版本码可选过滤）。"""
        path = f"/player/{friend_code}/trend"
        if version is not None:
            path += f"?version={version}"
        data = await self._get(path, name="trend")
        return self._parse_trend_list(data, "trend")

    # 个人 API（Authorization: Bearer <OAuth token>；404 = 未同步中二数据）

    async def user_player(self, access_token: str) -> ChuPlayer:
        """本人玩家信息（个人 API；含中二好友码——绑定自动链路的取值点）。"""
        data = await self._get(
            "/player",
            name="player（个人）",
            headers=self._bearer(access_token),
            base_url=self.USER_BASE_URL,
        )
        return await self._player_from(data, "player（个人）")

    async def user_bests(self, access_token: str) -> ChuBests:
        """本人 Rating 构成（个人 API）：Best 30 + Selection 10 + New 20。"""
        data = await self._get(
            "/player/bests",
            name="bests（个人）",
            headers=self._bearer(access_token),
            base_url=self.USER_BASE_URL,
        )
        return await self._bests_from(data, "bests（个人）")

    async def user_scores(self, access_token: str) -> list[ChuScore]:
        """本人全量成绩（个人 API；开发者 API 拿不到完整游玩信息）。"""
        data = await self._get(
            "/player/scores",
            name="scores（个人）",
            headers=self._bearer(access_token),
            base_url=self.USER_BASE_URL,
        )
        return self._parse_score_list(data, "scores（个人）")

    async def user_trend(
        self, access_token: str, *, version: int | None = None
    ) -> list[ChuRatingTrend]:
        """本人 Rating 趋势（个人 API）。"""
        path = "/player/trend"
        if version is not None:
            path += f"?version={version}"
        data = await self._get(
            path,
            name="trend（个人）",
            headers=self._bearer(access_token),
            base_url=self.USER_BASE_URL,
        )
        return self._parse_trend_list(data, "trend（个人）")

    @staticmethod
    def _parse_score_list(data: Any, name: str) -> list[ChuScore]:
        try:
            return [ChuScore.model_validate(item) for item in data]
        except (TypeError, ValidationError) as e:
            raise LxnsError(f"落雪 {name} 返回了不合法的结构") from e

    @staticmethod
    def _parse_trend_list(data: Any, name: str) -> list[ChuRatingTrend]:
        try:
            return [ChuRatingTrend.model_validate(item) for item in data]
        except (TypeError, ValidationError) as e:
            raise LxnsError(f"落雪 {name} 返回了不合法的结构") from e
