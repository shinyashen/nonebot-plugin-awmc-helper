"""落雪 ``hud/hudTextures.ts`` 的公开异步装载合同。"""

from __future__ import annotations

import io
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image


def _png(size=(2, 2), color=(12, 34, 56, 78)) -> bytes:
    output = io.BytesIO()
    Image.new("RGBA", size, color).save(output, format="PNG")
    return output.getvalue()


async def test_load_hud_texture_images_handles_packed_encoded_file_and_jacket():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_scene import (
        HudTexture,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_loader import (
        CancellationSignal,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_renderer import (  # noqa: E501
        HudTextureImage,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_textures import (  # noqa: E501
        load_hud_texture_images,
    )

    encoded = _png()
    packed = bytes((1, 2, 3, 4))
    scene_bytes = packed + encoded
    jacket = HudTextureImage(2, 2, b"jacket")
    scene = SimpleNamespace(
        meta={
            "textures": (
                HudTexture(
                    "packed",
                    1,
                    1,
                    {"kind": "packed", "offset": 0, "length": 4},
                ),
                HudTexture(
                    "encoded",
                    2,
                    2,
                    {"kind": "encoded", "offset": 4, "length": len(encoded)},
                ),
                HudTexture(
                    "file",
                    2,
                    2,
                    {"kind": "file", "url": "images/file.png"},
                ),
                HudTexture("jacket", 2, 2, {"kind": "jacket"}),
            ),
            "view": {"width": 1920, "height": 1080},
        },
        bytes=scene_bytes,
    )
    requested: list[str] = []

    async def fetcher(url, signal):
        requested.append(url)
        assert not signal.aborted
        return encoded

    images = await load_hud_texture_images(
        scene,
        "https://assets.test/hud/manifest.json",
        jacket,
        CancellationSignal(),
        fetcher=fetcher,
    )
    assert images[0].width == 1
    assert images[0].height == 1
    assert images[0].pixels == packed
    assert images[1].width == 2
    np.testing.assert_array_equal(
        np.asarray(images[1].pixels),
        np.full((2, 2, 4), (12, 34, 56, 78), dtype="u1"),
    )
    assert requested == ["https://assets.test/hud/images/file.png"]
    assert images[3] is jacket


async def test_load_hud_texture_images_closes_siblings_on_decode_failure():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_scene import (
        HudTexture,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_loader import (
        CancellationSignal,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_textures import (  # noqa: E501
        load_hud_texture_images,
    )

    class ImageRecord:
        def __init__(self, width, height):
            self.width = width
            self.height = height
            self.closed = 0

        def close(self):
            self.closed += 1

    records = []

    async def fetcher(url, signal):
        return b"bad" if url.endswith("bad.png") else b"good"

    def decode(data):
        if data == b"bad":
            raise ValueError("decode failed")
        record = ImageRecord(2, 2)
        records.append(record)
        return record

    scene = SimpleNamespace(
        meta={
            "textures": (
                HudTexture(
                    "good",
                    2,
                    2,
                    {"kind": "file", "url": "good.png"},
                ),
                HudTexture(
                    "bad",
                    2,
                    2,
                    {"kind": "file", "url": "bad.png"},
                ),
            )
        },
        bytes=b"",
    )
    with pytest.raises(ValueError, match="decode failed"):
        await load_hud_texture_images(
            scene,
            "https://assets.test/hud/manifest.json",
            None,
            CancellationSignal(),
            fetcher=fetcher,
            decode_image=decode,
        )
    assert len(records) == 1
    assert records[0].closed == 1


async def test_load_hud_texture_images_rejects_preexisting_abort():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_loader import (
        CancellationSignal,
        HudLoadAbortedError,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_textures import (  # noqa: E501
        load_hud_texture_images,
    )

    signal = CancellationSignal()
    signal.abort()
    with pytest.raises(HudLoadAbortedError) as raised:
        await load_hud_texture_images(
            SimpleNamespace(meta={"textures": ()}, bytes=b""),
            "https://assets.test/hud/manifest.json",
            None,
            signal,
        )
    assert raised.value.name == "AbortError"
