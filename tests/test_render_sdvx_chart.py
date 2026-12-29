"""sdvx.in 三层叠图与缓存测试。"""

from io import BytesIO

import pytest
from PIL import Image


def _layer(size=(4, 3), pixel=None, background=(0, 0, 0, 0)) -> Image.Image:
    image = Image.new("RGBA", size, background)
    if pixel is not None:
        xy, color = pixel
        image.putpixel(xy, color)
    return image


def _webp(image: Image.Image) -> bytes:
    buf = BytesIO()
    image.save(buf, format="WEBP", lossless=True)
    return buf.getvalue()


def test_compose_layers_order_and_size_validation():
    from nonebot_plugin_awmc_helper.core.render.chu import sdvx_chart

    bg = _layer(pixel=((0, 0), (20, 30, 40, 255)), background=(1, 2, 3, 255))
    obj = _layer(pixel=((0, 0), (200, 0, 0, 255)))
    bar = _layer(pixel=((0, 0), (0, 220, 0, 255)))
    result = sdvx_chart.compose_sdvx_layers(
        {"bg": _webp(bg), "obj": _webp(obj), "bar": _webp(bar)}
    )
    assert result.mode == "RGB"
    assert result.size == bg.size
    # bar 后叠在 obj 上，证明层序是 bg → obj → bar。
    assert result.getpixel((0, 0)) == (0, 220, 0)
    # 全透明位置落站点同口径不透明黑底，而不是保留透明。
    assert result.getpixel((1, 1)) == (1, 2, 3)

    wrong = _layer(size=(5, 3), pixel=((0, 0), (9, 9, 9, 255)))
    with pytest.raises(sdvx_chart.SdvxImageError, match="尺寸不一致"):
        sdvx_chart.compose_sdvx_layers(
            {"bg": _webp(bg), "obj": _webp(wrong), "bar": _webp(bar)}
        )
