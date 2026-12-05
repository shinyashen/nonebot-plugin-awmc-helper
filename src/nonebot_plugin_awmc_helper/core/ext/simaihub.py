"""SimaiHub 第三级兜底（simaihub.dev，assets2/moant 双缺时补谱面文本）。

AstroDX 生态的官谱 simai 镜像（FastAPI + 独立 CDN，作者 realtvop），与前两级
**基建完全独立**——assets2/moant 同属落雪系生态（落雪 CDN 停摆前科见
``maiwiki-notes.md``），本源作为灾难恢复的最后一级。仅补谱面文本：音频/
打击音效不换源（缺失谱面对应的音频根 id 全部可从落雪取到）。

接口形态（2026-12-04 实测，调研全文 ``local/reference/simaihub-notes.md``）：
``POST /api/chart/{官方id}/download``，JSON body ``{"pv": false}``，匿名可用，
返回 ``{"base_url": "https://storage-cdn.simaihub.dev/{id}/base.zip"}``；zip 内
``maidata.txt + bg.png + track.mp3``。**Cloudflare 托管，裸 UA（curl/python
默认）直连被断，必须带浏览器 UA**。谱面文本与落雪同方言、同官方 id 命名
空间（SD=曲根 id，DX=根 id+10000，宴=100000 组合式），零转换。

已知边界：极新曲可能为临时谱（終わってる料理番組 MASTER 实测多 16 滑键段，
dxdata+gamerch 双证官方值）；存量修订曲继承社区文件血统的滞后——本源仅作
双缺灾难恢复，不作常态源，物量/预览以落雪为准。
"""

import io
import zipfile

from . import ExtError, FallbackChartBundle, ext_request
from ...constants import official_chart_id_candidates

SIMAIHUB_BASE = "https://simaihub.dev"
# Cloudflare 拦裸 UA（curl/python-httpx 默认 UA 实测全断），浏览器 UA 必带
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


async def fetch_chart_text(root_id: int, *, dx: bool) -> FallbackChartBundle | None:
    """按根 id 拉取 simai 谱面文本（含随源音频），命中返回 bundle。

    候选 id 与落雪/moant 同构（官方 id 命名空间零转换）；双探均无谱面返回
    None（调用方维持落雪的 ChartNotAvailableError 语义）。
    """
    primary, fallback = official_chart_id_candidates(root_id, dx=dx)
    bundle = await _fetch_chart_file(primary)
    if bundle is not None:
        return bundle
    return await _fetch_chart_file(fallback)


async def fetch_chart_text_by_id(official_id: int) -> FallbackChartBundle | None:
    """按官方谱面 id 直接拉取（宴谱 diff_id 同构路径）。"""
    return await _fetch_chart_file(official_id)


async def _fetch_chart_file(official_id: int) -> FallbackChartBundle | None:
    """取单谱面：下载 API 换 CDN 直链 → zip 内存解包出 maidata + track.mp3。

    404/响应异常/zip 内无 maidata 返回 None；其余 HTTP 错误抛 ExtError。
    zip 缺音频（audio 恒可缺）不影响命中。
    """
    resp = await ext_request(
        "POST",
        f"{SIMAIHUB_BASE}/api/chart/{official_id}/download",
        json={"pv": False},
        headers={"User-Agent": _UA},
        name="SimaiHub 兜底谱面",
        retries=1,
        timeout=15,
    )
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise ExtError(f"SimaiHub 兜底谱面拉取失败（HTTP {resp.status_code}）")
    try:
        base_url = resp.json()["base_url"]
    except (ValueError, KeyError) as e:
        raise ExtError("SimaiHub 兜底谱面返回了无效数据") from e
    if not base_url:
        return None

    zip_resp = await ext_request(
        "GET",
        base_url,
        headers={"User-Agent": _UA},
        name="SimaiHub 兜底谱面包",
        retries=0,
        timeout=120,
    )
    if zip_resp.status_code != 200:
        raise ExtError(f"SimaiHub 兜底谱面包拉取失败（HTTP {zip_resp.status_code}）")
    try:
        with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
            names = set(zf.namelist())
            if "maidata.txt" not in names:
                # 缺 maidata 按无谱面处理（最后一级不新增错误面，与 moant
                # 占位响应同款语义）
                return None
            text = zf.read("maidata.txt").decode("utf-8", errors="replace")
            # 音频恒可缺：缺 track.mp3 不影响命中
            audio = zf.read("track.mp3") if "track.mp3" in names else None
    except zipfile.BadZipFile:
        return None
    # 与 moant 同款防御：必须含谱面正文键才算有效
    if "&inote_" not in text:
        return None
    return FallbackChartBundle(text, official_id, audio)
