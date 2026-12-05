"""中二节奏薄荷（Mint）主题渲染原语库（C1 查歌出图，D17 主题结构首个主题）。

本模块是 mint 主题精调定稿（chunithm-mint-theme-spec.md §2 C1–C8 组件，
用户逐项验收冻结）向正式渲染层的**像素级移植收编**：函数体与坐标自
`local/scratch/chu_extract/` 精调脚本（tune_c1/c3/c4 系列）原样搬运，仅
适配素材路径（static/chu/mint，素材包不入库由用户部署）与字体位置
（static/chu/font）。**勿改动任何槽位坐标 / 字号 / 色值**——版式是
2× 超采样 + 墨迹对齐口径下的验收产物，改动即视觉回归。

依赖边界：本包禁 import nonebot/sqlmodel/maimai_py（渲染纯 PIL），与
core/games/chunithm/ 的拆包纪律同规；异步链路（曲绘在线缓存）在
:mod:`.assets`。
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

from ....config import NICKNAME, plugin_config
from ....constants import SERVICE_LXNS, SERVICE_DISPLAY

# ---------------------------------------------------------------------------
# 主题与素材路径（static/chu/<theme>/，素材包不入库；缺失即 FileNotFoundError，
# 由部署完整性保证——与舞萌 assets.pic 同口径）
# ---------------------------------------------------------------------------

CHU_ROOT = "chu"
DEFAULT_CHU_THEME = "mint"
"""中二渲染默认主题（D17：主题机制自首个主题定型，追加主题零结构改动）。"""

CHU_FONT_DIR = "chu/font"
"""中二专用字体目录（FOT-RodinNTLGPro，Rikka 机台原味方案）。"""


def theme_dir(theme: str = DEFAULT_CHU_THEME) -> Path:
    return Path(plugin_config.awmc_static_path) / CHU_ROOT / theme


def theme_img(name: str, theme: str = DEFAULT_CHU_THEME) -> Image.Image:
    """主题件素材（RGBA 副本——调用方就地绘制，不污染缓存；舞萌 Assets.canvas
    同语义。中二素材件数少，暂不做内存缓存，按需重读）。"""
    return Image.open(theme_dir(theme) / name).convert("RGBA")


def theme_img_optional(
    name: str, theme: str = DEFAULT_CHU_THEME
) -> "Image.Image | None":
    path = theme_dir(theme) / name
    return Image.open(path).convert("RGBA") if path.exists() else None


# ---------------------------------------------------------------------------
# 字体（FOT-RodinNTLGPro B/EB + 通用中文 ResourceHanRoundedCN，进程级缓存）
# ---------------------------------------------------------------------------

_FONT_MAIN = "FOT-RodinNTLGPro-B.otf"
_FONT_NUM = "FOT-RodinNTLGPro-EB.otf"
_FONT_TITLE = "ResourceHanRoundedCN-Bold.ttf"  # static/font 通用区（舞萌共用）

_font_cache: "dict[tuple[str, float], ImageFont.FreeTypeFont]" = {}


def _font(path: Path, size: float) -> ImageFont.FreeTypeFont:
    key = (str(path), size)
    f = _font_cache.get(key)
    if f is None:
        f = ImageFont.truetype(str(path), size)
        _font_cache[key] = f
    return f


def f_main(size: float) -> ImageFont.FreeTypeFont:
    """主文字（曲名/定数/ID/称号正文）：FOT-RodinNTLGPro-B。"""
    return _font(Path(plugin_config.awmc_static_path) / CHU_FONT_DIR / _FONT_MAIN, size)


def f_num(size: float) -> ImageFont.FreeTypeFont:
    """核心数值与强调（分数/Rating/分区标题）：FOT-RodinNTLGPro-EB。"""
    return _font(Path(plugin_config.awmc_static_path) / CHU_FONT_DIR / _FONT_NUM, size)


def f_title(size: float) -> ImageFont.FreeTypeFont:
    """简体中文大标题兜底：ResourceHanRoundedCN-Bold（static/font 通用区）。"""
    return _font(Path(plugin_config.awmc_static_path) / "font" / _FONT_TITLE, size)


# ---------------------------------------------------------------------------
# 色板（spec §1.2 单源；难度色/阴影随 DIFF_SPECS）
# ---------------------------------------------------------------------------

TEXT_MINT = (38, 152, 134, 255)
TITLE_STROKE = (78, 136, 214, 255)
DARK_TEXT = (44, 56, 72, 255)
GRAY_TEXT = (106, 122, 138, 255)
WHITE = (255, 255, 255, 255)

BG_MINT_TOP = (176, 250, 224)
BG_CYAN_MID = (158, 240, 252)
BG_LAV_BOT = (224, 206, 255)

DIFF_SPECS: "dict[str, dict]" = {
    "basic": {
        "grad": ((60, 204, 150), (32, 172, 126)),
        "accent": (28, 162, 118),
        "shadow": (10, 96, 68, 135),
    },
    "advanced": {
        "grad": ((248, 172, 58), (234, 136, 34)),
        "accent": (218, 122, 20),
        "shadow": (152, 68, 4, 145),
    },
    "expert": {
        "grad": ((242, 102, 120), (222, 70, 90)),
        "accent": (212, 62, 82),
        "shadow": (138, 24, 42, 135),
    },
    "master": {
        "grad": ((166, 102, 232), (136, 70, 206)),
        "accent": (128, 64, 198),
        "shadow": (68, 22, 128, 135),
    },
    "ultima": {
        "grad": ((40, 36, 54), (24, 21, 34)),
        "accent": (222, 42, 88),
        "shadow": (8, 6, 14, 175),
    },
    "worlds_end": {
        "grad": ((104, 198, 246), (176, 134, 246)),
        "accent": (66, 140, 208),
        "shadow": (18, 24, 54, 170),
    },
}
"""六难度渐变/强调/阴影（spec §1.2 难度参考色 + §1.3 同色系深阴影定稿）。"""

DIFF_LIST: "list[tuple[str, str, tuple[int, int, int]]]" = [
    ("basic", "BASIC", (46, 188, 138)),
    ("advanced", "ADVANCED", (242, 154, 46)),
    ("expert", "EXPERT", (232, 86, 105)),
    ("master", "MASTER", (151, 86, 219)),
    ("ultima", "ULTIMA", (36, 32, 48)),
]

DIFF_KEYS_5 = ("basic", "advanced", "expert", "master", "ultima")

NOTE_COLORS = {
    "TAP": (238, 86, 108),
    "HOLD": (242, 152, 42),
    "SLIDE": (62, 158, 236),
    "AIR": (56, 194, 106),
    "FLICK": (36, 192, 192),
}


def chu_credit_text(service: "str | None" = SERVICE_LXNS) -> str:
    """对齐舞萌 core/render/tools.py::credit_text 的中二卡面署名（生成者 =
    NICKNAME 变量，未配置回落插件名——2026-12-03 用户指正的替换漏做）。

    ``service`` 传数据源键（如 ``lxns``）或已映射的显示名均可：键经
    ``SERVICE_DISPLAY`` 取品牌名（未登记的原样显示）——署名数据源字面在
    此单点收口（2026-12-05 用户定案：落雪一律 ``Lxns-Network``，舞萌/中二
    统一；定稿脚本页脚的字面 ``LXNS`` 不再使用）。缺省 = 落雪曲库键：C7
    查歌列表页等「只有曲库数据」的卡面沿用；不带数据源的卡面显式传 None。"""
    text = "Designed by shinya."
    if service:
        text += f" Data from {SERVICE_DISPLAY.get(service, service)}."
    return f"{text} Generated by {NICKNAME or 'awmc-helper'} BOT"


# ---------------------------------------------------------------------------
# 渐变与几何原语
# ---------------------------------------------------------------------------


def linear_grad_h(w: int, h: int, c0, c1, c2=None) -> Image.Image:
    strip = Image.new("RGBA", (w, 1))
    px = strip.load()
    assert px is not None  # PIL stub：RGB(A) 画布 load() 恒非 None
    for x in range(w):
        t = x / max(1, w - 1)
        if c2 is None:
            rgb = [int(c0[k] + (c1[k] - c0[k]) * t) for k in range(3)]
        elif t < 0.5:
            f = t * 2
            rgb = [int(c0[k] + (c1[k] - c0[k]) * f) for k in range(3)]
        else:
            f = (t - 0.5) * 2
            rgb = [int(c1[k] + (c2[k] - c1[k]) * f) for k in range(3)]
        px[x, 0] = (*rgb, 255)
    return strip.resize((w, h), Image.Resampling.BILINEAR)


def linear_grad_v(w: int, h: int, c0, c1) -> Image.Image:
    strip = Image.new("RGBA", (1, h))
    px = strip.load()
    assert px is not None
    for y in range(h):
        t = y / max(1, h - 1)
        px[0, y] = (
            int(c0[0] + (c1[0] - c0[0]) * t),
            int(c0[1] + (c1[1] - c0[1]) * t),
            int(c0[2] + (c1[2] - c0[2]) * t),
            255,
        )
    return strip.resize((w, h), Image.Resampling.BILINEAR)


def vertical_gradient(w: int, h: int, stops) -> Image.Image:
    """按位置比例 (0.0~1.0) 生成平滑垂直渐变 RGBA 底图。"""
    strip = Image.new("RGBA", (1, h))
    px = strip.load()
    assert px is not None
    for y in range(h):
        t = y / max(1, h - 1)
        c0, c1c = stops[0], stops[-1]
        for i in range(len(stops) - 1):
            if stops[i][0] <= t <= stops[i + 1][0]:
                c0, c1c = stops[i], stops[i + 1]
                break
        span = max(1e-6, c1c[0] - c0[0])
        f = max(0.0, min(1.0, (t - c0[0]) / span))
        rgb = [int(c0[1][k] + (c1c[1][k] - c0[1][k]) * f) for k in range(3)]
        px[0, y] = (*rgb, 255)
    return strip.resize((w, h), Image.Resampling.BILINEAR)


def cover_resize(im: Image.Image, w: int, h: int) -> Image.Image:
    """等比放大铺满目标尺寸并居中裁剪（CSS object-fit: cover）。"""
    scale = max(w / im.width, h / im.height)
    nw, nh = round(im.width * scale), round(im.height * scale)
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    lx = (nw - w) // 2
    ty = (nh - h) // 2
    return resized.crop((lx, ty, lx + w, ty + h))


def tile_pattern(
    pat: Image.Image, w: int, h: int, alpha_scale: float = 1.0
) -> Image.Image:
    """无缝平铺纹理至指定尺寸，并可调节透明度。"""
    if alpha_scale < 1.0:
        pat = set_alpha(pat, alpha_scale)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    pw, ph = pat.size
    for y in range(0, h, ph):
        for x in range(0, w, pw):
            out.paste(pat, (x, y))
    return out


def set_alpha(im: Image.Image, factor: float) -> Image.Image:
    out = im.copy()
    r, g, b, a = out.split()
    a = a.point(lambda v: int(v * factor))
    return Image.merge("RGBA", (r, g, b, a))


def truncate_px(text: str, font: ImageFont.FreeTypeFont, max_w: float) -> str:
    if font.getlength(text) <= max_w:
        return text
    ell = "…"
    ell_w = font.getlength(ell)
    out = text
    while out and font.getlength(out) + ell_w > max_w:
        out = out[:-1]
    return out + ell


def threshold_bbox(im: Image.Image, alpha_min: int = 16):
    """忽略极淡透明噪点取可见内容包围盒（舞萌 tools.threshold_bbox 同口径）。"""
    a = im.convert("RGBA").getchannel("A")
    mask = a.point(lambda v, lo=alpha_min: 255 if v >= lo else 0)  # type: ignore[arg-type,return-value]
    return mask.getbbox()


# ---------------------------------------------------------------------------
# 面板与文字绘制（2× 超采样 + 墨迹对齐口径，spec §1.3 硬规范）
# ---------------------------------------------------------------------------


def draw_rect_frosted_panel(
    canvas: Image.Image,
    box: "tuple[int, int, int, int]",
    fill_alpha: int = 230,
    border_grad: bool = True,
    top_bar: bool = False,
    shadow_alpha: int = 44,
) -> Image.Image:
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rectangle(
        [x0 + 4, y0 + 5, x1 + 4, y1 + 5], fill=(64, 108, 134, shadow_alpha)
    )
    sh = sh.filter(ImageFilter.GaussianBlur(5))
    out = Image.alpha_composite(canvas, sh)

    card = linear_grad_v(w, h, (248, 255, 253), (254, 252, 255))
    card.putalpha(Image.new("L", (w, h), fill_alpha))
    out.alpha_composite(card, (x0, y0))

    if top_bar:
        tb = linear_grad_h(w, 4, (64, 214, 178), (102, 198, 248), (176, 138, 244))
        out.alpha_composite(tb, (x0, y0))

    if border_grad:
        bgrad = linear_grad_h(w, h, (92, 222, 188), (112, 196, 246), (178, 144, 242))
        bmask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(bmask).rectangle([0, 0, w - 1, h - 1], outline=225, width=2)
        bgrad.putalpha(bmask)
        out.alpha_composite(bgrad, (x0, y0))
    return out


def draw_panel_outer_border(im: Image.Image, box) -> Image.Image:
    """最后一层叠加 2px 连续薄荷→冰青→薰衣草渐变外框（防被表头色条吃掉）。"""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    bgrad = linear_grad_h(w, h, (92, 222, 188), (112, 196, 246), (178, 144, 242))
    bmask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(bmask).rectangle([0, 0, w - 1, h - 1], outline=235, width=2)
    bgrad.putalpha(bmask)
    im.alpha_composite(bgrad, (x0, y0))
    return im


def draw_ss_text(
    canvas: Image.Image,
    xy,
    text: str,
    font_fn,
    size: float,
    fill,
    *,
    anchor: str = "lm",
    stroke_width: float = 0,
    stroke_fill=None,
    shadow_fill=None,
    shadow_offset: "tuple[float, float]" = (1.0, 1.0),
) -> None:
    """局部 2× 超采样文字绘制辅助（不建整图大图，速度快且全字号零锯齿/零
    hinting 错位；spec §1.3 小字号抗锯齿硬规范）。"""
    S = 2
    f2 = font_fn(round(size * S))
    # 估算紧包盒
    dummy = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bb = dummy.textbbox((0, 0), text, font=f2, stroke_width=round(stroke_width * S))
    pad = round((stroke_width + 4) * S)
    tw = max(1, (bb[2] - bb[0]) + pad * 2)
    th = max(1, (bb[3] - bb[1]) + pad * 2)
    # 用简单画布足够覆盖锚点
    w1 = int(tw / S) + 12
    h1 = int(th / S) + 12
    layer = Image.new("RGBA", (w1 * S, h1 * S), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    # 根据 anchor 选择局部原点
    ax = {"l": 6, "m": w1 / 2, "r": w1 - 6}[anchor[0]]
    ay = {"t": 6, "m": h1 / 2, "b": h1 - 6, "s": h1 - 10}[anchor[1]]
    if shadow_fill:
        ld.text(
            ((ax + shadow_offset[0]) * S, (ay + shadow_offset[1]) * S),
            text,
            font=f2,
            fill=shadow_fill,
            anchor=anchor,
        )
    ld.text(
        (ax * S, ay * S),
        text,
        font=f2,
        fill=fill,
        anchor=anchor,
        stroke_width=round(stroke_width * S) if stroke_width else 0,
        stroke_fill=stroke_fill,
    )
    img1 = layer.resize((w1, h1), Image.Resampling.LANCZOS)
    canvas.alpha_composite(img1, (round(xy[0] - ax), round(xy[1] - ay)))


def _paste_ink_centered(
    dst: Image.Image,
    center_xy,
    text: str,
    font_fn,
    size: float,
    fill,
) -> None:
    """2× 超采样并按实际字形墨迹 bbox 严格几何居中贴图（消除 em-box 基线偏心）。"""
    S = 2
    f2 = font_fn(round(size * S))
    tw = max(400, int(f2.getlength(text)) + 80)
    th = max(120, int(size * S * 2.5) + 40)
    tmp = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(tmp).text((tw / 2, th / 2), text, font=f2, fill=fill, anchor="mm")
    bb = tmp.getbbox()
    if not bb:
        return
    pad = 2
    crop = tmp.crop(
        (
            max(0, bb[0] - pad),
            max(0, bb[1] - pad),
            min(tmp.width, bb[2] + pad),
            min(tmp.height, bb[3] + pad),
        )
    )
    cw = max(1, round(crop.width / S))
    ch = max(1, round(crop.height / S))
    g1 = crop.resize((cw, ch), Image.Resampling.LANCZOS)
    px = round(center_xy[0] - cw / 2)
    py = round(center_xy[1] - ch / 2)
    dst.alpha_composite(g1, (px, py))


# ---------------------------------------------------------------------------
# 薄荷动态底图（对标舞萌 tools.generate_prism_bg 拓展模式，spec §1.1 审美红线 3）
# ---------------------------------------------------------------------------


def diagonal_mint_base(w: int, h: int, verse_tex: Image.Image) -> Image.Image:
    """官方 10_verse 柔滑薄荷斜向极光底 + 微垂直柔化（任何画幅不生硬）。"""
    base = cover_resize(verse_tex, w, h)
    base = base.filter(ImageFilter.GaussianBlur(1.5))
    base = ImageEnhance.Brightness(base).enhance(1.04)
    grad = vertical_gradient(
        w, h, [(0.0, BG_MINT_TOP), (0.48, BG_CYAN_MID), (1.0, BG_LAV_BOT)]
    )
    return Image.blend(base, grad, 0.34)


def generate_mint_dynamic_bg(
    w: int,
    h: int,
    *,
    theme: str = DEFAULT_CHU_THEME,
    separator: "Image.Image | None" = None,
    separator_y: "int | None" = None,
) -> Image.Image:
    """薄荷动态延展底图（任意高度不拉伸）：母底 + 顶饰 + 星光 + 网格 + 托景。"""
    verse_tex = theme_img("base_verse.png", theme)
    top_aurora = theme_img("bg_top_aurora.png", theme)
    shines = theme_img("bg_shines.png", theme)
    pattern = theme_img("pattern.png", theme)
    bottom_ring = theme_img("bg_bottom_ring.png", theme)

    im = diagonal_mint_base(w, h, verse_tex)
    ta = top_aurora.resize(
        (w, int(w * top_aurora.height / top_aurora.width)), Image.Resampling.LANCZOS
    )
    im.alpha_composite(ta, (0, 0))
    sh = shines.resize(
        (w, int(w * shines.height / shines.width)), Image.Resampling.LANCZOS
    )
    im.alpha_composite(sh, (0, 0))
    im = Image.alpha_composite(im, tile_pattern(pattern, w, h, 1.0))
    br = bottom_ring.resize(
        (w, int(w * bottom_ring.height / bottom_ring.width)), Image.Resampling.LANCZOS
    )
    im.alpha_composite(br, (0, h - br.height))
    if separator is not None and separator_y is not None:
        sw = w - 200
        sp = separator.resize((sw, separator.height), Image.Resampling.LANCZOS)
        im.alpha_composite(sp, (100, separator_y))
    return im


def build_mint_base_1200x1300(theme: str = DEFAULT_CHU_THEME) -> Image.Image:
    """1200×1300 竖版底图（谱面详情卡固定画幅）。"""
    W, H = 1200, 1300
    base = generate_mint_dynamic_bg(W, H, theme=theme)
    verse_tex = theme_img("base_verse.png", theme)
    # 原精调口径：verse 覆层模糊提亮 + 34% 渐变混合（generate_mint_dynamic_bg
    # 内部已含同款；此处按原函数补 grid_cross 十字网格淡层）
    scale = max(W / verse_tex.width, H / verse_tex.height)
    nw, nh = int(verse_tex.width * scale), int(verse_tex.height * scale)
    v = cover_resize(verse_tex, nw, nh).crop(
        ((nw - W) // 2, (nh - H) // 2, (nw + W) // 2, (nh + H) // 2)
    )
    v = ImageEnhance.Brightness(v.filter(ImageFilter.GaussianBlur(1.5))).enhance(1.04)
    grad = vertical_gradient(
        W, H, [(0.0, BG_MINT_TOP), (0.48, BG_CYAN_MID), (1.0, BG_LAV_BOT)]
    )
    base = Image.blend(
        base, Image.blend(v, grad.resize((W, H), Image.Resampling.BILINEAR), 0.34), 0.5
    )
    grid64 = theme_img("grid_cross_64.png", theme)
    pat = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    for y in range(0, H, 64):
        for x in range(0, W, 64):
            pat.alpha_composite(grid64, (x, y))
    pat.putalpha(pat.getchannel("A").point(lambda a: int(a * 0.18)))
    return Image.alpha_composite(base, pat)


def soft_we_texture(w: int, h: int, theme: str = DEFAULT_CHU_THEME) -> Image.Image:
    """WE 柔化彩纹底（官方 strip_worlds_end 裁净版缩放降饱和提亮）。"""
    raw = theme_img("sl_worlds_end.png", theme).resize((w, h), Image.Resampling.LANCZOS)
    rgb = ImageEnhance.Color(raw.convert("RGB")).enhance(0.62)
    rgb = ImageEnhance.Brightness(rgb).enhance(1.12)
    rgb = Image.blend(rgb, Image.new("RGB", (w, h), (255, 255, 255)), 0.08)
    return rgb.convert("RGBA")


def ink_x_shift(font: ImageFont.FreeTypeFont, text: str, anchor: str = "lm") -> float:
    """计算文本「墨迹对齐」所需的 x 平移量（去除字形两侧 side bearing 空白）。

    spec §1.3 固化规范：数字 ``1`` 两侧留有明显空白，按 advance 锚点对齐时首列
    墨迹会被挤偏。本函数经 ``font.getmask2`` 测出实际着墨区间，按 anchor 语义
    换算整体平移（分数内部字距不变）；**行卡定数→Ra 行例外，保持 advance 对齐**。
    """
    mask, offset = font.getmask2(text, anchor=anchor)
    mbb = mask.getbbox()
    if mbb is None:
        return 0.0
    left = offset[0] + mbb[0]
    right = offset[0] + mbb[2]
    h = anchor[0]
    if h == "l":
        return float(-left)
    if h == "r":
        return float(-right)
    if h == "m":
        return float(-(left + right) / 2.0)
    return 0.0


def tint_white_sprite(im: Image.Image, rgb: "tuple[int, int, int]") -> Image.Image:
    """将白色前景的官方位图精灵染成指定 RGB（保留原 alpha 与亮度轮廓）。"""
    rgba = im.convert("RGBA")
    r, g, b, a = rgba.split()
    lum = Image.merge("RGB", (r, g, b)).convert("L")
    tr = lum.point(lambda v: int(v * rgb[0] / 255))
    tg = lum.point(lambda v: int(v * rgb[1] / 255))
    tb = lum.point(lambda v: int(v * rgb[2] / 255))
    return Image.merge("RGBA", (tr, tg, tb, a))
