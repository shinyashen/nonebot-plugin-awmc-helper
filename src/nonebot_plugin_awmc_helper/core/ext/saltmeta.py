"""SaltMeta 日服曲库补充：数字 id 与当前字段的 fill 兜底。

- 只读 ``meta.next.compacted.json``（约 2 MB，按日/国际/国/美分地区）；
- 只取 ``regions.jp`` 存在的谱面，不把 SaltMeta 当在列/删除信号；
- 普通曲 id 是根 id；宴谱实际保存 6 位 ``diff_id``，解析时拆回
  ``root_id + level_id`` 后再索引；
- 只回填当前缺失的曲/谱面组：版本与日期取 ``otoge-db``/pending 载荷，
  不采信 SaltMeta 的版本级 ``releaseDate``；
- 按 ``(标题, 类型)`` 数字 id 冲突、同名多义或重复 id 一律跳过；
- 不导入别名（落雪+柚子已由现有别名链直接覆盖）、拟合难度或中国区字段。
"""

from __future__ import annotations

import re
import json
from typing import Any
from collections import defaultdict
from dataclasses import dataclass

from nonebot import logger
from sqlmodel import select

from . import ExtError, fetch_json
from .. import store, songdb
from ...config import plugin_config
from ...constants import DX_ID_OFFSET, UTAGE_ID_BASE

_CDN_URL = "https://meta.salt.realtvop.top/meta.next.compacted.json"
_COMPACT_VERSION = 1
_SOURCE = "saltmeta"
_REQUEST_TIMEOUT = 60

_CATEGORIES = (
    "POPS＆アニメ",
    "niconico＆ボーカロイド",
    "東方Project",
    "ゲーム＆バラエティ",
    "maimai",
    "オンゲキ＆CHUNITHM",
    "宴会場",
)
_CATEGORY_TO_GENRE = {
    "POPS＆アニメ": "POPSアニメ",
    "niconico＆ボーカロイド": "niconicoボーカロイド",
    "東方Project": "東方Project",
    "ゲーム＆バラエティ": "ゲームバラエティ",
    "maimai": "maimai",
    "オンゲキ＆CHUNITHM": "オンゲキCHUNITHM",
    "宴会場": "宴会場",
}
_TYPE_BY_INDEX = {0: "sd", 1: "dx", 2: "utage"}
_LEVEL_SUFFIX = {0: "bas", 1: "adv", 2: "exp", 3: "mas", 4: "rem"}
_UTAGE_TITLE_RE = re.compile(r"^\[[^\]]+\](.+)$")


@dataclass(frozen=True, slots=True)
class SaltMetaChart:
    """SaltMeta 的日服可用谱面（其余地区在解析阶段已剔除）。"""

    kind: str
    level_id: int
    level: str
    level_value: float | None
    designer: str | None
    notes: tuple[int, int, int, int, int] | None


@dataclass(frozen=True, slots=True)
class SaltMetaMusic:
    """SaltMeta 单曲；``raw_id`` 对宴谱保留 6 位 diff_id。"""

    raw_id: int
    title: str
    artist: str
    bpm: int | float | None
    genre: str
    comment: str | None
    charts: tuple[SaltMetaChart, ...]

    @property
    def is_utage(self) -> bool:
        return self.raw_id >= UTAGE_ID_BASE

    @property
    def root_id(self) -> int:
        return self.raw_id % DX_ID_OFFSET if self.is_utage else self.raw_id

    @property
    def utage_level_id(self) -> int | None:
        if not self.is_utage:
            return None
        return (self.raw_id // DX_ID_OFFSET) % 10


@dataclass(slots=True)
class SaltMetaCatalog:
    """解析后的 SaltMeta 快照与题目索引。"""

    musics: tuple[SaltMetaMusic, ...]
    by_title: dict[str, tuple[SaltMetaMusic, ...]]

    def find(self, title: str, kind: str) -> list[SaltMetaMusic]:
        """按归一标题与类型找日服可用候选。"""
        found: list[SaltMetaMusic] = []
        for music in self.by_title.get(songdb.norm_title(title), ()):
            if kind == "utage":
                if not music.is_utage:
                    continue
            elif music.is_utage:
                continue
            if any(chart.kind == kind for chart in music.charts):
                found.append(music)
        return found


def _int_value(value: Any) -> int | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_value(value: Any) -> float | None:
    if isinstance(value, bool) or value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clean_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text and text != "-" else None


def _notes(value: Any, kind: str) -> tuple[int, int, int, int, int] | None:
    if kind == "utage" or not isinstance(value, list) or len(value) < 5:
        return None
    values: list[int] = []
    for index, raw in enumerate(value[:5]):
        if raw is None and index == 3:  # 标准谱原先以 null 表示无 touch
            values.append(0)
            continue
        parsed = _int_value(raw)
        if parsed is None:
            return None
        values.append(parsed)
    return (values[0], values[1], values[2], values[3], values[4])


def parse_metadata(payload: Any) -> SaltMetaCatalog:
    """解析 ``meta.next.compacted.json``；格式漂移直接失败，由上层整源跳过。"""
    if not isinstance(payload, dict):
        raise ExtError("SaltMeta compacted-next 顶层不是对象")
    if _int_value(payload.get("version")) != _COMPACT_VERSION:
        raise ExtError("SaltMeta compacted-next 版本不受支持")
    raw_musics = payload.get("musics")
    if not isinstance(raw_musics, list):
        raise ExtError("SaltMeta compacted-next 缺少 musics 数组")

    musics: list[SaltMetaMusic] = []
    for row in raw_musics:
        if not isinstance(row, list) or len(row) < 7:
            continue
        raw_id = _int_value(row[0])
        title = row[1].strip() if isinstance(row[1], str) else ""
        if raw_id is None or raw_id < 0 or not title:
            continue
        artist = row[2].strip() if isinstance(row[2], str) else ""
        bpm = (
            row[3]
            if isinstance(row[3], (int, float)) and not isinstance(row[3], bool)
            else None
        )
        category_index = _int_value(row[4])
        category = (
            _CATEGORIES[category_index]
            if category_index is not None and 0 <= category_index < len(_CATEGORIES)
            else "maimai"
        )
        genre = _CATEGORY_TO_GENRE.get(category, "maimai")
        raw_charts = row[6]
        if not isinstance(raw_charts, list):
            continue

        charts: list[SaltMetaChart] = []
        for raw_chart in raw_charts:
            if not isinstance(raw_chart, list) or len(raw_chart) < 5:
                continue
            type_index = _int_value(raw_chart[0])
            if type_index is None:
                continue
            kind = _TYPE_BY_INDEX.get(type_index)
            if kind is None:
                continue
            # 普通曲/宴谱两个 id 空间不能混用；异常条目按谱面丢弃。
            if kind == "utage":
                if raw_id < UTAGE_ID_BASE:
                    continue
                level_id = (raw_id // DX_ID_OFFSET) % 10
            else:
                if raw_id >= DX_ID_OFFSET:
                    continue
                level_id = _int_value(raw_chart[1])
                if level_id is None or not 0 <= level_id <= 4:
                    continue
            raw_regions = raw_chart[2]
            if not isinstance(raw_regions, list):
                continue
            jp = next(
                (
                    region
                    for region in raw_regions
                    if isinstance(region, list)
                    and len(region) >= 3
                    and region[0] == "jp"
                ),
                None,
            )
            if jp is None:
                continue
            level_value = _float_value(jp[2])
            if level_value is not None and level_value <= 0:
                level_value = None
            charts.append(
                SaltMetaChart(
                    kind=kind,
                    level_id=level_id,
                    level=str(jp[1] or ""),
                    level_value=level_value,
                    designer=_clean_text(raw_chart[3]),
                    notes=_notes(raw_chart[4], kind),
                )
            )
        if not charts:
            continue
        comment = _clean_text(row[8]) if len(row) > 8 else None
        musics.append(
            SaltMetaMusic(
                raw_id=raw_id,
                title=title,
                artist=artist,
                bpm=bpm,
                genre=genre,
                comment=comment,
                charts=tuple(charts),
            )
        )

    by_title_lists: dict[str, list[SaltMetaMusic]] = defaultdict(list)
    for music in musics:
        by_title_lists[songdb.norm_title(music.title)].append(music)
    by_title = {key: tuple(value) for key, value in by_title_lists.items()}
    return SaltMetaCatalog(tuple(musics), by_title)


async def fetch_catalog() -> SaltMetaCatalog:
    """拉取并解析 SaltMeta 的 compacted-next 快照。"""
    payload = await fetch_json(
        _CDN_URL,
        name="SaltMeta meta.next.compacted.json",
        timeout=_REQUEST_TIMEOUT,
    )
    return parse_metadata(payload)


def _entry_groups(item: dict[str, Any]) -> set[str]:
    """otoge 条目当前携带的谱面组；宴字段与普通 SD 字段分开识别。"""
    groups: set[str] = set()
    if any(str(key).startswith("lev_utage") for key in item):
        groups.add("utage")
    for suffix in _LEVEL_SUFFIX.values():
        if any(str(item.get(f"lev_{suffix}{tail}") or "") for tail in ("", "_i")):
            groups.add("sd")
        if any(str(item.get(f"dx_lev_{suffix}{tail}") or "") for tail in ("", "_i")):
            groups.add("dx")
    return groups


def _entry_notes(
    item: dict[str, Any], prefix: str
) -> tuple[int, int, int, int, int] | None:
    tap = _int_value(item.get(f"{prefix}_notes_tap"))
    if tap is None:
        return None
    return (
        tap,
        _int_value(item.get(f"{prefix}_notes_hold")) or 0,
        _int_value(item.get(f"{prefix}_notes_slide")) or 0,
        _int_value(item.get(f"{prefix}_notes_touch")) or 0,
        _int_value(item.get(f"{prefix}_notes_break")) or 0,
    )


def _entry_version(item: dict[str, Any]) -> int | None:
    version = _int_value(item.get("version"))
    return version if version and 0 < version < 30_000 else None


def _entry_date(kind: str, item: dict[str, Any]) -> int | None:
    added = _int_value(item.get("date_added"))
    if kind == "sd":
        return added
    if kind == "utage":
        return _int_value(item.get("release")) or added
    return (
        _int_value(item.get("release")) or _int_value(item.get("date_updated")) or added
    )


def _entry_genre(item: dict[str, Any], fallback: str) -> str:
    return songdb.OTOGE_CATCODE_TO_GENRE.get(item.get("catcode") or "") or fallback


def _normal_contents(
    item: dict[str, Any],
    kind: str,
    charts: list[SaltMetaChart],
) -> list[dict[str, Any]]:
    prefix = "dx_lev" if kind == "dx" else "lev"
    contents: list[dict[str, Any]] = []
    for chart in sorted(charts, key=lambda value: value.level_id):
        suffix = _LEVEL_SUFFIX.get(chart.level_id)
        if suffix is None:
            continue
        content: dict[str, Any] = {"level_id": chart.level_id}
        designer = (
            _clean_text(item.get(f"{prefix}_{suffix}_designer")) or chart.designer
        )
        if designer:
            content["designer"] = designer
        notes = _entry_notes(item, f"{prefix}_{suffix}") or chart.notes
        if notes is not None:
            content["notes"] = list(notes)
        level = _float_value(item.get(f"{prefix}_{suffix}_i"))
        if level is None or level <= 0:
            level = chart.level_value
        if level is not None and level > 0:
            content["level"] = [level]
        contents.append(content)
    return contents


def _utage_content(
    item: dict[str, Any],
    chart: SaltMetaChart,
    level_id: int,
) -> dict[str, Any]:
    content: dict[str, Any] = {"level_id": level_id}
    designer = _clean_text(item.get("lev_utage_designer")) or chart.designer
    if designer:
        content["designer"] = designer
    kanji = _clean_text(item.get("kanji"))
    if kanji:
        content["kanji"] = kanji
    comment = _clean_text(item.get("comment"))
    if comment:
        content["comment"] = comment
    is_buddy = item.get("buddy") == "○"
    if is_buddy:
        content["is_buddy"] = True
        left = _entry_notes(item, "lev_utage_left")
        right = _entry_notes(item, "lev_utage_right")
        if left is not None or right is not None:
            content["notes_left"] = list(left or (0, 0, 0, 0, 0))
            content["notes_right"] = list(right or (0, 0, 0, 0, 0))
    else:
        notes = _entry_notes(item, "lev_utage") or chart.notes
        if notes is not None:
            content["notes"] = list(notes)
    level_value = songdb.parse_level_float(str(item.get("lev_utage") or ""))
    if level_value is None:
        level_value = chart.level_value
    if level_value is not None and level_value > 0:
        content["level"] = [level_value]
    return content


def _merge_sheet(
    song_doc: dict[str, Any],
    kind: str,
    sheet: dict[str, Any],
) -> None:
    sheets = song_doc.setdefault("sheets", {})
    target = sheets.setdefault(kind, {})
    for key in ("version", "date"):
        if sheet.get(key) is not None and target.get(key) is None:
            target[key] = sheet[key]
    by_level = {
        int(content["level_id"]): content
        for content in target.get("contents") or []
        if content.get("level_id") is not None
    }
    for content in sheet.get("contents") or []:
        level_id = content.get("level_id")
        if level_id is not None and int(level_id) not in by_level:
            by_level[int(level_id)] = content
    if by_level:
        target["contents"] = [by_level[key] for key in sorted(by_level)]


def _utage_host(title: str) -> str | None:
    match = _UTAGE_TITLE_RE.match(title)
    return match.group(1) if match else None


def _same_title(title: str, existing: str) -> bool:
    left = songdb.norm_title(title)
    right = songdb.norm_title(existing)
    if left == right:
        return True
    host = _utage_host(title)
    return bool(host and songdb.norm_title(host) == right)


def _merge_doc_entry(
    docs: dict[str, dict[str, Any]],
    root_id: int,
    item: dict[str, Any],
    music: SaltMetaMusic,
    sheets: dict[str, dict[str, Any]],
) -> bool:
    """合并单曲文档；同根异名冲突返回 False。"""
    title = str(item.get("title") or music.title)
    key = str(root_id)
    existing = docs.get(key)
    if existing is None:
        song_doc: dict[str, Any] = {"sheets": {}}
        docs[key] = song_doc
    else:
        existing_title = str(existing.get("title") or title)
        if not _same_title(title, existing_title):
            return False
        song_doc = existing

    fields = {
        "title": title,
        "artist": _clean_text(item.get("artist")) or music.artist,
        "genre": _entry_genre(item, music.genre),
        "bpm": (
            str(item.get("bpm"))
            if _clean_text(str(item.get("bpm") or ""))
            else (str(music.bpm) if music.bpm is not None else "")
        ),
        "image_url": _clean_text(item.get("image_url")),
    }
    for field, value in fields.items():
        if value and not song_doc.get(field):
            song_doc[field] = value
    for kind, sheet in sheets.items():
        _merge_sheet(song_doc, kind, sheet)
    return True


def _dedup_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同标题/组/版本的 pending 与 live 载荷只留最后一份（live 后置覆盖）。"""
    unique: dict[tuple[str, tuple[str, ...], str], dict[str, Any]] = {}
    for item in entries:
        title = _clean_text(item.get("title"))
        groups = _entry_groups(item)
        if not title or not groups:
            continue
        key = (
            songdb.norm_title(title),
            tuple(sorted(groups)),
            str(item.get("version") or ""),
        )
        unique[key] = item
    return list(unique.values())


def build_fill_docs(
    catalog: SaltMetaCatalog,
    state: songdb.State,
    entries: list[dict[str, Any]],
    *,
    excluded_ids: set[int] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, int]]:
    """生成严格 fill 的 01 标准文档；只处理当前缺曲或缺谱面组的条目。"""
    title_ids: dict[str, set[int]] = defaultdict(set)
    for song_id, row in state.songs.items():
        if row.title:
            title_ids[songdb.norm_title(row.title)].add(song_id)

    docs: dict[str, dict[str, Any]] = {}
    stats = {
        "candidates": 0,
        "unmatched": 0,
        "ambiguous": 0,
        "conflicts": 0,
        "already_present": 0,
    }
    excluded = excluded_ids or set()

    for item in _dedup_entries(entries):
        title = str(item.get("title") or "")
        title_key = songdb.norm_title(title)
        groups = _entry_groups(item)
        existing_ids = title_ids.get(title_key, set())
        missing_normal = {
            kind
            for kind in groups
            if kind in ("sd", "dx")
            and not any((song_id, kind) in state.groups for song_id in existing_ids)
        }
        want_utage = "utage" in groups
        if not missing_normal and not want_utage:
            continue
        stats["candidates"] += 1

        if missing_normal:
            resolved: dict[str, tuple[int, list[SaltMetaChart]]] = {}
            failed = False
            for kind in sorted(missing_normal):
                matches = catalog.find(title, kind)
                roots = {music.root_id for music in matches}
                if not roots:
                    stats["unmatched"] += 1
                    failed = True
                    break
                if len(roots) != 1:
                    stats["ambiguous"] += 1
                    failed = True
                    break
                root_id = next(iter(roots))
                by_level: dict[int, SaltMetaChart] = {}
                for music in matches:
                    if music.root_id != root_id:
                        continue
                    for chart in music.charts:
                        if chart.kind == kind:
                            by_level.setdefault(chart.level_id, chart)
                if not by_level:
                    stats["unmatched"] += 1
                    failed = True
                    break
                resolved[kind] = (root_id, list(by_level.values()))
            roots = {root_id for root_id, _charts in resolved.values()}
            if not failed and len(roots) > 1:
                stats["ambiguous"] += 1
                failed = True
            if not failed:
                root_id = next(iter(roots))
                existing_row = state.songs.get(root_id)
                if (
                    root_id in excluded
                    or (existing_ids and root_id not in existing_ids)
                    or (
                        existing_row is not None
                        and songdb.norm_title(existing_row.title) != title_key
                    )
                ):
                    stats["conflicts"] += 1
                else:
                    version = _entry_version(item)
                    if version is None:
                        stats["unmatched"] += 1
                    else:
                        sheets: dict[str, dict[str, Any]] = {}
                        for kind, (_root, charts) in resolved.items():
                            contents = _normal_contents(item, kind, charts)
                            if not contents:
                                continue
                            sheet: dict[str, Any] = {
                                "version": version,
                                "contents": contents,
                            }
                            date = _entry_date(kind, item)
                            if date is not None:
                                sheet["date"] = date
                            sheets[kind] = sheet
                        music = next(
                            iter(catalog.find(title, sorted(missing_normal)[0]))
                        )
                        if sheets and _merge_doc_entry(
                            docs, root_id, item, music, sheets
                        ):
                            title_ids[title_key].add(root_id)
                        elif sheets:
                            stats["conflicts"] += 1

        if want_utage:
            matches = catalog.find(title, "utage")
            raw_ids = {music.raw_id for music in matches}
            if not raw_ids:
                stats["unmatched"] += 1
                continue
            if len(raw_ids) != 1:
                stats["ambiguous"] += 1
                continue
            music = matches[0]
            root_id = music.root_id
            level_id = music.utage_level_id
            if level_id is None:
                stats["unmatched"] += 1
                continue
            if (root_id, "utage", level_id) in state.charts:
                stats["already_present"] += 1
                continue
            existing_row = state.songs.get(root_id)
            if root_id in excluded or (
                existing_row is not None and not _same_title(title, existing_row.title)
            ):
                stats["conflicts"] += 1
                continue
            version = _entry_version(item)
            if version is None:
                stats["unmatched"] += 1
                continue
            chart = next(chart for chart in music.charts if chart.kind == "utage")
            content = _utage_content(item, chart, level_id)
            comment = _clean_text(item.get("comment")) or music.comment
            if comment and not content.get("comment"):
                content["comment"] = comment
            sheet = {"version": version, "contents": [content]}
            date = _entry_date("utage", item)
            if date is not None:
                sheet["date"] = date
            if _merge_doc_entry(
                docs,
                root_id,
                item,
                music,
                {"utage": sheet},
            ):
                title_ids[title_key].add(root_id)
            else:
                stats["conflicts"] += 1

    return docs, stats


async def _pending_entries() -> list[dict[str, Any]]:
    async with store.session() as session:
        rows = list((await session.exec(select(store.SongPending))).all())
    entries: list[dict[str, Any]] = []
    for row in rows:
        try:
            payload = json.loads(row.payload)
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            entries.append(payload)
    return entries


async def run_fill(
    *,
    otoge_entries: list[dict[str, Any]] | None = None,
    excluded_ids: set[int] | None = None,
) -> dict[str, Any]:
    """执行 SaltMeta fill；异常由调用方按可选源失败处理。"""
    if not plugin_config.awmc_saltmeta_fill:
        return {"status": "disabled"}
    catalog = await fetch_catalog()
    state = await songdb.State.load()
    pending = await _pending_entries()
    entries = [*pending, *(otoge_entries or [])]
    docs, stats = build_fill_docs(
        catalog,
        state,
        entries,
        excluded_ids=excluded_ids,
    )
    summary: dict[str, Any] = {
        "sources": 1,
        "applied": 0,
        "created": 0,
        "changed_fields": 0,
        "changed": False,
    }
    if docs:
        summary = await songdb.apply_supplement_docs(
            _SOURCE,
            docs,
            excluded_ids=excluded_ids,
        )
    result: dict[str, Any] = {
        "status": (
            "applied" if summary["changed"] else ("unchanged" if docs else "noop")
        ),
        "catalog_musics": len(catalog.musics),
        "matched_songs": len(docs),
        **stats,
        "applied_charts": summary["applied"],
        "created": summary["created"],
        "changed_fields": summary["changed_fields"],
        "changed": summary["changed"],
    }
    await store.kv_set("saltmeta_fill", result)
    logger.info(
        "SaltMeta 回填完成："
        f"候选 {result['candidates']}，命中 {result['matched_songs']}，"
        f"新增 {result['created']} 曲，谱面字段 {result['applied_charts']} 处"
    )
    return result
