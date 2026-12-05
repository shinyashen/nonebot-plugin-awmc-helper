"""中二定数表 / 分数列表 / 完成表 / 进度 / 制霸表（tables 复用指令的中二分支）。

图片对接（C3，薄荷主题）：定数表/完成表/制霸表 = 封面网格（border_* 框体 +
Result_Rank/圆章盖章 + complete.png 统计栏）；分数列表/版本进度 = mint
表格；素材缺失（FileNotFoundError/OSError）降级文本链（:func:`_try_render`
单点）。条件解析复用条件组合查询纯库（``filter_chu_scores``/
``chart_chu_entries``——谱面键集只过滤成绩，不排序不截断）。

翻页模型对齐舞萌 ``cond_table_reply``（Q74，2026-12-05）：显式页码只渲该页
（越界提示页数）、默认发全（合并转发，首节点计数；单页单图；转发失败降级
多图直发）；单页行数上限 = ``render.chu.tables.CHU_TABLE_PAGE_ROWS``。

空条件/非标级条件静默返回（对齐解析失败静默惯例；「中二」头剥除见
matchers 中二分支——中二态按中二执行、舞萌态保留类别 combo 语义，D13）。
"""

from typing import TYPE_CHECKING

from nonebot_plugin_alconna.uniseg import UniMessage

from ...core.store import UserBinding, UserGameProfile
from ...core.binding import strip_at_segments
from ...core.chunithm_songs import CHU_DIFF_DISPLAY, chu_song_service
from ...core.games.chunithm import combo as chu_combo

if TYPE_CHECKING:
    from ...core.games.chunithm.fusion import ChuSongData, ChuChartData
    from ...core.games.chunithm.models import ChuScore
from ...core.games.chunithm.enums import (
    ChuClearType,
    ChuDifficulty,
    ChuFullComboType,
    rank_of_score,
)

USAGE = (
    " 用法：chu <标级|定数|条件>定数表"
    "（如 chu 14定数表 / chu 14.5定数表 / chu 东方定数表 2）"
)
"""无条件的穿透形态提示（显式前缀已是明确指令意图，给用法而非静默）。"""

_DS_TABLE_TYPES: "frozenset[chu_combo.ChuCondType]" = frozenset(
    {
        chu_combo.ChuCondType.VERSION,
        chu_combo.ChuCondType.GENERATION,
        chu_combo.ChuCondType.NEWNESS,
        chu_combo.ChuCondType.GENRE,
        chu_combo.ChuCondType.SIDE,
        chu_combo.ChuCondType.DIFF,
        chu_combo.ChuCondType.LEVEL,
        chu_combo.ChuCondType.DS,
        chu_combo.ChuCondType.DESIGNER,
    }
)
"""定数表适用的谱面类条件（对齐舞萌 DS_TABLE 适用矩阵）：成绩类条件（连击/
CLEAR/评级/寸/名刀）与「仅WE」对纯谱面定数表无意义，提示不适用。"""

_PURE_DS_FORM: "frozenset[chu_combo.ChuCondType]" = frozenset(
    {chu_combo.ChuCondType.LEVEL, chu_combo.ChuCondType.DS}
)
"""单一标级/定数条件 = 连续网格形态（不分节、每格标定数）。"""

_CONST_DOMAIN = frozenset(
    {ChuDifficulty.EXPERT, ChuDifficulty.MASTER, ChuDifficulty.ULTIMA}
)
"""定数表过滤的难度域（bas/adv 无定数、WE 无定数，不参与）。"""

PER_PAGE = 40
"""文本降级列表每页行数（单屏可读上限；定数表/完成表文本链）。"""

_FC_DISPLAY: "dict[str, str]" = {
    ChuFullComboType.FC.value: "FC",
    ChuFullComboType.AJ.value: "AJ",
    ChuFullComboType.AJC.value: "AJC",
}

_CLEAR_DISPLAY: "dict[str, str]" = {
    "catastrophy": "天地",
    "absolute": "绝",
    "brave": "勇",
    "hard": "hard",
    "clear": "clear",
    "failed": "failed",
}


def _card_row(score, catalog, *, ra_text: "str | None" = None) -> dict:
    """成绩 → C1 行卡 dict（b50.render_score_card 入参）。"""
    from ...core.render.chu import assets as chu_assets
    from ...core.render.chu.adapt import const_of

    row = catalog.get(score.id)
    try:
        diff = ChuDifficulty(score.level_index)
    except ValueError:
        diff = ChuDifficulty.MASTER
    ds_str = score.level or "-"
    if row is not None:
        chart = next(
            (c for c in row.charts if c.difficulty == diff and not c.is_we), None
        )
        if (const := const_of(chart)) is not None:
            ds_str = f"{const:.1f}"
    rank = score.rank or rank_of_score(score.score)
    return {
        "diff_key": diff.name.lower(),
        "jacket": chu_assets.jacket_image(score.id),
        "song_id": str(score.id),
        "title": score.song_name
        or (row.title if row is not None else f"ID {score.id}"),
        "score_str": f"{score.score:,}",
        "ds_str": ds_str,
        "ra_str": ra_text
        if ra_text is not None
        else (f"{score.rating:.2f}" if score.rating is not None else ""),
        "rank": rank,
        "fc": score.full_combo,
    }


def _score_line(score, title: str) -> str:
    """成绩 → 文本行 ``rating｜score 评级 连击 CLEAR｜难度｜id｜曲名``（分数
    列表与进度「已完成/未完成」分类段共用）。"""
    rank = score.rank or rank_of_score(score.score)
    badges = [f"{score.score:,}", chu_combo.RATE_DISPLAY.get(rank, "-")]
    if score.full_combo is not None:
        badges.append(_FC_DISPLAY.get(score.full_combo.value) or score.full_combo.value)
    if score.clear is not None and (clear := _CLEAR_DISPLAY.get(score.clear.value)):
        badges.append(clear)
    diff = CHU_DIFF_DISPLAY.get(
        ChuDifficulty(score.level_index), str(score.level_index)
    )
    ra = f"{score.rating:.2f}" if score.rating is not None else "-"
    return f"{ra}｜{' '.join(badges)}｜{diff}｜{score.id}｜{title}"


def _try_render(fn, *args, **kwargs):
    """薄荷出图单点（素材缺失 FileNotFoundError/OSError → None = 文本降级
    链；测试桩亦打在此名字上）。"""
    try:
        return fn(*args, **kwargs)
    except (FileNotFoundError, OSError):
        return None


def _diff_key(difficulty) -> str:
    return difficulty.name.lower()


def _tables_render():
    """渲染模块懒加载（keep plugin import 轻量）。"""
    from ...core.render.chu import tables

    return tables


def _default_theme(profile) -> str:
    from ...core.render.chu.kit import DEFAULT_CHU_THEME

    # profile 为 None = 无查询凭据的纯曲库路径（定数表图片），走默认主题
    return profile.theme if profile is not None and profile.theme else DEFAULT_CHU_THEME


def _png_bytes(im):
    """PIL Image → PNG bytes（UniMessage.image 消费形态）。"""
    from ...core.render.tools import image_to_bytes

    return image_to_bytes(im.convert("RGB"))


_DEFAULT_CHU_THEME = "mint"
"""渲染入口缺省主题（kit.DEFAULT_CHU_THEME 的字面兜底，懒加载前可用）。"""


async def chunithm_score_list(
    conds: "list | None",
    page: int,
    binding: UserBinding,
    profile: UserGameProfile,
) -> None:
    """中二分数列表（「成绩列表」为旧名）：全量（conds=None）/ 条件化。

    **分数降序**、每页 80 行（``render.score.score_list_page`` 与舞萌同源；
    对齐舞萌分数列表的达成率降序 × 80/页，2026-12-05 用户定案，此前 rating
    降序 × 40/页）；行
    格式 ``rating｜score 评级 连击 CLEAR｜难度｜id｜曲名``；WE 成绩随 has_we
    条件出入（默认排除，与条件组合查询同口径）。谱面集空（ChuComboEmpty）
    文案终止；成绩集空提示。页码越界钳到末页（图片与文本降级同页同序）。
    """
    from ...core.utils import slow_notice
    from ...core.sources import ChuSourceBase, source_for
    from ...core.render.score import SCORE_LIST_PER_PAGE, score_list_page
    from ...core.chunithm_score import cn_rows_of, prepare_chu_combo_env
    from ...core.games.protocol import GAME_CHUNITHM

    src = source_for(GAME_CHUNITHM, profile.service)
    if not isinstance(src, ChuSourceBase):
        await UniMessage.text(" 当前中二数据源暂不支持分数列表").finish(at_sender=True)
    if conds:
        await prepare_chu_combo_env()
    catalog = await chu_song_service.ensure_loaded()
    scores = await src.chu_scores_all(binding, profile, notify_slow=slow_notice())
    # 过滤统一走 filter_chu_scores（conds=[] = 无条件全量，WE 默认排除——
    # 与条件组合查询同口径；谱面集空仅在带条件时可能出现）
    filtered = chu_combo.filter_chu_scores(conds or [], cn_rows_of(catalog), scores)
    if isinstance(filtered, chu_combo.ChuComboEmpty):
        await UniMessage.text(f" {filtered.message}").finish(at_sender=True)
    scores = sorted(filtered, key=lambda s: s.score, reverse=True)  # 稳定排序

    # 翻页钳制走舞萌同源 score_list_page（80/页口径单源）
    total_pages, pg = score_list_page(len(scores), page)
    start_off = (pg - 1) * SCORE_LIST_PER_PAGE
    # 曲绘预热仅当前页行卡（行卡同步读缓存，未预热出占位图；对齐定数表/
    # 完成表的「当前页预热」口径）
    from ...core.render.chu import assets as chu_assets

    await chu_assets.ensure_jackets(
        [
            (s.id, r.image if (r := catalog.get(s.id)) is not None else None)
            for s in scores[start_off : pg * SCORE_LIST_PER_PAGE]
        ]
    )

    def _title_of(score) -> str:
        if score.song_name:
            return score.song_name
        row = catalog.get(score.id)
        return row.title if row is not None else f"ID {score.id}"

    head = "中二 分数列表"
    if conds:
        head = f"中二 分数列表（{chu_combo.conds_title(conds)}）"
    if not scores:
        await UniMessage.text(f" {head}：没有符合条件的成绩").finish(at_sender=True)

    items = [_card_row(s, catalog) for s in scores]
    lines = [_score_line(s, _title_of(s)) for s in scores]

    page_rows = items[start_off : pg * SCORE_LIST_PER_PAGE]
    sections = [
        (f"No.{start_off + num + 1} - No.{start_off + num + len(chunk)}", chunk)
        for num in range(0, len(page_rows), 20)
        if (chunk := page_rows[num : num + 20])
    ]
    png = _try_render(
        _tables_render().render_card_sections,
        sections,
        title=head.removeprefix("中二 "),
        footer=f"共 {len(items)} 条 · 第 {pg}/{total_pages} 页 · 分数降序",
        service=profile.service,
        theme=profile.theme or _DEFAULT_CHU_THEME,
    )
    if png is not None:
        await UniMessage.image(raw=_png_bytes(png)).finish(at_sender=True)

    # 文本降级与图片同页同序（按钳位后的 pg 切片：越界页码两侧都落到末页）
    shown = lines[start_off : pg * SCORE_LIST_PER_PAGE]
    text = f"{head}（共 {len(scores)} 条，分数降序）\n" + "\n".join(shown)
    if pg < total_pages:
        text += f"\n第 {pg} 页，可带页码翻页（如「分数列表 {pg + 1}」）"
    await UniMessage.text(" " + text).finish(at_sender=True)


# ---------------------------------------------------------------------------
# 成绩染色共用件（C3：定数表染色 / 完成表盖章 / 版本进度，判定=中二章法
# 天地/绝/勇/hard/clear/rank——成绩侧优先 CLEAR 徽章、缺席回落评级档）
# ---------------------------------------------------------------------------


async def _score_map_of(binding: UserBinding, profile: UserGameProfile):
    """玩家成绩键表 ``{(id, level_index): ChuScore}``（染色/盖章/进度共用）。"""
    from ...core.utils import slow_notice
    from ...core.sources import ChuSourceBase, source_for
    from ...core.games.protocol import GAME_CHUNITHM

    src = source_for(GAME_CHUNITHM, profile.service)
    if not isinstance(src, ChuSourceBase):
        await UniMessage.text(" 当前中二数据源暂不支持该指令").finish(at_sender=True)
    scores = await src.chu_scores_all(binding, profile, notify_slow=slow_notice())
    return {(s.id, s.level_index): s for s in scores}


def _stamp_of(score) -> str:
    """成绩 → 达成标（中二章法）：CLEAR 徽章汉字优先，缺席回落评级档。"""
    if score is None:
        return "未游玩"
    if score.clear is not None:
        label = _CLEAR_DISPLAY.get(score.clear.value)
        if label:
            return label
    rank = score.rank or rank_of_score(score.score)
    return chu_combo.RATE_DISPLAY.get(rank, "已游玩")


def _sheet_stamp_of(score, checker=None) -> "dict[str, object]":
    """完成表盖章（舞萌评级完成表同构：**恒画评级等第字**，如 AAA/SSS，
    用官方 Result_Rank 立体字）——三态按**判型**分（舞萌 checker 驱动同款，
    2026-12-04 真机 2705 教训推广：白罩必须 = 达标，不能 = 已游玩）：

    - 无成绩 ``plain``（封面原样）；
    - 判型达标（:func:`chu_combo.plan_checker_of`——条件集首个达标型，
      无达标条件默认通关）→ ``rank_pass`` 白罩 + 评级字；
    - 有成绩未达标 / FAILED → ``rank_fail`` 黑罩 + 评级字（此前把
      "failed" 当评级文件名导致空罩无章，真机 881 案例）。
    """
    if score is None:
        return {"mode": "plain", "rank_key": None, "circle_key": None}
    achieved = (
        checker(score) if checker is not None else score.clear != ChuClearType.FAILED
    )
    return {
        "mode": "rank_pass" if achieved else "rank_fail",
        "rank_key": _rank_file_of(score),
        "circle_key": None,
    }


def _rank_file_of(score) -> str:
    """成绩 → Result_Rank 文件后缀（SSS+→SSSp / SS+→SSp / S+→Sp，其余原名）。"""
    rank = score.rank or rank_of_score(score.score)
    display = chu_combo.RATE_DISPLAY.get(rank, "")
    return _RANK_FILE_KEY.get(display, display)


_RANK_FILE_KEY: "dict[str, str]" = {
    "SSS+": "SSSp",
    "SS+": "SSp",
    "S+": "Sp",
}


async def _send_grid_pages(bot, session, title: str, pngs: "list") -> None:
    """封面网格多页发送（舞萌 ``send_paged_cond_table`` 同构）：单页单图；多页
    合并转发（首节点纯文本计数）+ 每页一图，非 OB11/转发失败降级多图直发。
    ``title`` 调用方拼好（如「东方定数表 共128谱面：」）。成功发送即终止
    handler。"""
    from .sheet import send_paged_cond_table

    if len(pngs) == 1:
        await UniMessage.image(raw=_png_bytes(pngs[0])).finish(at_sender=True)
    await send_paged_cond_table(bot, session, title, [_png_bytes(png) for png in pngs])


async def _paged_reply(
    bot,
    session,
    *,
    total_pages: int,
    page: int,
    explicit: bool,
    label: str,
    count: str,
    render,
    warm,
) -> None:
    """封面表/行卡列表分页回复编排（舞萌 ``cond_table_reply`` 同构，Q74
    2026-12-05）：显式页码只渲该页（越界文案提示页数并终止）；默认发全
    ——单页单图，多页合并转发（首节点 ``label 共count：``）+ 每页一图，
    转发失败降级多图直发。待渲页先经 ``warm(页序列表)`` 预热曲绘，再逐页
    ``render(页序)``；任一页素材缺失（渲染返回 None）→ 不发图，交调用方
    文本降级链（页体两类共用：封面网格页 / 行卡分段页）。"""
    if page > total_pages:
        await UniMessage.text(f" {label}共 {total_pages} 页，页码超出范围").finish(
            at_sender=True
        )
    render_idx = [page - 1] if explicit else list(range(total_pages))
    await warm(render_idx)
    pngs = [render(i) for i in render_idx]
    if all(png is not None for png in pngs):
        await _send_grid_pages(bot, session, f"{label} 共{count}：", pngs)


def _text_page(head: str, lines: "list[str]", page: int, *, hint: str) -> str:
    """文本降级链分页（``PER_PAGE`` 行/页；图片路径的越界拦截在前，这里按
    页码切片）：首行 ``head`` + 当页行，非末页附 ``hint``（``{page}``/``{next}``
    占位）。"""
    start = (page - 1) * PER_PAGE
    text = head + "\n" + "\n".join(lines[start : start + PER_PAGE])
    if start + PER_PAGE < len(lines):
        text += "\n" + hint.format(page=page, next=page + 1)
    return " " + text


async def _score_map_try(binding: "UserBinding | None", profile) -> "dict | None":
    """best-effort 成绩键表（定数表文本降级染色，Q73）：无可用凭据（绑定/
    档案为 None）返回 None；数据源不支持、未授权、上游失败同样回 None——
    不拦截、不回话，定数表主路径是纯曲库封面图，成绩只是可选增强。"""
    if binding is None or profile is None:
        return None
    from ...core.score import UserScoreError

    try:
        # 复用 _score_map_of 单点（测试桩同门；真实链路含数据源不支持判定
        # 与错误映射）——上游失败按可选增强语义静默吞掉
        return await _score_map_of(binding, profile)
    except UserScoreError:
        return None


async def chunithm_ds_table(
    cond_text: str,
    page: int,
    bot,
    session,
    binding: "UserBinding | None",
    profile: "UserGameProfile | None",
    *,
    explicit: bool = False,
) -> None:
    """中二定数表（条件化，Q73 2026-12-05 对齐舞萌）：条件 → 定数域谱面集
    （EXPERT/MASTER/ULTIMA 且有定数）→ 封面网格（纯定数表态，每格左上标
    定数）。

    - 单一标级（14定数表）/ 单一定数（14.5定数表）条件：连续网格不分节、
      定数降序（「Level. 14 定数表」/「定数 14.5 定数表」）；
    - 其余条件（东方定数表 / 新曲定数表 / 紫定数表…）：按标级大组分节（节内
      定数降序），对齐舞萌跨等级条件定数表的标级大组分组；成绩类条件提示
      「不适用于定数表」；
    - **图片不依赖个人成绩**（纯曲库，未绑定可查）：成绩只用于文本降级行尾
      染色，``binding``/``profile`` 有凭据时 best-effort 拉取，否则不染色；
    - 翻页对齐舞萌（Q74）：显式页码只渲该页（越界提示页数），默认发全
      （合并转发，单页单图）；素材缺失走文本降级链。
    """
    from ...core.chunithm_score import cn_rows_of, prepare_chu_combo_env

    text = strip_at_segments(cond_text).strip()
    if not text:
        return
    await prepare_chu_combo_env()
    conds = chu_combo.parse_chu_combo(text, numeric_level=True)
    if conds is None:
        return
    if bad := [c for c in conds if c.ctype not in _DS_TABLE_TYPES]:
        await UniMessage.text(
            f" {'、'.join(c.label for c in bad)} 不适用于定数表"
        ).finish(at_sender=True)
    catalog = await chu_song_service.ensure_loaded()
    entries = chu_combo.chart_chu_entries(conds, cn_rows_of(catalog))
    if isinstance(entries, chu_combo.ChuComboEmpty):
        await UniMessage.text(f" {entries.message}").finish(at_sender=True)
    entries = [
        (row, chart)
        for row, chart in entries
        if chart.difficulty in _CONST_DOMAIN and chart.level_value is not None
    ]
    cond_title = chu_combo.conds_title(conds)
    if not entries:
        await UniMessage.text(f" 中二曲库没有「{cond_title}」的定数谱面").finish(
            at_sender=True
        )

    pure = len(conds) == 1 and conds[0].ctype in _PURE_DS_FORM
    if pure:
        cond = conds[0]
        title = (
            f"Level. {cond.value} 定数表"
            if cond.ctype is chu_combo.ChuCondType.LEVEL
            else f"定数 {cond.value:.1f} 定数表"
        )
    else:
        title = f"{cond_title} 定数表"

    def _cell(row, chart) -> dict:
        # 纯定数表态（C2 v3 demo：无盖章覆盖——盖章语义在完成表）
        return {
            "song_id": row.id,
            "diff_key": _diff_key(chart.difficulty),
            "mode": "plain",
            "rank_key": None,
            "circle_key": None,
            "ds": chart.level_value,
        }

    def _by_ds(cell: dict):
        return (-(cell["ds"] or 0.0), cell["song_id"])

    # 连续网格形态（稀疏定数节免横向留白）：不分节整段铺满、定数降序，定数
    # 值标在每格左上（show_ds）——信息位由分节标签移至格内
    if pure:
        groups: "list[tuple[str, list[dict]]]" = [
            ("", sorted((_cell(r, c) for r, c in entries), key=_by_ds))
        ]
    else:
        bucket: "dict[str, list[dict]]" = {}
        for row, chart in entries:
            bucket.setdefault(chart.level or "-", []).append(_cell(row, chart))
        # 标级大类降序、组内定数降序（舞萌跨等级条件定数表同构）
        groups = [
            (lv, sorted(cells, key=_by_ds))
            for lv, cells in sorted(
                bucket.items(), key=lambda kv: _lv_key(kv[0]), reverse=True
            )
        ]
    pages = _tables_render().pack_groups(groups)
    total = len(pages)
    from ...core.render.chu import assets as chu_assets

    async def _warm(idx_list: "list[int]") -> None:
        await chu_assets.ensure_jackets(
            [
                (c["song_id"], r.image if (r := catalog.get(c["song_id"])) else None)
                for i in idx_list
                for _, cells in pages[i]
                for c in cells
            ]
        )

    await _paged_reply(
        bot,
        session,
        total_pages=len(pages),
        page=page,
        explicit=explicit,
        label=title,
        count=f"{len(entries)}谱面",
        warm=_warm,
        render=lambda i: _try_render(
            _tables_render().render_cover_grid,
            pages[i],
            title=title,
            footer=f"第 {i + 1}/{total} 页 · 共 {len(entries)} 谱面",
            show_ds=True,
            service=profile.service if profile is not None else None,
            theme=_default_theme(profile),
        ),
    )

    # 文本降级链：行 = 定数｜id｜曲名｜难度｜成绩标（有凭据时 best-effort 染色）
    score_map = await _score_map_try(binding, profile)
    # 定数域过滤已保证 level_value 非空（EXPERT/MASTER/ULTIMA 且有定数）
    ordered = sorted(
        entries,
        key=lambda rc: (-(rc[1].level_value or 0.0), rc[0].id, rc[1].difficulty.name),
    )
    lines = [
        f"{chart.level_value:.1f}｜{row.id}｜{row.title}｜{chart.difficulty.name}"
        + (
            f"｜{_stamp_of(_score_of(score_map, row, chart))}"
            if score_map is not None
            else ""
        )
        for row, chart in ordered
    ]
    if pure:
        cond = conds[0]  # pure = 恰一个标级/定数条件
        head = (
            f"中二 标级 {cond.value} 定数表（{len(entries)} 谱面，按定数降序）"
            if cond.ctype is chu_combo.ChuCondType.LEVEL
            else f"中二 定数 {cond.value:.1f} 定数表（{len(entries)} 谱面，按定数降序）"
        )
        hint = f"第 {{page}} 页，可「chu {cond.value}定数表 {{next}}」翻页"
    else:
        head = f"中二 {cond_title} 定数表（{len(entries)} 谱面，标级大组内按定数降序）"
        hint = "第 {page} 页，可带页码翻页"
    text_out = _text_page(head, lines, page, hint=hint)
    if score_map is None:
        text_out += "\n※ 绑定查分器后行尾附成绩染色"
    await UniMessage.text(text_out).finish(at_sender=True)


def _lv_key(label: str):
    """标级组排序键（"13+"/"13" 数字+加号降序；"WE" 组殿后）。"""
    if label == "WE":
        return (0, 0)
    if label.endswith("+"):
        return (int(label[:-1]), 1)
    return (int(label), 0)


async def chunithm_sheet(
    conds: "list",
    page: int,
    bot,
    session,
    binding: UserBinding,
    profile: UserGameProfile,
    *,
    explicit: bool = False,
) -> None:
    """中二完成表（C3）：条件/标级谱面集 → 全量清单 + 中二章法盖章。

    行 ``难度 标级｜id｜曲名｜达标标``；头部完成度 已达标/总数（达标 =
    有成绩即计入，标位展示 CLEAR/评级——与舞萌「13fc完成表」按条件盖章
    不同，中二 v1 不做条件判型收敛，直接展示谱面达成标）。谱面集空 →
    空集文案（版本∩世代矛盾点破同条件50）。翻页对齐舞萌（Q74，见
    :func:`_paged_reply`）。
    """
    from ...core.chunithm_score import cn_rows_of, prepare_chu_combo_env
    from ...core.chunithm_songs import CHU_DIFF_DISPLAY

    if conds:
        await prepare_chu_combo_env()
    catalog = await chu_song_service.ensure_loaded()
    entries = chu_combo.chart_chu_entries(conds, cn_rows_of(catalog))
    if isinstance(entries, chu_combo.ChuComboEmpty):
        await UniMessage.text(f" {entries.message}").finish(at_sender=True)
    score_map = await _score_map_of(binding, profile)
    entries = sorted(entries, key=lambda rc: (rc[0].id, rc[1].difficulty.value))
    # 判型单源（舞萌 plan_of 同构）：条件集首个达标型谓词，无达标条件默认
    # 通关（中二章法）——白罩 = 达标而非已游玩（真机 2705 教训推广）
    checker = chu_combo.plan_checker_of(conds)
    achieved = sum(
        1 for row, chart in entries if checker(_score_of(score_map, row, chart))
    )
    head = (
        f"中二 完成表（{chu_combo.conds_title(conds) if conds else '全库'}）"
        f"：{achieved}/{len(entries)}（{achieved / len(entries):.1%}）"
    )

    # 封面网格（C2 契约）：标级大类降序分组（组内定数降序，WE 组殿后）→
    # pack → 按页渲染 + 16 项统计栏（complete.png）
    # 封面网格分组口径对齐舞萌 table_layout 分流（恰一个 LEVEL 条件且无
    # 其他谱面类条件 → 定数小数节 group_by_ds；跨等级/其余条件 → 标级大类
    # group_by_level）：
    chart_conds = [c for c in conds if c.chart is not None] if conds else []
    single_level = len(chart_conds) == 1 and (
        chart_conds[0].ctype is chu_combo.ChuCondType.LEVEL
    )
    level_label = (
        chart_conds[0].value
        if single_level
        else (chu_combo.conds_title(conds) if conds else "全库")
    )
    labeled: "list[tuple[str, dict]]" = []
    for row, chart in entries:
        score = _score_of(score_map, row, chart)
        kanji = (
            f"{chart.we_kanji}☆{chart.star}".strip()
            if chart.is_we and chart.we_kanji
            else None
        )
        if single_level:
            # 定数节标签 = 完整定数（15.5~14.5 降序；未公布定数殿后）
            label = f"{chart.level_value:.1f}" if chart.level_value else "-"
        else:
            label = "WE" if chart.is_we else (chart.level or "-")
        labeled.append(
            (
                label,
                {
                    "song_id": row.id,
                    "diff_key": _diff_key(chart.difficulty),
                    **_sheet_stamp_of(score, checker),
                    "ds": chart.level_value,
                    "kanji": kanji,
                },
            )
        )

    bucket: "dict[str, list[dict]]" = {}
    for label, cell in labeled:
        bucket.setdefault(label, []).append(cell)
    if single_level:
        # 定数节降序，"-"（未公布定数）组殿后；组内保持 id 序（by_ds 同构）
        groups = sorted(
            bucket.items(),
            key=lambda kv: (kv[0] == "-", -float(kv[0]) if kv[0] != "-" else 0.0),
        )
    else:
        # 标级大类降序、组内定数降序（by_level 同构）
        groups = [
            (lv, sorted(cells, key=lambda c: (-(c["ds"] or 0.0), c["song_id"])))
            for lv, cells in sorted(
                bucket.items(), key=lambda kv: _lv_key(kv[0]), reverse=True
            )
        ]
    pages = _tables_render().pack_groups(groups)
    total = len(pages)
    image_of = {row.id: row.image for row, _ in entries}

    async def _warm(idx_list: "list[int]") -> None:
        from ...core.render.chu import assets as chu_assets

        await chu_assets.ensure_jackets(
            [
                (c["song_id"], image_of.get(c["song_id"]))
                for i in idx_list
                for _, cells in pages[i]
                for c in cells
            ]
        )

    title = f"Level. {level_label} 完成表" if single_level else f"{level_label} 完成表"
    ratio = f"{achieved}/{len(entries)}（{achieved / len(entries):.1%}）"
    await _paged_reply(
        bot,
        session,
        total_pages=len(pages),
        page=page,
        explicit=explicit,
        label=title,
        count=f"{len(entries)}谱面",
        warm=_warm,
        render=lambda i: _try_render(
            _tables_render().render_cover_grid,
            pages[i],
            title=title,
            footer=f"第 {i + 1}/{total} 页 · 共 {len(entries)} 谱面 · {ratio}",
            stats=_sheet_counts(entries, score_map),
            service=profile.service,
            theme=_default_theme(profile),
        ),
    )

    lines = []
    for row, chart in entries:
        score = _score_of(score_map, row, chart)
        lv = (
            f"{chart.we_kanji}☆{chart.star}".strip()
            if chart.is_we
            else chart.level or "-"
        )
        lines.append(
            f"{CHU_DIFF_DISPLAY[chart.difficulty]} {lv}｜{row.id}｜{row.title}"
            f"｜{_stamp_of(score if score is not None else None)}"
        )
    await UniMessage.text(
        _text_page(head, lines, page, hint="第 {page} 页，可带页码翻页")
    ).finish(at_sender=True)


def _has_score(score_map, row, chart) -> bool:
    return _score_of(score_map, row, chart) is not None


def _sheet_counts(entries, score_map) -> "dict[str, str]":
    """完成表 16 项统计（complete.png 槽位口径）：CLEAR/ALL + 评级累计
    （≥ 档）+ 连击族 + FULL CHAIN + 计温槽（严到宽包含式）。"""
    from ...core.games.chunithm.enums import (
        ChuRankType,
        ChuClearType,
        ChuFullChainType,
        rank_of_score,
    )

    rank_order = list(ChuRankType)  # 定义序 SSSP..D，序号小 = 档高
    clear_order = list(ChuClearType)  # 定义序 CATASTROPHY..FAILED，序号小 = 严

    def ridx(rank):
        return rank_order.index(rank)

    played = [
        s
        for row, chart in entries
        if (s := _score_of(score_map, row, chart)) is not None
    ]
    ranks = [s.rank or rank_of_score(s.score) for s in played]

    def ge(tier: ChuRankType) -> int:
        return sum(1 for r in ranks if ridx(r) <= ridx(tier))

    def clear_le(kind: ChuClearType) -> int:
        return sum(
            1
            for s in played
            if s.clear is not None
            and clear_order.index(s.clear) <= clear_order.index(kind)
        )

    return {
        # CLEAR/ALL 的 CLEAR = 已通关（FAILED 不算；水鱼无 clear 字段按通关计）
        "clear_all": f"{sum(1 for s in played if s.clear != ChuClearType.FAILED)}"
        f" / {len(entries)}",
        "s": str(ge(ChuRankType.S)),
        "sp": str(ge(ChuRankType.SP)),
        "ss": str(ge(ChuRankType.SS)),
        "sssp_": str(ge(ChuRankType.SSP)),
        "sss": str(ge(ChuRankType.SSS)),
        "sssp": str(ge(ChuRankType.SSSP)),
        "fc": str(sum(1 for s in played if s.full_combo is not None)),
        "aj": str(
            sum(
                1
                for s in played
                if s.full_combo in (ChuFullComboType.AJ, ChuFullComboType.AJC)
            )
        ),
        "ajc": str(sum(1 for s in played if s.full_combo == ChuFullComboType.AJC)),
        "fcn_g": str(
            sum(1 for s in played if s.full_chain == ChuFullChainType.FULLCHAIN2)
        ),
        "fcn_r": str(
            sum(1 for s in played if s.full_chain == ChuFullChainType.FULLCHAIN)
        ),
        "hard": str(clear_le(ChuClearType.HARD)),
        "brave": str(clear_le(ChuClearType.BRAVE)),
        "abs": str(clear_le(ChuClearType.ABSOLUTE)),
        "cata": str(clear_le(ChuClearType.CATASTROPHY)),
    }


def _score_of(score_map, row, chart):
    """谱面 → 玩家成绩（WE 键 we_id/宿主 id 双形态；普通谱 id+难度）。"""
    if chart.is_we:
        return score_map.get((chart.we_id, chart.difficulty.value)) or score_map.get(
            (row.id, chart.difficulty.value)
        )
    return score_map.get((row.id, chart.difficulty.value))


async def _progress_category_cards(
    data: "list[tuple[ChuSongData, ChuScore]]",
    *,
    head_label: str,
    page: int,
    bot,
    session,
    binding: UserBinding,
    profile: UserGameProfile,
    explicit: bool,
) -> None:
    """进度「已完成/未完成」分类段（舞萌 ``draw_category`` 同构）：行卡分数
    列表 80/页・分数降序（Q78 口径），``render_card_sections`` 4 段 × 20 行；
    显式页码单图 / 默认发全（合并转发）；素材缺失降级文本链。"""
    from ...core.render.score import score_list_page

    catalog = await chu_song_service.ensure_loaded()
    data = sorted(data, key=lambda rs: rs[1].score, reverse=True)
    total_pages, _pg = score_list_page(len(data), page)

    async def _warm(idx_list: "list[int]") -> None:
        from ...core.render.chu import assets as chu_assets

        rows = [
            (row.id, row.image)
            for i in idx_list
            for row, _ in data[(i) * 80 : (i + 1) * 80]
        ]
        await chu_assets.ensure_jackets(rows)

    def _render(i: int):
        chunk = data[i * 80 : (i + 1) * 80]
        cards = [_card_row(sc, catalog) for _, sc in chunk]
        sections = [
            (f"No.{i * 80 + num + 1} - No.{i * 80 + num + len(part)}", part)
            for num in range(0, len(cards), 20)
            if (part := cards[num : num + 20])
        ]
        return _try_render(
            _tables_render().render_card_sections,
            sections,
            title=head_label,
            footer=(
                f"共 {len(data)} 条 · 第 {i + 1}/{total_pages} 页 · 分数降序"
                if total_pages > 1
                else f"共 {len(data)} 条 · 分数降序"
            ),
            service=profile.service,
            theme=_default_theme(profile),
        )

    await _paged_reply(
        bot,
        session,
        total_pages=total_pages,
        page=page,
        explicit=explicit,
        label=head_label,
        count=f"{len(data)}条",
        render=_render,
        warm=_warm,
    )

    # 文本降级与图片同页同序（同 80/页切片；越界页码已被 _paged_reply 拦截）
    start = (min(max(page, 1), total_pages) - 1) * 80
    shown = [_score_line(sc, row.title) for row, sc in data[start : start + 80]]
    text = f"{head_label}（共 {len(data)} 条，分数降序）\n" + "\n".join(shown)
    if start + 80 < len(data):
        text += f"\n第 {page} 页，可带页码翻页"
    await UniMessage.text(" " + text).finish(at_sender=True)


async def _progress_notplayed_grid(
    notplayed: "list[tuple[ChuSongData, ChuChartData]]",
    *,
    head_label: str,
    page: int,
    bot,
    session,
    profile: UserGameProfile,
    explicit: bool,
) -> None:
    """进度「未游玩」分类段：封面网格分页（40 行/页，对齐舞萌翻页模型而非其
    单图全量网格——中二格距 96px 的高度在全库条件下失控）；显式页码单图 /
    默认发全；素材缺失降级文本链。"""
    catalog = await chu_song_service.ensure_loaded()
    cells = [
        {
            "song_id": row.id,
            "diff_key": _diff_key(chart.difficulty),
            "mode": "plain",
            "rank_key": None,
            "circle_key": None,
            "ds": chart.level_value,
        }
        for row, chart in sorted(
            notplayed, key=lambda rc: (-(rc[1].level_value or 0.0), rc[0].id)
        )
    ]
    pages = _tables_render().pack_groups([("", cells)])
    total = len(pages)

    async def _warm(idx_list: "list[int]") -> None:
        from ...core.render.chu import assets as chu_assets

        await chu_assets.ensure_jackets(
            [
                (c["song_id"], r.image if (r := catalog.get(c["song_id"])) else None)
                for i in idx_list
                for _, part in pages[i]
                for c in part
            ]
        )

    await _paged_reply(
        bot,
        session,
        total_pages=total,
        page=page,
        explicit=explicit,
        label=head_label,
        count=f"{len(cells)}谱面",
        warm=_warm,
        render=lambda i: _try_render(
            _tables_render().render_cover_grid,
            pages[i],
            title=head_label,
            footer=f"第 {i + 1}/{total} 页 · 共 {len(cells)} 谱面（未游玩）",
            show_ds=True,
            service=profile.service,
            theme=_default_theme(profile),
        ),
    )

    # 文本降级与图片同页同序（同一 pack 页边界；越界页码已被 _paged_reply 拦截）
    ordered = sorted(notplayed, key=lambda rc: (-(rc[1].level_value or 0.0), rc[0].id))
    pg = min(max(page, 1), total)
    page_ids = {c["song_id"] for _, part in pages[pg - 1] for c in part}
    shown = [
        f"{chart.level or '-'}｜{row.id}｜{row.title}｜{chart.difficulty.name}"
        for row, chart in ordered
        if row.id in page_ids
    ]
    text = f"{head_label}（共 {len(cells)} 谱面，按定数降序）\n" + "\n".join(shown)
    if pg < total:
        text += f"\n第 {pg} 页，可带页码翻页"
    await UniMessage.text(" " + text).finish(at_sender=True)


async def chunithm_progress(
    conds: "list",
    category: "str | None",
    page: int,
    bot,
    session,
    binding: UserBinding,
    profile: UserGameProfile,
    *,
    explicit: bool = False,
) -> None:
    """中二版本进度（C3）：条件谱面集按 **CN 批次分区** 的达标进度。

    无类别（``category`` None）= 三段总览（已完成/未完成/未游玩，展示上限
    30/60/30/100 对齐舞萌 ``combo_progress_card``）+ 批次分区文本；
    ``已完成/未完成`` 分类段 = 行卡分数列表（80/页・分数降序，Q78 同口径；
    显式页码单页 / 默认发全）；``未游玩/未开始`` = 封面网格分页（40 行/页，
    Q74 对齐舞萌翻页模型）。判型 = 条件集首个达标型（舞萌 plan_of 同构），
    无达标条件默认通关（中二章法；2026-12-04 与完成表一同从「已游玩」切换
    ——真机 2705 教训：白罩/完成计数必须是判型达标）。批次归属取谱面级
    ``version_cn``（落雪口径）；WE 随条件（默认排除）。条件谱面集空 →
    空集文案。
    """
    from ...core.chunithm_score import cn_rows_of, prepare_chu_combo_env
    from ...core.games.chunithm.enums import cn_version_name

    if conds:
        await prepare_chu_combo_env()
    catalog = await chu_song_service.ensure_loaded()
    entries = chu_combo.chart_chu_entries(conds, cn_rows_of(catalog))
    if isinstance(entries, chu_combo.ChuComboEmpty):
        await UniMessage.text(f" {entries.message}").finish(at_sender=True)
    score_map = await _score_map_of(binding, profile)
    checker = chu_combo.plan_checker_of(conds)
    buckets: "dict[int, tuple[int, int]]" = {}
    for row, chart in entries:
        code = chart.version_cn or 0
        total, played = buckets.get(code, (0, 0))
        played += 1 if checker(_score_of(score_map, row, chart)) else 0
        buckets[code] = (total + 1, played)
    total_all = sum(t for t, _ in buckets.values())
    played_all = sum(p for _, p in buckets.values())
    head = (
        f"中二 进度（{chu_combo.conds_title(conds) if conds else '全库'}）"
        f"：{played_all}/{total_all}（{played_all / total_all:.1%}）"
    )
    # 舞萌 draw_plan 三段：已完成（判型达标）/ 未完成（有成绩未达标）/ 未游玩
    completed: "list[tuple[ChuSongData, ChuScore]]" = []
    unfinished: "list[tuple[ChuSongData, ChuScore]]" = []
    notplayed: "list[tuple[ChuSongData, ChuChartData]]" = []
    for row, chart in entries:
        sc = _score_of(score_map, row, chart)
        if sc is None:
            notplayed.append((row, chart))
        elif checker(sc):
            completed.append((row, sc))
        else:
            unfinished.append((row, sc))
    # 曲绘预热先于行卡 dict 装配（_card_row 建 dict 时同步读缓存，晚预热只会
    # 烘进占位图）；预热集 = 渲染层同一份展示切片（progress_shown 截断后
    # 才会被画到的行卡/封面小卡）
    if category in ("已完成", "未完成"):
        await _progress_category_cards(
            completed if category == "已完成" else unfinished,
            head_label=f"{chu_combo.conds_title(conds) or '全库'}进度 · {category}",
            page=page,
            bot=bot,
            session=session,
            binding=binding,
            profile=profile,
            explicit=explicit,
        )
        return
    if category in ("未游玩", "未开始"):
        await _progress_notplayed_grid(
            notplayed,
            head_label=f"{chu_combo.conds_title(conds) or '全库'}进度 · 未游玩",
            page=page,
            bot=bot,
            session=session,
            profile=profile,
            explicit=explicit,
        )
        return
    shown = _tables_render().progress_shown(completed, unfinished, notplayed)
    from ...core.render.chu import assets as chu_assets

    warm: "dict[int, str | None]" = {}
    for part in shown:
        for row, _ in part:
            warm.setdefault(row.id, row.image)
    await chu_assets.ensure_jackets(list(warm.items()))
    completed_cards = [_card_row(sc, catalog) for _, sc in completed]
    unfinished_cards = [_card_row(sc, catalog) for _, sc in unfinished]
    notplayed_cells = [
        {"song_id": row.id, "diff_key": _diff_key(chart.difficulty)}
        for row, chart in notplayed
    ]
    png = _try_render(
        _tables_render().render_progress_sections,
        completed_cards,
        unfinished_cards,
        notplayed_cells,
        title=head.removeprefix("中二 "),
        goal="达标",
        service=profile.service,
        theme=_default_theme(profile),
    )
    if png is not None:
        await UniMessage.image(raw=_png_bytes(png)).finish(at_sender=True)
    lines = [
        f"{cn_version_name(code) or str(code)}（{code}）{p}/{t}（{p / t:.1%}）"
        for code, (t, p) in sorted(buckets.items(), reverse=True)
    ]
    text = head + "\n" + "\n".join(lines)
    await UniMessage.text(" " + text).finish(at_sender=True)


# ---------------------------------------------------------------------------
# 版本制霸完成表 / 进度总览（C3 补做：定稿场景②——官方牌页头 + 批次谱面
# 按所选档盖章；银/将 = 评级字三态，神 = AJ/AJC 圆章；范围 MASTER 及以下）
# ---------------------------------------------------------------------------

_DIFF_SHORT: "dict[str, str]" = {
    "BASIC": "BAS",
    "ADVANCED": "ADV",
    "EXPERT": "EXP",
    "MASTER": "MAS",
}
"""进度总览难度节标签短码（定稿节标签槽 130px 宽度约束）。"""


def _conquest_master_stamp(
    master_score, tier_key, *, chu_conquest
) -> "dict[str, object]":
    """制霸格 MASTER 槽盖章（舞萌牌单同构：**合格槽才白罩章**——白罩 =
    MASTER 达成所选档；2705 MASTER AAA 未到 S 曾误加白罩，真机
    2026-12-04）：神档 = AJ/AJC 圆章、银/将 = 白罩评级字、其余 plain。"""
    if master_score is None:
        return {"mode": "plain", "rank_key": None, "circle_key": None}
    if tier_key == "legend":
        circle = chu_conquest.legend_circle_key(master_score)
        if circle is not None:
            return {"mode": "circle_pass", "rank_key": None, "circle_key": circle}
        return {"mode": "plain", "rank_key": None, "circle_key": None}
    if chu_conquest.conquest_achieved(master_score, tier_key):
        return {
            "mode": "rank_pass",
            "rank_key": _rank_file_of(master_score),
            "circle_key": None,
        }
    return {"mode": "plain", "rank_key": None, "circle_key": None}


def _conquest_header_of(query) -> "dict | None":
    """制霸页头 dict（定稿场景②：牌素材相对路径 / 版本 Logo 代序 / 条件行 /
    四难度格留待调用方填计数）；官方牌未出（未知代）→ None 走纯文本。"""
    if query.plate_rel is None:
        return None
    return {
        "plate_rel": query.plate_rel,
        "logo_nn": query.logo_nn,
        "cond_text": query.cond_text,
        "diff_stats": [],
    }


async def _conquest_preview(query, profile: UserGameProfile, *, mode: str) -> None:
    """日服领先代制霸预览（舞萌「未」牌同构，2026-12-04 用户拍板）：国服
    零内容 → 日服视图 **0 完成状态**（不取成绩、不盖达成标志），页头以
    色字纯文本称号（银/金/彩）替代未发放的官方牌。

    中二版本名确定，无需舞萌式占位代替字；先发预览提示再出图。
    """
    from ...core.render.chu import assets as chu_assets
    from ...core.games.chunithm import conquest as chu_conquest
    from ...core.render.chu.tables import _CONQUEST_PROG_COLORS

    jp_rows = await chu_song_service.jp_rows()
    songs: "list[tuple[ChuSongData, dict[ChuDifficulty, ChuChartData]]]" = []
    for row in jp_rows:
        # version_jp = 曲初登场代（歌级，otoge join 口径；谱面级仅 CN 码）
        if row.version_jp != query.version_display:
            continue
        charts = {
            c.difficulty: c
            for c in row.charts
            if not c.is_we and c.difficulty in chu_conquest.MASTER_AND_BELOW
        }
        if ChuDifficulty.MASTER in charts:
            songs.append((row, charts))
    if not songs:
        await UniMessage.text(
            f" 日服曲库也没有 {query.version_display} 的谱面（世代尚未实装）"
        ).finish(at_sender=True)
    songs.sort(
        key=lambda rc: (-(rc[1][ChuDifficulty.MASTER].level_value or 0.0), rc[0].id)
    )
    label = "完成表" if mode == "sheet" else "进度"
    head = (
        f"中二 {query.version_display}{query.tier.char}{label}"
        f"（{query.tier.label} OF · 预览）：{len(songs)} 曲"
    )
    notice = (
        f" 「{query.version_display}」（日服{query.jp_status}世代）官方制霸牌"
        "尚未发放（牌随版本完结隔代发放），图为日服口径预览、不计达成标志"
    )
    await UniMessage.text(notice).send(at_sender=True)

    warm: "list[tuple[int, str | None]]" = []
    if mode == "sheet":
        # 每曲一槽 MASTER 标级分组（与正牌表同构，无章无点纯预览）
        bucket: "dict[str, list[dict]]" = {}
        for row, charts in songs:
            master = charts[ChuDifficulty.MASTER]
            bucket.setdefault(master.level or "-", []).append(
                {
                    "song_id": row.id,
                    "diff_key": "master",
                    "base_frame": True,
                    "mode": "plain",
                    "ds": master.level_value,
                }
            )
            warm.append((row.id, row.image))
        groups = [
            (lv, sorted(cells, key=lambda c: (-(c["ds"] or 0.0), c["song_id"])))
            for lv, cells in sorted(
                bucket.items(), key=lambda kv: _lv_key(kv[0]), reverse=True
            )
        ]
    else:
        # 四难度分节（MAS→BAS 短码）全量谱面清单
        groups = []
        for diff in (
            ChuDifficulty.MASTER,
            ChuDifficulty.EXPERT,
            ChuDifficulty.ADVANCED,
            ChuDifficulty.BASIC,
        ):
            pairs = [
                (r, c) for r, cs in songs for c in cs.values() if c.difficulty == diff
            ]
            pairs.sort(key=lambda rc: (-(rc[1].level_value or 0.0), rc[0].id))
            groups.append(
                (
                    _DIFF_SHORT[diff.name],
                    [
                        {
                            "song_id": r.id,
                            "diff_key": _diff_key(c.difficulty),
                            "base_frame": True,
                            "ds": c.level_value,
                        }
                        for r, c in pairs
                    ],
                )
            )
            warm.extend((r.id, r.image) for r, _ in pairs)
    header = {
        "plate_text": f"{query.tier.label} OF {query.version_display}",
        "plate_tier": query.tier.key,
        "logo_nn": query.logo_nn,
        "cond_text": (
            f"{query.version_display} 全曲 BASIC~MASTER 谱面 "
            f"RANK {query.tier.official_rank}（牌未发放 · 预览不计达成）"
        ),
        "diff_stats": [
            (diff.name, "待实装", _CONQUEST_PROG_COLORS[diff.name.lower()])
            for diff in (
                ChuDifficulty.BASIC,
                ChuDifficulty.ADVANCED,
                ChuDifficulty.EXPERT,
                ChuDifficulty.MASTER,
            )
        ],
    }
    await chu_assets.ensure_jackets(warm)
    png = _try_render(
        _tables_render().render_cover_grid,
        groups,
        title="",
        footer=f"预览 · 共 {len(songs)} 曲（不计达成标志）",
        header=header,
        service=profile.service,
        theme=_default_theme(profile),
    )
    if png is not None:
        await UniMessage.image(raw=_png_bytes(png)).finish(at_sender=True)
    lines = []
    if mode == "sheet":
        for row, charts in songs:
            master = charts[ChuDifficulty.MASTER]
            lines.append(f"MASTER {master.level or '-'}｜{row.id}｜{row.title}｜预览")
    else:
        for diff in (
            ChuDifficulty.MASTER,
            ChuDifficulty.EXPERT,
            ChuDifficulty.ADVANCED,
            ChuDifficulty.BASIC,
        ):
            pairs = sorted(
                (
                    (r, c)
                    for r, cs in songs
                    for c in cs.values()
                    if c.difficulty == diff
                ),
                key=lambda rc: (-(rc[1].level_value or 0.0), rc[0].id),
            )
            lines.append(f"{CHU_DIFF_DISPLAY[diff]} {len(pairs)} 面")
            lines.extend(f"  {c.level or '-'}｜{r.id}｜{r.title}" for r, c in pairs)
    await UniMessage.text(" " + head + "\n" + "\n".join(lines)).finish(at_sender=True)


async def chunithm_conquest(
    query,
    page: int,
    bot,
    session,
    binding: UserBinding,
    profile: UserGameProfile,
    *,
    explicit: bool = False,
) -> None:
    """中二版本制霸完成表（定稿场景②，舞萌牌单完成表同构）：**每曲一槽**
    ——排列/分组/盖章代表取 MASTER 槽，格 = base 中性框 + MASTER 达标
    白罩章（银/将评级字、神 AJ/AJC 圆章）+ 四难度达成点；页头 = 官方牌 +
    四难度逐谱面计数格。

    曲口径 = 官方 MASTER 及以下四难度（ULTIMA/WE 不参与）；头部达成数 =
    四难度全达标曲数（官方制霸语义）。日服领先代（code=None）走
    :func:`_conquest_preview`；批次无曲（国服未实装）点破终止。
    """
    from ...core.render.chu import assets as chu_assets
    from ...core.chunithm_score import cn_rows_of
    from ...core.games.chunithm import conquest as chu_conquest

    if query.is_preview:
        await _conquest_preview(query, profile, mode="sheet")
    tier_key = query.tier.key
    catalog = await chu_song_service.ensure_loaded()
    songs = chu_conquest.conquest_song_entries(cn_rows_of(catalog), query.code)
    songs.sort(
        key=lambda rc: (-(rc[1][ChuDifficulty.MASTER].level_value or 0.0), rc[0].id)
    )
    if not songs:
        await UniMessage.text(
            f" 国服曲库没有 {query.version_display} 批次的谱面，无法统计制霸进度"
        ).finish(at_sender=True)
    score_map = await _score_map_of(binding, profile)
    achieved_songs = 0
    bucket: "dict[str, list[dict]]" = {}
    for row, charts in songs:
        master = charts[ChuDifficulty.MASTER]
        dots = chu_conquest.song_conquest_dots(
            charts, lambda c: _score_of(score_map, row, c), tier_key
        )
        if len(dots) == len(charts) == 4:
            achieved_songs += 1
        master_score = _score_of(score_map, row, master)
        stamp = _conquest_master_stamp(
            master_score, tier_key, chu_conquest=chu_conquest
        )
        bucket.setdefault(master.level or "-", []).append(
            {
                "song_id": row.id,
                "diff_key": "master",
                "base_frame": True,
                "dots": dots,
                **stamp,
                "ds": master.level_value,
            }
        )
    head = (
        f"中二 {query.version_display}{query.tier.char}完成表"
        f"（{query.tier.label} OF）：{achieved_songs}/{len(songs)}"
        f"（{achieved_songs / len(songs):.1%}）"
    )

    # 封面网格：MASTER 标级降序分组（组内 MASTER 定数降序）→ pack → 按页
    # 渲染 + 定稿场景②页头（四难度格 = 逐谱面计数，官方口径）
    groups = [
        (lv, sorted(cells, key=lambda c: (-(c["ds"] or 0.0), c["song_id"])))
        for lv, cells in sorted(
            bucket.items(), key=lambda kv: _lv_key(kv[0]), reverse=True
        )
    ]
    pages = _tables_render().pack_groups(groups)
    header = _conquest_header_of(query)
    if header is not None:
        from ...core.render.chu.tables import _CONQUEST_PROG_COLORS

        diff_stats = []
        for diff in (
            ChuDifficulty.BASIC,
            ChuDifficulty.ADVANCED,
            ChuDifficulty.EXPERT,
            ChuDifficulty.MASTER,
        ):
            pairs = [(r, cs[diff]) for r, cs in songs if diff in cs]
            ach = sum(
                1
                for r, c in pairs
                if chu_conquest.conquest_achieved(_score_of(score_map, r, c), tier_key)
            )
            diff_stats.append(
                (
                    diff.name,
                    f"{ach}/{len(pairs)}",
                    _CONQUEST_PROG_COLORS[diff.name.lower()],
                )
            )
        header["diff_stats"] = diff_stats
        image_of = {row.id: row.image for row, _ in songs}

        async def _warm(idx_list: "list[int]") -> None:
            await chu_assets.ensure_jackets(
                [
                    (c["song_id"], image_of.get(c["song_id"]))
                    for i in idx_list
                    for _, cells in pages[i]
                    for c in cells
                ]
            )

        total = len(pages)
        ratio = (
            f"{query.tier.char}制霸 {achieved_songs}/{len(songs)}"
            f"（{achieved_songs / len(songs):.1%}）"
        )
        await _paged_reply(
            bot,
            session,
            total_pages=total,
            page=page,
            explicit=explicit,
            label=f"{query.version_display}{query.tier.char}完成表",
            count=f"{len(songs)}曲",
            warm=_warm,
            render=lambda i: _try_render(
                _tables_render().render_cover_grid,
                pages[i],
                title="",
                footer=f"第 {i + 1}/{total} 页 · 共 {len(songs)} 曲 · {ratio}",
                header=header,
                service=profile.service,
                theme=_default_theme(profile),
            ),
        )

    lines = []
    for row, charts in songs:
        master = charts[ChuDifficulty.MASTER]
        master_score = _score_of(score_map, row, master)
        dots = chu_conquest.song_conquest_dots(
            charts, lambda c: _score_of(score_map, row, c), tier_key
        )
        mark = "未游玩" if master_score is None else f"{len(dots)}/4"
        lines.append(f"MASTER {master.level or '-'}｜{row.id}｜{row.title}｜{mark}")
    await UniMessage.text(
        _text_page(head, lines, page, hint="第 {page} 页，可带页码翻页")
    ).finish(at_sender=True)


async def chunithm_conquest_progress(
    query, binding: UserBinding, profile: UserGameProfile
) -> None:
    """中二版本制霸进度总览（舞萌牌单 DrawPlateProgress 同构）：官方牌页头
    + 四难度分节（标签 = 难度 已达成/总数）+ 未达成谱面纯封面网格。

    难度节 MASTER→BASIC 殿后序（舞萌牌单 Re:MASTER→Basic 同向）；全部
    达成 → 点破贺辞终止。
    """
    from ...core.render.chu import assets as chu_assets
    from ...core.chunithm_score import cn_rows_of
    from ...core.games.chunithm import conquest as chu_conquest

    if query.is_preview:
        await _conquest_preview(query, profile, mode="progress")
    tier_key = query.tier.key
    catalog = await chu_song_service.ensure_loaded()
    entries = chu_conquest.conquest_entries(cn_rows_of(catalog), query.code)
    if not entries:
        await UniMessage.text(
            f" 国服曲库没有 {query.version_display} 批次的谱面，无法统计制霸进度"
        ).finish(at_sender=True)
    score_map = await _score_map_of(binding, profile)
    diff_order = (
        ChuDifficulty.MASTER,
        ChuDifficulty.EXPERT,
        ChuDifficulty.ADVANCED,
        ChuDifficulty.BASIC,
    )
    achieved = sum(
        1
        for row, chart in entries
        if chu_conquest.conquest_achieved(_score_of(score_map, row, chart), tier_key)
    )
    head = (
        f"中二 {query.version_display}{query.tier.char}进度"
        f"（{query.tier.label} OF）：{achieved}/{len(entries)}"
        f"（{achieved / len(entries):.1%}）"
    )
    if achieved == len(entries):
        await UniMessage.text(
            f" {head} —— {query.version_display} 已全{query.tier.char}制霸！"
        ).finish(at_sender=True)

    header = _conquest_header_of(query)
    if header is not None:
        from ...core.render.chu.tables import _CONQUEST_PROG_COLORS

        diff_stats = []
        groups: "list[tuple[str, list[dict]]]" = []
        warm: "list[tuple[int, str | None]]" = []
        for diff in diff_order:
            charts = [(r, c) for r, c in entries if c.difficulty == diff]
            total = len(charts)
            ach = sum(
                1
                for r, c in charts
                if chu_conquest.conquest_achieved(_score_of(score_map, r, c), tier_key)
            )
            diff_stats.append(
                (diff.name, f"{ach}/{total}", _CONQUEST_PROG_COLORS[diff.name.lower()])
            )
            remaining = [
                {
                    "song_id": r.id,
                    "diff_key": _diff_key(c.difficulty),
                    "base_frame": True,
                    "ds": c.level_value,
                }
                for r, c in sorted(
                    charts, key=lambda rc: (-(rc[1].level_value or 0.0), rc[0].id)
                )
                if not chu_conquest.conquest_achieved(
                    _score_of(score_map, r, c), tier_key
                )
            ]
            # 节标签用难度短码（全名+计数在页头四难度格；定稿标签槽 130px
            # 容不下 "MASTER 0/8" 全名形态）
            groups.append((_DIFF_SHORT[diff.name], remaining))
            warm.extend((r.id, r.image) for r, _ in charts)
        header["diff_stats"] = diff_stats
        await chu_assets.ensure_jackets(warm)
        png = _try_render(
            _tables_render().render_cover_grid,
            groups,
            title="",
            footer=f"共 {len(entries)} 谱面 · {query.tier.char}达成 "
            f"{achieved}/{len(entries)}（{achieved / len(entries):.1%}）",
            header=header,
            service=profile.service,
            theme=_default_theme(profile),
        )
        if png is not None:
            await UniMessage.image(raw=_png_bytes(png)).finish(at_sender=True)

    lines = []
    for diff in diff_order:
        charts = [(r, c) for r, c in entries if c.difficulty == diff]
        ach = sum(
            1
            for r, c in charts
            if chu_conquest.conquest_achieved(_score_of(score_map, r, c), tier_key)
        )
        lines.append(f"{CHU_DIFF_DISPLAY[diff]} {ach}/{len(charts)}")
        lines.extend(
            f"  {c.level or '-'}｜{r.id}｜{r.title}"
            for r, c in sorted(
                charts, key=lambda rc: (-(rc[1].level_value or 0.0), rc[0].id)
            )
            if not chu_conquest.conquest_achieved(_score_of(score_map, r, c), tier_key)
        )
    await UniMessage.text(" " + head + "\n" + "\n".join(lines)).finish(at_sender=True)
