"""表格编排域：评价计划判定、等级条目查询、牌子完成表与进度总览。

被 matchers 的各表格指令 handler 共用；不注册 matcher。
"""

from nonebot.adapters import Bot
from nonebot.exception import FinishedException
from nonebot_plugin_uninfo import Session
from nonebot_plugin_alconna.uniseg import UniMessage

from ...constants import LEVEL_LIST, PLATE_CHARS, DEFAULT_THEME, chart_display_id
from ...core.combo import (
    ComboEmpty,
    goal_of,
    plan_of,
    conds_title,
    combo_chart_entries,
    combo_filtered_scores,
)
from ...core.score import score_service
from ...core.songs import song_service
from ...core.store import UserBinding
from ...core.utils import slow_notice
from ...core.plates import (
    PLATE_KINDS,
    PLATE_CHARS_JP,
    PLATE_LATEST_CHAR,
    PLATE_KIND_ALIAS_CHARS,
    PLATE_FULL_SET_VERSIONS,
    PLATE_LATEST_VERSION_NAME,
    PLATE_VERSION_ALIAS_CHARS,
    version_code_of,
    plate_version_range,
)
from ...core.binding import service_display
from ...core.forward import try_send_forward_session
from ...core.sources import Capability
from ...core.plate_source import collect_plate_entries
from ...core.render.score import (
    SCORE_LIST_PER_PAGE,
    SCORE_LIST_HEAD_HEIGHT,
    DrawScore,
    score_list_page,
    score_list_height,
)
from ...core.render.rating_table import draw_rating_table_cond
from ...core.render.plate_progress import plate_progress_bytes

_LEVEL_ORDER = {lv: i for i, lv in enumerate(LEVEL_LIST)}
"""标级 → 序号（替代循环内 LEVEL_LIST.index 的 O(n) 查找）。"""

# ---- 条件化进度（NB DrawScore 版式移植）几何口径 ----
# 数值均来自 NB 版 DrawScore 版式原值，只许整组对齐上游调整，勿单点改动
_PROGRESS_MIN_ROWS = 4
"""已游玩段最少行数（空段也保留网格占位）。"""
_PROGRESS_PLAYED_PER_ROW = 5
"""已游玩行卡每行槽位数。"""
_PROGRESS_PLAYED_ROW_HEIGHT = 109
"""已游玩行卡单行高度（px）。"""
_PROGRESS_NOTPLAYED_ROW_HEIGHT = 65
"""未游玩网格单行高度（px）。"""
_PROGRESS_NOTPLAYED_PER_ROW = 20
"""未游玩网格每行条数。"""
_PROGRESS_NOTPLAYED_LIMIT = 100
"""三段总览未游玩网格展示条数上限。"""
_PROGRESS_SECTION_HEAD = 140
"""三段总览各段区头高度（px）。"""
_PROGRESS_PLAYED_LIMIT_FULL = 60
"""三段总览仅完成（无未完成/未游玩）时完成段展示上限（NB 同款放宽）。"""
_PROGRESS_PLAYED_LIMIT = 30
"""三段总览完成/未完成段常规展示上限。"""
_WU_PLATE_PAGE_BOUNDARY = "13"
"""舞/霸牌子按等级 13 分界分页（NB 同款）。"""


def _latest_plate_notice() -> str:
    """「未」占位提示（国服日服通用）：非官方牌名，告知对应的具体版本名。"""
    return (
        f" 「未」为占位字：指日服现行版本「{PLATE_LATEST_VERSION_NAME}」"
        "（官方尚未公布该代牌字），非官方牌名"
    )


async def send_paged_cond_table(
    bot: Bot, session: Session, title: str, pngs: "list[bytes]"
) -> None:
    """条件完成表/定数表多页发送：合并转发（首节点纯文本「…表 共n张：」+
    每页一图节点），非 OB11/发送失败降级为多图普通消息。

    ``title`` 调用方拼好（如「术力口·将完成表 共342张：」）；n 为**谱面
    总数**而非页数。转发成功经 FinishedException 终止 handler。
    """
    if await try_send_forward_session(
        bot, [title, *[UniMessage.image(raw=p) for p in pngs]], session
    ):
        raise FinishedException
    msg = UniMessage()
    for png in pngs:
        msg = msg.image(raw=png)
    await msg.finish(at_sender=True)


async def plate_completion_sheet(
    bot,
    session,
    binding,
    version: str,
    kind: str,
    page: int,
    *,
    preview: bool = False,
    explicit: bool = False,
) -> None:
    """完成表（NB DrawPlateTable：底图 + 达成章 + 各槽位计数与进度条）。

    ``preview``（2026-10-05 定案）：国服数据源查日服领先版本（丸/回，含
    「未」= 日服现行代占位）——牌子国服待实装，仅作前瞻：强制日服视图出
    谱面网格，不取成绩、不盖任何达成标志，发图前提示待实装。
    舞/霸双页牌默认**发全两页**（合并转发，首节点按曲计数；2026-10-29）；
    ``explicit``（用户显式带页码）只渲染对应那一页，越界提示共几页
    （范围保护）；其余牌单页单图不变。
    """
    from ...core.render import table_template

    theme = binding.theme or DEFAULT_THEME
    # 数据源门禁先行（未开放牌子能力的源）：与牌子进度总览同语义，避免
    # 「范围内没有谱面」之类的次要文案盖过能力边界提示
    if not score_service.supports(binding.service, Capability.PLATES):
        from ...core.sources import source_of

        raise source_of(binding.service).unsupported(Capability.PLATES)
    # 牌单口径决定曲库视图与版本区间：日服口径（丸/回 等）用日服视图——
    # JP 限定曲在牌范围内，缺了永远差曲（CN 口径维持国服网格不变）；
    # 预览查询同走日服视图（领先牌的曲目只在日服视图里）
    jp = preview or score_service.view_of(binding.service) == "jp"
    songs = await (song_service.jp_all() if jp else song_service.get_all())
    # 底图网格与叠章同一收集（单一事实源 plate_source.collect_plate_entries）：
    # 区间 + 白名单 + 当期新曲受控放行——两口径漂移即全网错位（11876 事故）
    entries, bypass = await collect_plate_entries(songs, version=version, jp=jp)
    if not entries:
        await UniMessage.text(" 该牌子范围内没有谱面").finish(at_sender=True)
    if preview:
        # 预览不取成绩：无章可盖（牌子待实装，达成本就无从谈起），还省一次
        # 全量成绩拉取
        scores = []
    else:
        scores = (
            await score_service.get_scores_all(binding, notify_slow=slow_notice())
        ).scores
    notice = ""
    if preview:
        if version == PLATE_LATEST_CHAR:
            notice = (
                f" 「未」为占位字：指日服现行版本「{PLATE_LATEST_VERSION_NAME}」，"
                "牌子国服待实装，图为完成表预览、不计达成标志"
            )
        else:
            notice = (
                f" 「{version}{kind}」牌子国服待实装，"
                "图为日服口径完成表预览、不计达成标志"
            )
    elif version == PLATE_LATEST_CHAR:
        notice = _latest_plate_notice()
    if notice:
        await UniMessage.text(notice).send(at_sender=True)
    # 舞/霸双页（底图固定两页）：默认发全（合并转发）；显式页码只渲对应页。
    # 范围保护：单页牌页码 >1、舞/霸页码 >2 一律提示范围（旧行为是读不到
    # 底图报「生成失败」）
    is_wu = version in PLATE_FULL_SET_VERSIONS
    total_pages = 2 if is_wu else 1
    if page > total_pages:
        await UniMessage.text(
            f" {version}{kind}完成表共 {total_pages} 页，页码超出范围"
        ).finish(at_sender=True)
    if explicit:
        render_pages: "tuple[int, ...]" = (page,)
    else:
        render_pages = (1, 2) if is_wu else (1,)
    pngs = []
    for p in render_pages:
        png = await table_template.draw_plate_table_with_fallback(
            version,
            kind,
            scores,
            entries,
            page=p,
            song_service=song_service,
            jp=jp,
            theme=theme,
            bypass=bypass,
        )
        if png is not None:
            pngs.append(png)
    if not pngs:
        await UniMessage.text(" 完成表底图生成失败，请稍后再试").finish(at_sender=True)
    if len(pngs) == 1:
        await UniMessage.image(raw=pngs[0]).finish(at_sender=True)
    # 首节点计数按曲（底图一格一曲，同曲 Master/Re:MASTER 合并一槽），与
    # 图内总数（len(song_level) 按曲）同口径
    total = len({song.id for song, _ in entries})
    await send_paged_cond_table(
        bot, session, f"{version}{kind}完成表 共{total}张：", pngs
    )


async def plate_progress_overview(
    binding, plates, version: str, kind: str, page: int
) -> None:
    """进度总览（NB DrawPlateProgress 版式总览图）。"""
    # 范围保护与完成表入口同口径：舞/霸两页，页码越界提示而非静默截断
    is_wu_plate = version in PLATE_FULL_SET_VERSIONS
    if page > (2 if is_wu_plate else 1):
        await UniMessage.text(
            f" {version}{kind}进度总览共 {2 if is_wu_plate else 1} 页，页码超出范围"
        ).finish(at_sender=True)
    cleared_plates = await plates.get_cleared()
    remained = await plates.get_remained()

    # song_id → (song, 剩余槽集, 达成槽集)；remained ∪ cleared = 牌子范围内全部曲
    info: dict[int, tuple] = {}
    for p in remained:
        info[p.song.id] = (p.song, set(p.levels), set())
    for p in cleared_plates:
        if p.song.id in info:
            info[p.song.id][2].update(p.levels)
        else:
            info[p.song.id] = (p.song, set(), set(p.levels))

    is_wu = version in PLATE_FULL_SET_VERSIONS
    slot_count = 5 if is_wu else 4
    # 未达成谱面取侧按版本区间（2026-10-11 类型门槛移除后，同曲可能以 SD 或
    # DX 条目进牌，主类型不能再当取侧依据）；区间外的谱面（他牌条目）不取
    jp = score_service.view_of(binding.service) == "jp"
    rng = plate_version_range(version, jp=jp)
    slot_total = [0] * slot_count
    slot_cleared = [0] * slot_count
    remained_by_slot: list[list[tuple[int, int, float, str]]] = [
        [] for _ in range(slot_count)
    ]
    completed_count = 0
    for song, remaining, cleared_l in info.values():
        if not remaining:
            completed_count += 1
        for li in remaining | cleared_l:
            if li.value < slot_count:
                slot_total[li.value] += 1
        for li in cleared_l:
            if li.value < slot_count:
                slot_cleared[li.value] += 1
        for li in remaining:
            d = next(
                (
                    x
                    for x in song.get_difficulties()
                    if x.level_index == li
                    and rng is not None
                    and (code := version_code_of(x)) is not None
                    and rng[0] <= code <= rng[1]
                ),
                None,
            )
            if d is not None:
                remained_by_slot[li.value].append(
                    (chart_display_id(song, d), li.value, d.level_value, d.level)
                )
    for slot in remained_by_slot:
        slot.sort(key=lambda x: -x[2])

    # 槽节倒序（Re:MASTER → Basic，NB 同款）；舞/霸按等级 13 分界分页（NB 同款）
    boundary = _LEVEL_ORDER[_WU_PLATE_PAGE_BOUNDARY]
    slots = []
    for li in range(slot_count):
        items_full = remained_by_slot[li]
        if is_wu:
            if page <= 1:
                items = [it[:3] for it in items_full if _LEVEL_ORDER[it[3]] >= boundary]
            else:
                items = [it[:3] for it in items_full if _LEVEL_ORDER[it[3]] < boundary]
        else:
            items = [it[:3] for it in items_full]
        slots.append(
            {
                "level_index": li,
                "cleared": slot_cleared[li],
                "total": slot_total[li],
                "items": items,
            }
        )
    slots = slots[::-1]
    service = service_display(binding)
    theme = binding.theme or DEFAULT_THEME
    png = plate_progress_bytes(
        version,
        kind,
        service=service,
        slots=slots,
        total_count=len(info),
        completed_count=completed_count,
        theme=theme,
    )
    if version == PLATE_LATEST_CHAR:
        # 「未」非官方牌名：进度总览同完成表，发图前告知具体版本名
        await UniMessage.text(_latest_plate_notice()).send(at_sender=True)
    await UniMessage.image(raw=png).finish(at_sender=True)


# ---------------------------------------------------------------- 条件化进度/分数列表

_PLATE_KIND_CHARS = frozenset((*PLATE_KINDS, *PLATE_KIND_ALIAS_CHARS))
"""牌种字符集（含繁体/和制；形状检测用）。"""

_PLATE_SHAPE_VERSION = frozenset(
    f"{PLATE_CHARS}{PLATE_CHARS_JP}{PLATE_VERSION_ALIAS_CHARS}{PLATE_LATEST_CHAR}"
)
"""版本字字符集（CN∪JP 牌单 + 繁体/和制 + 现行代占位「未」；形状检测不分
数据源，口径合法性由 matchers 经 ``plate_in_roster`` 按绑定数据源收口）。"""


def plate_shape(text: str) -> "tuple[str, str] | None":
    """条件串的**牌组合形状**：(版本字, 牌种字)。

    只判形状不判合法性——「真将进度」这类用户显然想要牌子的输入保持旧
    拒绝文案（牌单点破），只有非牌形状的文本才继续条件分解管线。合法性
    由调用方经 :func:`is_valid_plate` 校验。
    """
    if not text:
        return None
    if text.endswith("舞舞"):
        ver, kind = text[:-2], "舞舞"
    elif (kind := text[-1:]) in _PLATE_KIND_CHARS:
        ver = text[:-1]
    else:
        return None
    if not ver or any(ch not in _PLATE_SHAPE_VERSION for ch in ver):
        return None
    return ver, kind


async def combo_progress_card(
    binding, conds, cond_text: str, category: str | None, page: int
) -> None:
    """条件化进度（版式泛化，NB draw_plan/draw_category 同布局）。

    条件 → 谱面集（core.combo 选谱启发式，karenbot-combo-notes.md §5）→
    逐谱面按玩家成绩盖章分三段（已完成/未完成/未游玩）；判型由条件集推导
    （:func:`plan_of`，无达标型条件 → 达成率 ≥80% 评级章）。
    """
    entries = await combo_chart_entries(conds, binding)
    if isinstance(entries, ComboEmpty):
        await UniMessage.text(f" {entries.message}").finish(at_sender=True)
    scores = await score_service.get_scores_all(binding, notify_slow=slow_notice())
    score_map = {(s.id, s.type, s.level_index): s for s in scores.scores}
    checker, _plan, kind = plan_of(conds)

    completed: list = []
    unfinished: list = []
    notplayed: list[tuple[int, int, float]] = []
    for song, d in entries:
        sc = score_map.get((song.id, d.type, d.level_index))
        if sc is None:
            # 未游玩网格显示游戏内 per-type id（DX 曲 10231 形状，NB 同款）
            notplayed.append(
                (chart_display_id(song, d), d.level_index.value, d.level_value)
            )
        elif checker(sc.achievements, sc.fc, sc.fs):
            completed.append(sc)
        else:
            unfinished.append(sc)
    total = len(completed) + len(unfinished) + len(notplayed)
    if total == 0:
        await UniMessage.text(" 没有符合条件的谱面").finish(at_sender=True)

    # NB 排序：按计划类型取值降序（fc/fs 枚举值越大越好，rate 按达成率）
    def _sort_key(sc):
        if kind == "rate":
            return sc.achievements or 0
        if kind == "fc":
            return sc.fc.value if sc.fc else -1
        return sc.fs.value if sc.fs else -1

    completed.sort(key=_sort_key, reverse=True)
    unfinished.sort(key=_sort_key, reverse=True)
    notplayed.sort(key=lambda x: x[2], reverse=True)

    service = service_display(binding)

    theme = binding.theme or DEFAULT_THEME

    def played_rows(count: int) -> int:
        return max(_PROGRESS_MIN_ROWS, -(-count // _PROGRESS_PLAYED_PER_ROW))

    if category is None:
        # 三段总览（展示上限语义对齐 NB：仅完成时放宽）
        comp_limit = (
            _PROGRESS_PLAYED_LIMIT_FULL
            if not unfinished and not notplayed
            else _PROGRESS_PLAYED_LIMIT
        )
        c_y = (
            played_rows(len(completed[:comp_limit])) * _PROGRESS_PLAYED_ROW_HEIGHT
            + _PROGRESS_SECTION_HEAD
        )
        u_y = (
            played_rows(len(unfinished[:_PROGRESS_PLAYED_LIMIT]))
            * _PROGRESS_PLAYED_ROW_HEIGHT
            + _PROGRESS_SECTION_HEAD
        )
        shown_notplayed = notplayed[:_PROGRESS_NOTPLAYED_LIMIT]
        n_y = (
            max(
                _PROGRESS_MIN_ROWS,
                -(-len(shown_notplayed) // _PROGRESS_NOTPLAYED_PER_ROW),
            )
            * _PROGRESS_NOTPLAYED_ROW_HEIGHT
            + _PROGRESS_SECTION_HEAD
        )
        card = DrawScore(150 + c_y + u_y + n_y, service=service, theme=theme)
        # 条件形态文案：level=规范化条件串（评级档大写）、plan 后缀置空
        # （避免「14+sss+SSSP」连串）、页脚达标线=条件 label（SSS+ 而非
        # 枚举名 SSSP）
        png = card.draw_plan(
            conds_title(conds) or cond_text,
            completed,
            c_y,
            unfinished,
            u_y,
            notplayed,
            "",
            comp_limit,
            goal=goal_of(conds),
        )
    elif category in ("已完成", "未完成"):
        data = completed if category == "已完成" else unfinished
        total_pages, real = score_list_page(len(data), page)
        display = data[(real - 1) * SCORE_LIST_PER_PAGE : real * SCORE_LIST_PER_PAGE]
        y_size = played_rows(len(display)) * _PROGRESS_PLAYED_ROW_HEIGHT
        card = DrawScore(240 + y_size + 120, service=service, theme=theme)
        png = card.draw_category(
            "completed" if category == "已完成" else "unfinished",
            data,
            real,
            total_pages,
        )
    else:
        y_size = (
            max(_PROGRESS_MIN_ROWS, -(-len(notplayed) // _PROGRESS_NOTPLAYED_PER_ROW))
            * _PROGRESS_NOTPLAYED_ROW_HEIGHT
        )
        card = DrawScore(max(240 + y_size + 120, 600), service=service, theme=theme)
        png = card.draw_category("notplayed", notplayed)
    await UniMessage.image(raw=png).finish(at_sender=True)


async def combo_score_list_card(binding, conds, cond_text: str, page: int) -> None:
    """条件化分数列表（行卡版式泛化，80/页）：条件 → 成绩集（键集全量
    过滤、无选谱收缩），按达成率降序分页。"""
    filtered = await combo_filtered_scores(conds, binding, notify_slow=slow_notice())
    if isinstance(filtered, ComboEmpty):
        await UniMessage.text(f" {filtered.message}").finish(at_sender=True)
    matched = sorted(filtered, key=lambda s: s.achievements or 0, reverse=True)
    if not matched:
        await UniMessage.text(" 没有找到符合条件的成绩").finish(at_sender=True)
    end_page, real = score_list_page(len(matched), page)
    # NB 高度公式已下沉 core（pc 列表等第三方扩展共用）
    plc = score_list_height(len(matched), real, end_page)
    service = service_display(binding)
    theme = binding.theme or DEFAULT_THEME
    card = DrawScore(SCORE_LIST_HEAD_HEIGHT + plc, service=service, theme=theme)
    png = card.draw_score_list(cond_text, matched, real, end_page)
    await UniMessage.image(raw=png).finish(at_sender=True)


async def cond_table_reply(
    bot: Bot,
    session: Session,
    binding: UserBinding,
    *,
    parsed,
    cond_text: str,
    suffix: str,
    page: int,
    explicit: bool,
) -> None:
    """定数表/完成表渲染编排（progress_cmd 表格分支单源，自 matchers 平移）。

    条目拉取 → 表头组装 → 定数表（单等级文件底图 / 跨等级条件分页）→
    完成表（lv15 三列大图 / 单等级文件底图 / 跨等级分页合并转发）。
    条目/歧义/适用矩阵与「进度」分支由调用方（matchers.progress_cmd）
    先行处理；``explicit``：用户显式带页码 → 分页表只渲对应页（默认发全）。
    """
    from ...core.combo import CondType
    from ...core.render import table_template

    entries = await combo_chart_entries(parsed, binding)
    if isinstance(entries, ComboEmpty):
        await UniMessage.text(f" {entries.message}").finish(at_sender=True)

    # 表头 = 规范化 label 串（评级档大写等，QoL：s 强制大写）
    header = conds_title(parsed) or cond_text

    # 日服视图禁用国服预渲染文件底图（网格=国服全量谱面，与日服曲集不一致
    # → 盖章错位/曲集缺漏）：单等级表按 entries 现算（不落盘，条件版同口径）
    use_file = score_service.view_of(binding.service) != "jp"
    theme = binding.theme or DEFAULT_THEME

    if suffix == "定数表":
        # 单等级条件走文件底图 + Level. 前缀（收编等价；页码无页概念，忽略）
        if len(parsed) == 1 and parsed[0].ctype is CondType.LEVEL:
            png = await table_template.rating_table_text_bytes(
                parsed[0].value, entries, use_file=use_file, theme=theme
            )
            await UniMessage.image(raw=png).finish(at_sender=True)
        # 跨等级条件分页（40 行/页）：显式页码只渲对应页（越界提示范围），
        # 默认发全（合并转发，单页时单图）
        pages = table_template.cond_table_page_groups(entries)
        total = len(pages)
        if page > total:
            await UniMessage.text(f" {header}定数表共 {total} 页，页码超出范围").finish(
                at_sender=True
            )
        if explicit:
            png = await table_template.rating_table_cond_text_page_bytes(
                pages[page - 1], header, idx=page - 1, total=total, theme=theme
            )
            await UniMessage.image(raw=png).finish(at_sender=True)
        pngs = [
            await table_template.rating_table_cond_text_page_bytes(
                pg, header, idx=i, total=total, theme=theme
            )
            for i, pg in enumerate(pages)
        ]
        if len(pngs) == 1:
            await UniMessage.image(raw=pngs[0]).finish(at_sender=True)
        await send_paged_cond_table(
            bot, session, f"{header}定数表 共{len(entries)}张：", pngs
        )

    # 完成表：单等级条件优先文件底图（同速同像素），lv15 单条件走既有三列
    # 大图管线；其余条件现算底图。checker 驱动盖章三态背景（QoL）
    checker, plan_word, _ = plan_of(parsed)
    plan = plan_word if plan_word in ("fc", "fcp", "ap", "fs", "fdx", "fsp") else None
    scores = await score_service.get_scores_all(binding, notify_slow=slow_notice())
    level_conds = [c for c in parsed if c.ctype is CondType.LEVEL]
    # 恰一个等级条件且无其他谱面条件 → 等价旧「<等级>完成表」，走文件底图
    other_chart = [
        c for c in parsed if c.chart is not None and c.ctype is not CondType.LEVEL
    ]
    single_level = (
        level_conds[0].value if len(level_conds) == 1 and not other_chart else None
    )
    if single_level == "15":
        png = await table_template.draw_rating_table_with_fallback(
            "15",
            plan,
            scores.scores,
            entries,
            theme=theme,
            song_service=song_service,
            checker=checker,
            use_file=use_file,
        )
        if png is None:
            await UniMessage.text(" 完成表底图生成失败，请稍后再试").finish(
                at_sender=True
            )
        await UniMessage.image(raw=png).finish(at_sender=True)

    # 跨等级条件：等级组整组分页渲染（40 行/页），单页输出与既往逐像素一致；
    # 默认发全（合并转发，首节点纯文本计数），失败降级多图直发；显式页码
    # 只渲对应页（越界提示范围）。单等级条件（14+sss+完成表 等）不走此路：
    # 底图为定数节文件底图，仅跨等级条件（single_level=None）为标级大类
    if single_level is not None:
        im = await table_template.rating_table_base_image(
            entries, single_level, use_file=use_file, theme=theme
        )
        png = draw_rating_table_cond(
            im,
            plan,
            scores.scores,
            entries,
            # 单等级表头 = Level. 前缀 + 等级（「Level. xx」整段日文字体口径，
            # 2026-10-01）；条件版 = 规范化条件串，无前缀。表型说明「完成表」
            # 由渲染层补并整体居中
            header_text=single_level,
            header_prefix="Level.",
            theme=theme,
            checker=checker,
            by_level=False,
        )
        if png is None:
            await UniMessage.text(" 完成表底图生成失败，请稍后再试").finish(
                at_sender=True
            )
        await UniMessage.image(raw=png).finish(at_sender=True)

    pages = table_template.cond_table_page_groups(entries)
    total = len(pages)
    if page > total:
        await UniMessage.text(f" {header}完成表共 {total} 页，页码超出范围").finish(
            at_sender=True
        )
    render_idx = [page - 1] if explicit else range(total)
    pngs = []
    for idx in render_idx:
        page_groups = pages[idx]
        page_entries = [pair for charts in page_groups.values() for pair in charts]
        im = await table_template.rating_table_base_image(
            page_entries, None, use_file=use_file, theme=theme
        )
        pngs.append(
            draw_rating_table_cond(
                im,
                plan,
                scores.scores,
                page_entries,
                header_text=header,
                header_prefix=None,
                theme=theme,
                checker=checker,
                by_level=True,
                suffix=("完成表" if total == 1 else f"完成表 {idx + 1}/{total}"),
            )
        )
    if len(pngs) == 1:
        await UniMessage.image(raw=pngs[0]).finish(at_sender=True)
    await send_paged_cond_table(
        bot, session, f"{header}完成表 共{len(entries)}张：", pngs
    )
