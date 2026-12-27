"""minfo 单曲成绩卡（Hoshino core/image/info.py::song_play_data 的移植）。

使用素材包主题底图 ``{theme}/play_info.png``（1200×900），左侧曲绘 + 曲目信息、
右侧按难度 5 行成绩（评级/FC/FS 徽章、DX 分与星数、未游玩谱灰行）。

与基准的差异（有意为之）：
- 版本 logo 用 :func:`nb_chart.fit_version_logo` 等比适配（防各世代画布拉伸）；
- ``service`` 为空（未绑定纯谱面视图）时省略「Data from …」句（嵌入署名行）；
- 难度槽定数小字统一 21pt 垂直居中（Hoshino 已玩 20pt/未玩 25pt 两档）。
"""

from PIL import Image, ImageDraw
from maimai_py import Song, Genre, SongType, ScoreExtend, SongDifficultyUtage

from ..calc import rate_type_of
from .fonts import FONT_HAN, FONT_NUM, FONT_RODIN, font
from .tools import (
    WHITE,
    UTAGE_PURPLE,
    credit_text,
    image_to_bytes,
    theme_text_color,
    truncate_hoshino,
)
from .assets import assets
from .nb_chart import (
    paste_logo,
    major_diffs,
    major_type_of,
    chart_version_of,
    banquet_card_image,
    paste_version_logo,
)
from .theme_card import draw_credit
from ...constants import (
    SYNC_FILE,
    COMBO_FILE,
    DEFAULT_THEME,
    ds_text,
    chart_display_id,
)

# 分类徽章（pic/info_*.png，320×320 覆盖在曲绘上；宴会場无素材，跳过）
_GENRE_FILE: dict[Genre, str] = {
    Genre.POPSアニメ: "info_anime.png",
    Genre.maimai: "info_maimai.png",
    Genre.niconicoボーカロイド: "info_niconico.png",
    Genre.東方Project: "info_touhou.png",
    Genre.ゲームバラエティ: "info_game.png",
    Genre.オンゲキCHUNITHM: "info_ongeki.png",
}


def song_play_data(
    song: Song,
    play_result: list[ScoreExtend],
    *,
    service: str | None = None,
    theme: str = DEFAULT_THEME,
    prefer_type: SongType | None = None,
) -> bytes:
    """谱面游玩成绩卡。

    ``play_result``：该曲成绩（maimai_py ``PlayerSong.scores``）；只取主类型
    谱面的成绩入槽，未游玩槽画灰行。``service``：数据源署名（未绑定省略）。
    """
    color = theme_text_color(theme)
    im = assets.canvas("play_info.png", theme)
    dr = ImageDraw.Draw(im)

    # logo
    paste_logo(im, theme, (42, 34))
    # 曲绘（assets.cover 自带回退链）
    im.alpha_composite(assets.cover(song.id).resize((300, 300)), (100, 260))
    # 分类徽章（素材缺失时跳过，如宴会場）
    genre_file = _GENRE_FILE.get(song.genre)
    if genre_file and (genre_img := assets.pic_optional(genre_file)):
        im.alpha_composite(genre_img, (100, 260))
    # 类型徽章与版本 logo 均跟随卡片主类型（major_type_of 单源判定）；
    # prefer_sd 从 major_type 派生——与原逐字判定的差异仅在「标准/DX 双空」
    # 不可达形态（major_diffs 对其 TypeError），DX 组空时 chart_version_of
    # 两取值同落标准组，逐像素一致
    major_type = major_type_of(song, prefer_type)
    prefer_sd = major_type == SongType.STANDARD
    # 版本 logo（等比适配槽位，项目内既定做法）：版本口径与查歌卡同源——
    # 主类型谱面组首谱面版本，组空/缺版本回落曲级（nb_chart.chart_version_of）
    paste_version_logo(im, chart_version_of(song, prefer_sd), (295, 205, 183, 90))
    if badge := assets.type_badge(
        "SD" if major_type == SongType.STANDARD else "DX", (55, 20)
    ):
        im.alpha_composite(badge, (350, 560))

    # 曲目信息（截断规则对齐 Hoshino：宽 >L 才截、截后保留 ≤L-1 列）
    dr.text(
        (255, 595),
        truncate_hoshino(song.artist, 58),
        font=font(12, FONT_HAN),
        fill=color,
        anchor="mm",
    )
    dr.text(
        (255, 622),
        truncate_hoshino(song.title, 38),
        font=font(18, FONT_HAN),
        fill=color,
        anchor="mm",
    )
    # 主类型谱面组：展示 id 与难度行共用
    diffs = major_diffs(song, prefer_type)
    card_id = chart_display_id(song, diffs[0]) if diffs else song.id
    dr.text(
        (160, 720), str(card_id), font=font(22, FONT_RODIN), fill=color, anchor="mm"
    )
    dr.text(
        (380, 720), str(song.bpm), font=font(22, FONT_RODIN), fill=color, anchor="mm"
    )

    # 按难度行成绩（只取主类型谱面的成绩入槽）
    by_slot = {s.level_index: s for s in play_result if s.type == major_type}
    slots = [d.level_index for d in diffs]
    step_y = 100
    # 难度槽定数小字：五档统一 21pt 并垂直居中于 d_N 色条（70×30 @ (650,235)）。
    # NB 原版已玩 20pt / 未玩 25pt 两档且 y 略偏上（用户要求统一并居中）
    level_y = 251
    for num, level_index in enumerate(slots):
        y = step_y * num
        im.alpha_composite(assets.pic(f"d_{num}.png"), (650, 235 + y))
        score = by_slot.get(level_index)
        diff = next(d for d in diffs if d.level_index == level_index)
        # 定数小字为白色（NB DrawText 默认色），两分支逐字相同 → 分支前单次
        # 绘制。z 序核验（2026-10-04）：已玩分支其后的绘制（ra_dx 底、
        # DX 星、DX 分、fcfs、连击/Sync 章、评级章、达成率文本）bbox 均不与
        # (685, 251+y) 白字区域相交，提前绘制不被覆盖，逐像素等价
        dr.text(
            (685, level_y + y),
            ds_text(diff.level_value),
            font=font(21, FONT_RODIN),
            fill=WHITE,
            anchor="mm",
        )
        if score is None:
            # 「未游玩」才是主题色
            dr.text(
                (800, 302 + y),
                "未游玩",
                font=font(30, FONT_HAN),
                fill=color,
                anchor="mm",
            )
            continue
        im.alpha_composite(
            assets.pic("ra_dx.png", theme).resize((102, 44)), (850, 272 + y)
        )
        dx_score = score.dx_score or 0
        # DX 星取库算值（ScoreExtend.dx_star，阈值同现算；0 分为 None → 不画星）
        star = score.dx_star or 0
        if star and (star_icon := assets.dx_star_icon(star, theme)):
            im.alpha_composite(star_icon.resize((32, 19)), (851, 296 + y))
        dr.text(
            (916, 304 + y),
            f"{dx_score}/{score.level_dx_score}",
            font=font(13, FONT_NUM),
            fill=color,
            anchor="mm",
        )
        im.alpha_composite(assets.pic("fcfs.png"), (965, 265 + y))
        if score.fc:
            im.alpha_composite(
                assets.play_bonus(COMBO_FILE[score.fc.name.lower()], (65, 65)),
                (960, 261 + y),
            )
        if score.fs:
            im.alpha_composite(
                assets.play_bonus(SYNC_FILE[score.fs.name.lower()], (65, 65)),
                (1025, 261 + y),
            )
        if score.rate and (rank_img := assets.rate_badge(score.rate, theme, (100, 45))):
            im.alpha_composite(rank_img, (737, 272 + y))
        dr.text(
            (500, 295 + y),
            f"{score.achievements or 0:.4f}%",
            font=font(30, FONT_RODIN),
            fill=color,
            anchor="lm",
        )
        dr.text(
            (915, 283 + y),
            str(int(score.dx_rating or 0)),
            font=font(18, FONT_NUM),
            fill=color,
            anchor="mm",
        )
    if len(slots) == 4:
        dr.text(
            (800, 302 + step_y * 4),
            "没有该难度",
            font=font(30, FONT_HAN),
            fill=color,
            anchor="mm",
        )

    # 底部署名行（Hoshino 同款：Data from 嵌入行内、20pt；未绑定省略该句）
    draw_credit(
        dr,
        600,
        830,
        credit_text(service),
        color=color,
        size=20,
        stroke=3,
    )
    return image_to_bytes(im)


# 宴成绩面板几何（2026-11-30 v5 定稿）：两侧霓虹圆弧区（y≈655-1050）的居中位，
# 左缘与 kanji 胶囊（x=140）对齐、右缘对称内收；素材实测口径见各元素注释
_PANEL = (140, 795, 1060, 905)
_PANEL_ROW_Y = 850
"""成绩面板矩形与行中心。"""


def song_play_banquet_data(
    song: Song,
    score: ScoreExtend,
    utage_diff: SongDifficultyUtage,
    *,
    service: str | None = None,
    jp: bool = False,
    theme: str = DEFAULT_THEME,
) -> bytes:
    """minfo 宴谱成绩卡（宴会卡无物量变体 + 成绩面板，v5 定稿版式）。

    ``score``：该张宴谱的成绩行（ScoreExtend，type=UTAGE、id=diff_id）——
    宴谱一个 kanji 只对应一张谱面，调用方必须先定位到成绩行再进本渲染器，
    「未游玩/未绑定」由指令层落纯文本/查询卡（渲染器不设空态）。

    成绩面板元素依次：等级（紫描边）→ 达成率 → 评级章 → Ra/DX 蓝框（Ra 槽
    画短横，宴谱不入 rating）→ FC/FS 章。buddy 谱达成率为左右两机台合计
    （上限 202，core.calc 既有考证），评级按 ``calc.rate_type_of`` ÷2 查普通
    档位（SSS+=201）。徽章与 Ra/DX 框内元素按素材实测几何对位：徽章图案
    本体只占画布 ~81%，72×72 才能盖住 54px 白圆；ra_dx 素材 176×80、分隔线
    y≈39.5，缩 112×48 后上行中心 +12 / 下行 +35，DX 星 32×19 贴紫柱内
    （右缘不越白区）。

    ``theme``：左上主 logo 随用户绑定主题切换。
    """
    im = banquet_card_image(
        song,
        utage_diff,
        jp=jp,
        play=True,
        credit=credit_text(service),
        theme=theme,
    )
    mr = ImageDraw.Draw(im)
    color = theme_text_color(theme)
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(overlay).rounded_rectangle(
        _PANEL, radius=18, fill=(16, 22, 48, 175), outline=UTAGE_PURPLE, width=3
    )
    im.alpha_composite(overlay)

    def t(
        pos,
        text,
        size,
        *,
        anchor="mm",
        font_type=FONT_RODIN,
        fill=WHITE,
        sw=0,
        stroke=None,
    ):
        mr.text(
            pos,
            text,
            font=font(size, font_type),
            fill=fill,
            anchor=anchor,
            stroke_width=sw,
            stroke_fill=stroke,
        )

    y = _PANEL_ROW_Y
    # 等级（紫描边延续 kanji 牌配色）→ 达成率（buddy 为两机台合计，如实显示）
    t((168, y), f"Lv. {utage_diff.level}", 28, anchor="lm", sw=3, stroke=UTAGE_PURPLE)
    ach = score.achievements or 0
    t((321, y), f"{ach:.4f}%", 36, anchor="lm")
    # 评级章：buddy ÷2 查普通档位（calc.rate_type_of 单源）
    if badge := assets.rate_badge(rate_type_of(utage_diff, ach), theme, size=(110, 50)):
        im.alpha_composite(badge, (594, y - 25))
    # Ra/DX 蓝框：Ra 槽填短横（宴谱不入 rating），DX 槽 = 星 + 分/上限
    im.alpha_composite(assets.pic("ra_dx.png", theme).resize((112, 48)), (752, y - 24))
    if score.dx_star and (icon := assets.dx_star_icon(score.dx_star, theme)):
        im.alpha_composite(icon.resize((32, 19)), (756, y + 2))
    t((826, y - 12), "-", 15, font_type=FONT_NUM, fill=color)
    level_dx_score = score.level_dx_score or utage_diff.level_dx_score
    t(
        (826, y + 11),
        f"{score.dx_score or 0}/{level_dx_score}",
        14,
        font_type=FONT_NUM,
        fill=color,
    )
    # FC/FS 章（白圆底板圆心 y+27 对齐行中心；72×72 徽章按圆心-36 盖画）
    im.alpha_composite(assets.pic("fcfs.png"), (912, y - 27))
    if score.fc:
        im.alpha_composite(
            assets.play_bonus(COMBO_FILE[score.fc.name.lower()], (72, 72)),
            (902, y - 37),
        )
    if score.fs:
        im.alpha_composite(
            assets.play_bonus(SYNC_FILE[score.fs.name.lower()], (72, 72)),
            (968, y - 37),
        )
    return image_to_bytes(im)
