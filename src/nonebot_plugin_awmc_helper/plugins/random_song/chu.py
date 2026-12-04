"""随机谱面中二分支（C4）：`随个/来个/给个 <中二难度/分类>`、`中二什么`、
`中二什么加分`（matcher 与 handler；帮助声明随本模块）。

- 难度/等级随机与分类随机复用 combo 公开词表（DIFF_WORDS/GENRE_WORDS，
  词表单源勿另行维护）；随机池 = chu_song_service.random（CN 视图、默认排
  WE——对齐舞萌随机排宴谱口径）；出图复用 core adapt.detail_png mint
  详情卡（子插件互不 import）；
- 「中二什么加分」中二语义 = 推 rating 候选（C3 纯库
  ``recommend_score_up`` 单源，禁另写公式）：top10 边际增益随机取一，
  未绑定 / 拉取失败 / 无候选退化为普通随机（对齐舞萌 mai什么加分降级）。
"""

import re
import random as _random
import asyncio

from nonebot import on_regex, on_command
from nonebot.params import RegexGroup
from nonebot.adapters import Event
from nonebot_plugin_uninfo import Session, UniSession
from nonebot_plugin_alconna.uniseg import UniMessage

from ...core.help import CommandSpec, help_registry
from ...core.score import UserScoreError
from ...core.utils import slow_notice, handle_errors
from ...core.binding import binding_service, resolve_session_query_game
from ...core.sources import ChuSourceBase, source_for
from ...core.render.chu import adapt as chu_adapt
from ...core.chunithm_score import cn_rows_of
from ...core.chunithm_songs import chu_song_service
from ...core.games.chunithm import combo as chu_combo
from ...core.games.protocol import GAME_CHUNITHM
from ...core.games.registry import CHU_GATE
from ...core.games.chunithm.recommend import recommend_score_up

# 随机谱面为跨游戏复用指令（C4/D5）：MAI 侧原 matcher 不动，中二侧
# CHU_GATE 承接中二难度/分类词（绿黄红紫黑 / 英文五档 + 分类词表）
chu_random_chart = on_regex(
    r"(?i)^[随来给]个(绿|黄|红|紫|黑|basic|advanced|expert|master|ultima)?"
    r"([0-9]+\+?)$",
    block=True,
    rule=CHU_GATE,
)
# 分类词交替（穷举 combo.GENRE_WORDS 键；长词优先防前缀遮蔽）
_CHU_GENRE_ALT = "|".join(
    re.escape(k) for k in sorted(chu_combo.GENRE_WORDS, key=len, reverse=True)
)
chu_genre_random = on_regex(
    f"^[随来给]个({_CHU_GENRE_ALT})$", block=True, rule=CHU_GATE
)
chu_what = on_command(
    "中二什么", aliases={"chu什么", "chunithm什么"}, block=True, rule=CHU_GATE
)
chu_what_rise = on_command(
    "中二什么加分",
    aliases={
        "中二什么推分",
        "中二什么上分",
        "chu什么加分",
        "chu什么推分",
        "chu什么上分",
    },
    block=True,
    rule=CHU_GATE,
)

_NO_MATCH = " 没有符合条件的谱面，换一个试试吧"


async def _finish_random() -> None:
    """普通随机收尾：CN 池随机谱面 → mint 详情卡；空池提示。"""
    hit = await chu_song_service.random()
    if hit is None:
        await UniMessage.text(" 曲库尚未就绪，请稍后再试").finish(at_sender=True)
    row, _chart = hit
    await UniMessage.image(raw=await chu_adapt.detail_png(row)).finish(at_sender=True)


@chu_random_chart.handle()
@handle_errors("随机失败，请稍后再试")
async def _(groups: tuple = RegexGroup()):
    """按难度/等级随机谱面（如 随个紫13 / 来个master14+；标级必带）。"""
    diff_raw, level = groups
    difficulty = (
        chu_combo.DIFF_WORDS.get((diff_raw or "").lower()) if diff_raw else None
    )
    hit = await chu_song_service.random(difficulty=difficulty, level=level)
    if hit is None:
        await UniMessage.text(_NO_MATCH).finish(at_sender=True)
    row, _chart = hit
    await UniMessage.image(raw=await chu_adapt.detail_png(row)).finish(at_sender=True)


@chu_genre_random.handle()
@handle_errors("随机失败，请稍后再试")
async def _(groups: tuple = RegexGroup()):
    """按分类随机谱面（随个东方/随个流行动漫 等，词表复用条件查询）。"""
    group = chu_combo.GENRE_WORDS[groups[0]]
    hit = await chu_song_service.random(genre_group=group)
    if hit is None:
        await UniMessage.text(_NO_MATCH).finish(at_sender=True)
    row, _chart = hit
    await UniMessage.image(raw=await chu_adapt.detail_png(row)).finish(at_sender=True)


@chu_what.handle()
@handle_errors("随机失败，请稍后再试")
async def _():
    """中二什么：CN 池随机一首（排 WE，对齐舞萌排宴谱口径）。"""
    await _finish_random()


@chu_what_rise.handle()
@handle_errors("推荐失败，请稍后再试")
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
):
    """中二什么加分：推 rating 候选（recommend_score_up 纯库单源）。

    未绑定 / 成绩拉取失败 / 无候选（SSS+ 及以上无边际）退化为普通随机
    （对齐舞萌 mai什么加分降级口径，不拦绑定引导）。"""
    try:
        binding, profile, _at = await resolve_session_query_game(
            session, event, GAME_CHUNITHM
        )
        if (
            binding is not None
            and profile is not None
            and binding_service.has_game_credentials(binding, profile, GAME_CHUNITHM)
        ):
            src = source_for(GAME_CHUNITHM, profile.service)
            if isinstance(src, ChuSourceBase):
                scores, catalog = await asyncio.gather(
                    src.chu_scores_all(binding, profile, notify_slow=slow_notice()),
                    chu_song_service.ensure_loaded(),
                )
                items = recommend_score_up(scores, cn_rows_of(catalog))
                if items:
                    item = _random.choice(items[:10])
                    text = (
                        f" 推荐推分：{item.row.title}（ID {item.row.id}）\n"
                        f"{item.chart.difficulty.name} {item.chart.level}"
                        f"（{item.ds:.1f}）当前 {item.score / 10000:.2f}% → "
                        f"SSS+ rating 可得 +{item.gain:.2f}"
                    )
                    await (
                        UniMessage.text(text)
                        .image(raw=await chu_adapt.detail_png(item.row))
                        .finish(at_sender=True)
                    )
    except UserScoreError:
        pass  # 成绩链路失败 → 退化普通随机
    await _finish_random()


# ---------------------------------------------------------------- 帮助声明

_CHU_GAMES = frozenset({GAME_CHUNITHM})

help_registry.declare(
    plugin="awmc.random_song",
    title="随机谱面",
    category="fun",
    commands=[
        CommandSpec(
            games=_CHU_GAMES,
            matcher=chu_random_chart,
            name="来个/随个/给个 <中二难度><等级>",
            brief="按难度/标级随机谱面（如 随个紫13 / 来个master14+）",
        ),
        CommandSpec(
            games=_CHU_GAMES,
            matcher=chu_genre_random,
            name="来个/随个/给个 <中二分类>",
            brief="按分类随机（东方/niconico/流行动漫/原创/其他游戏）",
        ),
        CommandSpec(
            games=_CHU_GAMES,
            matcher=chu_what,
            name="中二什么",
            aliases=("chu什么", "chunithm什么"),
            brief="中二全库随机一首（排除 WE）",
        ),
        CommandSpec(
            games=_CHU_GAMES,
            matcher=chu_what_rise,
            name="中二什么加分",
            aliases=(
                "中二什么推分",
                "中二什么上分",
                "chu什么加分",
                "chu什么推分",
                "chu什么上分",
            ),
            brief="推 rating 候选随机单曲（未绑定/无候选退化普通随机）",
            detail=(
                "基于全量成绩的 rating 边际增益候选（同 中二推分 算法）"
                "随机推荐一首；未绑定或无候选时退化为普通随机。"
            ),
        ),
    ],
)
