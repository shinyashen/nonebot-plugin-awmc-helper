"""sdvx.in 静态谱面三层图的解码校验及合成。"""

import io

from PIL import Image, UnidentifiedImageError

from ...ext.sdvx import SDVX_LAYER_ORDER


class SdvxImageError(ValueError):
    """sdvx 三层图无法安全合成（尺寸不一致或图片损坏）。"""


def _decode_layer(data: bytes, layer: str) -> Image.Image:
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.convert("RGBA")
    except (OSError, UnidentifiedImageError) as exc:
        raise SdvxImageError(f"sdvx {layer} 图层不是有效图片") from exc


def compose_sdvx_layers(layers: dict[str, bytes]) -> Image.Image:
    """按 ``bg → obj → bar`` 直接合成，返回 RGB、自然尺寸的结果。

    页面 ``.score-layers`` 的深色背景不会出现在透明 PNG 中；离线图片使用
    不透明黑色底，保证各层之外的空白与站点展示一致，也避免聊天客户端按
    透明图自行补黑白底。
    """
    missing = [layer for layer in SDVX_LAYER_ORDER if layer not in layers]
    if missing:
        raise SdvxImageError(f"sdvx 谱面缺少图层：{', '.join(missing)}")
    decoded = {layer: _decode_layer(layers[layer], layer) for layer in SDVX_LAYER_ORDER}
    size = decoded["bg"].size
    mismatched = [layer for layer, image in decoded.items() if image.size != size]
    if mismatched:
        details = "、".join(
            f"{layer}={decoded[layer].size[0]}×{decoded[layer].size[1]}"
            for layer in SDVX_LAYER_ORDER
        )
        raise SdvxImageError(f"sdvx 谱面图层尺寸不一致（{details}）")
    canvas = Image.new("RGBA", size, (0, 0, 0, 255))
    for layer in SDVX_LAYER_ORDER:
        canvas.alpha_composite(decoded[layer])
    return canvas.convert("RGB")
