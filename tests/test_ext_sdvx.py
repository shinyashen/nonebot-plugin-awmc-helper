"""sdvx.in 中二静态谱面外源测试（respx mock）。"""

from io import BytesIO

import httpx
import respx
import pytest
from PIL import Image


def _webp_bytes(size=(4, 4), color=(1, 2, 3, 255)) -> bytes:
    buf = BytesIO()
    Image.new("RGBA", size, color).save(buf, format="WEBP")
    return buf.getvalue()


def test_parse_chart_link_and_urls():
    from nonebot_plugin_awmc_helper.core.ext import sdvx

    normal = sdvx.parse_chart_link("ult/01046ult")
    assert normal is not None
    assert normal.id_text == "01046"
    assert normal.source_suffix == "ult"
    # 链接第一段是 otoge 的历史分组；viewer 实际目录取编号前两位。
    assert normal.folder == "01"
    assert normal.layer_urls == {
        "bg": "https://sdvx.in/chunithm/01/bg/01046bg.webp",
        "obj": "https://sdvx.in/chunithm/01/obj/data01046ult.webp",
        "bar": "https://sdvx.in/chunithm/01/bg/01046bar.webp",
    }

    we = sdvx.parse_chart_link("end/03079end")
    assert we is not None
    assert we.difficulty == "end"
    assert we.folder == "end"
    with pytest.raises(ValueError, match="必须先解析"):
        we.layer_url("obj")
    suffixed = sdvx.parse_chart_link("end/01046end2")
    assert suffixed is not None
    assert suffixed.difficulty == "end"
    assert suffixed.source_suffix == "end2"
    assert sdvx.parse_chart_link(None) is None
    with pytest.raises(ValueError, match="格式不正确"):
        sdvx.parse_chart_link("bad-link")


@pytest.mark.asyncio
async def test_resolve_we_chart_ref_from_current_listings():
    from nonebot_plugin_awmc_helper.core.ext import sdvx

    ref = sdvx.parse_chart_link("end/03172end3")
    assert ref is not None
    we_entries = [
        {
            "id": "118",
            "title": "volcanic",
            "levels": "狂4",
            "designer": "自然の脅威が君に襲い掛かる！",
        },
        {
            "id": "304",
            "title": "volcanic",
            "levels": "避4",
            "designer": "ダメージのーツが君に襲い掛かる！",
        },
        # 无谱面占位同样有曲名/谱师，但 levels 以 _ 开头，不提供资源。
        {
            "id": "999",
            "title": "volcanic",
            "levels": "_避4",
            "designer": "ダメージのーツが君に襲い掛かる！",
        },
    ]
    with respx.mock(assert_all_called=True) as m:
        m.get("https://sdvx.in/chunithm/_/json/songs_we.json").respond(json=we_entries)
        for name in ("songs_wedel.json", "songs_wecourse.json", "songs_weuso.json"):
            m.get(f"https://sdvx.in/chunithm/_/json/{name}").respond(json=[])
        resolved = await sdvx.resolve_chart_ref(
            ref,
            title="volcanic",
            designer="ダメージのーツが君に襲い掛かる！",
            we_kanji="避",
        )

    assert resolved.asset_id == "304"
    assert resolved.cache_key == "end_304_end"
    assert resolved.layer_urls == {
        "bg": "https://sdvx.in/chunithm/end/bg/304bg.webp",
        "obj": "https://sdvx.in/chunithm/end/obj/data304end.webp",
        "bar": "https://sdvx.in/chunithm/end/bg/304bar.webp",
    }


@pytest.mark.asyncio
async def test_resolve_we_chart_ref_skips_non_chart_placeholders():
    from nonebot_plugin_awmc_helper.core.ext import sdvx

    ref = sdvx.parse_chart_link("end/08014end")
    assert ref is not None
    placeholders = [
        {
            "id": str(item),
            "title": "Random",
            "levels": "_分3",
            "designer": "Techno Kitchen＋？",
        }
        for item in range(235, 241)
    ]
    with respx.mock(assert_all_called=True) as m:
        m.get("https://sdvx.in/chunithm/_/json/songs_we.json").respond(json=[])
        for name, entries in (
            ("songs_wedel.json", []),
            ("songs_wecourse.json", placeholders),
            ("songs_weuso.json", []),
        ):
            m.get(f"https://sdvx.in/chunithm/_/json/{name}").respond(json=entries)
        with pytest.raises(sdvx.SdvxChartNotAvailableError):
            await sdvx.resolve_chart_ref(
                ref,
                title="Random",
                designer="Techno Kitchen + ?",
                we_kanji="分",
            )


@pytest.mark.asyncio
async def test_fetch_layer_success_and_conditional():
    from nonebot_plugin_awmc_helper.core.ext import sdvx

    ref = sdvx.parse_chart_link("10/10150mst")
    assert ref is not None
    data = _webp_bytes()
    url = ref.layer_url("bg")
    with respx.mock(assert_all_called=True) as m:
        m.get(url).respond(
            content=data,
            headers={"etag": '"v1"', "last-modified": "Wed, 18 Dec 2026 00:00:00 GMT"},
        )
        got = await sdvx.fetch_chart_layer(ref, "bg")
    assert got.data == data
    assert not got.not_modified
    assert got.etag == '"v1"'

    seen: list[httpx.Request] = []

    def _not_modified(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(304, headers={"etag": '"v1"'})

    with respx.mock(assert_all_called=True) as m:
        m.get(url).mock(side_effect=_not_modified)
        got2 = await sdvx.fetch_chart_layer(
            ref,
            "bg",
            etag='"v1"',
            last_modified="Wed, 18 Dec 2026 00:00:00 GMT",
        )
    assert got2.not_modified
    assert got2.data is None
    assert seen[0].headers["if-none-match"] == '"v1"'
    assert seen[0].headers["if-modified-since"].startswith("Wed, 18 Dec 2026")


@pytest.mark.asyncio
async def test_fetch_layer_missing_and_html_are_unavailable():
    from nonebot_plugin_awmc_helper.core.ext import sdvx

    ref = sdvx.parse_chart_link("10/10150mst")
    assert ref is not None
    with respx.mock(assert_all_called=True) as m:
        m.get(ref.layer_url("obj")).respond(status_code=404)
        with pytest.raises(sdvx.SdvxChartNotAvailableError):
            await sdvx.fetch_chart_layer(ref, "obj")
    with respx.mock(assert_all_called=True) as m:
        m.get(ref.layer_url("bar")).respond(
            text="<!doctype html><title>sdvx.in</title>",
            headers={"content-type": "text/html"},
        )
        with pytest.raises(sdvx.SdvxChartNotAvailableError):
            await sdvx.fetch_chart_layer(ref, "bar")
