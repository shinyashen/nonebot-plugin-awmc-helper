"""2fRATE 排行榜（dxscore-tools）直连：榜单列表 + 单人 b50 帧 + 官方头像。

上游 ``https://2frate.want131611.workers.dev/``（Cloudflare Worker，作者
なふ＝dxscore-tools/2fRATE 社区，与 maimai.py 同生态）。数据为玩家在 NET
书签工具里点「ランキングに登録」**自行登记的快照**（``updatedAt`` 各自独立），
非官方、非实时。API 契约见 ``local/reference/dxscore-tools-notes.md`` §8：

- ``GET /?t=<ts>``：全量榜单 ``{ok, updated, list[]}``（无排序，排序/过滤
  口径在 core.star_rate 装配层）；
- ``GET /?top50=<id>``：单人三帧 ``{ok, top50: {full, cap6, cap5},
  favorite}``——服务端已按公式算完（star/value/rare/estimated），消费方
  零复算；
- 头像：榜单条目 ``icon`` 字段 = NET 官方图标哈希名（16hex.png），
  ``https://maimaidx.jp/maimai-mobile/img/Icon/<name>`` 直链（站上同款
  热链，官方素材不保存不分发）。

礼仪缓存：Worker 为作者免费额度资源——榜单 ~10min、单人帧 ~30min
（kv_cache 落库，payload 自带 epoch 时间戳）；头像落
:data:`online_item_cache_dir("icon")`。版权边界：只用公开 JSON + 自有
渲染，不复制其程序/设计/名称/logo，署名走页脚 ``Data from 2fRATE``。
"""

import time
from dataclasses import dataclass

import httpx

from . import EXT_CLIENT_TIMEOUT, ExtError, ext_request
from ..store import kv_get, kv_set
from ..render.assets import online_item_cache_dir

API = "https://2frate.want131611.workers.dev/"
ICON_BASE = "https://maimaidx.jp/maimai-mobile/img/Icon/"

LIST_TTL = 600  # 榜单缓存秒数（10min）
TOP50_TTL = 1800  # 单人帧缓存秒数（30min）

_KV_LIST = "2frate_ranking_list"
_KV_TOP50 = "2frate_top50_{}"


@dataclass
class RankEntry:
    """榜单条目（装配层消费字段；raw dict 中的 counts/favorite 等按需透传）。"""

    id: str | None
    name: str
    icon: str | None
    anonymous: bool
    rate_full: float | None
    rate_cap6: float | None
    rate_cap5: float | None
    has_top50: bool
    updated_at: str
    raw: dict


async def fetch_ranking_list() -> list[RankEntry]:
    """全量榜单（kv_cache 礼仪缓存，过期重拉）。

    网络失败时降级回过期缓存（登记榜为低频更新数据，旧几分钟无碍）；
    无任何缓存可回退才抛错。
    """
    cached = await kv_get(_KV_LIST)
    if cached and time.time() - cached["t"] < LIST_TTL:
        return _entries(cached["data"])
    try:
        data = await _get_json("?t=" + str(int(time.time() * 1000)), "2fRATE 榜单")
        # 只缓存 list 本体，存取形状单源一致
        await kv_set(_KV_LIST, {"t": time.time(), "data": data["list"]})
    except ExtError:
        if cached:
            return _entries(cached["data"])
        raise
    return _entries(data["list"])


async def fetch_player_top50(pid: str) -> dict:
    """单人 b50 三帧（``{full, cap6, cap5, favorite}``，kv_cache 礼仪缓存）。

    缓存回退口径同 :func:`fetch_ranking_list`。
    """
    key = _KV_TOP50.format(pid)
    cached = await kv_get(key)
    if cached and time.time() - cached["t"] < TOP50_TTL:
        return cached["data"]
    try:
        data = await _get_json(
            f"?top50={pid}&t=" + str(int(time.time() * 1000)), "2fRATE b50 帧"
        )
        # 只缓存 top50 本体（favorite 随帧取），存取形状单源一致
        top50 = data["top50"]
        await kv_set(key, {"t": time.time(), "data": top50})
    except ExtError:
        if cached:
            return cached["data"]
        raise
    return top50


async def fetch_player_icon(icon: str) -> bytes | None:
    """NET 官方图标直链取图（本地缓存落 :data:`online_item_cache_dir`）。

    maimaidx.jp 省略中间证书，走 net 源同款补充 CA；失败返回 None（调用方
    落渲染层默认头像链）。非哈希名（``camera`` 等）直接 None。
    """
    import re

    if not re.fullmatch(r"[0-9a-f]{16}\.png", icon):
        return None
    path = online_item_cache_dir("icon") / icon
    if path.exists():
        return path.read_bytes()
    from ..http import create_smart_client
    from ..ext.net import maimaidx_ssl_context

    try:
        async with create_smart_client(
            timeout=EXT_CLIENT_TIMEOUT, verify=maimaidx_ssl_context()
        ) as cli:
            resp = await cli.get(ICON_BASE + icon)
            resp.raise_for_status()
            content = resp.content
    except httpx.HTTPError:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return content


async def _get_json(query: str, name: str) -> dict:
    """Worker GET JSON（幂等 GET 共 3 次尝试）；``ok`` 为假按业务错误抛。"""
    resp = await ext_request("GET", API + query, name=name, retries=2)
    if resp.status_code != 200:
        raise ExtError(f"{name}拉取失败（HTTP {resp.status_code}）")
    try:
        data = resp.json()
    except ValueError as e:
        raise ExtError(f"{name}返回了无效数据") from e
    if not data.get("ok"):
        raise ExtError(f"{name}不可用")
    return data


def _entries(raw_list: list) -> list[RankEntry]:
    """raw 榜单 → 条目（剔除无名/非对象行，数值缺省 None）。"""
    entries = []
    for r in raw_list:
        if not isinstance(r, dict) or not isinstance(r.get("name"), str):
            continue
        entries.append(
            RankEntry(
                id=r.get("id"),
                name=r["name"],
                icon=r.get("icon"),
                anonymous=bool(r.get("anonymous")),
                rate_full=r.get("rateFull"),
                rate_cap6=r.get("rateCap6"),
                rate_cap5=r.get("rateCap5"),
                has_top50=bool(r.get("hasTop50")) and bool(r.get("id")),
                updated_at=r.get("updatedAt") or "",
                raw=r,
            )
        )
    return entries
