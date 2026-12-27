"""落雪 ``assets/loadAssets.ts`` 的 pack、纹理档与 shader 装载语义。"""

from __future__ import annotations

import inspect
from typing import Any, Protocol, cast
from dataclasses import dataclass
from urllib.parse import urljoin
from collections.abc import Mapping, Callable, Awaitable, Collection

import httpx

from .pack import Pack, read_pack, pack_slice, retain_pack_entries
from .shader_compile import ProgramSource
from .shader_compile import compile_programs as compile_shaders
from .texture_format import (
    TextureChoice,
    TextureTarget,
    read_device_signals,
    choose_texture_target,
)
from .gpu_texture_upload import UploadedKtx2, upload_ktx2

_FALLBACK: dict[TextureTarget, tuple[TextureTarget, ...]] = {
    "bc": ("bc", "rgba8"),
    "astc": ("astc", "etc2", "rgba8"),
    "etc2": ("etc2", "rgba8"),
    "rgba8": ("rgba8",),
}
_COMPRESSED: tuple[TextureTarget, ...] = ("bc", "astc", "etc2")


class FetchResponse(Protocol):
    """``httpx.Response`` 与测试假响应共享的最小字段。"""

    status_code: int
    content: bytes


Fetch = Callable[[str], Awaitable[FetchResponse | bytes]]


@dataclass(frozen=True, slots=True)
class LoadedTexture:
    """一个已上传纹理及其逻辑尺寸。"""

    texture: Any
    width: int
    height: int


@dataclass(slots=True)
class ChunithmAssets:
    """pack 与 GL 纹理/程序的装载结果。"""

    pack: Pack
    textures: dict[str, LoadedTexture]
    programs: dict[str, Any]
    choice: TextureChoice
    _ensure: Callable[[Collection[str]], None]
    _dispose: Callable[[], None]
    _gpu_bytes: Callable[[], int]

    @property
    def gpu_bytes(self) -> int:
        """累计上传到 GL 的纹理 payload 字节数。"""
        return self._gpu_bytes()

    def ensure_textures(self, ids: Collection[str]) -> None:
        """按需上传指定纹理 id；重复请求为 no-op。"""
        self._ensure(ids)

    def dispose(self) -> None:
        """删除当前持有的 GL 纹理和程序。"""
        self._dispose()


async def _default_fetch(url: str) -> httpx.Response:
    async with httpx.AsyncClient(follow_redirects=True) as client:
        return await client.get(url)


async def _fetch_response(
    url: str,
    fetcher: Fetch | None,
) -> tuple[int, bytes]:
    if fetcher is None:
        response: Any = await _default_fetch(url)
    else:
        response = fetcher(url)
        if inspect.isawaitable(response):
            response = await response
    if isinstance(response, bytes):
        return 200, response
    status = getattr(response, "status_code", getattr(response, "status", None))
    content = getattr(response, "content", getattr(response, "body", None))
    if type(status) is not int or not isinstance(content, bytes):
        raise TypeError("资源响应必须包含整数 status 和 bytes content")
    return status, content


async def fetch_pack(
    pack_url: str,
    fetcher: Fetch | None = None,
    engine: str = "chunithm",
) -> Pack:
    """下载并读取一个 CHUNPACK。"""
    status, content = await _fetch_response(pack_url, fetcher)
    if not 200 <= status < 300:
        raise RuntimeError(f"Asset pack {pack_url} returned {status}")
    return read_pack(content, expected_engine=engine)


def _shader_sources(pack: Pack) -> list[ProgramSource]:
    sources: list[ProgramSource] = []
    for name, entry in pack.entries.items():
        if entry.kind != "shader":
            continue
        text = pack_slice(pack, name).decode("utf-8", errors="replace")
        separator = text.find("\0")
        if separator < 0:
            vertex, fragment = text[:-1], text
        else:
            vertex, fragment = text[:separator], text[separator + 1 :]
        sources.append(ProgramSource(name[7:], vertex, fragment))
    return sources


async def load_chunithm_assets(
    gl: Any,
    pack_url: str,
    *,
    fetcher: Fetch | None = None,
    pack: Pack | Awaitable[Pack] | None = None,
    override: str | None = None,
    engine: str = "chunithm",
    schedule: Callable[[Callable[[], None]], None] | None = None,
    compile_programs: bool = True,
    texture_ids: Callable[[Pack], Collection[str]] | None = None,
) -> ChunithmAssets:
    """装载主 pack、纹理子包、所选纹理档与全部 shader 程序。"""
    main = await pack if pack is not None and inspect.isawaitable(pack) else pack
    if main is None:
        main = await fetch_pack(
            pack_url,
            fetcher,
            engine,
        )
    if not isinstance(main, Pack):
        raise TypeError("pack 必须是 Pack 或 Awaitable[Pack]")

    choice = choose_texture_target(read_device_signals(gl), override)
    split = main.entries.get("textures/manifest")
    texture_pack = main
    if split is not None:
        tiers = split.meta.get("tiers")
        file = tiers.get(choice.target) if isinstance(tiers, Mapping) else None
        if not isinstance(file, str) or not file:
            raise ValueError(f"Texture pack has no {choice.target} tier")
        texture_pack = await fetch_pack(
            urljoin(pack_url, file),
            fetcher,
            engine,
        )

    selected_ids = texture_ids(main) if texture_ids is not None else None
    selected_set = set(selected_ids) if selected_ids is not None else None
    ids: list[str] = []
    seen: set[str] = set()
    for name, entry in texture_pack.entries.items():
        if entry.kind != "texture":
            continue
        parts = name.split("/")
        texture_id = parts[1] if len(parts) > 1 else ""
        if selected_set is None or texture_id in selected_set:
            if texture_id not in seen:
                ids.append(texture_id)
                seen.add(texture_id)
    if selected_set is not None:
        for texture_id in selected_set:
            if texture_id not in seen:
                raise ValueError(
                    f"Required texture {texture_id} is missing from the pack"
                )

    shader_sources = _shader_sources(main) if compile_programs else []
    textures: dict[str, LoadedTexture] = {}
    programs: dict[str, Any] = {}
    gpu_bytes = 0

    def ensure_textures(wanted: Collection[str]) -> None:
        nonlocal gpu_bytes
        for texture_id in wanted:
            if texture_id in textures:
                continue
            variant = next(
                (
                    target
                    for target in _FALLBACK[choice.target]
                    if f"tex/{texture_id}/{target}" in texture_pack.entries
                ),
                None,
            )
            if variant is None:
                raise RuntimeError(
                    f"Texture {texture_id} has no variant usable as {choice.target}"
                )
            entry = texture_pack.entries[f"tex/{texture_id}/{variant}"]
            rgba8_only = (
                entry.meta.get("rgba8Only") is True
                if split is not None
                else not any(
                    f"tex/{texture_id}/{target}" in texture_pack.entries
                    for target in _COMPRESSED
                )
            )
            if rgba8_only:
                effective = TextureChoice("rgba8", False, choice.compare)
            elif variant == choice.target:
                effective = choice
            else:
                fallback_target = cast(TextureTarget, variant)
                effective = TextureChoice(
                    fallback_target,
                    fallback_target == "rgba8" and not choice.compare,
                    choice.compare,
                )
            uploaded: UploadedKtx2 = upload_ktx2(
                gl,
                pack_slice(texture_pack, entry.name),
                effective,
            )
            textures[texture_id] = LoadedTexture(
                texture=uploaded.texture,
                width=uploaded.width,
                height=uploaded.height,
            )
            gpu_bytes += uploaded.gpu_bytes

    def dispose() -> None:
        for texture in textures.values():
            gl.delete_texture(texture.texture)
        for program in programs.values():
            gl.delete_program(program)
        textures.clear()
        programs.clear()

    try:
        ensure_textures(ids)
        if compile_programs:
            programs = await compile_shaders(gl, shader_sources, schedule)
    except BaseException:
        for texture in textures.values():
            gl.delete_texture(texture.texture)
        raise

    packed = (
        retain_pack_entries(main, lambda entry: entry.kind != "texture")
        if split is None
        else main
    )
    return ChunithmAssets(
        pack=packed,
        textures=textures,
        programs=programs,
        choice=choice,
        _ensure=ensure_textures,
        _dispose=dispose,
        _gpu_bytes=lambda: gpu_bytes,
    )


__all__ = [
    "ChunithmAssets",
    "Fetch",
    "FetchResponse",
    "LoadedTexture",
    "fetch_pack",
    "load_chunithm_assets",
]
