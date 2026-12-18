"""sdvx.in 三层叠图与缓存测试。"""

from io import BytesIO
from pathlib import Path

import httpx
import respx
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


def _valid_layers():
    bg = _layer(pixel=((0, 0), (10, 20, 30, 255)), background=(1, 2, 3, 255))
    obj = _layer(pixel=((0, 0), (200, 0, 0, 255)))
    bar = _layer(pixel=((1, 0), (0, 200, 0, 255)))
    return {"bg": _webp(bg), "obj": _webp(obj), "bar": _webp(bar)}


def _sdvx_urls(link: str):
    from nonebot_plugin_awmc_helper.core.ext.sdvx import parse_chart_link

    ref = parse_chart_link(link)
    assert ref is not None
    return ref, ref.layer_urls


@pytest.mark.asyncio
async def test_cache_conditional_304(tmp_path: Path, monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chu import sdvx_chart

    cache = tmp_path / "sdvx"
    monkeypatch.setattr(sdvx_chart, "cache_dir", lambda: cache)
    _ref, urls = _sdvx_urls("10/10150mst")
    layers = _valid_layers()
    etags = {layer: f'"{layer}-1"' for layer in layers}

    with respx.mock(assert_all_called=True) as m:
        for layer, url in urls.items():
            m.get(url).respond(content=layers[layer], headers={"etag": etags[layer]})
        first = await sdvx_chart.load_sdvx_preview("10/10150mst")
    assert not first.cached
    assert first.path.is_file()
    with Image.open(first.path) as image:
        assert image.size == (4, 3)
        assert image.getpixel((0, 0)) == (200, 0, 0)
        assert image.getpixel((1, 0)) == (0, 200, 0)

    seen: list[httpx.Request] = []

    def _not_modified(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        layer = next(name for name, url in urls.items() if str(request.url) == url)
        return httpx.Response(304, headers={"etag": etags[layer]})

    with respx.mock(assert_all_called=True) as m:
        for url in urls.values():
            m.get(url).mock(side_effect=_not_modified)
        second = await sdvx_chart.load_sdvx_preview("10/10150mst")
    assert second.cached
    assert second.path == first.path
    assert len(seen) == 3
    assert {request.headers["if-none-match"] for request in seen} == set(etags.values())


@pytest.mark.asyncio
async def test_cache_rebuilds_when_one_layer_changes(tmp_path: Path, monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chu import sdvx_chart

    cache = tmp_path / "sdvx"
    monkeypatch.setattr(sdvx_chart, "cache_dir", lambda: cache)
    _ref, urls = _sdvx_urls("10/10150mst")
    layers = _valid_layers()
    with respx.mock(assert_all_called=True) as m:
        for layer, url in urls.items():
            m.get(url).respond(content=layers[layer], headers={"etag": f'"{layer}-1"'})
        await sdvx_chart.load_sdvx_preview("10/10150mst")

    changed_obj = _webp(_layer(pixel=((2, 2), (0, 0, 255, 255))))

    def _reply(request: httpx.Request) -> httpx.Response:
        if str(request.url) == urls["obj"]:
            return httpx.Response(200, content=changed_obj, headers={"etag": '"obj-2"'})
        return httpx.Response(
            304, headers={"etag": request.headers.get("if-none-match")}
        )

    with respx.mock(assert_all_called=True) as m:
        for url in urls.values():
            m.get(url).mock(side_effect=_reply)
        updated = await sdvx_chart.load_sdvx_preview("10/10150mst")
    assert not updated.cached
    with Image.open(updated.path) as image:
        assert image.getpixel((2, 2)) == (0, 0, 255)


@pytest.mark.asyncio
async def test_missing_layer_does_not_write_cache(tmp_path: Path, monkeypatch):
    from nonebot_plugin_awmc_helper.core.ext.sdvx import SdvxChartNotAvailableError
    from nonebot_plugin_awmc_helper.core.render.chu import sdvx_chart

    cache = tmp_path / "sdvx"
    monkeypatch.setattr(sdvx_chart, "cache_dir", lambda: cache)
    _ref, urls = _sdvx_urls("10/10150mst")
    with respx.mock(assert_all_called=True) as m:
        for url in urls.values():
            m.get(url).respond(text="<html>missing</html>")
        with pytest.raises(SdvxChartNotAvailableError):
            await sdvx_chart.load_sdvx_preview("10/10150mst")
    assert not list(cache.glob("*/chart.png")) if cache.exists() else True


@pytest.mark.asyncio
async def test_we_preview_resolves_then_composes(tmp_path: Path, monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chu import sdvx_chart

    cache = tmp_path / "sdvx"
    monkeypatch.setattr(sdvx_chart, "cache_dir", lambda: cache)
    layers = _valid_layers()
    designer = "ダメージのーツが君に襲い掛かる！"
    we_entries = [
        {
            "id": "304",
            "title": "volcanic",
            "levels": "避4",
            "designer": designer,
        }
    ]
    with respx.mock(assert_all_called=True) as m:
        m.get("https://sdvx.in/chunithm/_/json/songs_we.json").respond(json=we_entries)
        for name in ("songs_wedel.json", "songs_wecourse.json", "songs_weuso.json"):
            m.get(f"https://sdvx.in/chunithm/_/json/{name}").respond(json=[])
        m.get("https://sdvx.in/chunithm/end/bg/304bg.webp").respond(
            content=layers["bg"]
        )
        m.get("https://sdvx.in/chunithm/end/obj/data304end.webp").respond(
            content=layers["obj"]
        )
        m.get("https://sdvx.in/chunithm/end/bg/304bar.webp").respond(
            content=layers["bar"]
        )
        preview = await sdvx_chart.load_sdvx_preview(
            "end/03172end3",
            title="volcanic",
            designer=designer,
            we_kanji="避",
        )

    assert not preview.cached
    assert preview.path.parent.name == "end_304_end"
    with Image.open(preview.path) as image:
        assert image.getpixel((0, 0)) == (200, 0, 0)
        assert image.getpixel((1, 0)) == (0, 200, 0)
