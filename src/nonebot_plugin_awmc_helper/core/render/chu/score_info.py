"""单曲成绩卡渲染（minfo 中二态，C3）：顶卡曲元信息 + 逐难度成绩表。

版式自 mint 主题件拼装（顶卡复用 ``chart_info.draw_top_card_v3``，槽位零
变化；成绩表行高随谱面数自适应——宿主挂多张 WE 谱（Random ×6 真实形态）
时不溢出）。成绩键匹配单源 :func:`match_song_scores`：普通谱
``(song_id, difficulty)``、WE 谱 ``we_id``/宿主 id 双形态（与条件组合查询
的键口径一致，落雪成绩 id 的 WE 语义以双键覆盖）。

数据入参全部为纯模型（ChuSongData/ChuScore），渲染函数不触库不触网
（曲绘经 :func:`song_scores_bytes` 预热后注入）。
"""

from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from . import kit
from .kit import (
    DARK_TEXT,
    TEXT_MINT,
    f_num,
    f_main,
    f_title,
    draw_ss_text,
)
from ..tools import image_to_bytes

if TYPE_CHECKING:
    from ...games.chunithm.fusion import ChuSongData, ChuChartData
    from ...games.chunithm.models import ChuScore

WE_LEVEL_INDEX = 5

_CLEAR_DISPLAY: "dict[str, str]" = {
    "catastrophy": "天地",
    "absolute": "绝",
    "brave": "勇",
    "hard": "hard",
    "clear": "clear",
    "failed": "failed",
}


def match_song_scores(
    row: "ChuSongData", scores: "list[ChuScore]"
) -> "list[tuple[ChuChartData, ChuScore | None]]":
    """曲行 × 成绩 → 逐谱面配对（普通谱 id+难度、WE 谱 we_id/宿主双键）。

    同键多成绩取分数最高一条（成绩流理论同键唯一，防御性取 max）；
    WE-only 独立行（宿主缺失补建的行，``row.id`` 即 WE 条目 id）同键成立。
    """
    by_normal: "dict[int, ChuScore]" = {}
    we_pool: "list[ChuScore]" = []
    for s in scores:
        if s.level_index == WE_LEVEL_INDEX:
            we_pool.append(s)
        elif s.id == row.id and (
            s.level_index not in by_normal or s.score > by_normal[s.level_index].score
        ):
            by_normal[s.level_index] = s
    pairs: "list[tuple[ChuChartData, ChuScore | None]]" = []
    for chart in row.charts:
        score: "ChuScore | None" = None
        if chart.is_we:
            hit = [s for s in we_pool if s.id in (chart.we_id, row.id)]
            if hit:
                score = max(hit, key=lambda s: s.score)
        else:
            score = by_normal.get(chart.difficulty.value)
        pairs.append((chart, score))
    return pairs


def has_any_score(pairs) -> bool:
    """配对结果是否存在任一成绩（全空 → 调用方出「尚未游玩」文本）。"""
    return any(s is not None for _, s in pairs)


def render_song_scores(
    row: "ChuSongData",
    pairs: "list[tuple[ChuChartData, ChuScore | None]]",
    *,
    theme: str = kit.DEFAULT_CHU_THEME,
) -> Image.Image:
    """成绩卡出口（薄荷定稿 C3 `play_info` 契约，1200×900 底图直填）：
    左栏曲绘/分类+版本 Logo/两行曲名/曲师/ID+BPM；右栏 5 主难度行——
    定数框、30px EB 大分数、Result_Rank 立体字（居中 x=722）、Ra/OP 双行盒
    （148×54 @ x=796）、最右双长灯条（上 CLEAR / 下 FC，badges_result_lg
    可见主体等比缩至 160×24；未达成位 = 纯空心直角细框）。
    """
    from PIL import ImageDraw as _ImageDraw

    from . import assets as chu_assets
    from .kit import GRAY_TEXT, theme_img
    from .adapt import lv_str_of
    from .assets import version_logo_image
    from ...games.chunithm.enums import rank_of_score

    im = theme_img("play_info.png", theme)
    # ---- 左栏 ----
    cover = chu_assets.jacket_image(row.id, theme=theme)
    im.alpha_composite(cover.resize((312, 312), Image.Resampling.LANCZOS), (74, 202))

    # 分类直角标 + 版本 Logo 独立一行（防撞曲名）
    genre = row.genre_cn or row.genre_jp or "-"
    gw = int(f_title(14).getlength(genre)) + 20
    d = _ImageDraw.Draw(im)
    d.rectangle(
        [68, 540, 68 + gw, 566],
        fill=(234, 249, 246, 250),
        outline=(92, 200, 184, 220),
        width=2,
    )
    kit._paste_ink_centered(im, (68 + gw / 2, 553), genre, f_title, 13, TEXT_MINT)
    logo = version_logo_image(row, theme=theme)
    if logo is not None:
        from .chart_info import fit_chu_version_logo

        box = fit_chu_version_logo(logo, (120, 48), min_h=30, min_w=70)
        im.alpha_composite(box, (392 - box.width, 552 - box.height // 2))

    # 曲名自动 2 行 + 曲师
    from .kit import truncate_px

    title = row.title
    f_t = f_main(24)
    line1 = truncate_px(title, f_t, 324)
    line2 = ""
    if len(line1) < len(title):
        line2 = truncate_px(title[len(line1) - 1 :], f_t, 324)
    draw_ss_text(im, (68, 592), line1, f_main, 24, DARK_TEXT, anchor="lm")
    if line2:
        draw_ss_text(im, (68, 624), line2, f_main, 24, DARK_TEXT, anchor="lm")
    artist = truncate_px(row.artist, f_main(15), 324)
    draw_ss_text(im, (68, 668), artist, f_main, 15, GRAY_TEXT, anchor="lm")
    kit._paste_ink_centered(im, (148, 770), str(row.id), f_num, 20, DARK_TEXT)
    kit._paste_ink_centered(im, (312, 770), str(row.bpm), f_num, 20, DARK_TEXT)

    # ---- 右栏：5 主难度行 ----
    by_diff = {c.difficulty.value: c for c, _ in pairs if not c.is_we}
    score_of = {c.difficulty.value: s for c, s in pairs if not c.is_we}
    line_ys = {0: 289, 1: 410, 2: 530, 3: 653, 4: 767}
    diff_keys = {0: "basic", 1: "advanced", 2: "expert", 3: "master", 4: "ultima"}
    for li, line_y in line_ys.items():
        cy = line_y - 40
        chart = by_diff.get(li)
        score = score_of.get(li)
        dk = diff_keys[li]
        accent = kit.DIFF_SPECS[dk]["accent"]
        # 定数框（60×26，块右侧）
        ds_str = "-"
        if chart is not None:
            ds = lv_str_of(chart)
            if ds:
                ds_str = ds.split(" ")[0]
        d = _ImageDraw.Draw(im)
        d.rectangle(
            [580, line_y - 96, 640, line_y - 70],
            fill=(255, 255, 255, 240),
            outline=(*accent, 200),
            width=2,
        )
        kit._paste_ink_centered(im, (610, line_y - 83), ds_str, f_num, 16, TEXT_MINT)
        if score is None:
            # 未游玩：主行留空（底图线即空槽）
            continue
        # 大分数
        draw_ss_text(
            im, (672, cy), f"{score.score:,}", f_num, 30, DARK_TEXT, anchor="rm"
        )
        # Result_Rank 立体字（居中 x=722）
        rank = score.rank or rank_of_score(score.score)
        display = chu_combo_rate_display(rank)
        art = _rank_art(display, max_w=70, max_h=32)
        if art is not None:
            shadow = art.getchannel("A").point(lambda a: int(a * 0.42))
            sh = Image.new("RGBA", art.size, (42, 48, 86, 255))
            sh.putalpha(shadow)
            im.alpha_composite(
                sh, (722 - art.width // 2 + 1, int(cy) - art.height // 2 + 2)
            )
            im.alpha_composite(art, (722 - art.width // 2, int(cy) - art.height // 2))
        # Ra / OP 双行盒（ra_dx 148×54 @ x=796）
        box = theme_img("ra_dx.png", theme)
        im.alpha_composite(box, (796, int(cy) - 27))
        ra = f"{score.rating:.2f}" if score.rating is not None else "-"
        op = f"{score.over_power:.2f}" if score.over_power else "-"
        kit._paste_ink_centered(im, (796 + 100, int(cy) - 13), ra, f_num, 16, TEXT_MINT)
        kit._paste_ink_centered(
            im, (796 + 100, int(cy) + 15), op, f_num, 16, (150, 122, 224)
        )
        # 双长灯条（上 CLEAR / 下 FC）
        _lamp_slot(
            im,
            (970, int(cy) - 29),
            _clear_lamp_key(score),
        )
        _lamp_slot(
            im,
            (970, int(cy) + 5),
            _fc_lamp_key(score),
        )
    return im


def chu_combo_rate_display(rank) -> str:
    """评级枚举 → 显示名（与条件50 RATE_DISPLAY 同表，避免跨层 import 纯库）。"""
    from ...games.chunithm.combo import RATE_DISPLAY

    return RATE_DISPLAY.get(rank, "")


_RANK_FILE = {"SSS+": "SSSp", "SS+": "SSp", "S+": "Sp"}


def _rank_art(display: str, *, max_w: int, max_h: int) -> "Image.Image | None":
    from .b50 import _ui_sprite

    key = _RANK_FILE.get(display, display)
    if not key:
        return None
    art = _ui_sprite(f"rank_art_composed/rank_art_{key}.png")
    if art is None:
        return None
    bb = art.getbbox()
    if bb:
        art = art.crop(bb)
    sc = min(max_w / art.width, max_h / art.height)
    return art.resize(
        (max(1, round(art.width * sc)), max(1, round(art.height * sc))),
        Image.Resampling.LANCZOS,
    )


_LONG_LAMP_FILES: "dict[str, str]" = {
    "清除": "lg_CLEAR",
    "hard": "lg_HARD",
    "勇": "lg_BRAVE",
    "绝": "lg_ABSOLUTE",
    "天地": "lg_CATASTROPHY",
    "FC": "lg_FC",
    "AJ": "lg_AJ",
    "AJC": "lg_AJC",
}


def _long_lamp(name: str) -> "Image.Image | None":
    """官方长灯条（badges_result_lg 可见主体裁净 → 等比缩至 160×24 内）。"""
    from .b50 import _ui_sprite

    art = _ui_sprite(f"badges_result_lg/{name}.png")
    if art is None:
        return None
    bb = art.getbbox()
    if bb:
        art = art.crop(bb)
    sc = min(160 / art.width, 24 / art.height)
    return art.resize(
        (max(1, round(art.width * sc)), max(1, round(art.height * sc))),
        Image.Resampling.LANCZOS,
    )


def _lamp_slot(im: Image.Image, pos: "tuple[int, int]", key: "str | None") -> None:
    """灯条槽：有达成 → 官方长灯条；无达成 → 纯空心直角细框（C3 契约）。"""
    if key is not None:
        lamp = _long_lamp(key)
        if lamp is not None:
            im.alpha_composite(
                lamp,
                (pos[0] + (160 - lamp.width) // 2, pos[1] + (24 - lamp.height) // 2),
            )
            return
    ImageDraw.Draw(im).rectangle(
        [pos[0], pos[1], pos[0] + 159, pos[1] + 23],
        outline=(196, 214, 226, 220),
        width=2,
    )


def _clear_lamp_key(score: "ChuScore") -> "str | None":
    from ...games.chunithm.models import ChuClearType

    if score.clear is None:
        return None
    mapping = {
        ChuClearType.CLEAR: "清除",
        ChuClearType.HARD: "hard",
        ChuClearType.BRAVE: "勇",
        ChuClearType.ABSOLUTE: "绝",
        ChuClearType.CATASTROPHY: "天地",
    }
    key = mapping.get(score.clear)
    if key is None:  # FAILED
        return None
    return _LONG_LAMP_FILES[key]


def _fc_lamp_key(score: "ChuScore") -> "str | None":
    from ...games.chunithm.models import ChuFullComboType

    mapping = {
        ChuFullComboType.FC: "FC",
        ChuFullComboType.AJ: "AJ",
        ChuFullComboType.AJC: "AJC",
    }
    fc = score.full_combo
    key = mapping.get(fc) if fc is not None else None
    return _LONG_LAMP_FILES[key] if key else None


async def song_scores_bytes(
    row: "ChuSongData",
    pairs: "list[tuple[ChuChartData, ChuScore | None]]",
    *,
    theme: str = kit.DEFAULT_CHU_THEME,
) -> bytes:
    """成绩卡异步渲染入口（预热曲绘后出 PNG 字节）。"""
    from . import assets as chu_assets

    await chu_assets.ensure_jackets([(row.id, row.image)])
    return image_to_bytes(render_song_scores(row, pairs, theme=theme).convert("RGB"))
