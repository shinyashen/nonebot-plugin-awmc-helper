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
from pathlib import Path

import httpx
from PIL import Image
from nonebot import logger
from nonebot_plugin_localstore import get_data_dir

from ....config import plugin_config
from ...games.chunithm.enums import jp_version_index
from ...games.chunithm.fusion import ChuSongData

JACKET_URL = "https://assets2.lxns.net/chunithm/jacket/{}.png"
"""落雪中二曲绘 CDN（免鉴权；频控 → 必须本地缓存）。"""


def jacket_cache_dir() -> Path:
    """曲绘在线缓存目录（localstore 数据区，对齐舞萌 jp_cache_dir 先例）。"""
    return get_data_dir("nonebot_plugin_awmc_helper") / "chu_jackets"


def jacket_path(song_id: int) -> Path:
    return jacket_cache_dir() / f"{song_id}.png"


_jacket_locks: "dict[int, asyncio.Lock]" = {}
"""按曲下载互斥（并发首查防重复拉取；键增长有界=曲库规模）。"""


def _default_jacket(theme: str = "mint") -> Image.Image:
    from .kit import theme_img_optional

    img = theme_img_optional("jacket_default.png", theme)
    if img is None:
        img = Image.new("RGBA", (400, 400), "#8f9aa6")
    return img


async def ensure_jacket(
    song_id: int, client: "httpx.AsyncClient | None" = None
) -> Path:
    """确保曲绘落盘：缓存命中直接返回；缺失经 CDN 下载（失败返回缓存路径
    ——不存在时渲染层回落占位）。best-effort：任何异常不外抛。"""
    path = jacket_path(song_id)
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = _jacket_locks.setdefault(song_id, asyncio.Lock())
    async with lock:
        if path.exists():
            return path
        owns = client is None
        http = client or httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10, read=30, write=10, pool=10)
        )
        try:
            resp = await http.get(JACKET_URL.format(song_id))
            resp.raise_for_status()
            path.write_bytes(resp.content)
        except Exception as e:
            logger.debug(f"中二曲绘下载失败（id={song_id}，渲染走占位）：{e}")
        finally:
            if owns:
                await http.aclose()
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
