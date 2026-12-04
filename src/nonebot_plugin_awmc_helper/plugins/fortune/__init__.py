"""awmc.fortune：今日运势（今日mai / 今日chu / 今日运势）。

qqhash 人品值 + 宜/忌（FORTUNE 13 项中 11 项参与判定）+ 每日随机推荐曲，
同人同日结果稳定（对齐原版 qqhash 语义）。C4 起为跨游戏复用指令（D5）：
- 「今日mai / 今日舞萌」显式舞萌（MAI_GATE，原路径零变化）；
- 「今日运势」按当前游戏分派（无游戏词，D3）；
- 「今日chu / 今日中二 / 中二运势」显式中二（CHU_GATE），推荐曲出中二池
  （含 WE 谱按谱面均匀，对齐舞萌「含宴谱」口径；同群同人同日同曲同口径）。
"""

import time
import zlib
import random

from nonebot import on_command
from nonebot.plugin import PluginMetadata
from nonebot_plugin_uninfo import Session, UniSession
from nonebot_plugin_alconna.uniseg import UniMessage

from ...constants import ds_text
from ...core.help import CommandSpec, help_registry
from ...core.songs import song_service
from ...core.utils import handle_errors
from ...core.render import song as song_render
from ...core.render.chu import adapt as chu_adapt
from ...core.chunithm_songs import level_summary, chu_song_service
from ...core.games.protocol import GAME_MAIMAI, GAME_CHUNITHM
from ...core.games.registry import CHU_GATE, MAI_GATE, session_game

__plugin_meta__ = PluginMetadata(
    name="awmc.fortune",
    description="舞萌DX/中二节奏 今日运势",
    usage="今日mai｜今日舞萌｜今日运势｜今日chu｜今日中二｜中二运势",
    type="application",
    homepage="https://github.com/shinyashen/nonebot-plugin-awmc-helper",
)

FORTUNE = [
    "拼机",
    "推分",
    "越级",
    "下埋",
    "夜勤",
    "练底力",
    "练手法",
    "打旧框",
    "干饭",
    "抓绝赞",
    "收歌",
]

# 「今日mai/今日舞萌」显式舞萌（MAI_GATE 原路径零变化）；「今日运势」无游戏
# 词按当前游戏分派（D3/C4）；「今日chu」系显式中二（CHU_GATE）
today_fortune = on_command("今日mai", aliases={"今日舞萌"}, block=True, rule=MAI_GATE)
today_fortune_any = on_command("今日运势", block=True)
today_fortune_chu = on_command(
    "今日chu", aliases={"今日中二", "中二运势"}, block=True, rule=CHU_GATE
)


def qqhash(qq: int) -> int:
    """与原版一致的日稳定哈希（同日同 QQ 结果相同）。"""
    days = (
        int(time.strftime("%d", time.localtime()))
        + 31 * int(time.strftime("%m", time.localtime()))
        + 77
    )
    return (days * qq) >> 8


def _seed_of(user_id: str) -> int:
    """user_id → 稳定种子（非数字 id 用 crc32——内建 hash 受 PYTHONHASHSEED
    盐化，重启即变，与「同人同日结果稳定」矛盾）。"""
    return int(user_id) if user_id.isdigit() else zlib.crc32(user_id.encode()) % (10**8)


def _fortune_lines(fortune_hash: int) -> list[str]:
    """人品值 + 宜/忌行（两游戏同构，qqhash 位语义不变）。"""
    rp = fortune_hash % 100
    h = fortune_hash
    lines = [f" 今日人品值：{rp}"]
    for i in range(len(FORTUNE)):
        wm = h & 3
        h >>= 2
        if wm == 3:
            lines.append(f"宜 {FORTUNE[i]}")
        elif wm == 0:
            lines.append(f"忌 {FORTUNE[i]}")
    return lines


async def _run_fortune_maimai(user_id: str) -> None:
    """舞萌运势（原 handler 主体，行为零变化）：推荐曲含宴谱按谱面均匀。"""
    fortune_hash = qqhash(_seed_of(user_id))
    daily_random = random.Random(fortune_hash)
    lines = _fortune_lines(fortune_hash)

    # 推荐曲与运势同源种子：同人同日稳定；random() 收口选曲（含宴谱，保持
    # 原语义——按谱面均匀而非按曲均匀，接受该差异换取 core 单源）
    hit = await song_service.random(exclude_utage=False, rng=daily_random)
    if hit is not None:
        song, _diff = hit
        ds = "/".join(ds_text(d.level_value) for d in song.get_difficulties())
        lines.append("打机时不要大力拍打或滑动哦")
        lines.append(f"今日推荐歌曲：ID.{song.id} - {song.title}（定数 {ds}）")
        await (
            UniMessage.text("\n".join(lines))
            .image(raw=song_render.song_card_bytes(song))
            .finish(at_sender=True)
        )
    await UniMessage.text("\n".join(lines)).finish(at_sender=True)


async def _run_fortune_chu(user_id: str) -> None:
    """中二运势（C4）：同日稳定口径对齐舞萌版；推荐曲出中二 CN 池（含 WE
    按谱面均匀，对齐舞萌「含宴谱」），出图走 mint 详情卡。"""
    fortune_hash = qqhash(_seed_of(user_id))
    daily_random = random.Random(fortune_hash)
    lines = _fortune_lines(fortune_hash)

    hit = await chu_song_service.random(include_we=True, rng=daily_random)
    if hit is not None:
        row, _chart = hit
        lines.append("打机时不要大力拍打或滑动哦")
        lines.append(f"今日推荐歌曲：ID.{row.id} - {row.title}（{level_summary(row)}）")
        await (
            UniMessage.text("\n".join(lines))
            .image(raw=await chu_adapt.detail_png(row))
            .finish(at_sender=True)
        )
    await UniMessage.text("\n".join(lines)).finish(at_sender=True)


@today_fortune.handle()
@handle_errors("查询失败，请稍后再试")
async def _(session: Session = UniSession()):
    await _run_fortune_maimai(str(session.user.id))


@today_fortune_any.handle()
@handle_errors("查询失败，请稍后再试")
async def _(session: Session = UniSession()):
    """「今日运势」按当前游戏分派（D3/C4）；文案出口与显式入口一致。"""
    if await session_game(session) == GAME_CHUNITHM:
        await _run_fortune_chu(str(session.user.id))
    await _run_fortune_maimai(str(session.user.id))


@today_fortune_chu.handle()
@handle_errors("查询失败，请稍后再试")
async def _(session: Session = UniSession()):
    await _run_fortune_chu(str(session.user.id))


# ---------------------------------------------------------------- 帮助声明

_MAI_GAMES = frozenset({GAME_MAIMAI})
_CHU_GAMES = frozenset({GAME_CHUNITHM})
_MULTI_GAMES = frozenset({GAME_MAIMAI, GAME_CHUNITHM})

help_registry.declare(
    plugin="awmc.fortune",
    title="今日运势",
    category="fun",
    commands=[
        CommandSpec(
            games=_MAI_GAMES,
            matcher=today_fortune,
            name="今日mai",
            aliases=("今日舞萌",),
            brief="今日人品值+宜/忌+舞萌随机推荐曲（同人同日结果稳定）",
        ),
        CommandSpec(
            games=_MULTI_GAMES,
            matcher=today_fortune_any,
            name="今日运势",
            brief="今日运势（推荐曲随当前游戏：舞萌/中二）",
        ),
        CommandSpec(
            games=_CHU_GAMES,
            matcher=today_fortune_chu,
            name="今日chu",
            aliases=("今日中二", "中二运势"),
            brief="今日人品值+宜/忌+中二随机推荐曲（同人同日结果稳定）",
        ),
    ],
)
