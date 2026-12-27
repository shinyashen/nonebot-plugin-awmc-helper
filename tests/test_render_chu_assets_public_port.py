"""落雪 ``assets/{packFormat,ktx2,packedFetch}`` 的公开命名合同。"""

from __future__ import annotations

import json
import struct
import asyncio

import pytest


def _pack_bytes(entries, *, version=1, engine="chunithm"):
    payload = b"".join(content for _, content in entries)
    offset = 12
    for _ in range(3):
        table = []
        cursor = 0
        for name, content in entries:
            table.append(
                {
                    "name": name,
                    "kind": "sample",
                    "offset": offset + cursor,
                    "length": len(content),
                    "meta": {},
                }
            )
            cursor += len(content)
        index = json.dumps(
            {"version": version, "engine": engine, "entries": table},
            separators=(",", ":"),
        ).encode()
        next_offset = 12 + len(index)
        if next_offset == offset:
            break
        offset = next_offset
    return b"CHUNPACK" + struct.pack("<I", len(index)) + index + payload


def test_pack_version_error_and_vk_format_public_contract():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.ktx2 import (
        VK_FORMAT,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        PackFormatError,
        PackVersionError,
        read_pack,
    )

    assert VK_FORMAT["R8G8B8A8_UNORM"] == 37
    assert VK_FORMAT["BC1_RGBA_UNORM"] == 133
    assert VK_FORMAT["ASTC_4x4_UNORM"] == 157
    with pytest.raises(TypeError):
        VK_FORMAT["OTHER"] = 1

    version_data = _pack_bytes((("sample/a", b"abc"),), version=2)
    with pytest.raises(PackVersionError, match="版本") as version_error:
        read_pack(version_data)
    assert isinstance(version_error.value, PackFormatError)
    engine_data = _pack_bytes((("sample/a", b"abc"),), engine="other")
    with pytest.raises(PackVersionError, match="引擎不匹配"):
        read_pack(engine_data)
    with pytest.raises(PackFormatError) as header_error:
        read_pack(b"not-a-pack")
    assert not isinstance(header_error.value, PackVersionError)


async def test_packed_fetch_shares_bundle_pending_and_forwards_unknown_urls():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.packed_fetch import (  # noqa: E501
        createPackedFetch,
    )

    bundle_data = _pack_bytes(
        (
            ("effects/a.bin", b"first-entry"),
            ("effects/b.bin", b"second-entry"),
        )
    )
    requested: list[str] = []

    async def fetcher(url, signal):
        requested.append(url)
        await asyncio.sleep(0)
        if url.endswith("shared.pack"):
            return bundle_data
        return ("unknown:" + url).encode()

    fetch = createPackedFetch(
        "https://assets.test/base/",
        {
            "effects/a.bin": "packs/shared.pack",
            "effects/b.bin": "packs/shared.pack",
        },
        AbortController().signal,
        fetcher,
    )
    first, second, unknown = await asyncio.gather(
        fetch("https://assets.test/base/effects/a.bin"),
        fetch("https://assets.test/base/effects/a.bin"),
        fetch("https://assets.test/other/data.bin"),
    )
    assert first == b"first-entry"
    assert second == b"first-entry"
    assert unknown == b"unknown:https://assets.test/other/data.bin"
    assert requested.count("https://assets.test/base/packs/shared.pack") == 1
    assert "https://assets.test/other/data.bin" in requested

    second_entry = await fetch("https://assets.test/base/effects/b.bin")
    assert second_entry == b"second-entry"
    assert requested.count("https://assets.test/base/packs/shared.pack") == 1


async def test_packed_fetch_throws_abort_error_before_starting_bundle():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortError,
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.packed_fetch import (  # noqa: E501
        createPackedFetch,
    )

    controller = AbortController()
    controller.abort()

    async def fetcher(url, signal):
        raise AssertionError("aborted fetch must not request")

    fetch = createPackedFetch(
        "https://assets.test/",
        {"effects/a.bin": "shared.pack"},
        controller.signal,
        fetcher,
    )
    with pytest.raises(AbortError) as raised:
        await fetch("https://assets.test/effects/a.bin")
    assert raised.value.name == "AbortError"
