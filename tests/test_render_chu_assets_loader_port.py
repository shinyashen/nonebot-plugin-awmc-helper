"""落雪公开 assets loader 组合语义的合同测试。"""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace

import pytest


def _pack(
    entries: list[tuple[str, str, bytes, dict[str, object]]],
    *,
    engine: str = "chunithm",
) -> bytes:
    offsets: list[int] = []
    payload = bytearray()
    for _name, _kind, content, _meta in entries:
        offsets.append(len(payload))
        payload.extend(content)
    base = 12
    for _ in range(3):
        index_entries = [
            {
                "name": name,
                "kind": kind,
                "offset": base + offsets[position],
                "length": len(content),
                "meta": meta,
            }
            for position, (name, kind, content, meta) in enumerate(entries)
        ]
        index = json.dumps(
            {"version": 1, "engine": engine, "entries": index_entries}
        ).encode()
        updated = 12 + len(index)
        if updated == base:
            break
        base = updated
    return b"CHUNPACK" + struct.pack("<I", len(index)) + index + bytes(payload)


def _ktx2_rgba8(width: int = 4, height: int = 4) -> bytes:
    payload = bytes(width * height * 4)
    level_index = 12 + 4 * 9 + 4 * 4 + 8 * 2
    payload_offset = level_index + 24
    output = bytearray(payload_offset + len(payload))
    output[:12] = bytes.fromhex("ab4b5458203230bb0d0a1a0a")
    struct.pack_into("<I", output, 12, 37)
    struct.pack_into("<II", output, 20, width, height)
    struct.pack_into("<I", output, 36, 1)
    struct.pack_into("<I", output, 40, 1)
    struct.pack_into("<QQ", output, level_index, payload_offset, len(payload))
    output[payload_offset:] = payload
    return bytes(output)


class _Object:
    def __init__(self, ident: int) -> None:
        self.ident = ident


class _Gl:
    MAX_TEXTURE_SIZE = 0x0D33

    def __init__(
        self,
        extensions: dict[str, object] | None = None,
        *,
        link_ok: bool = True,
    ) -> None:
        self.extensions = extensions or {}
        self.link_ok = link_ok
        self.calls: list[tuple[object, ...]] = []
        self.next_id = 0
        self.max_texture_size = 8192

    def _object(self) -> _Object:
        self.next_id += 1
        return _Object(self.next_id)

    def get_extension(self, name: str):
        return self.extensions.get(name)

    def get_parameter(self, name: int):
        assert name == self.MAX_TEXTURE_SIZE
        return self.max_texture_size

    def create_texture(self):
        value = self._object()
        self.calls.append(("create_texture", value))
        return value

    def delete_texture(self, texture) -> None:
        self.calls.append(("delete_texture", texture))

    def bind_texture(self, target: int, texture) -> None:
        self.calls.append(("bind_texture", target, texture))

    def tex_storage_2d(self, *values) -> None:
        self.calls.append(("tex_storage_2d", *values))

    def tex_sub_image_2d(self, *values) -> None:
        self.calls.append(("tex_sub_image_2d", *values))

    def compressed_tex_sub_image_2d(self, *values) -> None:
        self.calls.append(("compressed_tex_sub_image_2d", *values))

    def tex_parameter_i(self, *values) -> None:
        self.calls.append(("tex_parameter_i", *values))

    def create_program(self):
        value = self._object()
        self.calls.append(("create_program", value))
        return value

    def create_shader(self, shader_type: int):
        value = self._object()
        self.calls.append(("create_shader", shader_type, value))
        return value

    def shader_source(self, shader, text: str) -> None:
        self.calls.append(("shader_source", shader, text))

    def compile_shader(self, shader) -> None:
        self.calls.append(("compile_shader", shader))

    def get_shader_parameter(self, shader, parameter: int) -> bool:
        return parameter == 4

    def get_shader_info_log(self, shader) -> str:
        return "shader log"

    def attach_shader(self, program, shader) -> None:
        self.calls.append(("attach_shader", program, shader))

    def link_program(self, program) -> None:
        self.calls.append(("link_program", program))

    def get_program_parameter(self, program, parameter: int):
        return self.link_ok if parameter == 3 else False

    def get_program_info_log(self, program) -> str:
        return "link log"

    def delete_program(self, program) -> None:
        self.calls.append(("delete_program", program))

    def delete_shader(self, shader) -> None:
        self.calls.append(("delete_shader", shader))

    def is_context_lost(self) -> bool:
        return False


def _main_pack(*, split: bool = True) -> bytes:
    entries = [
        (
            "shader/basic",
            "shader",
            b"vertex-source\0fragment-source",
            {},
        ),
        (
            "mesh/quad",
            "mesh",
            b"mesh",
            {"stride": 8},
        ),
    ]
    if split:
        entries.append(
            (
                "textures/manifest",
                "table",
                b"{}",
                {"tiers": {"rgba8": "textures.pack"}},
            )
        )
    else:
        entries.append(
            (
                "tex/7/rgba8",
                "texture",
                _ktx2_rgba8(),
                {"rgba8Only": True},
            )
        )
    return _pack(entries)


def _texture_pack() -> bytes:
    return _pack(
        [
            (
                "tex/7/rgba8",
                "texture",
                _ktx2_rgba8(4, 2),
                {"rgba8Only": True},
            ),
            (
                "tex/8/rgba8",
                "texture",
                _ktx2_rgba8(8, 4),
                {"rgba8Only": True},
            ),
        ]
    )


async def test_load_chunithm_assets_fetches_texture_tier_and_compiles_programs():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.assets_loader import (  # noqa: E501
        load_chunithm_assets,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        TextureChoice,
    )

    fetched: list[str] = []
    resources = {
        "https://assets.test/base/main.pack": _main_pack(),
        "https://assets.test/base/textures.pack": _texture_pack(),
    }

    async def fetcher(url: str):
        fetched.append(url)
        return SimpleNamespace(status_code=200, content=resources[url])

    gl = _Gl()
    assets = await load_chunithm_assets(
        gl,
        "https://assets.test/base/main.pack",
        fetcher=fetcher,
        override="compare",
        texture_ids=lambda _pack: {"7"},
    )
    assert fetched == list(resources)
    assert assets.choice == TextureChoice("rgba8", False, True)
    assert set(assets.textures) == {"7"}
    assert assets.textures["7"].width == 4
    assert assets.textures["7"].height == 2
    assert assets.gpu_bytes == 4 * 2 * 4
    assert set(assets.programs) == {"basic"}
    shader_sources = [call for call in gl.calls if call[0] == "shader_source"]
    assert [call[2] for call in shader_sources] == [
        "vertex-source",
        "fragment-source",
    ]
    assert assets.ensure_textures({"7"}) is None
    assert len([call for call in gl.calls if call[0] == "create_texture"]) == 1

    assets.dispose()
    assert assets.textures == {}
    assert assets.programs == {}
    assert len([call for call in gl.calls if call[0] == "delete_texture"]) == 1
    assert len([call for call in gl.calls if call[0] == "delete_program"]) == 1


async def test_load_chunithm_assets_retains_non_texture_entries_without_split():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.assets_loader import (  # noqa: E501
        load_chunithm_assets,
    )

    gl = _Gl()
    main = read_pack(_main_pack(split=False))
    assets = await load_chunithm_assets(
        gl,
        "https://unused.test/main.pack",
        pack=main,
        override="compare",
    )
    assert set(assets.textures) == {"7"}
    assert set(assets.pack.entries) == {"shader/basic", "mesh/quad"}
    assert assets.pack.read("mesh/quad") == b"mesh"
    assert main.read("tex/7/rgba8").startswith(bytes.fromhex("ab4b5458"))
    assert assets.gpu_bytes == 4 * 4 * 4


@pytest.mark.parametrize(
    ("case", "exception", "message"),
    [
        ("fetch", RuntimeError, "returned 404"),
        ("tier", ValueError, "no rgba8 tier"),
        ("missing", ValueError, "Required texture 9"),
        ("compile", RuntimeError, "failed to link"),
    ],
)
async def test_load_chunithm_assets_errors_clean_up_uploaded_textures(
    case: str,
    exception: type[Exception],
    message: str,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.assets_loader import (  # noqa: E501
        load_chunithm_assets,
    )

    gl = _Gl(link_ok=False)
    main = _main_pack(split=case != "tier")
    if case == "tier":
        main = _pack(
            [
                (
                    "textures/manifest",
                    "table",
                    b"{}",
                    {"tiers": {"bc": "bc.pack"}},
                )
            ]
        )

    async def fetcher(url: str):
        if url.endswith("main.pack"):
            return SimpleNamespace(status_code=200, content=main)
        if case == "fetch":
            return SimpleNamespace(status_code=404, content=b"")
        return SimpleNamespace(
            status_code=200,
            content=_texture_pack() if case != "tier" else b"",
        )

    with pytest.raises(exception, match=message):
        await load_chunithm_assets(
            gl,
            "https://assets.test/main.pack",
            fetcher=fetcher,
            override="compare",
            texture_ids=(lambda _pack: {"9"}) if case == "missing" else None,
        )
    if case == "compile":
        assert any(call[0] == "delete_texture" for call in gl.calls)
