"""谱面预览编排：难度词解析 → 曲目定位 → 抓取/解析/渲染/缓存。

渲染是 CPU 密集任务（整曲约半分钟，视 CPU），调用方必须在线程池执行
（``asyncio.to_thread``）；产物按 (根 id, 谱面类型, 难度) 落盘缓存，
命中直接发送。
"""

import os
import json
import time
import asyncio
import hashlib
import tempfile
import threading
from pathlib import Path
from functools import lru_cache
from dataclasses import field, dataclass

from nonebot import logger
from nonebot_plugin_localstore import get_cache_dir

from ...config import plugin_config
from ...core.ext import FallbackChartBundle
from ...core.simai import parse_simai
from ...core.songs import ChartEntry, utage_diff_of
from ...core.types import SongType, LevelIndex
from ...core.ext.moant import (
    fetch_chart_text as moant_fetch_chart_text,
)
from ...core.ext.moant import (
    fetch_chart_text_by_id as moant_fetch_chart_text_by_id,
)
from ...core.ext.simaihub import (
    fetch_chart_text as simaihub_fetch_chart_text,
)
from ...core.ext.simaihub import (
    fetch_chart_text_by_id as simaihub_fetch_chart_text_by_id,
)
from ...core.ext.lxns_assets import (
    ChartNotAvailableError,
    fetch_music,
    fetch_chart_text,
    fetch_hit_sounds,
    fetch_chart_text_by_id,
)
from ...core.render.chart_notes import SiteChart, parse_site_chart
from ...core.render.chart_range import (
    snap_range,
    add_preroll,
    format_time,
    parse_range_token,
)
from ...core.render.chart_stats import ChartStats, compute_chart_stats
from ...core.render.chart_video import render_chart_video

_SUFFIX_BY_INDEX = {0: 2, 1: 3, 2: 4, 3: 5, 4: 6}
"""难度序（LevelIndex 0-4）→ simai 难度后缀（2-6）。"""

_INDEX_NAMES = ("Basic", "Advanced", "Expert", "Master", "Re:Master")

_CACHE_SUBDIR = "chart_preview"
_CACHE_MIN_AGE_SECONDS = 60.0

_CACHE_LEASE_LOCK = threading.Lock()
_CACHE_LEASES: dict[Path, int] = {}


def _cache_identity(path: Path) -> Path:
    """缓存租约使用的稳定路径键，不要求目标此刻仍存在。"""
    return path.resolve(strict=False)


class CacheLease:
    """缓存文件的共享租约；发送或读取完成后幂等释放。"""

    __slots__ = ("_identity", "_released", "path")

    def __init__(self, path: Path) -> None:
        self.path = path
        self._identity = _cache_identity(path)
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        with _CACHE_LEASE_LOCK:
            count = _CACHE_LEASES.get(self._identity, 0)
            if count <= 1:
                _CACHE_LEASES.pop(self._identity, None)
            else:
                _CACHE_LEASES[self._identity] = count - 1

    def __del__(self) -> None:
        if globals().get("_CACHE_LEASE_LOCK") is not None:
            self.release()


def acquire_cache_lease(path: Path) -> CacheLease:
    """声明即将读取或发送该缓存文件，淘汰必须等待全部租约释放。"""
    lease = CacheLease(path)
    with _CACHE_LEASE_LOCK:
        _CACHE_LEASES[lease._identity] = _CACHE_LEASES.get(lease._identity, 0) + 1
    return lease


def cache_lease_count(path: Path) -> int:
    """返回当前持租约的读者数；写入发布用它判断旧内容是否仍被使用。"""
    with _CACHE_LEASE_LOCK:
        return _CACHE_LEASES.get(_cache_identity(path), 0)


def publish_cache_bundle(
    staged_video: Path,
    staged_sidecar: Path,
    target_video: Path,
    target_sidecar: Path,
    *,
    owner: CacheLease,
) -> bool:
    """仅在只有发布者租约时原子替换视频与 sidecar，读者不会串代。"""
    identity = _cache_identity(target_video)
    with _CACHE_LEASE_LOCK:
        if (
            owner._released
            or owner._identity != identity
            or _CACHE_LEASES.get(identity, 0) != 1
        ):
            return False
        os.replace(staged_video, target_video)
        os.replace(staged_sidecar, target_sidecar)
        return True


def discard_cache_files(*paths: Path) -> bool:
    """仅在没有租约时删除文件；有读者/发送者时留给原子覆盖或后续淘汰。"""
    with _CACHE_LEASE_LOCK:
        if any(_CACHE_LEASES.get(_cache_identity(path), 0) for path in paths):
            return False
        for path in paths:
            path.unlink(missing_ok=True)
        return True


def atomic_write_text(path: Path, text: str) -> None:
    """同目录临时文件 + fsync + replace，读者只会看到旧全文或新全文。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as target:
            temporary = Path(target.name)
            target.write(text)
            target.flush()
            os.fsync(target.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


# 渲染引擎源码文件：内容变化即视为输出可能变化（缓存指纹的一部分）。
# chart_video 拆为包后逐文件列出（新渲染引擎文件入包时需同步补进本清单）。
_RENDER_ENGINE_FILES = (
    "chart_video/__init__.py",
    "chart_video/constants.py",
    "chart_video/render_config.py",
    "chart_video/notes.py",
    "chart_video/motion.py",
    "chart_video/canvas.py",
    "chart_video/note_renderer.py",
    "chart_video/slide_renderer.py",
    "chart_video/touch_renderer.py",
    "chart_video/press_fx.py",
    "chart_video/hud.py",
    "chart_video/composer.py",
    "chart_video/encoder.py",
    "chart_notes.py",
    "chart_audio.py",
    "chart_range.py",
    "fonts.py",
)
# 输出相关配置项（与帧内容/编码有关；workers 不影响输出故不含）。
_OUTPUT_CONFIG_KEYS = (
    "awmc_chart_preview_fps",
    "awmc_chart_preview_supersample",
    "awmc_chart_preview_hit_sounds",
    "awmc_chart_preview_sound_offset_ms",
    "awmc_chart_preview_loudness_lufs",
    "awmc_chart_preview_preroll_measures",
    "awmc_chart_preview_limit_seconds",
    "awmc_chart_preview_ffmpeg",
)
_FONT_FILES = (
    "ResourceHanRoundedCN-Bold.ttf",
    "Torus SemiBold.otf",
    "FOT-NewRodin Pro EB.otf",
    "ShangguMonoSC-Regular.otf",
)


def _hash_file(digest, path: Path) -> None:
    digest.update(path.name.encode())
    try:
        digest.update(path.read_bytes())
    except OSError:
        digest.update(b"<missing>")


@lru_cache(maxsize=16)
def _render_fingerprint(hi_speed: float) -> str:
    """渲染指纹：源码/字体/输出相关配置/流速任一变化 → 缓存键变化并重渲。

    不再用硬编码 ``_CACHE_REVISION``（容易忘记 bump）：改渲染逻辑、字体或
    fps/超采样/音效/响度/前置等配置后，指纹自动变化，旧缓存自然失效。
    """
    digest = hashlib.sha256()
    render_dir = Path(__file__).resolve().parents[2] / "core" / "render"
    for name in _RENDER_ENGINE_FILES:
        _hash_file(digest, render_dir / name)
    _hash_file(digest, Path(__file__).resolve())
    font_dir = Path(plugin_config.awmc_static_path) / "font"
    for name in _FONT_FILES:
        _hash_file(digest, font_dir / name)
    params = [hi_speed] + [getattr(plugin_config, key) for key in _OUTPUT_CONFIG_KEYS]
    digest.update(repr(params).encode())
    return digest.hexdigest()[:12]


@dataclass(frozen=True)
class PreviewResult:
    """渲染结果 + 合并转发所需的歌曲/视频信息。"""

    path: Path
    label: str
    stats: ChartStats
    range_text: str | None = None
    preroll_measures: int = 0
    buddy_stats: ChartStats | None = None  # buddy 宴谱 2P 侧统计（1P 在 stats）
    lease: CacheLease | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class _PreparedPreview:
    """prepare 阶段产物：谱面数据就绪，只差音频抓取与渲染。"""

    out: Path
    song_id: int
    hi_speed: float
    site_chart: SiteChart
    buddy_chart: SiteChart | None
    stats: ChartStats
    buddy_stats: ChartStats | None
    level_label: str
    range_text: str | None
    preroll_measures: int
    clip_start: float
    clip_end: float | None
    notes_start: float | None
    # 兜底源随谱面带回的音频（SimaiHub zip 内置 / moant track.mp3）：非
    # None 时渲染直接使用，不再向落雪取音频（灾难恢复场景落雪可能不可达）
    fallback_audio: bytes | None = None


def cache_dir() -> Path:
    d = get_cache_dir("nonebot_plugin_awmc_helper") / _CACHE_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cache_groups() -> list[tuple[float, int, list[Path]]]:
    """将视频 sidecar 与同 URL 资源文件分组，按组整体淘汰。"""
    root = cache_dir()
    groups: list[tuple[float, int, list[Path]]] = []
    seen: set[Path] = set()
    for video in sorted(root.glob("*.mp4")):
        files = [video]
        for sidecar in (
            video.with_suffix(".stats.json"),
            video.with_suffix(".json"),
        ):
            if sidecar.is_file():
                files.append(sidecar)
        seen.update(files)
        groups.append(
            (
                max(path.stat().st_mtime for path in files),
                sum(path.stat().st_size for path in files),
                files,
            )
        )
    # 视频被外部删除或上次写盘中断后，孤儿 sidecar 仍必须计入容量。
    for pattern in ("*.json", "*.stats.json", "*.tmp"):
        for path in sorted(root.glob(pattern)):
            if not path.is_file() or path in seen:
                continue
            seen.add(path)
            groups.append((path.stat().st_mtime, path.stat().st_size, [path]))
    staging_root = root / ".staging"
    if staging_root.is_dir():
        for path in sorted(staging_root.iterdir()):
            if path.is_file():
                groups.append((path.stat().st_mtime, path.stat().st_size, [path]))
    engine_root = root / "chunithm-engine"
    if engine_root.is_dir():
        by_key: dict[str, list[Path]] = {}
        for path in engine_root.iterdir():
            if not path.is_file() or "." not in path.name:
                continue
            key = path.name.split(".", 1)[0]
            by_key.setdefault(key, []).append(path)
        for files in by_key.values():
            groups.append(
                (
                    max(path.stat().st_mtime for path in files),
                    sum(path.stat().st_size for path in files),
                    files,
                )
            )
    return groups


def sweep_cache(cap_mb: int, *, protect: Path | None = None) -> None:
    """按使用时间淘汰超限缓存；当前产物和所有租约文件都不会被删除。"""
    if cap_mb <= 0:
        return
    cap = cap_mb * 1024 * 1024
    groups = _cache_groups()
    total = sum(size for _, size, _ in groups)
    protected = protect.resolve() if protect is not None else None
    with _CACHE_LEASE_LOCK:
        for used_at, size, files in sorted(groups, key=lambda item: item[0]):
            if total <= cap:
                break
            resolved = [_cache_identity(path) for path in files]
            if protected is not None and protected in resolved:
                continue
            if any(_CACHE_LEASES.get(path, 0) for path in resolved):
                continue
            if time.time() - used_at < _CACHE_MIN_AGE_SECONDS:
                # 刚发布但尚未进入发送流程的产物也有短暂保护窗口。
                continue
            for path in files:
                path.unlink(missing_ok=True)
            total -= size
            logger.debug(f"chart_preview 缓存清理：{files[0].name}")


def _sweep_cache(cap_mb: int) -> None:
    """兼容舞萌原入口。"""
    sweep_cache(cap_mb)


_BUDDY_LEFT_SUFFIX = 2  # 落雪 buddy 谱面拆分约定：&inote_2 = 1P
_BUDDY_RIGHT_SUFFIX = 102  # &inote_102 = 2P（落雪独创：1p/2p 两张谱面）


def _counts_tuple(counts: dict[str, int]) -> tuple[int, int, int, int, int]:
    """统一取 5 类物量：兼容 simai 解析的小写键与 ChartStats 的大写键。"""
    lower = {key.lower(): value for key, value in counts.items()}

    def get(name: str) -> int:
        return int(counts[name] if name in counts else lower[name.lower()])

    return (get("TAP"), get("HOLD"), get("SLIDE"), get("TOUCH"), get("BREAK"))


def _official_counts_tuple(diff) -> tuple[int, int, int, int, int]:
    return (
        int(diff.tap_num),
        int(diff.hold_num),
        int(diff.slide_num),
        int(diff.touch_num),
        int(diff.break_num),
    )


def _counts_distance(left: tuple[int, ...], right: tuple[int, ...]) -> int:
    return sum(abs(a - b) for a, b in zip(left, right, strict=True))


def _pick_utage_suffixes(simai_text: str, utage_diff) -> tuple[int, int | None]:
    """宴谱后缀定位：返回 (1P 后缀, 2P 后缀或 None)。

    普通宴谱只有一张（通常 &inote_2）；buddy 宴谱按落雪约定拆成两张：
    &inote_2 = 1P、&inote_102 = 2P。物量与规范表可能差 1–2（官方计数与
    解析口径差异），按距离最小分配左右；多个候选却对不上时抛错，绝不
    回落成 BASIC（历史 bug：宿主曲的普通谱 &inote_1 被当成宴谱渲染）。
    """
    parsed = parse_simai(simai_text).difficulties
    if not parsed:
        raise ValueError("该宴谱没有可渲染的谱面数据")
    is_buddy = bool(getattr(utage_diff, "is_buddy", False))
    buddy_notes = getattr(utage_diff, "buddy_notes", None) if is_buddy else None
    if is_buddy and buddy_notes is not None:
        left = (
            buddy_notes.left_tap_num,
            buddy_notes.left_hold_num,
            buddy_notes.left_slide_num,
            buddy_notes.left_touch_num,
            buddy_notes.left_break_num,
        )
        right = (
            buddy_notes.right_tap_num,
            buddy_notes.right_hold_num,
            buddy_notes.right_slide_num,
            buddy_notes.right_touch_num,
            buddy_notes.right_break_num,
        )
        ordered = (
            _BUDDY_LEFT_SUFFIX,
            _BUDDY_RIGHT_SUFFIX,
        )
        pair = (
            ordered if ordered[0] in parsed and ordered[1] in parsed else tuple(parsed)
        )
        if len(pair) != 2:
            raise ValueError("该 buddy 宴谱缺少 1P/2P 两张谱面数据")
        candidates = [
            (
                _counts_distance(_counts_tuple(parsed[pair[0]].counts()), left)
                + _counts_distance(_counts_tuple(parsed[pair[1]].counts()), right),
                pair[0],
                pair[1],
            ),
            (
                _counts_distance(_counts_tuple(parsed[pair[1]].counts()), left)
                + _counts_distance(_counts_tuple(parsed[pair[0]].counts()), right),
                pair[1],
                pair[0],
            ),
        ]
        _score, left_suffix, right_suffix = min(candidates)
        return left_suffix, right_suffix

    expect = _official_counts_tuple(utage_diff) if utage_diff is not None else None
    if expect is not None:
        exact = [
            suffix
            for suffix, diff in parsed.items()
            if _counts_tuple(diff.counts()) == expect
        ]
        if len(exact) == 1:
            return exact[0], None
        distances = [
            (_counts_distance(_counts_tuple(diff.counts()), expect), suffix)
            for suffix, diff in parsed.items()
        ]
        best_distance, best_suffix = min(distances)
        if best_distance <= 5:
            return best_suffix, None
    if len(parsed) == 1:
        return next(iter(parsed)), None
    raise ValueError("无法定位该宴谱的谱面（物量与规范表不一致），暂不支持渲染")


def _stats_with_counts(site_chart, counts: dict[str, int]) -> ChartStats:
    """用官方物量计数 + 解析出的 EX 计数组装统计（buddy 1P/2P 各一份）。"""
    parsed = compute_chart_stats(site_chart)
    return ChartStats(
        chart_ms=parsed.chart_ms,
        measures=parsed.measures,
        counts=counts,
        ex_counts=parsed.ex_counts,
    )


def _range_suffix(range_token: str | None) -> str:
    """片段缓存键后缀：用请求的原始范围（对齐前的输入）保证稳定。"""
    if not range_token:
        return ""
    if parse_range_token(range_token) is None:
        return ""
    safe = range_token.replace(":", "m").replace(".", "p")
    pre = max(0, plugin_config.awmc_chart_preview_preroll_measures)
    return f"_t{safe}_p{pre}"


def _speed_suffix(hi_speed: float) -> str:
    return f"_v{hi_speed:g}"


def _stats_sidecar(video: Path) -> Path:
    return video.with_suffix(".stats.json")


def _write_stats(result: PreviewResult) -> None:
    payload = {
        "label": result.label,
        "range_text": result.range_text,
        "preroll_measures": result.preroll_measures,
        "chart_ms": result.stats.chart_ms,
        "measures": result.stats.measures,
        "counts": result.stats.counts,
        "ex_counts": result.stats.ex_counts,
        "buddy_stats": (
            {
                "chart_ms": result.buddy_stats.chart_ms,
                "measures": result.buddy_stats.measures,
                "counts": result.buddy_stats.counts,
                "ex_counts": result.buddy_stats.ex_counts,
            }
            if result.buddy_stats is not None
            else None
        ),
    }
    atomic_write_text(
        _stats_sidecar(result.path),
        json.dumps(payload, ensure_ascii=False),
    )


def _read_stats(
    video: Path,
    *,
    lease: CacheLease | None = None,
) -> PreviewResult | None:
    sidecar = _stats_sidecar(video)
    if not sidecar.exists():
        return None

    def parse_stats(raw: dict) -> ChartStats:
        return ChartStats(
            chart_ms=float(raw["chart_ms"]),
            measures=int(raw["measures"]),
            counts={k: int(v) for k, v in raw["counts"].items()},
            ex_counts={k: int(v) for k, v in raw["ex_counts"].items()},
        )

    try:
        payload = json.loads(sidecar.read_text(encoding="utf-8"))
        stats = parse_stats(payload)
        buddy_raw = payload.get("buddy_stats")
        buddy_stats = parse_stats(buddy_raw) if buddy_raw else None
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    return PreviewResult(
        path=video,
        label=str(payload.get("label", "")),
        stats=stats,
        range_text=payload.get("range_text"),
        preroll_measures=int(payload.get("preroll_measures", 0)),
        buddy_stats=buddy_stats,
        lease=lease,
    )


def _cache_file(
    song_id: int, type_key: str, index: int, fp: str, cache_suffix: str
) -> Path:
    """缓存文件名单源（cached_path 与 build_preview 共用，漂移即「渲染中」
    提示与实际缓存键失配）。"""
    return cache_dir() / f"{song_id}_{type_key}_{index}_r{fp}{cache_suffix}.mp4"


def _type_key_of(prefer: SongType | None) -> str:
    return "ut" if prefer is None else ("dx" if prefer is SongType.DX else "sd")


def cached_path(
    entry: ChartEntry,
    index: int,
    range_token: str | None = None,
    hi_speed: float = 7.0,
) -> Path | None:
    """缓存命中查询（供 matcher 决定是否发「渲染中」提示）。"""
    _display_id, song, prefer = entry
    cache_suffix = _range_suffix(range_token) + _speed_suffix(hi_speed)
    fp = _render_fingerprint(hi_speed)
    out = _cache_file(song.id, _type_key_of(prefer), index, fp, cache_suffix)
    return out if out.exists() else None


async def _load_chart_text(root_id: int, *, dx: bool) -> FallbackChartBundle:
    """落雪优先取谱面文本；仅 404（ChartNotAvailableError）时按开关逐级回退
    moant → SimaiHub 兜底源。

    回退关闭或兜底也无谱面时原样抛落雪的 ChartNotAvailableError（保留
    「素材站没有该谱面数据」语义）；网络错误/5xx 不回退，直接透传——
    兜底只补「落雪没有」而非「落雪暂时坏了」。SimaiHub 为最后一级灾难
    恢复源（落雪系之外独立基建，详见 core/ext/simaihub.py 模块文档）；
    兜底命中时音频随 bundle 带回（灾难场景落雪音频可能同样不可达）。
    """
    try:
        return FallbackChartBundle(*(await fetch_chart_text(root_id, dx=dx)))
    except ChartNotAvailableError as exc:
        if plugin_config.awmc_chart_preview_moant_fallback:
            hit = await moant_fetch_chart_text(root_id, dx=dx)
            if hit is not None:
                logger.info(
                    f"谱面预览兜底：moant 命中官方 id {hit.official_id}"
                    f"（root {root_id}）"
                )
                return hit
        if plugin_config.awmc_chart_preview_simaihub_fallback:
            hit = await simaihub_fetch_chart_text(root_id, dx=dx)
            if hit is not None:
                logger.info(
                    f"谱面预览兜底：SimaiHub 命中官方 id {hit.official_id}"
                    f"（root {root_id}）"
                )
                return hit
        raise exc


async def _load_chart_text_by_id(official_id: int) -> FallbackChartBundle:
    """宴谱 diff_id 直取的兜底版本（语义同 :func:`_load_chart_text`）。"""
    try:
        return FallbackChartBundle(
            text=await fetch_chart_text_by_id(official_id), official_id=official_id
        )
    except ChartNotAvailableError as exc:
        if plugin_config.awmc_chart_preview_moant_fallback:
            hit = await moant_fetch_chart_text_by_id(official_id)
            if hit is not None:
                logger.info(
                    f"谱面预览兜底：moant 命中官方 id {official_id}（宴谱直取）"
                )
                return hit
        if plugin_config.awmc_chart_preview_simaihub_fallback:
            hit = await simaihub_fetch_chart_text_by_id(official_id)
            if hit is not None:
                logger.info(
                    f"谱面预览兜底：SimaiHub 命中官方 id {official_id}（宴谱直取）"
                )
                return hit
        raise exc


async def prepare_preview(
    entry: ChartEntry,
    index: int,
    range_token: str | None = None,
    hi_speed: float = 7.0,
) -> "PreviewResult | _PreparedPreview":
    """渲染前置阶段：难度校验 + 谱面文本抓取解析（含兜底源下载）。

    **所有可能「找不到」的检查都收在本阶段**（素材站有没有该谱面、谱面
    数据缺不缺该难度、buddy 双谱定位）；难度存在性已由 matcher 在提示前
    本地预检（2026-12-06 用户口径：提示先于网络抓取——兜底下载可达数十秒
    不让用户白等，「找不到」类失败在提示之后回错）。

    返回 ``PreviewResult`` = 缓存完整命中（可直接发送，无需渲染）；
    返回 ``_PreparedPreview`` = 谱面数据就绪，交 :func:`render_prepared`
    出产物。失败抛 ValueError/ExtError（message 面向用户）。``index`` 为
    LevelIndex 序号；宴谱条目（prefer=None）忽略该参数，谱面由条目
    diff_id 定位。
    """
    display_id, song, prefer = entry
    is_utage = prefer is None
    dx = prefer is SongType.DX

    utage_diff = utage_diff_of(song, display_id) if is_utage else None
    diff = None
    if is_utage:
        level_label = utage_diff.kanji if utage_diff else "宴"
    else:
        diff = song.get_difficulty(prefer, LevelIndex(index))
        if diff is None:
            raise ValueError(f"该曲目没有 {_INDEX_NAMES[index]} 难度")
        level_label = diff.level

    type_key = "ut" if is_utage else ("dx" if dx else "sd")
    cache_suffix = _range_suffix(range_token) + _speed_suffix(hi_speed)
    fp = _render_fingerprint(hi_speed)
    out = _cache_file(song.id, type_key, index, fp, cache_suffix)
    if out.exists():
        lease = acquire_cache_lease(out)
        cached = _read_stats(out, lease=lease)
        if cached is not None:
            return cached
        lease.release()

    buddy_chart = None
    buddy_stats: ChartStats | None = None
    fallback_audio: bytes | None = None
    if is_utage:
        # 宴谱文件以 diff_id 命名（宿主曲 id 对应的是普通谱，不能拿来渲染）
        bundle = await _load_chart_text_by_id(display_id)
        simai_text = bundle.text
        fallback_audio = bundle.audio
        simai_suffix, buddy_suffix = _pick_utage_suffixes(simai_text, utage_diff)
        site_chart = parse_site_chart(simai_text, difficulty=simai_suffix).get(
            simai_suffix
        )
        if site_chart is None:
            raise ValueError("素材站的谱面数据缺少该难度")
        if buddy_suffix is not None:
            buddy_chart = parse_site_chart(simai_text, difficulty=buddy_suffix).get(
                buddy_suffix
            )
            if buddy_chart is None:
                raise ValueError("素材站缺少该 buddy 宴谱的 2P 谱面数据")
    else:
        bundle = await _load_chart_text(song.id, dx=dx)
        simai_text = bundle.text
        fallback_audio = bundle.audio
        simai_suffix = _SUFFIX_BY_INDEX[index]
        site_chart = parse_site_chart(simai_text, difficulty=simai_suffix).get(
            simai_suffix
        )
        if site_chart is None:
            raise ValueError("素材站的谱面数据缺少该难度")

    buddy_notes = getattr(utage_diff, "buddy_notes", None) if is_utage else None
    if buddy_chart is not None and buddy_notes is not None:
        # buddy：1P/2P 分别用官方左右物量（解析口径与官方可能差 1–2）
        stats = _stats_with_counts(
            site_chart,
            {
                "TAP": buddy_notes.left_tap_num,
                "HOLD": buddy_notes.left_hold_num,
                "SLIDE": buddy_notes.left_slide_num,
                "TOUCH": buddy_notes.left_touch_num,
                "BREAK": buddy_notes.left_break_num,
            },
        )
        buddy_stats = _stats_with_counts(
            buddy_chart,
            {
                "TAP": buddy_notes.right_tap_num,
                "HOLD": buddy_notes.right_hold_num,
                "SLIDE": buddy_notes.right_slide_num,
                "TOUCH": buddy_notes.right_touch_num,
                "BREAK": buddy_notes.right_break_num,
            },
        )
    else:
        stats = compute_chart_stats(site_chart, utage_diff or diff)

    clip_start = 0.0
    clip_end = None
    notes_start = None
    range_text: str | None = None
    preroll_measures = 0
    if range_token:
        parsed = parse_range_token(range_token)
        if parsed is None:
            raise ValueError("片段范围格式应形如 0:35-1:20 或 35-80（单位秒）")
        preroll = max(0, plugin_config.awmc_chart_preview_preroll_measures)
        clip = snap_range(site_chart, parsed[0], parsed[1])
        clip_start, notes_start, clip_end = add_preroll(site_chart, clip, preroll)
        preroll_measures = preroll
        start_label = "0:00" if parsed[0] is None else format_time(clip.start_ms)
        end_label = "结尾" if parsed[1] is None else format_time(clip.end_ms)
        range_text = f"{start_label}-{end_label}"
        level_label = f"{level_label} · {range_text}"

    return _PreparedPreview(
        out=out,
        song_id=song.id,
        hi_speed=hi_speed,
        site_chart=site_chart,
        buddy_chart=buddy_chart,
        stats=stats,
        buddy_stats=buddy_stats,
        level_label=level_label,
        range_text=range_text,
        preroll_measures=preroll_measures,
        clip_start=clip_start,
        clip_end=clip_end,
        notes_start=notes_start,
        fallback_audio=fallback_audio,
    )


async def render_prepared(prepared: _PreparedPreview) -> PreviewResult:
    """渲染执行阶段：抓音频（缺失出无声视频）→ 线程池渲染 → 写统计侧车。

    入参来自 :func:`prepare_preview`（谱面数据已就绪，本阶段不再有
    「找不到」类失败）。
    """
    out = prepared.out
    if out.exists():
        # 旧缓存（或无侧车）补建统计侧车后直接返回，不重复渲染
        lease = acquire_cache_lease(out)
        result = PreviewResult(
            path=out,
            label=prepared.level_label,
            stats=prepared.stats,
            range_text=prepared.range_text,
            preroll_measures=prepared.preroll_measures,
            buddy_stats=prepared.buddy_stats,
            lease=lease,
        )
        try:
            _write_stats(result)
            return result
        except BaseException:
            lease.release()
            raise

    if prepared.fallback_audio is not None:
        # 兜底源随谱面带回的音频优先（灾难恢复场景落雪可能不可达）
        audio = prepared.fallback_audio
    else:
        try:
            audio = await fetch_music(prepared.song_id)
        except ChartNotAvailableError:
            audio = None  # 个别无音频场景：出无声视频
    hit_sounds = None
    if plugin_config.awmc_chart_preview_hit_sounds:
        hit_sounds = await fetch_hit_sounds()

    limit = plugin_config.awmc_chart_preview_limit_seconds or None
    lease = acquire_cache_lease(out)
    try:
        await asyncio.to_thread(
            render_chart_video,
            prepared.site_chart,
            audio=audio,
            out_path=out,
            limit_seconds=limit,
            workers=plugin_config.awmc_chart_preview_workers,
            supersample=plugin_config.awmc_chart_preview_supersample,
            fps=plugin_config.awmc_chart_preview_fps,
            sound_effects=hit_sounds,
            sound_offset_ms=plugin_config.awmc_chart_preview_sound_offset_ms,
            loudness_lufs=plugin_config.awmc_chart_preview_loudness_lufs,
            start_ms=prepared.clip_start,
            end_ms=prepared.clip_end,
            notes_start_ms=prepared.notes_start,
            hi_speed=prepared.hi_speed,
            ffmpeg=plugin_config.awmc_chart_preview_ffmpeg,
            buddy_chart=prepared.buddy_chart,
        )
    except BaseException:
        lease.release()
        raise
    result = PreviewResult(
        path=out,
        label=prepared.level_label,
        stats=prepared.stats,
        range_text=prepared.range_text,
        preroll_measures=prepared.preroll_measures,
        buddy_stats=prepared.buddy_stats,
        lease=lease,
    )
    try:
        _write_stats(result)
        sweep_cache(plugin_config.awmc_chart_preview_cache_mb, protect=out)
        return result
    except BaseException:
        lease.release()
        raise


async def build_preview(
    entry: ChartEntry,
    index: int,
    range_token: str | None = None,
    hi_speed: float = 7.0,
) -> PreviewResult:
    """谱面类型条目 + 难度序 → 渲染好的 mp4 路径与难度标签。

    :func:`prepare_preview`（全部「找不到」类检查与抓取解析）+ 命中缓存
    直返 + :func:`render_prepared`（音频/渲染/缓存）的直连组合；需要在
    两阶段之间插「渲染中」提示的调用方（matcher）应分别使用两函数。
    失败抛 ValueError/ExtError（message 面向用户）。
    """
    prepared = await prepare_preview(entry, index, range_token, hi_speed)
    if isinstance(prepared, PreviewResult):
        return prepared
    return await render_prepared(prepared)
