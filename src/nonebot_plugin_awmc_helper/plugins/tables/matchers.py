"""表格指令入口：定数表 / 完成表 / 进度 / 牌子 / 分数列表 / 底图更新。"""

from collections.abc import Callable, Awaitable

from nonebot import on_regex, on_command, on_fullmatch
from nonebot.rule import Rule
from nonebot.params import RegexGroup
from nonebot.adapters import Bot, Event
from nonebot.permission import SUPERUSER
from nonebot_plugin_uninfo import Session, UniSession
from nonebot_plugin_alconna.uniseg import UniMessage

from . import chu as chu_table
from .sheet import (
    plate_shape,
    cond_table_reply,
    combo_progress_card,
    combo_score_list_card,
    plate_completion_sheet,
    plate_progress_overview,
)
from ...core.help import CommandSpec, help_registry
from ...core.combo import (
    OutputKind,
    ComboAmbiguity,
    parse_combo,
    inapplicable,
    ensure_designer_rules,
)
from ...core.score import UserScoreError, score_service
from ...core.songs import song_service
from ...core.utils import parse_page, slow_notice, handle_errors, run_with_progress
from ...core.plates import (
    norm_plate,
    is_valid_plate,
    plate_in_roster,
    plate_kinds_hint,
    plate_roster_hint,
    plate_is_jp_leading,
)
from ...core.binding import (
    at_tolerant,
    query_binding,
    strip_at_segments,
    peek_query_binding_game,
    resolve_query_binding_game,
)
from ...core.sources import Capability
from ...core.render.tools import text_image_bytes
from ...core.chunithm_score import strip_chu_cond_head, prepare_chu_combo_env
from ...core.games.chunithm import combo as chu_combo
from ...core.games.chunithm import conquest as chu_conquest
from ...core.games.protocol import GAME_MAIMAI, GAME_CHUNITHM
from ...core.games.registry import (
    CHU_GATE,
    MAI_GATE,
    GAME_PREFIX_HEADS,
    game_gate,
    group_game_enabled,
    resolve_session_game,
)


async def _not_chu_game_prefixed(event: Event) -> bool:
    """「chu/chunithm + 空白」开头让给中二定数表 matcher（多游戏 C1）。

    「中二」不排除——舞萌侧「中二定数表」「中二 13定数表」是既有 combo
    类别语义（D13 零破坏）；中二游戏前缀用 chu/chunithm 穿透（词表边界
    规则：与舞萌既有语义冲突的形态不识别，core.games.registry）。
    """
    text = event.get_plaintext().lstrip().lower()
    return not (text.startswith("chu ") or text.startswith("chunithm "))


# 表格条件化统一入口（条件化收编，karenbot-combo-notes.md §12.2：定数表/
# 完成表尾缀并入，触发文本逐字不变；类别词/页码为尾缀附带参数）
progress_cmd = on_regex(
    at_tolerant(
        r"^(.+?)(已完成|未完成|未游玩|未开始)?(进度|完成表|定数表)\s?([0-9]+)?$"
    ),
    block=True,
    rule=Rule(_not_chu_game_prefixed),
)
# 中二定数表穿透入口（D3 显式前缀单次执行）：仅「chu/chunithm + 空白」
# 形态（无既有舞萌语义冲突）；条件可选（标级/定数/分类版本等，Q73 条件化），
# handler 内解析；页码显式携带时只渲该页
chunithm_ds_table_cmd = on_regex(
    r"^(?:chunithm|chu)\s+[·・]?\s*(.*?)定数表\s?([0-9]+)?$", block=True
)
# 分数列表（双游戏分派；Q78③ 指令名对齐舞萌，2026-12-05）：显式
# 「chu/chunithm/mai/maimai + 空白」头按该游戏执行（D3 穿透）；「中二/舞萌」
# 紧贴前缀不识别（舞萌侧既有类别条件语义，D13——同 _not_chu_game_prefixed）
score_list_cmd = on_regex(
    at_tolerant(r"^((?i:chunithm|chu|maimai|mai)\s+)?(.*?)分数列表\s?([0-9]+)?$"),
    block=True,
    rule=game_gate(GAME_MAIMAI, GAME_CHUNITHM),
)
# 「成绩列表」= 中二态 C3 起的旧指令名，保留为别名（零破坏）
chu_score_list_cmd = on_regex(
    at_tolerant(r"^(.+?)成绩列表\s?([0-9]+)?$"), block=True, rule=CHU_GATE
)

plate_help = on_fullmatch("牌子条件", block=True, rule=MAI_GATE)
# priority=0：条件化表格 matcher（priority=1 的 `(.+?)(完成表|定数表)` 万能
# 捕获在同层先注册先跑，会吞掉「更新完成表」——「更新」的单字解析曾命中
# newness 条件；提权后 permission 不满足时非阻塞跳过，不误伤普通用户
update_rating = on_command(
    "更新定数表", permission=SUPERUSER, block=True, priority=0, rule=MAI_GATE
)
update_plate = on_command(
    "更新完成表", permission=SUPERUSER, block=True, priority=0, rule=MAI_GATE
)


@chunithm_ds_table_cmd.handle()
@handle_errors()
async def _(
    bot: Bot,
    session: Session = UniSession(),
    event: Event | None = None,
    groups: tuple = RegexGroup(),
):
    """中二定数表穿透：显式 chu/chunithm 前缀按中二执行（D3），双态一致。
    图片 = 纯曲库封面网格，**不设绑定门禁**（Q73）；成绩只用于文本降级
    染色，有查询凭据时 best-effort 拉取。群关中二静默（D9）。"""
    if not await group_game_enabled(session, GAME_CHUNITHM):
        return
    cond_text, page_raw = groups
    if not cond_text.strip():
        await UniMessage.text(chu_table.USAGE).finish(at_sender=True)
    binding, profile = await peek_query_binding_game(session, event, GAME_CHUNITHM)
    await chu_table.chunithm_ds_table(
        cond_text,
        parse_page(page_raw),
        bot,
        session,
        binding,
        profile,
        explicit=bool(page_raw),
    )


async def _chu_score_list(
    session: Session, event: "Event | None", cond_text: str, page: int
):
    """中二分数列表（「成绩列表」别名同入口）：全量（空条件 /「chu/中二」头）
    / 条件化（东方分数列表等）。条件解析同条件组合查询（静默口径一致——
    零条件/纯数字/未识别汉字不回话）；@代查经 resolve_query_binding_game（D11）。"""
    clean = strip_chu_cond_head(cond_text).strip()
    if clean in ("", "chu", "chunithm"):  # 「chu/中二 分数列表」= 全量
        conds = []
    else:
        await prepare_chu_combo_env()
        conds = chu_combo.parse_chu_combo(clean)
        if conds is None:
            return
    binding, profile = await resolve_query_binding_game(
        session, event, GAME_CHUNITHM, unbound_hint="对方尚未绑定中二查分器，无法代查"
    )
    await chu_table.chunithm_score_list(conds, page, binding, profile)


@chu_score_list_cmd.handle()
@handle_errors("查询失败", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    groups: tuple = RegexGroup(),
):
    """「成绩列表」别名（中二态旧名，C3）：转入双游戏分数列表的中二链。"""
    cond_text, page_raw = groups
    await _chu_score_list(session, event, cond_text, parse_page(page_raw))


def _parse_chu_cond(cond_text: str):
    """中二表格条件解析（中文尾缀语境：裸数字/裸小数即条件）；静默口径与
    条件50一致（None = 零条件/纯数字外闲聊）。"""
    return chu_combo.parse_chu_combo(
        strip_at_segments(cond_text).strip(), numeric_level=True
    )


@progress_cmd.handle()
@handle_errors("生成表格失败", except_with_message=(UserScoreError,))
async def _(
    bot: Bot,
    event: Event | None = None,
    groups: tuple = RegexGroup(),
    session: Session = UniSession(),
):
    """条件化表格（进度/完成表/定数表统一入口，条件化收编
    karenbot-combo-notes.md §12.2）：

    牌组合文本经形状回认走牌子专用渲染（非法牌保持旧拒绝文案）；完成表/
    定数表的单等级条件走文件底图与既有版式（收编等价 + 同速），其余条件
    底图现算（不缓存，2026-09-30 拍板）；超 40 行按等级组分页合并转发
    （2026-10-27，首节点纯文本计数）。
    """

    cond_text, category, suffix, page_raw = groups
    page = parse_page(page_raw)
    # 复用指令按当前游戏分派（D3/D5）：中二态定数表（C3 成绩染色）/完成表/
    # 版本进度；牌子为舞萌语义中二静默（牌子组合回认仅舞萌分支）
    if await resolve_session_game(session, None) == GAME_CHUNITHM:
        # 中二态「中二15定数表」字面语义（Q70 分派原则覆盖条件面）：剥
        # 「中二/中二节奏」头按中二执行；舞萌态保留类别 combo 语义（D13）
        chu_text = strip_chu_cond_head(cond_text)
        if suffix == "定数表":
            # 纯曲库路径免绑定（Q73）：不建行、不门禁，成绩仅作文本降级染色
            opt_binding, opt_profile = await peek_query_binding_game(
                session, event, GAME_CHUNITHM
            )
            await chu_table.chunithm_ds_table(
                chu_text,
                page,
                bot,
                session,
                opt_binding,
                opt_profile,
                explicit=bool(page_raw),
            )
            return
        binding, profile = await resolve_query_binding_game(
            session,
            event,
            GAME_CHUNITHM,
            unbound_hint="对方尚未绑定中二查分器，无法代查",
        )
        # 显式页码 = 只渲对应页（Q74 对齐舞萌翻页模型）；默认发全（合并转发）
        explicit = bool(page_raw)
        if suffix == "完成表":
            # 制霸形状回认（版本字必带，如「X-VERSE银完成表」；日服领先代
            # xversex/mate = 预览查询）；未命中走既有条件链（「13sss完成表」
            # 等零回归）
            chu_clean = strip_at_segments(chu_text)
            query = chu_conquest.parse_conquest_query(chu_clean)
            if query is not None:
                await chu_table.chunithm_conquest(
                    query, page, bot, session, binding, profile, explicit=explicit
                )
            conds = _parse_chu_cond(chu_text)
            if conds is not None:
                await chu_table.chunithm_sheet(
                    conds, page, bot, session, binding, profile, explicit=explicit
                )
        elif suffix == "进度":
            query = chu_conquest.parse_conquest_query(strip_at_segments(chu_text))
            if query is not None:
                await chu_table.chunithm_conquest_progress(query, binding, profile)
            clean = strip_at_segments(chu_text).strip()
            conds = (
                []  # 「版本进度/全进度/中二进度」= 全库分区
                if clean in ("", "版本", "全", "chu", "chunithm")
                else _parse_chu_cond(chu_text)
            )
            if conds is not None:
                # 分类段（Q74 对齐舞萌）：已完成/未完成 = 行卡分数列表 80/页，
                # 未游玩/未开始 = 封面网格分页
                await chu_table.chunithm_progress(
                    conds,
                    category,
                    page,
                    bot,
                    session,
                    binding,
                    profile,
                    explicit=explicit,
                )
        return
    await ensure_designer_rules()

    # 牌形状回认：进度（无类别）与完成表；定数表无牌子语义不回认
    if suffix != "定数表" and category is None:
        shape = plate_shape(cond_text)
        if shape is not None:
            version, kind = norm_plate(shape[0]), norm_plate(shape[1])
            if not is_valid_plate(version, kind):
                await UniMessage.text(
                    f" 没有找到「{version}{kind}」牌子。{plate_kinds_hint(version)}"
                ).finish(at_sender=True)
            # 牌单口径限制（2026-10-04 定案）：真实存在的牌子还要落在绑定
            # 数据源的可查牌单内——国服 ≤ current_version（回，舞萌DX2027）、
            # 日服 ≤ CiRCLE PLUS（回，current_version_jp 前一枚举成员）；「未」为
            # 现行代占位的日服 latest 特殊查询（plate_in_roster 内特判放行，
            # 不进口径提示文案）。国服查「未」仅完成表降级为预览放行
            # （sheet 侧强制日服视图、不计达成），进度总览维持拒绝。丸/回
            # 已随国服 2027 实装，走正常国服查询。
            binding = await query_binding(session, event)
            jp = score_service.view_of(binding.service) == "jp"
            preview = not jp and suffix == "完成表" and plate_is_jp_leading(version)
            if not plate_in_roster(version, jp=jp) and not preview:
                await UniMessage.text(
                    f" 没有找到「{version}{kind}」牌子。{plate_roster_hint(jp)}"
                ).finish(at_sender=True)
            if suffix == "进度":
                plates = await score_service.get_plates(
                    binding, f"{version}{kind}", notify_slow=slow_notice()
                )
                await plate_progress_overview(binding, plates, version, kind, page)
            else:
                await plate_completion_sheet(
                    bot,
                    session,
                    binding,
                    version,
                    kind,
                    page,
                    preview=preview,
                    explicit=bool(page_raw),
                )
            return

    # 中文尾缀（进度/完成表/定数表）排除纯数字闲聊，裸数字等级/定数一律
    # 放行（定案口径：级/定数必带仅限数字尾缀 50/40；曾把进度语境排除在
    # 外——14+sss+进度 的「14+」被丢弃，整表退化为纯 sss+ 过滤）
    # explicit：用户显式带页码 → 分页表只渲对应页（默认发全）
    explicit = bool(page_raw)
    parsed = parse_combo(cond_text, numeric_level=True)
    if parsed is None:
        return
    if isinstance(parsed, ComboAmbiguity):
        await UniMessage.text(f" {parsed.message}").finish(at_sender=True)
    output = OutputKind.DS_TABLE if suffix == "定数表" else OutputKind.TABLE
    if bad := inapplicable(parsed, output):
        await UniMessage.text(
            f" {'、'.join(c.label for c in bad)} 不适用于{suffix}"
        ).finish(at_sender=True)

    binding = await query_binding(session, event)
    if suffix == "进度":
        await combo_progress_card(binding, parsed, cond_text, category, page)
        return

    await cond_table_reply(
        bot,
        session,
        binding,
        parsed=parsed,
        cond_text=cond_text,
        suffix=suffix,
        page=page,
        explicit=explicit,
    )


@score_list_cmd.handle()
@handle_errors("查询失败", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    groups: tuple = RegexGroup(),
):
    """条件化分数列表（双游戏分派，80/页）：显式 chu/mai 头按该游戏执行
    （D3 穿透；群关该游戏时静默，D9），否则按会话生效游戏——舞萌 = 条件 →
    成绩集达成率降序，中二 = 全量/条件化分数降序。"""
    head, cond_text, page_raw = groups
    page = parse_page(page_raw)
    game = await resolve_session_game(session, None)
    if head:
        explicit = GAME_PREFIX_HEADS[head.strip().lower()]
        if explicit == game:
            # 同游戏态保持原条件串：「chu 紫分数列表」等解构口径与旧名一致
            cond_text = head + cond_text
        else:
            game = await resolve_session_game(session, explicit)
            if game != explicit:
                return
    if game == GAME_CHUNITHM:
        await _chu_score_list(session, event, cond_text, page)
        return
    binding = await query_binding(session, event)
    await ensure_designer_rules()
    parsed = parse_combo(cond_text, numeric_level=True)
    if parsed is None:
        return
    if isinstance(parsed, ComboAmbiguity):
        await UniMessage.text(f" {parsed.message}").finish(at_sender=True)
    if bad := inapplicable(parsed, OutputKind.SCORE_LIST):
        await UniMessage.text(
            f" {'、'.join(c.label for c in bad)} 不适用于分数列表"
        ).finish(at_sender=True)
    await combo_score_list_card(binding, parsed, cond_text, page)


@plate_help.handle()
@handle_errors()
async def _():
    from ...constants import PLATE_KIND_ZH

    lines = ["牌子达成条件说明："]
    lines += [f"{kind}：{desc}" for kind, desc in PLATE_KIND_ZH.items()]
    lines.append("舞/霸：旧作（含 Re:MASTER 单列）全曲谱面")
    png = text_image_bytes("\n".join(lines))
    await UniMessage.image(raw=png).finish(at_sender=True)


async def _run_template_update(
    notice: str,
    refresh: Callable[[], Awaitable[tuple[int, list[str]]]],
    done_fmt: str,
) -> None:
    """「更新定数表/完成表」双胞胎 handler 的共用控制流：进度提示 → 预渲染
    → 完成回执（``done_fmt`` 以 total/extra 填充，文案差异留调用方）。
    进度 send 而非 finish 的坑说明单源 core.run_with_progress。
    """

    async def heavy() -> str:
        total, failed = await refresh()
        extra = f"；失败 {len(failed)} 项：{'、'.join(failed)}" if failed else ""
        return done_fmt.format(total=total, extra=extra)

    await run_with_progress(notice, heavy)


@update_rating.handle()
@handle_errors("生成底图失败")
async def _():
    from ...core.render import table_template

    await _run_template_update(
        " 正在生成定数表底图，请稍候……",
        lambda: table_template.refresh_all_rating_tables(song_service),
        " 定数表底图生成完成（{total} 谱面次）{extra}。",
    )


@update_plate.handle()
@handle_errors("生成底图失败")
async def _():
    from ...core.render import table_template

    await _run_template_update(
        " 正在生成完成表底图，需要一些时间，请稍候……",
        lambda: table_template.refresh_all_plate_tables(song_service),
        " 完成表底图生成完成（{total} 谱面次）{extra}。",
    )


# ---------------------------------------------------------------- 帮助声明

help_registry.declare(
    plugin="awmc.tables",
    title="表格",
    category="table",
    description="定数表/完成表/牌子/进度/分数列表",
    commands=[
        CommandSpec(
            matcher=progress_cmd,
            games=frozenset({GAME_MAIMAI, GAME_CHUNITHM}),
            name="<条件>进度|完成表|定数表",
            capability=Capability.SCORES_ALL,
            brief="条件化进度/完成表/定数表（@某人=代查）",
            detail=(
                "格式：<条件串>进度|完成表|定数表 [页]，条件同条件50。\n"
                "【舞萌】条件同舞萌条件50（辉/东方/13级/紫谱/fc…）；"
                "进度可加类别：已完成|未完成|未游玩（如 13fc进度 2、"
                "东方未完成进度），无达标条件按达成率 ≥80% 盖章；\n"
                "完成表同款盖章（如 13fc完成表、东方完成表；"
                "达标白底/不达标黑底/未打无底）；\n"
                "定数表为谱面网格（13+定数表、雪辉dx定数表；跨等级按标级大类"
                "分组）；\n"
                "牌组合（真极完成表/樱极进度/舞舞进度等）走牌子专用渲染"
                "（牌种按各代真实牌表校验，如真代无极将、霸仅者），"
                "牌子进度不分页、始终展示全部标级；"
                "达成条件见「牌子条件」；占位字「未」指日服现行版本，"
                "国服可查完成表预览、不计达成标志。\n"
                "【中二】条件同中二条件50（sun/新曲/紫/sss+…，标级裸数字即"
                "条件）：完成表全量清单 + 天地/绝/勇/hard/clear/rank 盖章；"
                "版本进度 = CN 批次分区（版本进度/全进度 = 全库；"
                "<条件>已完成进度/未完成进度 = 80/页分数降序清单、"
                "<条件>未游玩进度 = 封面网格）；"
                "定数表条件化（紫定数表/东方定数表/14.5定数表，封面网格"
                "不依赖绑定、文本降级行尾附成绩染色）；"
                "跨页表默认发全（合并转发）、显式页码只渲该页，越界提示页数；\n"
                "【中二制霸表】<版本><银|将|神|金|彩|S|SSS|AJ>完成表/进度"
                "（版本字必带，支持社区简称 xvx，如 X-VERSE银完成表、xvx将"
                "进度、verse神进度）：官方版本制霸称号（银=全S/将=全SSS/"
                "神=全AJ，MASTER 及以下四难度），每曲一槽 base 框 + 四难度"
                "达成点 + MASTER 达标白罩章，进度 = 四难度分节未达成清单；"
                "日服领先代（xversex/mate，官方牌未出）出日服视图预览"
                "（不计达成，称号框 + 文本代替牌）。"
            ),
        ),
        CommandSpec(
            matcher=plate_help,
            games=frozenset({GAME_MAIMAI}),
            name="牌子条件",
            brief="各代牌子达成条件说明",
        ),
        CommandSpec(
            matcher=score_list_cmd,
            games=frozenset({GAME_MAIMAI, GAME_CHUNITHM}),
            name="<条件>分数列表",
            aliases=("成绩列表",),
            capability=Capability.SCORES_ALL,
            brief="条件化分数列表（80/页；@某人=代查）",
            detail=(
                "格式：<条件串>分数列表 [页]，按当前游戏执行（chu/mai 前缀可临时"
                "切换）；\n"
                "【舞萌】条件同舞萌条件50（13级/14.5定数/紫谱/东方/fc…），"
                "按达成率降序（如 14.5分数列表、东方分数列表 2）；\n"
                "【中二】条件同中二条件50（东方/新曲/紫/sss+/aj/寸…），"
                "按分数降序（如 14.5分数列表、东方分数列表 2）；"
                "不带条件或「chu 分数列表」为全量；行格式 "
                "rating｜score 评级 连击 CLEAR｜难度｜id｜曲名；"
                "「成绩列表」为中二旧名，同效。"
            ),
            example="14.5分数列表 / 东方分数列表 2 / chu 分数列表",
        ),
        CommandSpec(
            matcher=chu_score_list_cmd,
            games=frozenset({GAME_CHUNITHM}),
            name="成绩列表",
            capability=Capability.SCORES_ALL,
            brief="「成绩列表」= 中二分数列表旧名（同效，Q78③ 统一后保留）",
            detail=(
                "格式：<条件串>成绩列表 [页]（中二态专属）——与「<条件串>分数列表」"
                "同链路同口径（80/页・分数降序），保留旧名零破坏。"
            ),
        ),
        CommandSpec(
            matcher=update_rating,
            games=frozenset({GAME_MAIMAI}),
            name="更新定数表",
            scope="SUPERUSER",
            hidden=True,
            brief="预渲染全部定数表底图",
            detail="预渲染全部定数表底图；改版/升级后执行，日常查询实时渲染无需手动更新。",
        ),
        CommandSpec(
            matcher=chunithm_ds_table_cmd,
            games=frozenset({GAME_CHUNITHM}),
            name="chu <条件>定数表",
            brief="中二条件化定数表（封面网格图，免绑定；文本降级行尾附成绩染色）",
            detail=(
                "格式：chu <条件>定数表 [页]（如 chu 14定数表 / chu 14.5定数表 / "
                "chu 紫定数表 / chu 东方定数表 2）\n"
                "中二曲库 EXPERT/MASTER/ULTIMA 定数谱面按条件过滤：单标级/定数"
                "为连续网格（定数降序、每格标定数），其余条件按标级大组分节"
                "（节内定数降序）；成绩类条件（fc/sss+/寸…）不适用；\n"
                "图为纯曲库封面网格，未绑定查分器也可查看；文本降级行尾附个人"
                "成绩染色（达成标/CLEAR 徽章汉字）；\n"
                "跨页默认发全（合并转发）、显式页码只渲该页，越界提示页数；"
                "中二态下直接发送「<条件>定数表」同效。"
            ),
            example="chu 14定数表 / chu 14.5定数表 / chu 东方定数表 2",
        ),
        CommandSpec(
            matcher=update_plate,
            games=frozenset({GAME_MAIMAI}),
            name="更新完成表",
            scope="SUPERUSER",
            hidden=True,
            brief="预渲染全部完成表底图",
            detail="预渲染全部完成表底图；改版/升级后执行，日常查询实时渲染无需手动更新。",
        ),
    ],
)
