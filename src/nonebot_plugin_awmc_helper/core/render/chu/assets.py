"""中二在线素材：曲绘（落雪 CDN）本地缓存与 22 代版本 Logo 映射。

- **曲绘**：落雪 ``assets2.lxns.net/chunithm/jacket/{id}.png``（免鉴权；
  CDN 有频控**必须本地缓存**，数据源笔记 §E）。缓存落 localstore 数据区
  ``chu_jackets/``（D14：在线缓存按游戏分目录；static 素材目录永不写入）。
  下载走注入的 :class:`httpx.AsyncClient`（core 胶水的智能代理 client，
  落雪域国内直连）；失败静默返回缺失路径，渲染层回落占位图。
- **版本 Logo**：``static/chu/version/{nn}.png``（nn = 22 代序号，01=無印
  … 22=Mate；主题间共用）。CN 批次码 → 批次主流代序号、JP-only 行 → otoge
  代名序号（显示映射，不做数据换算，D12）；未知回落 None（渲染跳过贴图）。

曲绘读取为同步（渲染链路），下载为异步（handler 出图前 await ensure）。
"""

import asyncio
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image
from nonebot import logger
from nonebot_plugin_localstore import get_data_dir

from ....config import plugin_config
from ...games.chunithm.enums import jp_version_index
from ...games.chunithm.fusion import ChuSongData

JACKET_URL = "https://assets2.lxns.net/chunithm/jacket/{}.png"
"""落雪中二曲绘 CDN（免鉴权；频控 → 必须本地缓存）。CN 曲覆盖，JP-only 大概率 404。"""

COLLECTION_URL = "https://assets2.lxns.net/chunithm/{kind}/{item_id}.png"
"""落雪中二收藏品 CDN（character / plate / icon / trophy；免鉴权，频控必缓存）。"""

OTOGE_JACKET_URL = (
    "https://raw.githubusercontent.com/zvuc/otoge-db/main/chunithm/jacket/{}"
)
"""otoge-db 仓库曲绘（官方哈希名 jpg，1,929 张 = JP 曲库主力覆盖）。

第二候选：落雪是国服快照，JP-only 曲必 404——官方哈希名（含 ``.jpg``
后缀）在规范表 ``chu_song.image``（C0 已入库），raw 经智能代理 client
拉取（2026-12-03 实测「狂命」5f167154120c68ed.jpg 200，190×190）。"""


def jacket_cache_dir() -> Path:
    """曲绘在线缓存目录（localstore 数据区，对齐舞萌 jp_cache_dir 先例）。"""
    return get_data_dir("nonebot_plugin_awmc_helper") / "chu_jackets"


def jacket_path(song_id: int) -> Path:
    return jacket_cache_dir() / f"{song_id}.png"


_jacket_locks: "dict[int, asyncio.Lock]" = {}
"""按曲下载互斥（并发首查防重复拉取；键增长有界=曲库规模）。"""

_proxy_client: "httpx.AsyncClient | None" = None
"""GitHub raw 候选的智能代理 client（懒建单例；落雪域直连不需要）。"""


async def _proxy_http() -> httpx.AsyncClient:
    global _proxy_client
    if _proxy_client is None:
        from ...http import create_smart_client

        _proxy_client = create_smart_client(
            timeout=httpx.Timeout(connect=10, read=30, write=10, pool=10)
        )
    return _proxy_client


def _default_jacket(theme: str = "mint") -> Image.Image:
    from .kit import theme_img_optional

    img = theme_img_optional("jacket_default.png", theme)
    if img is None:
        img = Image.new("RGBA", (400, 400), "#8f9aa6")
    return img


async def ensure_jacket(
    song_id: int,
    *,
    image_hash: "str | None" = None,
    client: "httpx.AsyncClient | None" = None,
) -> Path:
    """确保曲绘落盘（双候选链，2026-12-03 真机反馈：JP-only 曲落雪 404）：

    1. 缓存命中直接返回；
    2. 落雪 CDN ``jacket/{id}.png``（CN 曲主力）；
    3. otoge-db 仓库 ``jacket/{官方哈希名}.jpg``（JP 曲主力；``image_hash``
       来自规范表 ``chu_song.image``，走智能代理 client）；
    4. 全失败返回缓存路径（不存在时渲染层回落占位图）。

    best-effort：任何异常不外抛。
    """
    path = jacket_path(song_id)
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = _jacket_locks.setdefault(song_id, asyncio.Lock())
    async with lock:
        if path.exists():
            return path

        async def _grab(url: str, http: "httpx.AsyncClient") -> bool:
            resp = await http.get(url)
            resp.raise_for_status()
            path.write_bytes(resp.content)
            return True

        try:
            lxns = client or httpx.AsyncClient(
                timeout=httpx.Timeout(connect=10, read=30, write=10, pool=10)
            )
            try:
                if await _grab(JACKET_URL.format(song_id), lxns):
                    return path
            except Exception as e:
                logger.debug(f"中二曲绘落雪候选失败（id={song_id}）：{e}")
            finally:
                if client is None:
                    await lxns.aclose()
            if image_hash:
                proxy = await _proxy_http()
                try:
                    if await _grab(OTOGE_JACKET_URL.format(image_hash), proxy):
                        logger.debug(f"中二曲绘 otoge 候选命中（id={song_id}）")
                        return path
                except Exception as e:
                    logger.debug(f"中二曲绘 otoge 候选失败（id={song_id}）：{e}")
        except Exception as e:  # 双候选外的意外异常同样不外抛
            logger.debug(f"中二曲绘下载失败（id={song_id}，渲染走占位）：{e}")
    return path


def jacket_image(song_id: int, *, theme: str = "mint") -> Image.Image:
    """同步读曲绘：本地缓存 → 素材包静态目录 → 官方占位图。"""
    path = jacket_path(song_id)
    if path.exists():
        return Image.open(path).convert("RGBA")
    static = Path(plugin_config.awmc_static_path) / "chu" / "cover" / f"{song_id}.png"
    if static.exists():
        return Image.open(static).convert("RGBA")
    return _default_jacket(theme)


def version_index(row: ChuSongData) -> "int | None":
    """行 → 22 代序号（1 起）：CN 批次码取主流代序、JP-only 取 otoge 代名序。

    CN 旧框 10000–15500（每 500 一代 → 序 1–12）、新框 20000–24000（→ 序
    13–19）；日服 X-VERSE-X/Mate（序 21/22）仅 JP 侧可得。未知回落 None。
    """
    if row.is_cn and row.version_cn:
        code = row.version_cn
        if 10000 <= code <= 15500:
            return (code - 10000) // 500 + 1
        if 20000 <= code <= 24000:
            return (code - 20000) // 500 + 13
        return None
    if row.is_jp:
        idx = jp_version_index(row.version_jp)
        return None if idx is None else idx + 1
    return None


def version_logo_image(
    row: ChuSongData, *, theme: str = "mint"
) -> "Image.Image | None":
    """行的版本 Logo（``static/chu/version/{nn:02d}.png``）；素材缺失/未知代
    返回 None（渲染跳过贴图，不做跨代回落——宁缺勿错代）。"""
    nn = version_index(row)
    if nn is None:
        return None
    path = Path(plugin_config.awmc_static_path) / "chu" / "version" / f"{nn:02d}.png"
    return Image.open(path).convert("RGBA") if path.exists() else None


def version_logo_by_nn(nn: "int | None") -> "Image.Image | None":
    """按代序号直取版本 Logo（制霸表页头用——页头代来自指令解析而非曲行；
    素材缺失返回 None，渲染跳过贴图，宁缺勿错代）。"""
    if nn is None:
        return None
    path = Path(plugin_config.awmc_static_path) / "chu" / "version" / f"{nn:02d}.png"
    return Image.open(path).convert("RGBA") if path.exists() else None


# ---------------------------------------------------------------------------
# 收藏品（角色/名牌）本地缓存 + 批量曲绘预热 + QQ 头像回退（C2 b50 名片用）
# ---------------------------------------------------------------------------

_collection_locks: "dict[tuple[str, int], asyncio.Lock]" = {}


def collection_path(kind: str, item_id: int) -> Path:
    """落雪中二收藏品缓存路径（localstore 数据区 ``chu_collections/<kind>/``）。"""
    return (
        get_data_dir("nonebot_plugin_awmc_helper")
        / "chu_collections"
        / kind
        / f"{item_id}.png"
    )


async def ensure_collection(
    kind: str, item_id: int, *, client: "httpx.AsyncClient | None" = None
) -> Path:
    """确保收藏品 PNG（character / plate 等）落盘；best-effort 不外抛。"""
    path = collection_path(kind, item_id)
    if path.exists():
        return path
    if not plugin_config.awmc_assets_online:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = _collection_locks.setdefault((kind, item_id), asyncio.Lock())
    async with lock:
        if path.exists():
            return path
        url = COLLECTION_URL.format(kind=kind, item_id=item_id)
        try:
            http = client or httpx.AsyncClient(
                timeout=httpx.Timeout(connect=10, read=20, write=10, pool=10)
            )
            try:
                resp = await http.get(url)
                resp.raise_for_status()
                path.write_bytes(resp.content)
            finally:
                if client is None:
                    await http.aclose()
        except Exception as e:
            logger.debug(f"中二收藏品下载失败（{kind}/{item_id}）：{e}")
    return path


def collection_image(kind: str, item_id: int) -> "Image.Image | None":
    """同步读收藏品缓存图；缺失回退素材包占位（``static/chu/ui/placeholders``）。"""
    path = collection_path(kind, item_id)
    if path.exists():
        try:
            return Image.open(path).convert("RGBA")
        except Exception:
            pass
    from .b50 import _ui_sprite

    placeholder = {
        "character": "placeholders/character_default_128.png",
        "plate": "placeholders/nameplate_default.png",
        "trophy": "placeholders/trophy_default.png",
        "icon": "placeholders/icon_default.png",
        "map": "placeholders/map_default.png",
    }.get(kind)
    if placeholder is not None:
        return _ui_sprite(placeholder)
    return None


async def ensure_jackets(
    items: "list[tuple[int, str | None]]", *, concurrency: int = 8
) -> None:
    """并发有界预热一批曲绘（b50 最多 50 张，共享单 client 防频控风暴）。"""
    unique = list(dict.fromkeys(items))
    missing = [(sid, img) for sid, img in unique if not jacket_path(sid).exists()]
    if not missing:
        return
    sem = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10, read=20, write=10, pool=10)
    ) as client:

        async def _one(sid: int, img_hash: "str | None") -> None:
            async with sem:
                await ensure_jacket(sid, image_hash=img_hash, client=client)

        await asyncio.gather(*(_one(sid, img) for sid, img in missing))


async def fetch_qq_avatar(qqid: int) -> "Image.Image | None":
    """QQ 头像（无落雪装备角色时的回退——对齐舞萌 best50._qq_avatar 走智能代理）。"""
    if not plugin_config.awmc_assets_online:
        return None
    try:
        from ...http import create_smart_client

        async with create_smart_client(timeout=10) as client:
            resp = await client.get(
                "https://q1.qlogo.cn/g",
                params={"b": "qq", "nk": str(qqid), "s": 100},
            )
            resp.raise_for_status()
            return Image.open(BytesIO(resp.content)).convert("RGBA")
    except Exception as e:
        logger.debug(f"中二 b50：QQ 头像获取失败（{e}）")
        return None


def default_character_image(theme: str = "mint") -> Image.Image:
    """默认角色头像兜底：优先主题包薄荷小企鹅 ``chara_right.png``，缺失纯色占位。"""
    from .kit import theme_img_optional

    for name in ("character_default_128.png", "chara_right.png", "jacket_default.png"):
        im = theme_img_optional(name, theme)
        if im is not None:
            return im
    return Image.new("RGBA", (128, 128), (158, 224, 214, 255))
