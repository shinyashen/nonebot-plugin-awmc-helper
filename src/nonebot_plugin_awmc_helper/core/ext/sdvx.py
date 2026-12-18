"""sdvx.in 中二节奏静态谱面图片直连。

谱面缩略图由站点预先生成成同尺寸三层 WebP：
``bg``（底纹）、``obj``（音符）与 ``bar``（节拍标记）。输入为 otoge-db
的 ``lev_*_chart_link``，如 ``10/10150mst``、``ult/01046ult`` 或
``end/03079end``。

注意：链接第一段是 otoge 的历史分组名（可能是 ``ult``），**不能直接当目录**。
当前 viewer 对普通谱面固定取 sdvx 编号前两位作目录，WE 固定使用 ``end``。
"""

from __future__ import annotations

import re
import asyncio
import unicodedata
from typing import Any
from dataclasses import replace, dataclass
from collections.abc import Mapping, Sequence

from . import ExtError, fetch_json, ext_request

SDVX_CHUNITHM_BASE = "https://sdvx.in/chunithm"
SDVX_JSON_BASE = f"{SDVX_CHUNITHM_BASE}/_/json"
SDVX_LAYER_ORDER: tuple[str, ...] = ("bg", "obj", "bar")
"""叠图顺序（页面 z-index：bg 普通底层，obj=1，bar=2）。"""
_WE_LISTING_FILES = (
    "songs_we.json",
    "songs_wedel.json",
    "songs_wecourse.json",
    "songs_weuso.json",
)

_CHART_LINK_RE = re.compile(
    r"^(?P<group>[^/]+)/(?P<id>\d{3,6})(?P<diff>exp|mst|ult|end\d*)$",
    re.IGNORECASE,
)


class SdvxChartNotAvailableError(ExtError):
    """sdvx.in 暂无该谱面图片（404 或返回站点首页 HTML）。"""


@dataclass(frozen=True)
class SdvxChartRef:
    """解析后的 sdvx 静态谱面编号；不含任何用户输入路径段。"""

    sdvx_id: int
    difficulty: str
    group: str
    """otoge 原始分组（保留作诊断；不参与实际 URL 目录）。"""
    source_suffix: str | None = None
    """otoge 原始难度尾缀；WE 多项时可能为 ``end2``/``end3``。"""
    asset_id: str | None = None
    """站点资源目录中的实际编号；普通难度直接用五位编号，WE 解析后为站点 id。"""

    @property
    def id_text(self) -> str:
        if self.difficulty == "end" and self.asset_id:
            return self.asset_id
        return f"{self.sdvx_id:05d}"

    @property
    def folder(self) -> str:
        """站点 viewer 的目录口径：WE=end，其余取五位编号前两位。"""
        return "end" if self.difficulty == "end" else self.id_text[:2]

    @property
    def cache_key(self) -> str:
        return f"{self.folder}_{self.id_text}_{self.difficulty}"

    def layer_url(self, layer: str) -> str:
        if layer not in SDVX_LAYER_ORDER:
            raise ValueError(f"未知 sdvx 图层：{layer}")
        if self.difficulty == "end" and not self.asset_id:
            raise ValueError("sdvx WE 谱面必须先解析站点资源编号")
        base = f"{SDVX_CHUNITHM_BASE}/{self.folder}"
        filename = {
            "bg": f"{self.id_text}bg.webp",
            "obj": f"data{self.id_text}{self.difficulty}.webp",
            "bar": f"{self.id_text}bar.webp",
        }[layer]
        directory = "obj" if layer == "obj" else "bg"
        return f"{base}/{directory}/{filename}"

    @property
    def layer_urls(self) -> dict[str, str]:
        return {layer: self.layer_url(layer) for layer in SDVX_LAYER_ORDER}


@dataclass(frozen=True)
class SdvxLayerFetch:
    """单层抓取结果；304 时 ``data`` 为 None，由缓存层读旧文件。"""

    data: bytes | None
    etag: str | None
    last_modified: str | None
    not_modified: bool


def parse_chart_link(value: str | None) -> SdvxChartRef | None:
    """解析 otoge ``lev_*_chart_link``；空值返回 None，非法值抛 ValueError。"""
    text = (value or "").strip()
    if not text:
        return None
    match = _CHART_LINK_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"sdvx 谱面路径格式不正确：{value}")
    source_suffix = match.group("diff").lower()
    difficulty = "end" if source_suffix.startswith("end") else source_suffix
    return SdvxChartRef(
        sdvx_id=int(match.group("id")),
        difficulty=difficulty,
        group=match.group("group"),
        source_suffix=source_suffix,
    )


def _match_key(value: object) -> str:
    """站点与 otoge 的标题/谱师比对键：宽度归一后只留文字数字。"""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return "".join(char for char in text if char.isalnum())


async def _fetch_we_listings() -> list[Sequence[Any]]:
    """并发读取当前 WE 列表；资源编号已由站点改成 WE 条目自身 id。"""
    pages = await asyncio.gather(
        *(
            fetch_json(
                f"{SDVX_JSON_BASE}/{name}",
                name=f"sdvx WE 列表 {name}",
            )
            for name in _WE_LISTING_FILES
        )
    )
    for name, page in zip(_WE_LISTING_FILES, pages, strict=True):
        if not isinstance(page, list):
            raise ExtError(f"sdvx WE 列表 {name} 返回了无效数据")
    return pages


def _we_asset_id(
    pages: Sequence[Sequence[Any]],
    *,
    title: str | None,
    designer: str | None,
    we_kanji: str | None,
) -> str:
    """按归一标题 + 谱师找站点 WE 资源号；无图占位项（levels 以 _ 开头）跳过。"""
    title_key = _match_key(title)
    designer_key = _match_key(designer)
    if not title_key or not designer_key:
        raise SdvxChartNotAvailableError("该谱面暂无 sdvx 静态图片预览")

    matches: list[dict[str, Any]] = []
    for page in pages:
        for raw in page:
            if not isinstance(raw, dict):
                continue
            levels = str(raw.get("levels") or "").strip()
            if levels.startswith("_"):
                continue
            if (
                _match_key(raw.get("title")) == title_key
                and _match_key(raw.get("designer")) == designer_key
            ):
                matches.append(raw)

    if len(matches) > 1 and we_kanji:
        kanji = unicodedata.normalize("NFKC", we_kanji).casefold()
        narrowed = [
            item
            for item in matches
            if unicodedata.normalize("NFKC", str(item.get("levels") or ""))
            .lstrip("_")
            .casefold()
            .startswith(kanji)
        ]
        if narrowed:
            matches = narrowed

    ids = {
        str(item.get("id") or "").strip()
        for item in matches
        if str(item.get("id") or "").strip().isdigit()
    }
    if len(ids) != 1:
        raise SdvxChartNotAvailableError("该谱面暂无 sdvx 静态图片预览")
    return next(iter(ids))


async def resolve_chart_ref(
    ref: SdvxChartRef,
    *,
    title: str | None = None,
    designer: str | None = None,
    we_kanji: str | None = None,
) -> SdvxChartRef:
    """普通谱面原样返回；WE 用曲名与谱师映射到当前站点资源编号。"""
    if ref.difficulty != "end" or ref.asset_id:
        return ref
    pages = await _fetch_we_listings()
    asset_id = _we_asset_id(
        pages,
        title=title,
        designer=designer,
        we_kanji=we_kanji,
    )
    return replace(ref, asset_id=asset_id)


def _is_webp(data: bytes) -> bool:
    """RIFF/WEBP 魔数；sdvx.in 缺失路径会 200 返回 HTML 首页。"""
    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"


async def fetch_chart_layer(
    ref: SdvxChartRef,
    layer: str,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
) -> SdvxLayerFetch:
    """抓取一层 WebP；支持 ETag/Last-Modified 条件请求。"""
    url = ref.layer_url(layer)
    headers = {"Accept-Encoding": "identity"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    response = await ext_request(
        "GET",
        url,
        name=f"sdvx 中二谱面 {ref.id_text}{ref.difficulty} {layer}",
        retries=2,
        timeout=60,
        headers=headers,
    )
    response_etag = response.headers.get("etag") or etag
    response_modified = response.headers.get("last-modified") or last_modified
    if response.status_code == 304:
        return SdvxLayerFetch(
            data=None,
            etag=response_etag,
            last_modified=response_modified,
            not_modified=True,
        )
    if response.status_code == 404:
        raise SdvxChartNotAvailableError("该谱面暂无 sdvx 静态图片预览")
    if response.status_code != 200:
        raise ExtError(f"sdvx 中二谱面图片拉取失败（HTTP {response.status_code}）")
    data = response.content
    if not _is_webp(data):
        # 站点缺失图片沿用 200 + text/html 首页，不能交给 Pillow 当成网络故障。
        raise SdvxChartNotAvailableError("该谱面暂无 sdvx 静态图片预览")
    return SdvxLayerFetch(
        data=data,
        etag=response_etag,
        last_modified=response_modified,
        not_modified=False,
    )


async def fetch_chart_layers(
    ref: SdvxChartRef,
    *,
    validators: Mapping[str, tuple[str | None, str | None]] | None = None,
) -> dict[str, SdvxLayerFetch]:
    """并发抓三层；条件请求校验值来自缓存元数据。"""
    validators = validators or {}

    async def _one(layer: str) -> tuple[str, SdvxLayerFetch]:
        etag, modified = validators.get(layer, (None, None))
        return layer, await fetch_chart_layer(
            ref,
            layer,
            etag=etag,
            last_modified=modified,
        )

    pairs = await asyncio.gather(*(_one(layer) for layer in SDVX_LAYER_ORDER))
    return dict(pairs)
