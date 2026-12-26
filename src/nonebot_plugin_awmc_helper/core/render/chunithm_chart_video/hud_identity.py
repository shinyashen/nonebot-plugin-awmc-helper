"""HUD 左上玩家名与头像的可选覆盖层。

落雪 HUD pack 把默认玩家名和游戏角色头像烘焙在底图里，没有独立 slot。
本模块在 HUD 合成完成后局部擦除玩家名，并按需覆盖 QQ 头像；头像缺失时不
触碰原区域，保留落雪素材作为 fallback。
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageOps, ImageDraw, ImageFont

AUTOPLAY_PLAYER_NAME = "AUTOPLAY"
FULLWIDTH_PLAYER_NAME_MAX_LENGTH = 8

# 1920×1080 HUD 坐标；左框保留 Lv. 与底图边框，右框仅覆盖头像角色所在区域。
_NAME_PATCH_BOX = (221, 93, 455, 150)
_NAME_INK_X = 234
_NAME_INK_CENTER_Y = 120
# 1280×720 生产帧实测斜线方框为 56×56，按视觉留白右移 1px 后为 x=312..368。
_AVATAR_BOX = (468, 86, 552, 170)


def display_player_name(name: str) -> str:
    """生成玩家名显示文本。

    短名称若每个字符都有标准 ASCII 全角形式，就统一用全角排版；达到长度
    上限或含有其它文字体系时保持原样，避免一行内混用两种半宽形态。
    """
    value = " ".join(name.strip().split()) or AUTOPLAY_PLAYER_NAME
    if len(value) > FULLWIDTH_PLAYER_NAME_MAX_LENGTH:
        return value

    converted: list[str] = []
    for char in value:
        codepoint = ord(char)
        if char == " ":
            converted.append("\u3000")
        elif 0x21 <= codepoint <= 0x7E:
            converted.append(chr(codepoint + 0xFEE0))
        else:
            return value
    return "".join(converted)


def _scale_box(
    box: tuple[int, int, int, int],
    width: int,
    height: int,
) -> tuple[int, int, int, int]:
    scale_x = width / 1920
    scale_y = height / 1080
    return (
        round(box[0] * scale_x),
        round(box[1] * scale_y),
        round(box[2] * scale_x),
        round(box[3] * scale_y),
    )


def _fit_text(
    font: ImageFont.FreeTypeFont,
    text: str,
    max_width: float,
) -> str:
    if font.getlength(text) <= max_width:
        return text
    ellipsis = "…"
    available = max_width - font.getlength(ellipsis)
    if available <= 0:
        return ellipsis
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if font.getlength(text[:middle]) <= available:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip() + ellipsis


def _fit_font_and_text(
    font: ImageFont.FreeTypeFont,
    text: str,
    max_width: float,
) -> tuple[ImageFont.FreeTypeFont, str]:
    """先等比缩小字号，仍放不下时才省略尾部字符。"""
    width = font.getlength(text)
    if width <= max_width:
        return font, text
    target_size = max(1, int(font.size * max_width / width))
    smaller = font.font_variant(size=target_size)
    if smaller.getlength(text) <= max_width:
        return smaller, text
    return smaller, _fit_text(smaller, text, max_width)


def _erase_baked_name(
    image: Image.Image,
    *,
    patch_box: tuple[int, int, int, int],
) -> None:
    """用每一行的亮部背景覆盖烘焙字形，保留原有纵向渐变。"""
    x0, y0, x1, y1 = patch_box
    pixels = np.asarray(image, dtype="u1")
    region = pixels[y0:y1, x0:x1, :3]
    if region.size == 0:
        return
    draw = ImageDraw.Draw(image)
    for offset, row in enumerate(region):
        luminance = row.mean(axis=1)
        cutoff = np.percentile(luminance, 70)
        background = np.median(row[luminance >= cutoff], axis=0)
        color = tuple(round(channel) for channel in background)
        draw.line(
            (x0, y0 + offset, x1 - 1, y0 + offset),
            fill=(*color, 255),
        )


def _paste_avatar(
    image: Image.Image,
    avatar_png: bytes,
    *,
    avatar_box: tuple[int, int, int, int],
) -> None:
    try:
        avatar = Image.open(io.BytesIO(avatar_png)).convert("RGBA")
    except (OSError, ValueError):
        return
    x0, y0, x1, y1 = avatar_box
    width, height = x1 - x0, y1 - y0
    if width <= 0 or height <= 0:
        return
    avatar = ImageOps.fit(
        avatar,
        (width, height),
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.5),
    )
    mask = Image.new("L", (width, height))
    radius = max(1, round(2 * min(width, height) / 56))
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, width - 1, height - 1),
        radius=radius,
        fill=255,
    )
    image.paste(avatar, (x0, y0), mask)


def apply_hud_identity(
    image: Image.Image,
    *,
    player_name: str,
    font: ImageFont.FreeTypeFont,
    avatar_png: bytes | None = None,
) -> Image.Image:
    """返回带玩家名和可选头像覆盖的副本。"""
    result = image.copy()
    width, height = result.size
    patch_box = _scale_box(_NAME_PATCH_BOX, width, height)
    avatar_box = _scale_box(_AVATAR_BOX, width, height)

    _erase_baked_name(result, patch_box=patch_box)
    ink_x = round(_NAME_INK_X * width / 1920)
    center_y = round(_NAME_INK_CENTER_Y * height / 1080)
    max_width = max(0, patch_box[2] - ink_x - max(1, width // 640))
    text = display_player_name(player_name)
    font, text = _fit_font_and_text(font, text, max_width)
    mask_bounds = font.getmask(text).getbbox()
    ink_shift = mask_bounds[0] if mask_bounds is not None else 0
    text_bounds = font.getbbox(text, anchor="ls")
    baseline_y = center_y - (text_bounds[1] + text_bounds[3]) / 2
    ImageDraw.Draw(result).text(
        (ink_x - ink_shift, baseline_y),
        text,
        font=font,
        fill=(24, 30, 44, 255),
        anchor="ls",
    )
    if avatar_png is not None:
        _paste_avatar(result, avatar_png, avatar_box=avatar_box)
    return result


__all__ = [
    "AUTOPLAY_PLAYER_NAME",
    "FULLWIDTH_PLAYER_NAME_MAX_LENGTH",
    "apply_hud_identity",
    "display_player_name",
]
