"""落雪咖啡屋（LXNS）CHUNITHM 直连客户端（纯库层，零框架依赖）。

端点基座 ``https://maimai.lxns.net/api/v0/chunithm``。公开端点（曲库/别名/
收藏品列表）免鉴权（2026-12-03 实测全 200）；玩家族端点（``player/{fc}``、
``user/...``）随 C2 查分链路扩展——开发者 API 头 ``Authorization: <开发者
token>``（无 Bearer）、个人 API ``Bearer <OAuth token>``（见数据源笔记 §4.1，
scope 游戏无关、现有凭据零改造）。

响应包装统一 ``{"success", "code", "message"?, "data"}``：非 200 / success=false
抛 :class:`LxnsError`，网络异常抛 :class:`LxnsNetworkError`。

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
    ChuPlate,
    ChuTrophy,
    ChuCharacter,
)

DEFAULT_TIMEOUT = httpx.Timeout(connect=10, read=30, write=10, pool=10)
# 幂等 GET 列表端点的额外重试次数（共 3 次尝试；对标 core/ext fetch_json 口径）
_RETRIES = 2
_RETRY_BACKOFF = 0.5


class LxnsError(Exception):
    """落雪接口业务错误（非 200 / success=false / 响应体不合法）。"""


class LxnsNetworkError(LxnsError):
    """落雪接口网络异常（重试耗尽后包装）。"""


class ChunithmLxnsClient:
    """落雪 CHUNITHM API 客户端（C0 曲库/别名/收藏品列表面）。"""

    BASE_URL = "https://maimai.lxns.net/api/v0/chunithm"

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
        """开发者 token（公开端点可省；留作 C2 玩家族端点鉴权）。"""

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

    async def _get(self, path: str, *, name: str) -> Any:
        """GET + 响应包装解包：返回 ``data`` 字段；非 200/success=false 抛错。"""
        last_error: httpx.RequestError | None = None
        for attempt in range(1 + _RETRIES):
            if attempt:
                await asyncio.sleep(_RETRY_BACKOFF * attempt)
            try:
                resp = await self.client.get(f"{self.BASE_URL}{path}")
                break
            except httpx.RequestError as e:
                last_error = e
        else:
            raise LxnsNetworkError(f"落雪 {name} 网络异常") from last_error
        if resp.status_code != 200:
            raise LxnsError(f"落雪 {name} 拉取失败（HTTP {resp.status_code}）")
        body = resp.json()
        # 响应双形态兼容（2026-12-03 部署实勘）：chunithm 公开端点为**裸数据
        # 直出**（{"songs": [...]}，无包装——本机快照与服务器 curl 双确认）；
        # success 包装形态（Rikka/KarenBot 口径，maimai 系端点）保留兼容——
        # 带 success 键即按包装校验解包，防上游将来改回包装时静默拿到 None。
        if isinstance(body, dict) and "success" in body:
            if not body.get("success"):
                raise LxnsError(
                    f"落雪 {name} 返回失败（{body.get('message') or 'success=false'}）"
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
