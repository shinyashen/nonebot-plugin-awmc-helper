"""core/render/tools.py 公共出图出口冒烟：image_to_bytes 透明度拍平。

2026-12-05 用户报告（舞萌/中二通用）：渲染层大量半透明色块（斑马纹
`(238,250,249,190)`、磨砂面板等）经 ImageDraw 以 RGBA 直写像素，出图若保留
alpha，查看器按自身底色合成——QQ 聊天列表白底下正常、点开原图（全屏黑底）
这些色块变灰。出口统一拍平到白底固化「聊天列表所见」。
"""

from io import BytesIO

from PIL import Image


def _reopen(data: bytes) -> Image.Image:
    return Image.open(BytesIO(data))


def test_image_to_bytes_flattens_semi_transparent_png():
    """半透明像素 → 拍平白底 RGB 出图（黑底查看器不再变色）。"""
    from nonebot_plugin_awmc_helper.core.render.tools import image_to_bytes

    im = Image.new("RGBA", (10, 10), (238, 250, 249, 190))  # 斑马纹同款色
    out = _reopen(image_to_bytes(im))
    assert out.mode == "RGB"
    # 白底合成：原色 alpha 190 → 比原色更浅，与聊天列表所见一致
    px = out.getpixel((0, 0))
    assert all(235 <= c <= 252 for c in px)


def test_image_to_bytes_flattens_partial_transparency_to_white():
    """局部全透明像素 → 白底（非黑底），混合透明度逐像素合成。"""
    from nonebot_plugin_awmc_helper.core.render.tools import image_to_bytes

    im = Image.new("RGBA", (2, 1), (0, 0, 0, 0))
    im.putpixel((1, 0), (200, 100, 50, 128))
    out = _reopen(image_to_bytes(im))
    assert out.mode == "RGB"
    assert out.getpixel((0, 0)) == (255, 255, 255)
    # alpha 128 半透明合成白底：c = round(v*128/255 + 255*127/255)
    assert out.getpixel((1, 0)) == (
        round(200 * 128 / 255 + 255 * 127 / 255),
        round(100 * 128 / 255 + 255 * 127 / 255),
        round(50 * 128 / 255 + 255 * 127 / 255),
    )


def test_image_to_bytes_keeps_opaque_image_unchanged():
    """完全不透明（alpha 恒 255）→ 保持 RGBA 原样（既有卡面字节不变）。"""
    from nonebot_plugin_awmc_helper.core.render.tools import image_to_bytes

    im = Image.new("RGBA", (10, 10), (10, 20, 30, 255))
    out = _reopen(image_to_bytes(im))
    assert out.mode == "RGBA"
    assert out.getpixel((0, 0)) == (10, 20, 30, 255)


def test_image_to_bytes_rgb_passthrough_and_jpeg():
    """无 alpha 的 RGB 直通；JPEG 路径拍平不变。"""
    from nonebot_plugin_awmc_helper.core.render.tools import image_to_bytes

    im = Image.new("RGB", (10, 10), (1, 2, 3))
    assert _reopen(image_to_bytes(im)).getpixel((0, 0)) == (1, 2, 3)
    out = _reopen(image_to_bytes(im, "JPEG"))
    assert out.mode == "RGB"
