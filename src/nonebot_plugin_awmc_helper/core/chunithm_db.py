"""中二节奏数据层管线（NoneBot 侧胶水，架构定案 D1/D12/D14）。

- **拉取**：落雪 CHUNITHM 曲库/别名（CN 主源，公开端点免鉴权）+ otoge-db
  三文件（JP 基线，GitHub raw 走代理）；
- **融合**：纯库层 ``core.games.chunithm.fusion``（区服双轨，CN 数字码 /
  JP 代名独立存，不做 carry-forward 推导）；
- **写库**：双源在场 → 整表替换；otoge 缺档 → 键级合并 CN 行（JP 字段与
  JP-only 行保留旧值）；落雪缺档 → 整轮放弃（库内现状即快照降级，指纹
  不变）；
- **指纹**：写库后从库重读构造内容指纹（进程变量 + kv 持久，对标
  ``songdb.CURRENT_FINGERPRINT``），供运行时视图失效判定；
- **调度**：每日 4:35 独立任务（错开舞萌 4:05 全量管线；中二源挂不阻塞
  舞萌管线——独立 scheduler job + 全链 try，D14 独立容错）；
- **旧库自愈**：规范表非空但所有谱面 ``chart_link`` 为空时，视为升级前库
  尚未回填图片链接，启动后后台执行一次 `refresh`；
- **收藏品列表**（trophy/character/plate/icon）：客户端能力就绪
  （:meth:`ChunithmLxnsClient.trophy_list` 等），运行时入库与消费归 C5
  称号族，C0 不落库。

挂接联动：刷新成功后 :func:`core.work.schedule_rebuild` 异步轻量重算
``music_work``（D14）；舞萌侧对称挂接在 ``core.songs.full_refresh`` 末尾。
"""

import json
import asyncio

from nonebot import logger, get_driver
from pydantic import ValidationError
from sqlmodel import col, select
from nonebot_plugin_apscheduler import scheduler

from . import store
from .http import create_smart_client
from ..config import plugin_config
from .games.chunithm import fusion
from .games.chunithm.lxns import LxnsError, ChunithmLxnsClient
from .games.chunithm.enums import ChuDifficulty
from .games.chunithm.otoge import parse_music_ex
from .games.chunithm.models import ChuSong, ChuNotes

CURRENT_CHU_FINGERPRINT: str | None = None
"""中二规范表内容指纹（进程内缓存，写库末尾刷新；运行时视图失效键）。"""

FP_KV_KEY = "chu_songdb_fp"
"""指纹的 kv 持久键（冷启动恢复用）。"""

_client: ChunithmLxnsClient | None = None


def chu_client() -> ChunithmLxnsClient:
    """落雪中二客户端单例（注入智能代理 client 与开发者 token：maimai.lxns.net
    属国内直连域，SmartProxyTransport 未命中国外名单自动直连；开发者 token
    用于好友码代查他人等开发者 API 端点，公开端点免鉴权不受影响）。"""
    global _client
    if _client is None:
        from .ext import EXT_CLIENT_TIMEOUT

        _client = ChunithmLxnsClient(
            create_smart_client(timeout=EXT_CLIENT_TIMEOUT),
            developer_token=plugin_config.awmc_lxns_developer_token,
        )
    return _client


# ---------------------------------------------------------------------------
# 库读 ↔ 表行转换（fusion 表行中间结构 ⇄ SQLModel 行）
# ---------------------------------------------------------------------------


def _rows_to_catalog(
    song_rows: list[store.ChuSongRow], chart_rows: list[store.ChuChartRow]
) -> dict[int, fusion.ChuSongData]:
    """规范表行 → 融合态（指纹计算/视图物化的库读路径）。"""
    charts_by_song: dict[int, list[fusion.ChuChartData]] = {}
    for row in chart_rows:
        notes = None
        if row.notes:
            try:
                notes = ChuNotes.model_validate(json.loads(row.notes))
            except (ValueError, ValidationError):
                notes = None  # 坏数据按未收录处理，不炸整表
        charts_by_song.setdefault(row.song_id, []).append(
            fusion.ChuChartData(
                song_id=row.song_id,
                difficulty=ChuDifficulty(row.difficulty),
                we_id=row.we_id,
                we_kanji=row.we_kanji,
                level=row.level,
                level_value=row.level_value,
                note_designer=row.note_designer,
                version_cn=row.version_cn,
                release_date_cn=row.release_date_cn,
                notes=notes,
                chart_link=row.chart_link,
                star=row.star,
                origin_id=row.origin_id,
            )
        )
    catalog: dict[int, fusion.ChuSongData] = {}
    for row in song_rows:
        catalog[row.id] = fusion.ChuSongData(
            id=row.id,
            title=row.title,
            artist=row.artist,
            bpm=row.bpm,
            genre_cn=row.genre_cn,
            genre_jp=row.genre_jp,
            image=row.image,
            version_cn=row.version_cn,
            version_jp=row.version_jp,
            date_cn=row.date_cn,
            date_jp=row.date_jp,
            is_new=row.is_new,
            intl=row.intl,
            locked=row.locked,
            rights=row.rights,
            map=row.map,
            charts=charts_by_song.get(row.id, []),
        )
    return catalog


def _catalog_to_rows(
    catalog: dict[int, fusion.ChuSongData],
) -> tuple[list[store.ChuSongRow], list[store.ChuChartRow]]:
    """融合态 → 规范表行（整表替换路径）。"""
    songs: list[store.ChuSongRow] = []
    charts: list[store.ChuChartRow] = []
    for row in catalog.values():
        songs.append(
            store.ChuSongRow(
                id=row.id,
                title=row.title,
                artist=row.artist,
                bpm=row.bpm,
                genre_cn=row.genre_cn,
                genre_jp=row.genre_jp,
                image=row.image,
                version_cn=row.version_cn,
                version_jp=row.version_jp,
                date_cn=row.date_cn,
                date_jp=row.date_jp,
                is_new=row.is_new,
                intl=row.intl,
                locked=row.locked,
                rights=row.rights,
                map=row.map,
            )
        )
        for c in row.charts:
            charts.append(
                store.ChuChartRow(
                    song_id=c.song_id,
                    difficulty=c.difficulty.value,
                    we_id=c.we_id,
                    we_kanji=c.we_kanji,
                    level=c.level,
                    level_value=c.level_value,
                    note_designer=c.note_designer,
                    version_cn=c.version_cn,
                    release_date_cn=c.release_date_cn,
                    notes=c.notes.model_dump_json() if c.notes else None,
                    chart_link=c.chart_link,
                    star=c.star,
                    origin_id=c.origin_id,
                )
            )
    return songs, charts


# ---------------------------------------------------------------------------
# 写库（双源整表替换 / otoge 缺档 CN 合并）
# ---------------------------------------------------------------------------


async def _merge_chu_cn(
    songs: list[store.ChuSongRow], charts: list[store.ChuChartRow]
) -> None:
    """otoge 缺档时的 CN 行键级合并：CN 列覆盖、JP 列与 JP-only 行保留旧值。

    曲行按 id merge（覆盖 CN 列；genre_jp/image/version_jp/date_jp/is_new/
    intl 六个 JP 列不动）；谱行按 (song_id, difficulty, we_id) merge——
    本轮产出的键整行替换，旧表仅存于上一轮 otoge 的先发谱行保留不动。
    """
    chart_keys = {(c.song_id, c.difficulty, c.we_id) for c in charts}
    new_song_ids = {s.id for s in songs}
    async with store.session() as db:
        existing = {
            row.id: row for row in (await db.exec(select(store.ChuSongRow))).all()
        }
        for row in songs:
            old = existing.get(row.id)
            if old is None:
                db.add(row)
                continue
            old.title = row.title
            old.artist = row.artist
            old.bpm = row.bpm
            old.genre_cn = row.genre_cn
            old.version_cn = row.version_cn
            old.date_cn = row.date_cn
            old.locked = row.locked
            old.rights = row.rights
            old.map = row.map
            db.add(old)
        stale_charts = list(
            (
                await db.exec(
                    select(store.ChuChartRow).where(
                        col(store.ChuChartRow.song_id).in_(new_song_ids)
                    )
                )
            ).all()
        )
        old_links = {
            (row.song_id, row.difficulty, row.we_id): row.chart_link
            for row in stale_charts
        }
        for row in stale_charts:
            if (row.song_id, row.difficulty, row.we_id) not in chart_keys:
                continue  # otoge 先发谱行（本轮缺档未重算）保留
            await db.delete(row)
        for row in charts:
            if row.chart_link is None:
                row.chart_link = old_links.get((row.song_id, row.difficulty, row.we_id))
            db.add(row)
        await db.commit()


# ---------------------------------------------------------------------------
# 刷新管线
# ---------------------------------------------------------------------------

OTOGE_CHUNITHM_BASE = (
    "https://raw.githubusercontent.com/zvuc/otoge-db/main/chunithm/data"
)


CHUNICONST_MANIFEST_URL = "https://raw.githubusercontent.com/unknnownnn003/chuni-const/main/site/data/manifest.json"
CHUNICONST_RAW_BASE = (
    "https://raw.githubusercontent.com/unknnownnn003/chuni-const/main/site/data"
)


async def fetch_chuniconst() -> "dict[int, dict[int, float]] | None":
    """chuni-const HDD 观察值拉取（manifest 解析当前 catalog 文件名）；
    失败返回 None（本轮跳过回填，JP 无定数谱面由渲染层标级下限兜底）。"""
    from .ext import fetch_github_raw, fetch_github_bytes
    from .games.chunithm import chuniconst

    _fetch = fetch_github_raw(CHUNICONST_RAW_BASE, source="chuni-const")
    _fetch_bytes = fetch_github_bytes(CHUNICONST_RAW_BASE, source="chuni-const")
    try:
        manifest = await _fetch("manifest.json")
        index = (manifest or {}).get("index")
        if not index:
            raise ValueError(f"manifest 缺 index 键：{manifest}")
        gz = await _fetch_bytes(index)
        return chuniconst.parse_catalog(gz)
    except Exception as e:
        logger.warning(f"chunithm 管线：chuni-const 拉取失败（本轮跳过回填）：{e}")
        return None


async def fetch_otoge() -> "tuple[list[dict], list[dict], list[dict]] | None":
    """otoge-db 中二三文件拉取（现役/国际服在位/删除记录）；失败返回 None
    （JP 侧本轮缺档，融合层按「只重建 CN 行」处理）。"""
    from .ext import fetch_github_raw

    _fetch = fetch_github_raw(OTOGE_CHUNITHM_BASE, source="otoge-db-chuni")
    try:
        live, intl, deleted = await asyncio.gather(
            _fetch("music-ex.json"),
            _fetch("music-ex-intl.json"),
            _fetch("music-ex-deleted.json"),
        )
    except Exception as e:
        logger.warning(f"chunithm 管线：otoge-db JP 基线拉取失败（JP 侧缺档）：{e}")
        return None
    return live, intl, deleted


async def _fetch_lxns_songs_for_test() -> "list":
    """测试助手：经 chu_client 拉落雪曲库对象列表（对账单测喂入用，
    与 refresh 的拉取同端点同解析）。"""
    return await chu_client().song_list()


async def _crosscheck_divingfish(songs: "list") -> int:
    """CN 定数交叉对账（水鱼 vs 落雪，轻量常驻：防单源错值无感知）。

    交集按普通曲难度位对齐（水鱼 WE 索引错位/`[止]` 前缀条目与历史条目
    天然不进落雪交集）；水鱼 0.0/空 = 未测定哨兵跳过。**只记日志不覆盖**
    ——落雪为 CN 主源（D12），差异交人工核对。返回差异数（进 refresh
    统计与日志）。
    """
    from .ext import ExtError
    from .ext import divingfish as df_ext

    try:
        df_rows = await df_ext.fetch_chunithm_music_data()
    except (ExtError, Exception) as e:  # 对账失败不影响主管线
        logger.warning(f"chunithm 管线：水鱼定数对账拉取失败（跳过本轮）：{e}")
        return -1
    df_by = {row["id"]: row for row in df_rows}
    diffs = 0
    for song in songs:
        dfe = df_by.get(song.id)
        if dfe is None or song.title.startswith("["):
            continue
        ds = dfe.get("ds") or []
        for chart in song.difficulties:
            if chart.is_we or chart.difficulty.value >= len(ds):
                continue
            dfv = ds[chart.difficulty.value]
            lv = chart.level_value
            if not dfv or lv is None:
                continue  # 水鱼未测定哨兵 / 谱面无定数
            if abs(lv - float(dfv)) > 0.001:
                diffs += 1
                logger.warning(
                    f"chunithm 定数对账差异（落雪 {lv} vs 水鱼 {dfv}）："
                    f"id={song.id} {song.title} diff={chart.difficulty.name}"
                )
    if diffs:
        logger.warning(
            f"chunithm 定数对账：本轮共 {diffs} 处差异（落雪 vs 水鱼），请人工核对"
        )
    else:
        logger.info("chunithm 定数对账：落雪与水鱼交集内零差异")
    return diffs


async def _detect_removals(
    catalog: "dict[int, fusion.ChuSongData]", *, jp_available: bool
) -> dict:
    """本轮删除/复活检测（对比旧库可见集，仅日志+统计；写库前调用）。

    可见集 = version_cn 非空（CN 视图）/ version_jp 非空（JP 视图）。
    信号已由融合层承载：CN 消失 = 落雪条目移出或 disabled 打标；JP 消失 =
    otoge 现役缺席。``jp_available=False``（otoge 缺档轮）JP 侧不判定
    （catalog 未含 JP 重建，全部 JP 行会被误报消失）。
    """
    old_rows, _charts = await store.load_chu_catalog()
    old_catalog = _rows_to_catalog(old_rows, _charts)
    old_cn = {i for i, r in old_catalog.items() if r.is_cn}
    old_jp = {i for i, r in old_catalog.items() if r.is_jp}
    new_cn = {i for i, r in catalog.items() if r.is_cn}
    new_jp = {i for i, r in catalog.items() if r.is_jp} if jp_available else old_jp
    report = {
        "cn_removed": len(old_cn - new_cn),
        "cn_added": len(new_cn - old_cn),
        "jp_removed": len(old_jp - new_jp) if jp_available else 0,
        "jp_added": len(new_jp - old_jp) if jp_available else 0,
    }
    for label, gone in (
        ("CN", sorted(old_cn - new_cn)),
        ("JP", sorted(old_jp - new_jp)) if jp_available else ("JP", []),
    ):
        if gone:

            def _title(i: int) -> str:
                r = catalog.get(i) or old_catalog.get(i)
                return r.title if r else "?"

            names = "、".join(f"{i}「{_title(i)}」" for i in gone[:10])
            logger.warning(f"chunithm 检测到{label}侧下架 {len(gone)} 首：{names}")
    return report


async def refresh(*, include_jp: bool = True) -> dict:
    """中二规范表刷新（CN 主源 + 可选 JP 基线），返回统计（已记日志）。

    容错口径（D14）：落雪失败返回 ``{"status": "cn_unavailable"}``（库不动，
    库内现状即快照降级）；otoge 失败仅合并 CN 行（JP 保留旧值）。
    """
    client = chu_client()
    started = asyncio.get_event_loop().time()
    try:
        songs = await client.song_list()
        aliases = await client.alias_list()
    except LxnsError as e:
        logger.warning(f"chunithm 管线：落雪 CN 主源拉取失败（本轮放弃）：{e}")
        return {"status": "cn_unavailable"}
    df_diffs = await _crosscheck_divingfish(songs)
    otoge_payload = await fetch_otoge() if include_jp else None
    otoge_data = parse_music_ex(*otoge_payload) if otoge_payload is not None else None
    chuniconst = await fetch_chuniconst() if include_jp else None
    catalog = fusion.fuse(songs, otoge_data, chuniconst)
    if not catalog:
        logger.warning("chunithm 管线：融合产物为空（异常 payload），本轮放弃")
        return {"status": "empty"}
    song_rows, chart_rows = _catalog_to_rows(catalog)
    # 删除/复活检测（Q71，用户拍板 2026-12-03）：写库前对比旧库可见集。
    # 信号口径（实测）：CN = 落雪条目整条移出（closed-world「在列→消失」）
    # + disabled 打标（融合层已把 disabled 曲 CN 列排除）；JP = otoge 现役
    # 缺席（拉取成功轮才判定，缺档轮 otoge_data None 时跳过 JP 对比）。
    # 「行保留 vs 行删除」取整表替换的行删除语义——用户面等价（复活自动
    # 重建行+别名快照独立不孤儿），管线更简。只记日志+统计，不做墓碑。
    report = await _detect_removals(catalog, jp_available=otoge_data is not None)
    if otoge_data is not None:
        await store.replace_chu_catalog(song_rows, chart_rows)
    else:
        await _merge_chu_cn(song_rows, chart_rows)
    await store.save_chu_aliases("lxns", aliases)
    await _sync_fingerprint()
    result = {
        "status": "ok",
        "songs": len(catalog),
        "cn_songs": sum(1 for r in catalog.values() if r.is_cn),
        "charts": sum(len(r.charts) for r in catalog.values()),
        "we_charts": sum(
            1
            for r in catalog.values()
            for c in r.charts
            if c.difficulty == ChuDifficulty.WORLDS_END
        ),
        "aliases": sum(len(v) for v in aliases.values()),
        "jp_available": otoge_data is not None,
        "chuniconst": bool(chuniconst),
        "df_diffs": df_diffs,
        "removals": report,
        "fingerprint": CURRENT_CHU_FINGERPRINT,
        "elapsed": round(asyncio.get_event_loop().time() - started, 1),
    }
    removal_note = ""
    if any(report.values()):
        # 下架与新增/复活分列（任一非零即打印——新曲上架也是用户关心的
        # 观测事件，中二侧无舞萌式轮询通知，靠刷新日志留痕）
        parts = []
        if report["cn_removed"] or report["jp_removed"]:
            parts.append(f"下架 CN {report['cn_removed']} / JP {report['jp_removed']}")
        if report["cn_added"] or report["jp_added"]:
            parts.append(f"新增/复活 CN {report['cn_added']} / JP {report['jp_added']}")
        removal_note = "，" + "、".join(parts)
    logger.info(
        f"chunithm 管线刷新完成：CN {result['cn_songs']} 曲 / "
        f"{result['charts']} 谱面（WE {result['we_charts']} 归原曲）/ "
        f"别名 {result['aliases']} 条，JP 侧"
        f"{'在场' if otoge_data is not None else '缺档（保留旧值）'}"
        f"{removal_note}，耗时 {result['elapsed']}s"
    )
    from . import work

    work.schedule_rebuild()
    return result


async def _sync_fingerprint() -> str:
    """库读构造内容指纹，进程变量 + kv 持久（库内真实状态为唯一口径）。"""
    global CURRENT_CHU_FINGERPRINT
    song_rows, chart_rows = await store.load_chu_catalog()
    catalog = _rows_to_catalog(song_rows, chart_rows)
    fingerprint = fusion.fingerprint(catalog) if catalog else ""
    CURRENT_CHU_FINGERPRINT = fingerprint or None
    await store.kv_set(FP_KV_KEY, fingerprint)
    return fingerprint


async def restore_fingerprint() -> None:
    """冷启动恢复：进程变量从 kv 回填（库未变时指纹不变，视图不重建）。"""
    global CURRENT_CHU_FINGERPRINT
    if CURRENT_CHU_FINGERPRINT is not None:
        return
    stored = await store.kv_get(FP_KV_KEY)
    CURRENT_CHU_FINGERPRINT = stored or None


async def is_empty() -> bool:
    """规范表为空（首启/新库）。"""
    song_rows, _ = await store.load_chu_catalog()
    return not song_rows


async def _needs_chart_link_backfill() -> bool:
    """旧库升级自愈判据：有谱面，但整份 ``chart_link`` 列仍为空。"""
    song_rows, chart_rows = await store.load_chu_catalog()
    return bool(song_rows and chart_rows) and all(
        row.chart_link is None for row in chart_rows
    )


async def chu_songs() -> list[ChuSong]:
    """CN 运行时视图（C1 查歌族消费）：库读物化落雪口径 ``ChuSong`` 列表。"""
    song_rows, chart_rows = await store.load_chu_catalog()
    catalog = _rows_to_catalog(song_rows, chart_rows)
    return fusion.to_cn_view(catalog)


# ---------------------------------------------------------------------------
# 调度（独立容错：中二任务任何异常不外泄，不阻塞舞萌管线）
# ---------------------------------------------------------------------------


async def _daily_chunithm() -> None:
    try:
        await refresh()
    except Exception:
        logger.exception("chunithm 每日刷新失败（不影响舞萌管线）")


_load_task: asyncio.Task | None = None


@get_driver().on_startup
async def _startup() -> None:
    """冷启动：规范表为空（首启/新库）后台全量重建；指纹自 kv 恢复。

    ``init_db`` 幂等前置：本钩子的注册顺序取决于 import 链（FIFO），不赌
    舞萌 ``core.songs._startup`` 先行建表——缺表时 ``is_empty`` 会报
    no such table 直接炸启动；同款调用幂等无害。
    """
    await store.init_db()
    await restore_fingerprint()
    if not plugin_config.awmc_startup_tasks:
        logger.debug("awmc_startup_tasks=false，跳过 chunithm 冷启动（测试环境）")
        return
    global _load_task
    if await is_empty():
        logger.info("chunithm 规范表为空，执行冷启动全量刷新（后台）……")
        _load_task = asyncio.get_running_loop().create_task(_cold_start())
    elif await _needs_chart_link_backfill():
        logger.info("chunithm 规范表缺少 chart_link，执行旧库回填刷新（后台）……")
        _load_task = asyncio.get_running_loop().create_task(_cold_start())


async def _cold_start() -> None:
    try:
        await refresh()
    except Exception:
        logger.exception("chunithm 冷启动刷新失败（下次定时任务重试）")


scheduler.add_job(_daily_chunithm, "cron", hour=4, minute=35)
