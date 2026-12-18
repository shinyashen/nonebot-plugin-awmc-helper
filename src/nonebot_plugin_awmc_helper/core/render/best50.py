"""B50 成绩图（视觉对齐 Hoshino 版 maimaiDX：core/image/best50.py + base.py）。

- 主题底图 ``{theme}/b50.png``（1400×1600），prism_plus/circle 双主题；
- 头部落雪名片：logo、名牌（落雪 name_plate → 在线 UI_Plate_XXXXXX；
  水鱼 plate 字符串 → plate_version；缺省 UI_Plate_550101）、头像
  （落雪 icon → 在线 UI_Icon_XXXXXX → QQ 头像 → 缺省 UI_Icon_509506）、
  DXRating 段位徽章（circle 高 rating 用带星版式）、Drating 数字图、
  段位认定牌（course_rank）与 でらっクラス徽章（class_rank）、称号条
  （无称号回退 B35/B15 统计条）、署名行（含数据来源）；
- 成绩行：b35 35 条 + b15 15 条，5 列布局，行卡 ``b50_score_{难度}.png``；
  标题/达成率/RA/DX 分按难度配色（白，Re:Master 紫），曲目 ID 按难度配色，
  数字一律 Torus（等宽字体过宽会与右侧 DX 分重叠）；曲目 ID 展示游戏内
  全 ID（落雪成绩缺 10000 位，水鱼已是全 id），标题超宽省略号截断。
"""

import asyncio
import colorsys
from io import BytesIO
from bisect import bisect_right
from typing import cast
from functools import lru_cache
from collections import Counter
from collections.abc import Callable

from PIL import Image, ImageDraw
from nonebot import logger
from maimai_py import (
    Player,
    SongType,
    LevelIndex,
    ScoreExtend,
)

from . import jp_cover
from ..http import create_smart_client
from .fonts import FONT_HAN, FONT_NUM, font
from .tools import (
    WHITE,
    CELL_COVER_75,
    ID_TEXT_COLORS,
    DIFF_TEXT_COLORS,
    fit_into,
    credit_text,
    image_to_bytes,
    theme_text_color,
    truncate_hoshino,
)
from .assets import assets, online_item_cache_dir
from ..plates import norm_plate
from ...config import plugin_config
from .download import DownloadGate, download_to_file
from .nb_chart import paste_logo
from .star_rate import dx_star67_icon
from ..star_rate import RANK_PLATES, StarMeta, star_tier_of
from ...constants import (
    SYNC_FILE,
    COMBO_FILE,
    DX_ID_OFFSET,
    THEME_CIRCLE,
    DEFAULT_THEME,
    SERVICE_DISPLAY,
    ds_text,
    root_song_id,
)
from .table_layout import (
    B50_B15_TOP,
    B50_B35_TOP,
    SCORE_ROW_GAP,
    SCORE_ROW_COLS,
    SCORE_ROW_START_X,
    SCORE_ROW_COL_STEP,
)

RA_THRESHOLD = [
    (1000, "01"),
    (2000, "02"),
    (4000, "03"),
    (7000, "04"),
    (10000, "05"),
    (12000, "06"),
    (13000, "07"),
    (14000, "08"),
    (14500, "09"),
    (15000, "10"),
]

B40_ROW_STEP = 125
"""b40 版式行距（行间 16）：行卡区收窄换取 25/15 区间间隙（用户拍板 2026-10-02）。"""

B40_B15_TOP = 941
"""b40 版式 b15 区起点：25 区底 844 + 区间 97；末行底 941+2×125+109=1300，
彩虹（底图拱 990–1380）上半遮进行卡、下段留作装饰（karenbot-combo-notes §13.2）。"""


DIFF_BG = {
    LevelIndex.BASIC: "b50_score_basic.png",
    LevelIndex.ADVANCED: "b50_score_advanced.png",
    LevelIndex.EXPERT: "b50_score_expert.png",
    LevelIndex.MASTER: "b50_score_master.png",
    LevelIndex.ReMASTER: "b50_score_remaster.png",
}


@lru_cache(maxsize=5)
def _score_row_bg(level_index: LevelIndex) -> Image.Image:
    """难度行卡底图（进程级缓存，B50/进度卡 50~80 行共用；返回值只读共用）。"""
    return Image.open(
        assets.static_path() / "mai" / "pic" / DIFF_BG[level_index]
    ).convert("RGBA")


@lru_cache(maxsize=5)
def _score_row_bg_plain(level_index: LevelIndex) -> Image.Image:
    """无 fc/fs 占位灰圆的行卡底图变体（2fRATE 排行榜行专用：帧不带连击/
    Sync 判定，灰圆空占位只余噪音，用户拍板直接不渲染）。

    修补做法：灰圆与其抗锯齿边缘均为 r=g=b 纯灰，落在纯白面板上（紫带
    色相不同不受影响），槽位邻域内色键替换为白即得；原素材不动，进程内
    缓存只读共用。
    """
    im = _score_row_bg(level_index).copy()
    px = im.load()
    if px is None:
        return im
    for y in range(60, im.height):  # 圆只可能在下部白面板区（紫带以下）
        for x in range(140, 230):  # fc/fs 槽位邻域
            # stub 的 PixelAccess 取值联合含 float 分支，显式收窄（star_rate 同款）
            r, g, b, a = cast("tuple[int, int, int, int]", px[x, y])
            if r == g == b and 180 < r < 255:
                px[x, y] = (255, 255, 255, a)
    return im


UTAGE_BAND_COLOR = (235, 119, 237)
"""宴谱行卡主色 #EB77ED（粉紫，区别于 BASIC 绿）。"""

UTAGE_ID_COLOR = (*UTAGE_BAND_COLOR, 255)
"""宴谱行卡曲目 ID 文字色（ID 落在白色底条上，同主色；对应 BASIC 绿 ID 字）。"""


@lru_cache(maxsize=1)
def _utage_score_bg() -> Image.Image:
    """由 BASIC 绿卡程序化染出宴谱底图（主色 #EB77ED），进程内缓存。

    做法：取底图出现最多的高饱和像素为源主色，在 HSV 空间全图色相
    旋转到目标色相、饱和度/明度等比缩放使源主色精确落在 #EB77ED；
    其中明度缩放只作用于有彩度的像素（否则浅灰圆会被推成纯白），
    白/灰区域完全不动，圆角与留白原样保留。返回值只读共用，
    调用方不得修改。
    """
    src = Image.open(
        assets.static_path() / "mai" / "pic" / DIFF_BG[LevelIndex.BASIC]
    ).convert("RGBA")
    alpha = src.getchannel("A")
    hsv = src.convert("RGB").convert("HSV")
    # 源主色取高饱和像素的众数（避开白色留白与抗锯齿边缘）
    # HSV 像素实为 (h, s, v) 三元组；stub 联合含 float 分支，显式收窄
    pixels = cast("tuple[tuple[int, int, int], ...]", hsv.get_flattened_data())
    counter = Counter(px for px in pixels if px[1] >= 128 and px[2] >= 128)
    if not counter:
        # 素材无高亮像素（异常/纯灰白图）：源主色无从取，回退原图不动色相
        return src
    dominant = counter.most_common(1)[0][0]
    th, ts, tv = colorsys.rgb_to_hsv(
        UTAGE_BAND_COLOR[0] / 255, UTAGE_BAND_COLOR[1] / 255, UTAGE_BAND_COLOR[2] / 255
    )
    dh = (round(th * 255) - dominant[0]) % 256
    ks = ts * 255 / dominant[1]
    kv = tv * 255 / dominant[2]
    h_ch, s_ch, v_ch = hsv.split()

    # Pillow 12 的 point() 重载会让内联 lambda 的参数类型推断跑偏，
    # 一律用具名 int 签名函数（Callable[[int], float] 的精确匹配）
    def _shift_h(x: int) -> int:
        return (x + dh) % 256

    def _scale_s(x: int) -> int:
        return min(255, round(x * ks))

    def _scale_v(x: int) -> int:
        return min(255, round(x * kv))

    # 同一 H/S 染色下，V 缩放与不缩放各出一份，按「有彩度」掩码逐像素取用
    def _hs_chans(scale_v: bool) -> tuple[Image.Image, Image.Image, Image.Image]:
        return (
            h_ch.point(_shift_h),
            s_ch.point(_scale_s),
            v_ch.point(_scale_v) if scale_v else v_ch,
        )

    def _has_chroma(x: int) -> int:
        return 255 if x >= 24 else 0

    mask = s_ch.point(_has_chroma)
    tinted = Image.composite(
        Image.merge("HSV", _hs_chans(True)).convert("RGB"),
        Image.merge("HSV", _hs_chans(False)).convert("RGB"),
        mask,
    ).convert("RGBA")
    tinted.putalpha(alpha)
    return tinted


# circle 主题 DXRating ≥14000 的星级（Hoshino _ra_pic_star 同款阈值）
RA_STAR_THRESHOLDS = [
    14000,
    14250,
    14500,
    14750,
    15000,
    15250,
    15500,
    15750,
    16000,
    16250,
    16500,
    16750,
]
RA_STAR_NUMS = [1, 2, 1, 2, 1, 2, 3, 4, 1, 2, 3, 4]

_ITEM_GATE = DownloadGate()
"""在线素材下载去重（同文件并发只发一次请求）。"""


def _item_host() -> str:
    """收藏品在线素材站：与别名 API 同站，跟随 ``awmc_yuzu_proxy`` 双域切换
    （CN 部署走 .cn 中转，素材下载不再固定打 .moe 慢域）。"""
    from ..ext.yuzu import YUZU_DOMAIN_CN, YUZU_DOMAIN_MOE

    return (
        YUZU_DOMAIN_CN if plugin_config.awmc_yuzu_proxy else YUZU_DOMAIN_MOE
    ) + "/assets/maimaidx"


def game_song_id(score: ScoreExtend) -> int:
    """游戏内曲目 ID：落雪 DX 谱 id 缺 DX_ID_OFFSET 位（水鱼为全 id），展示时补全。"""
    if score.type == SongType.DX and score.id < DX_ID_OFFSET:
        return score.id + DX_ID_OFFSET
    return score.id


def cover_song_id(score: ScoreExtend) -> int:
    """曲绘文件 ID：素材包封面按根 id 命名——DX 展示 id（根+DX_ID_OFFSET）与
    水鱼全 id 取模归一到根 id，落雪缺位 id 本就是根 id。

    宴谱 diff id = UTAGE_ID_BASE + level_id × UTAGE_LEVEL_STRIDE + 根 id
    （步进恰 10000，取模即根 id）＝宿主曲 id：宿主曲的标准/DX 谱面封面与
    宴谱同曲同图；纯宴谱曲（[宴]Oshama Scramble! (Cranky Remix)＝998、
    [幸]犬日和。(はっぴー歌唱Ver)＝851，国服无标准/DX 谱面）素材包同样按
    根 id 收录其官方曲绘（已与 otoge-db 官方 jacket 逐一比对确认），取模
    同样命中。新版本素材包未收录的新宴谱宿主由 cover 候选链落占位图。
    """
    return root_song_id(score.id)


async def prefetch_score_covers(
    scores: list[ScoreExtend], *, parallelism: int = 8
) -> None:
    """按曲绘文件 id 预取 B50 族封面（在线兜底入口的统一接线）。

    水鱼成绩已是根 id，落雪 DX/宴谱可能是五/六位展示 id；渲染行卡统一按
    ``cover_song_id`` 读取根 id 文件，因此预取也必须使用同一归一结果。
    """
    song_ids = list(dict.fromkeys(cover_song_id(score) for score in scores))
    sem = asyncio.Semaphore(parallelism)

    async def _one(song_id: int) -> None:
        async with sem:
            await jp_cover.get_cover_path(song_id)

    await asyncio.gather(*(_one(song_id) for song_id in song_ids))


def dani_plate_num(course_rank: int) -> str:
    """段位认定牌文件序号：>10 段文件号跳一位（Hoshino 同款）。"""
    return f"{course_rank if course_rank <= 10 else course_rank + 1:02d}"


def ra_badge_num(rating: int, theme: str = DEFAULT_THEME) -> str:
    """DXRating 段位牌号：≥15000 归 11 号；circle 主题 16000–16999 用 12 号。"""
    for limit, n in RA_THRESHOLD:
        if rating < limit:
            return n
    if theme == THEME_CIRCLE:
        if rating < 16000:
            return "11"
        if rating < 17000:
            return "12"
    return "11"


OLD_RA_THRESHOLD = [
    (1000, "01"),
    (2000, "02"),
    (3000, "03"),
    (4000, "04"),
    (5000, "05"),
    (6000, "06"),
    (7000, "07"),
    (8000, "08"),
    (8500, "09"),
]
"""旧 rating 语境（FiNALE 口径 b40）的 DXRating 分段：每 1000 一档到 8000、
8000–8499 归 09、≥8500 封顶 11 号——旧系数数值域低（单曲上限 ≈200），无
10/12 号。取材用户 maimaiDX fork 合并上游前的 b40 实现（shinyashen/maimaiDX
5d2cc02635「增加b40」引入、bc077f9d50「修复b40计算」未动此表）。"""


def old_ra_badge_num(rating: int) -> str:
    """b40 头部 DXRating 牌号（旧 rating 语境，与 :func:`ra_badge_num` 的
    语境差异：无主题 12 号、无带星版式——fork 原样，恒标准 186×35 槽位）。"""
    for limit, n in OLD_RA_THRESHOLD:
        if rating < limit:
            return n
    return "11"


def ra_star_num(rating: int) -> str:
    """circle 高 rating 星级文件号（rating ≥ 14000 前置由调用方保证）。

    函数内仍钳住下标防负：rating < 14000 时 ``bisect_right - 1`` 为 -1，
    裸取会错拿末档星级。
    """
    idx = max(0, bisect_right(RA_STAR_THRESHOLDS, rating) - 1)
    return f"0{RA_STAR_NUMS[idx]}"


async def _fetch_item_image(kind: str, item_id: int) -> Image.Image | None:
    """收藏品原图（kind: plate/icon）：本地缓存 → yuzuchan 在线（可关）。

    失败返回 None，由调用方走回退链；下载按目标路径去重。
    """
    path = online_item_cache_dir(kind) / f"UI_{kind.capitalize()}_{item_id:06d}.png"
    if path.exists():
        return Image.open(path).convert("RGBA")
    if not plugin_config.awmc_assets_online:
        return None
    url = f"{_item_host()}/{kind}/{path.name}"
    if not await _ITEM_GATE.run(
        path, lambda: download_to_file(url, path, subject="b50：在线素材")
    ):
        return None
    return Image.open(path).convert("RGBA")


async def _qq_avatar(qqid: int) -> Image.Image | None:
    """QQ 头像（无落雪头像时的回退）。

    经 :func:`core.http.create_smart_client` 走统一智能代理分流（裸
    ``httpx.AsyncClient`` 会把 q1.qlogo.cn 送进全局代理，CN 站反而变慢/失败）。
    """
    try:
        async with create_smart_client(timeout=10) as client:
            resp = await client.get(
                "https://q1.qlogo.cn/g",
                params={"b": "qq", "nk": str(qqid), "s": 100},
            )
            resp.raise_for_status()
            return Image.open(BytesIO(resp.content)).convert("RGBA")
    except Exception as e:
        logger.warning(f"b50：QQ 头像获取失败（{e}）")
        return None


def _version_plate_image(plate: str) -> Image.Image | None:
    """水鱼版本牌字符串转本地牌头图；先归一繁体/和制牌字再拆版本与牌种。"""
    raw = plate.strip()
    if len(raw) < 2:
        return None
    return assets.plate_version(norm_plate(raw[0]), norm_plate(raw[1:]))


async def _player_plate_image(
    player: Player | None,
    *,
    nameplate_image: bytes | None = None,
) -> Image.Image:
    """按数据源身份字段取 B50 头部名牌，失败逐级回退到默认牌框。

    - 水鱼：``DivingFishPlayer.plate`` 是版本牌字符串，如「彩将」；
    - 落雪/其它收藏品源：``name_plate`` 是收藏品对象，按 id 在线取图；
    - NET：``nameplate_image`` 注入装备中的姓名框原图；
    - 均缺失：默认 ``UI_Plate_550101``。
    """
    version_plate = getattr(player, "plate", None)
    if isinstance(version_plate, str):
        plate_img = _version_plate_image(version_plate)
        if plate_img is not None:
            return plate_img

    plate_item = getattr(player, "name_plate", None)
    if isinstance(plate_item, str):
        plate_img = _version_plate_image(plate_item)
        if plate_img is not None:
            return plate_img
    elif plate_item is not None:
        plate_img = await _fetch_item_image("plate", plate_item.id)
        if plate_img is not None:
            return plate_img

    if nameplate_image:
        return fit_into(
            Image.open(BytesIO(nameplate_image)).convert("RGBA"),
            (800, 130),
            allow_upscale=True,
        )
    return assets.get(assets.static_path() / "mai" / "pic" / "UI_Plate_550101.png")


async def _draw_header(
    im: Image.Image,
    draw: ImageDraw.ImageDraw,
    *,
    player_name: str,
    player: Player | None,
    qqid: int | None,
    rating: int,
    rating_b35: int,
    rating_b15: int,
    theme: str,
    icon_image: bytes | None = None,
    trophy_name: str | None = None,
    trophy_color: str | None = None,
    course_image: bytes | None = None,
    class_image: bytes | None = None,
    nameplate_image: bytes | None = None,
    force_trophy_name: bool = False,
    layout: str = "b50",
    star_meta: "StarMeta | None" = None,
    plain_header: bool = False,
) -> None:
    """头部落雪名片，元素与层级顺序照搬 Hoshino PlayerBest50.draw。

    NET 数据源无 Player 概念，经 icon_image（头像原始 bytes）、
    trophy_name/trophy_color（NET 首页称号与稀有度）、course_image/
    class_image（NET 官方段位认定/でらっクラス徽章图）、nameplate_image
    （NET 收藏品页装备中姓名框图）注入身份；仅在 player 缺失/无对应字段时
    生效。边框 NET 收藏品页有但本卡版式不渲染，不采集。``layout``：与
    成绩行版式联动（b40 → 头部徽章走旧 rating 语境分段）。

    ``plain_header``：无官方身份的外部数据源卡（2fRATE 排行榜玩家）置位——
    course/class 徽章槽留空，不落 course_rank/class_rank 默认素材。
    """
    pic = assets.static_path() / "mai" / "pic"
    paste_logo(im, theme, (14, 60))

    # 名牌：水鱼版本牌字符串 → plate_version；落雪收藏牌 → 在线素材；
    # NET 装备中姓名框 → 官方原图放大适配；缺省 550101
    plate_img = await _player_plate_image(player, nameplate_image=nameplate_image)
    im.alpha_composite(plate_img.resize((800, 130)), (300, 60))

    # 头像：落雪 icon → NET 头像 bytes → QQ 头像 → 缺省 509506
    icon_img = None
    icon_item = getattr(player, "icon", None)
    if icon_item is not None:
        icon_img = await _fetch_item_image("icon", icon_item.id)
    if icon_img is None and icon_image:
        icon_img = Image.open(BytesIO(icon_image)).convert("RGBA")
    if icon_img is None and qqid is not None:
        icon_img = await _qq_avatar(qqid)
    if icon_img is None:
        icon_img = assets.get(pic / "UI_Icon_509506.png")
    im.alpha_composite(icon_img.resize((120, 120)), (305, 65))

    # DXRating 段位徽章 + rating 数字（circle 高 rating 用带星版式）；
    # b40 旧 rating 语境：分段表不同（old_ra_badge_num）且无带星版式（fork 原样）；
    # star50 卡：牌位改绘段位牌（circle 色阶牌 + 星档 + 右对齐 rating），不画官方牌
    badge_size, star_img = (186, 35), None
    num_x, num_y, num_gap, num_size = 520, 80, 15, (17, 20)
    if star_meta is not None:
        # star50 卡：DXRating 牌位改绘段位牌（含右对齐 rating），不画官方牌
        _draw_star50_badge(im, draw, theme, star_meta)
    else:
        if layout == "b40":
            badge_num = old_ra_badge_num(rating)
        else:
            badge_num = ra_badge_num(rating, theme)
            if theme == THEME_CIRCLE and rating >= 14000:
                badge_size = (170, 35)
                star_img = assets.pic(
                    f"UI_CMN_DXRating_Star_{ra_star_num(rating)}.png", theme
                ).resize((21, 35))
                num_x, num_y, num_gap, num_size = 515, 82, 13, (14, 17)
        im.alpha_composite(
            assets.pic(f"UI_CMN_DXRating_{badge_num}.png", theme).resize(badge_size),
            (435, 72),
        )
        if star_img is not None:
            im.alpha_composite(star_img, (590, 72))
        for n, digit in enumerate(f"{rating:05d}"):
            im.alpha_composite(
                assets.get(pic / f"UI_NUM_Drating_{digit}.png").resize(num_size),
                (num_x + num_gap * n, num_y),
            )

    im.alpha_composite(assets.get(pic / "Name.png"), (435, 115))

    # 段位认定牌：NET 官方徽章图优先（哈希名无数字，等比贴入槽位）；
    # 其余源按数字取本地素材（水鱼无该字段时回退 additional_rating，再回退 0）
    course_rank = getattr(player, "course_rank", None)
    if course_rank is None:
        course_rank = getattr(player, "additional_rating", 0) or 0
    course_badge = None
    if course_image:
        course_badge = fit_into(
            Image.open(BytesIO(course_image)).convert("RGBA"), (80, 32)
        )
    elif not plain_header:
        course_badge = assets.get(
            pic / f"UI_DNM_DaniPlate_{dani_plate_num(course_rank)}.png"
        ).resize((80, 32))
    if course_badge is not None:
        im.alpha_composite(course_badge, (625, 120))
    class_badge = None
    if class_image:
        class_badge = fit_into(
            Image.open(BytesIO(class_image)).convert("RGBA"), (90, 54)
        )
    elif not plain_header:
        class_rank = getattr(player, "class_rank", 0) or 0
        class_badge = assets.get(pic / f"UI_FBR_Class_{class_rank:02d}.png").resize(
            (90, 54)
        )
    if class_badge is not None:
        im.alpha_composite(class_badge, (620, 60))

    # 称号条：先确定文本/字体与底色来源（落雪称号优先，NET 称号次之；
    # force_trophy_name=True 时自定义称号覆盖数据源称号——条件50/40 口径，
    # 2026-10-01 QoL）；color=None 表示无称号。同一段底图装配（无称号彩虹
    # 底 + B35/B15 统计）
    trophy = getattr(player, "trophy", None)
    if force_trophy_name and trophy_name:
        trophy = None  # 条件口径覆盖数据源称号
    shougou_dir = assets.static_path() / "mai" / "shougou"
    if trophy is not None:
        color: str | None = trophy.color or "Normal"
        trophy_text, trophy_font = trophy.name, font(14, FONT_HAN)
    elif trophy_name:
        color = trophy_color or "Normal"
        trophy_text, trophy_font = trophy_name, font(14, FONT_HAN)
    else:
        color = None
        trophy_text = f"B35: {rating_b35} + B15: {rating_b15} = {rating}"
        trophy_font = font(14, FONT_NUM)
    if color is None:
        shougou = assets.get(shougou_dir / "UI_CMN_Shougou_Rainbow.png").resize(
            (270, 27)
        )
    else:
        if not (shougou_dir / f"UI_CMN_Shougou_{color}.png").exists():
            color = "Normal"
        shougou = assets.get(shougou_dir / f"UI_CMN_Shougou_{color}.png").resize(
            (270, 27)
        )
    im.alpha_composite(shougou, (435, 160))
    draw.text((570, 172), trophy_text, font=trophy_font, fill="#000000", anchor="mm")

    draw.text(
        (445, 135),
        player_name,
        font=font(20, FONT_HAN),
        fill="#000000",
        anchor="lm",
    )


# ---- star50 头部段位牌（circle 色阶牌 + 星档 + 右对齐 rating，2026-11-29 定稿） ----

_STAR50_SLOT = (435, 72)
"""段位牌槽位（＝生产 DXRating 牌位，与官方牌等位替换）。"""

_STAR50_NUM_STD = (520, 80, 15, (17, 20))
"""无星位牌（06-08 银/铜/紫）的数字几何＝生产原位。"""

_STAR50_NUM_STAR = (515, 82, 13, (14, 17))
"""带星位牌（09-12 金以上，牌缩 170 + 星章 21×35）的数字几何＝生产 circle 版。"""

_STAR50_STAR_POS = (590, 72, (21, 35))
"""星章贴入位与尺寸（生产 circle b50 同款）。"""

_STAR50_DIGIT_COLOR = (255, 222, 69)
"""官方 DX rating 数字切图的本体色（采样），小数点同色。"""


@lru_cache(maxsize=1)
def _star50_dot_sprite() -> Image.Image:
    """rating 小数点：官方无「.」切图，8× 超采样画正圆缩小（4px，避免小尺寸
    椭圆呈菱形）。"""
    s = 8
    big = Image.new("RGBA", (4 * s, 4 * s), (0, 0, 0, 0))
    ImageDraw.Draw(big).ellipse((0, 0, 4 * s - 1, 4 * s - 1), fill=_STAR50_DIGIT_COLOR)
    return big.resize((4, 4), Image.Resampling.LANCZOS)


def _star50_digits(im: Image.Image, pic, digits: str, num: tuple) -> None:
    """rating 数字右对齐到生产 5 位末位右缘（前导格留空）；小数点缩小靠格左、
    与数字字形底边内距齐平（scratch 预览定稿几何）。"""
    num_x, num_y, gap, (w, h) = num
    right = num_x + 4 * gap + w
    dot = _star50_dot_sprite()
    for n, ch in enumerate(digits):
        x = right - (len(digits) - 1 - n) * gap - w
        if ch == ".":
            im.alpha_composite(dot, (x + 3, num_y + h - 7))
        else:
            im.alpha_composite(
                assets.get(pic / f"UI_NUM_Drating_{ch}.png").resize((w, h)), (x, num_y)
            )


def _draw_star50_badge(
    im: Image.Image,
    draw: ImageDraw.ImageDraw,
    theme: str,
    meta: StarMeta,
) -> None:
    """star50 头部段位牌：circle 主题 DXRating 色阶牌按段位等位替换官方牌。

    金(09)以上牌面右缘贴官方星章（带内位置 ★1-★4，生产 circle b50 同款几何：
    牌缩 170×35、星 21×35 贴 (590,72)、数字缩小）；PLUS 档仅内部区分，
    渲染不加角标（2026-11-29 用户拍板）。
    """
    pic = assets.static_path() / "mai" / "pic"
    plate_rel = RANK_PLATES[meta.rank]
    plate_no = int(plate_rel.rsplit("_", 1)[-1].split(".")[0])
    has_star_slot = plate_no >= 9
    bx, by = _STAR50_SLOT
    bw, bh = (170, 35) if has_star_slot else (186, 35)
    im.alpha_composite(
        Image.open(pic / plate_rel).convert("RGBA").resize((bw, bh)), (bx, by)
    )
    if has_star_slot:
        tier = star_tier_of(meta.rating, meta.band_min, legend=meta.rank == "LEGEND")
        sx, sy, (sw, sh) = _STAR50_STAR_POS
        im.alpha_composite(
            assets.get(pic / "circle" / f"UI_CMN_DXRating_Star_{tier:02d}.png").resize(
                (sw, sh)
            ),
            (sx, sy),
        )
    _star50_digits(
        im,
        pic,
        f"{meta.rating:.2f}",
        _STAR50_NUM_STAR if has_star_slot else _STAR50_NUM_STD,
    )


def draw_score_row(
    im: Image.Image,
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    score: ScoreExtend,
    theme: str,
    *,
    sub_of: Callable[[ScoreExtend], str | None] | None = None,
    star50: bool = False,
) -> None:
    """单张 B50 风格成绩行卡（b50_score_* 底图，B50 大图与等级完成表共用）。

    宴谱成绩（``score.type == UTAGE``，库把其 level_index 记为 BASIC）
    换用程序染色的 #EB77ED 宴谱底图，ID 文字同色，其余版式不变。
    ``star50``：DX 星图标启用 6★/7★ 合成（dx_star 为 0-7 刻度，仅 star50 卡
    传入；其余卡面 dx_star 为游戏 1-5 口径，图标行为不变）。

    ``sub_of``：副行文字提取器，返回 None 回退默认「定数 -> 单曲Ra」；
    供第三方扩展把该行替换为自有数据展示（如导分插件的游玩次数）。

    行对象携带 ``rare_bonus``（希少ボーナス加算值，2fRATE 排行榜行专用临时
    属性）时在 fc/fs 槽位绘制加算 chip；携带 ``plain_slots``（真值）时该行
    换用无灰圆占位的底图变体（帧无连击/Sync 数据）；普通行无这些属性零变化。
    """
    diff = score.level_index.value  # LevelIndex.value 恰为 DIFF_*_COLORS 下标 0-4
    if score.type == SongType.UTAGE:
        im.alpha_composite(_utage_score_bg(), (x, y))
    elif getattr(score, "plain_slots", False):
        # 排行榜行：无连击/Sync 数据，fc/fs 灰圆占位不渲染（擦除变体底图）
        im.alpha_composite(_score_row_bg_plain(score.level_index), (x, y))
    else:
        im.alpha_composite(_score_row_bg(score.level_index), (x, y))
    cover = assets.cover(cover_song_id(score)).resize(CELL_COVER_75)
    im.alpha_composite(cover, (x + 12, y + 12))
    type_abbr = "DX" if score.type == SongType.DX else "SD"
    if badge := assets.type_badge(type_abbr, (37, 14)):
        im.alpha_composite(badge, (x + 51, y + 91))
    # rate 为 None（2fRATE 排行榜帧不带官方达成率档）时槽位留空，不画徽章
    rate = (
        assets.rate_badge(score.rate, theme, size=(63, 28))
        if score.rate is not None
        else None
    )
    if rate is not None:
        im.alpha_composite(rate, (x + 92, y + 78))
    fc = assets.mss_icon(COMBO_FILE, score.fc, size=(34, 34))
    if fc is not None:
        im.alpha_composite(fc, (x + 154, y + 77))
    fs = assets.mss_icon(SYNC_FILE, score.fs, size=(34, 34))
    if fs is not None:
        im.alpha_composite(fs, (x + 185, y + 77))
    rare = getattr(score, "rare_bonus", 0)
    if rare:
        # 希少ボーナス chip：仅 2fRATE 排行榜行携带 rare_bonus 临时属性时绘制，
        # 复用 fc/fs 空槽位（排行榜帧无 fc/fs 数据）；金底圆角小牌 + 加算值
        draw.rounded_rectangle(
            (x + 150, y + 80, x + 200, y + 104),
            radius=10,
            fill="#F2C531",
            outline="#8A6A08",
            width=2,
        )
        draw.text(
            (x + 175, y + 92),
            f"+{rare:.2f}",
            font=font(14, FONT_NUM),
            fill="#3D2E00",
            anchor="mm",
        )
    star_val = score.dx_star or 0
    if star50 and star_val >= 6:
        # ☆6/☆7：合成「N⭐」（官方素材仅 1-5），尺寸与官方切图调用侧一致
        star = dx_star67_icon(star_val, theme)
        if star is not None:
            im.alpha_composite(star, (x + 217, y + 80))
    else:
        star = assets.dx_star_icon(score.dx_star or 0, theme)
        if star is not None:
            im.alpha_composite(star.resize((47, 26)), (x + 217, y + 80))

    draw.text(
        (x + 26, y + 98),
        str(game_song_id(score)),
        font=font(13, FONT_NUM),
        fill=UTAGE_ID_COLOR if score.type == SongType.UTAGE else ID_TEXT_COLORS[diff],
        anchor="mm",
    )
    draw.text(
        (x + 93, y + 14),
        truncate_hoshino(score.title, 18),
        font=font(14, FONT_HAN),
        fill=DIFF_TEXT_COLORS[diff],
        anchor="lm",
    )
    draw.text(
        (x + 93, y + 38),
        f"{score.achievements or 0:.4f}%",
        font=font(30, FONT_NUM),
        fill=DIFF_TEXT_COLORS[diff],
        anchor="lm",
    )
    draw.text(
        (x + 219, y + 65),
        f"{score.dx_score or 0}/{score.level_dx_score}",
        font=font(15, FONT_NUM),
        fill=DIFF_TEXT_COLORS[diff],
        anchor="mm",
    )
    sub_text = sub_of(score) if sub_of else None
    draw.text(
        (x + 93, y + 65),
        sub_text
        if sub_text is not None
        else f"{ds_text(score.level_value)} -> {int(score.dx_rating or 0)}",
        font=font(15, FONT_NUM),
        fill=DIFF_TEXT_COLORS[diff],
        anchor="lm",
    )


def _b50_footer(draw: ImageDraw.ImageDraw, theme: str, service: str | None) -> None:
    """b50 系卡页脚（draw_b50_nb / draw_b50_flat 逐字共用的底部署名行）。

    服务名经 SERVICE_DISPLAY 映射（未登记源留空省略「Data from …」句），
    主题色正文（theme_text_color）+ 白描边，锚 (700, 1570) mm。
    """
    service_name = SERVICE_DISPLAY.get(service or "", "")
    draw.text(
        (700, 1570),
        credit_text(service_name or None),
        font=font(22, FONT_HAN),
        fill=theme_text_color(theme),
        anchor="mm",
        stroke_width=5,
        stroke_fill=WHITE,
    )


async def _draw_b50(
    player_name: str,
    rating: int,
    rating_b35: int,
    rating_b15: int,
    sections: list[tuple[list[ScoreExtend], Callable[[int], int]]],
    *,
    player: Player | None = None,
    qqid: int | None = None,
    service: str | None = None,
    theme: str = DEFAULT_THEME,
    icon_image: bytes | None = None,
    trophy_name: str | None = None,
    trophy_color: str | None = None,
    course_image: bytes | None = None,
    class_image: bytes | None = None,
    nameplate_image: bytes | None = None,
    sub_of: Callable[[ScoreExtend], str | None] | None = None,
    force_trophy_name: bool = False,
    layout: str = "b50",
    star_meta: "StarMeta | None" = None,
    plain_header: bool = False,
) -> Image.Image:
    """b50 系大图统一实现（draw_b50_nb / draw_b50_flat 的单源装配，勿直调）。

    ``sections``：成绩分区 ``（条目, 行 y 函数）`` 列表，行 y 函数输入行号
    返回该行 y——nb 版式为「分区锚点 + 行号×行距」网格，flat 版式为
    :func:`_flat_row_y` 等距满卡布；头部装配与页脚两版式逐字共用。
    ``star_meta``（star50 卡）：给定时头部 DXRating 牌位改绘段位牌
    （circle 色阶牌 + 星档 + 右对齐 rating），且成绩行 DX 星启用 6★/7★
    合成图标（其余卡面图标行为不变）。``plain_header`` 透传 :func:`_draw_header`。
    """
    await prefetch_score_covers([score for section, _ in sections for score in section])
    im = assets.canvas("b50.png", theme)
    draw = ImageDraw.Draw(im)

    await _draw_header(
        im,
        draw,
        player_name=player_name,
        player=player,
        qqid=qqid,
        rating=rating,
        rating_b35=rating_b35,
        rating_b15=rating_b15,
        theme=theme,
        icon_image=icon_image,
        trophy_name=trophy_name,
        trophy_color=trophy_color,
        course_image=course_image,
        class_image=class_image,
        nameplate_image=nameplate_image,
        force_trophy_name=force_trophy_name,
        layout=layout,
        star_meta=star_meta,
        plain_header=plain_header,
    )

    # 成绩行：分区逐格网格（列几何见 table_layout，行 y 由分区行函数给出）
    for data, row_y in sections:
        for num, score in enumerate(data):
            row, col = divmod(num, SCORE_ROW_COLS)
            draw_score_row(
                im,
                draw,
                SCORE_ROW_START_X + col * SCORE_ROW_COL_STEP,
                row_y(row),
                score,
                theme,
                sub_of=sub_of,
                star50=layout == "star50",
            )

    _b50_footer(draw, theme, service)
    return im


async def draw_b50_nb(
    player_name: str,
    rating: int,
    rating_b35: int,
    rating_b15: int,
    scores_b35: list[ScoreExtend],
    scores_b15: list[ScoreExtend],
    *,
    player: Player | None = None,
    qqid: int | None = None,
    service: str | None = None,
    theme: str = DEFAULT_THEME,
    icon_image: bytes | None = None,
    trophy_name: str | None = None,
    trophy_color: str | None = None,
    course_image: bytes | None = None,
    class_image: bytes | None = None,
    nameplate_image: bytes | None = None,
    sub_of: Callable[[ScoreExtend], str | None] | None = None,
    force_trophy_name: bool = False,
    layout: str = "b50",
) -> Image.Image:
    """NB 版 B50 大图（player 携带落雪名片信息，service 为绑定源键）。

    icon_image/trophy_name/trophy_color/course_image/class_image/nameplate_image
    为 NET 数据源身份注入（player 缺失或对应字段缺失时生效）；
    ``sub_of`` 透传成绩行副行钩子（pc50 等变体替换「定数 -> 单曲Ra」）；
    ``force_trophy_name``：trophy_name（条件50/40 口径串）强制覆盖数据源称号。
    ``layout``：``"b50"`` 标准 35/15 版式（默认）；``"b40"`` = 25/15 行距 125、
    b15 起 941 的收窄版式（行数少、区间分开，见 B40_ROW_STEP/B40_B15_TOP）。
    """
    # 成绩行分区锚点（Hoshino 布局，几何见 table_layout）；b40 版式
    # （layout="b40"）= 5+3 行、行距 125、b15 起 941（区间间隙 97 区分区块，
    # 末行底 1300——彩虹作下半装饰，用户拍板 2026-10-02）
    b15_top = B40_B15_TOP if layout == "b40" else B50_B15_TOP
    row_step = B40_ROW_STEP if layout == "b40" else SCORE_ROW_GAP
    return await _draw_b50(
        player_name,
        rating,
        rating_b35,
        rating_b15,
        [
            (scores_b35, lambda row: B50_B35_TOP + row * row_step),
            (scores_b15, lambda row: b15_top + row * row_step),
        ],
        player=player,
        qqid=qqid,
        service=service,
        theme=theme,
        icon_image=icon_image,
        trophy_name=trophy_name,
        trophy_color=trophy_color,
        course_image=course_image,
        class_image=class_image,
        nameplate_image=nameplate_image,
        sub_of=sub_of,
        force_trophy_name=force_trophy_name,
        layout=layout,
    )


FLAT_ROW_SPAN = 1078
"""flat 版式行距跨度：10 行等距铺满原 b35+b15 总跨度（首行 y=235、
末行卡底 1422，行距 ≈119.8；几何定稿见 karenbot-combo-notes §8.4）。"""


def _flat_row_y(row: int) -> int:
    """flat 版式第 ``row`` 行（0-9）的 y 坐标：235 + round(row × 1078/9)。"""
    return 235 + round(row * FLAT_ROW_SPAN / 9)


async def draw_b50_flat(
    player_name: str,
    rating_total: int,
    scores: list[ScoreExtend],
    *,
    label: str,
    player: Player | None = None,
    qqid: int | None = None,
    service: str | None = None,
    theme: str = DEFAULT_THEME,
    icon_image: bytes | None = None,
    trophy_name: str | None = None,
    trophy_color: str | None = None,
    course_image: bytes | None = None,
    class_image: bytes | None = None,
    nameplate_image: bytes | None = None,
    sub_of: Callable[[ScoreExtend], str | None] | None = None,
) -> Image.Image:
    """条件50 flat 版式（karenbot-combo-notes §8.4，原型已验证）。

    取消 35/15 分区，10 行等距 × 5 列满卡布；底部装饰带与页脚位置和标准卡
    完全一致、**不裁高**；不足 50 条空槽留底图。头部 rating 位=``rating_total``
    （合计 RA），称号条=``label``（「条件 · 条数 · 合计RA」口径防误读，
    强制覆盖数据源称号——flat 版式只服务于条件50、label 必填；文字区约
    260px / 14pt ≈ 36 显示列，超宽按 Hoshino 规则截断）。
    """
    return await _draw_b50(
        player_name,
        rating_total,
        0,
        0,
        [(scores, _flat_row_y)],
        player=player,
        qqid=qqid,
        service=service,
        theme=theme,
        icon_image=icon_image,
        trophy_name=truncate_hoshino(label, 36),
        force_trophy_name=True,  # 条件口径覆盖数据源称号（与标准卡条件路径同口径）
        trophy_color=trophy_color,
        course_image=course_image,
        class_image=class_image,
        nameplate_image=nameplate_image,
        sub_of=sub_of,
    )


async def best50_bytes(*args, **kwargs) -> bytes:
    """:func:`draw_b50_nb` 的 bytes 出口（参数原样透传，签名单源在 draw 层）。"""
    return image_to_bytes(await draw_b50_nb(*args, **kwargs))


async def best50_flat_bytes(*args, **kwargs) -> bytes:
    """:func:`draw_b50_flat` 的 bytes 出口（条件50 flat 版式，参数原样透传）。"""
    return image_to_bytes(await draw_b50_flat(*args, **kwargs))


async def draw_star50(
    player_name: str,
    scores: list[ScoreExtend],
    *,
    star_meta: StarMeta,
    label: str,
    player: Player | None = None,
    qqid: int | None = None,
    service: str | None = None,
    theme: str = DEFAULT_THEME,
    sub_of: Callable[[ScoreExtend], str | None] | None = None,
    plain_header: bool = False,
    icon_image: bytes | None = None,
) -> Image.Image:
    """star50 大图（DX 分数☆驱动的自制 rating，core.star_rate 组装后调用）。

    版式＝条件50 flat 同款（50 行等距满卡布）；头部 DXRating 牌位改绘段位牌
    （circle 色阶牌 + 星档 + 右对齐 rating，``star_meta`` 携带段位与数值）；
    成绩行副槽由 ``sub_of`` 给出「定数 -> 单曲 rate」，DX 星启用 6★/7★ 合成。
    ``label`` 为称号条文案（另两档数值），强制覆盖数据源称号（与条件卡同
    机制）。rating 数字与官方 rating 槽解耦——不画官方 DXRating 牌。

    ``plain_header``：外部数据源卡（2fRATE 排行榜玩家，无官方 course/class
    身份数据）置位——段位认定/でらっクラス徽章槽留空。
    ``icon_image``：外部头像原始 bytes（排行榜玩家取榜单 icon 热链图，
    NET 官方图标哈希名直链），player 缺失时生效，口径同 ``_draw_header``。
    """
    return await _draw_b50(
        player_name,
        0,
        0,
        0,
        [(scores, _flat_row_y)],
        player=player,
        qqid=qqid,
        service=service,
        theme=theme,
        icon_image=icon_image,
        trophy_name=truncate_hoshino(label, 36),
        force_trophy_name=True,
        sub_of=sub_of,
        layout="star50",
        star_meta=star_meta,
        plain_header=plain_header,
    )


async def star50_bytes(*args, **kwargs) -> bytes:
    """:func:`draw_star50` 的 bytes 出口。"""
    return image_to_bytes(await draw_star50(*args, **kwargs))
