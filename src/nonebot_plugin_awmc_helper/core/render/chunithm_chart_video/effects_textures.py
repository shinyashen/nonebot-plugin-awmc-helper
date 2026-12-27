"""落雪 ``effects/textures.ts`` 的设备档、移动 atlas、上传与引用计数合同。"""

from __future__ import annotations

import io
import json
import inspect
from typing import Any
from dataclasses import dataclass
from urllib.parse import urljoin
from collections.abc import Mapping, Callable, Sequence

import httpx
import numpy as np
from PIL import Image

from .pack import parse_ktx2
from .texture_format import (
    DeviceSignals,
    TextureChoice,
    TextureTarget,
    DeviceEnvironment,
    read_device_signals,
    choose_texture_target,
)
from .effects_decoder import (
    EffectFormatError,
    EffectTextureSpec,
    parse_effect_texture_manifest,
)
from .gpu_texture_upload import upload_ktx2
from ...games.chunithm.chart_preview.abort import throw_if_aborted

EFFECT_TEXTURE_AUTO_LIMIT = 1024 * 1024
_TARGET_TIERS: Mapping[TextureTarget, tuple[str, ...]] = {
    "bc": ("bc",),
    "astc": ("astc", "etc2"),
    "etc2": ("etc2",),
    "rgba8": (),
}
_LARGE_TIERS = ("astc", "etc2", "bc")
_TEXTURE_TARGETS: tuple[TextureTarget, ...] = ("bc", "astc", "etc2", "rgba8")
_EffectTextureIdentity = tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class EffectTextureImage:
    width: int
    height: int
    pixels: bytes | np.ndarray | None = None


@dataclass(frozen=True, slots=True)
class EffectTextureLevels:
    resource_id: int
    resource_index: int
    levels: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class EffectTextureKtx2:
    resource_id: int
    resource_index: int
    tier: str
    ktx2: bytes


@dataclass(slots=True)
class EffectTextureCacheEntry:
    texture: Any
    references: int
    reduced: bool
    dispose: Callable[[], None]


EffectTextureCache = dict[_EffectTextureIdentity, EffectTextureCacheEntry]


@dataclass(slots=True)
class EffectTextures:
    reduced: tuple[str, ...]
    _textures: dict[int, Any]
    _owners: list[Callable[[], None]]

    def texture(self, resource_id: int, resource_index: int) -> Any | None:
        return self._textures.get(resource_id * 0x10000 + resource_index)

    def dispose(self) -> None:
        while self._owners:
            self._owners.pop()()
        self._textures.clear()


def _texture_key(resource_id: int, resource_index: int) -> int:
    return resource_id * 0x10000 + resource_index


def _delete_texture(gl: Any, texture: Any) -> None:
    gl.delete_texture(texture)


def _upload_image_levels(
    gl: Any,
    levels: Sequence[Any],
) -> Any:
    if not levels:
        raise ValueError("Effect texture has no levels")
    base = levels[0]
    base_width = int(getattr(base, "width"))
    base_height = int(getattr(base, "height"))
    texture = gl.create_texture()
    if texture is None:
        raise RuntimeError("An effect texture could not be allocated")
    try:
        gl.bind_texture(gl.TEXTURE_2D, texture)
        gl.pixel_store_i(gl.UNPACK_FLIP_Y_WEBGL, False)
        gl.pixel_store_i(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, False)
        gl.pixel_store_i(
            gl.UNPACK_COLORSPACE_CONVERSION_WEBGL,
            gl.NONE,
        )
        gl.tex_storage_2d(
            gl.TEXTURE_2D,
            len(levels),
            gl.RGBA8,
            base_width,
            base_height,
        )
        for index, level in enumerate(levels):
            width = int(getattr(level, "width"))
            height = int(getattr(level, "height"))
            if width != max(1, base_width >> index) or height != max(
                1, base_height >> index
            ):
                raise ValueError("Effect texture level has unexpected dimensions")
            pixels = getattr(level, "pixels", None)
            if isinstance(pixels, np.ndarray):
                pixels = np.ascontiguousarray(pixels, dtype=np.uint8).tobytes()
            gl.tex_sub_image_2d(
                gl.TEXTURE_2D,
                index,
                0,
                0,
                width,
                height,
                gl.RGBA,
                gl.UNSIGNED_BYTE,
                level if pixels is None else pixels,
            )
        gl.tex_parameter_i(gl.TEXTURE_2D, gl.TEXTURE_BASE_LEVEL, 0)
        gl.tex_parameter_i(
            gl.TEXTURE_2D,
            gl.TEXTURE_MAX_LEVEL,
            len(levels) - 1,
        )
        return texture
    except BaseException:
        _delete_texture(gl, texture)
        raise


def _upload_chain(
    gl: Any,
    chain: EffectTextureLevels | EffectTextureKtx2,
) -> Any:
    if isinstance(chain, EffectTextureKtx2):
        target = chain.tier
        if target not in _TEXTURE_TARGETS:
            raise ValueError(f"Effect texture target {target!r} is invalid")
        uploaded = upload_ktx2(
            gl,
            chain.ktx2,
            TextureChoice(target, False, False),
        )
        return uploaded.texture
    return _upload_image_levels(gl, chain.levels)


def create_effect_textures(
    gl: Any,
    chains: Sequence[EffectTextureLevels | EffectTextureKtx2],
    reduced: Sequence[str] = (),
) -> EffectTextures:
    """上传 decoded mip chains / KTX2 tiers，并共享同一 slot 的去重规则。"""
    textures: dict[int, Any] = {}
    try:
        for chain in chains:
            key = _texture_key(chain.resource_id, chain.resource_index)
            if key in textures:
                raise ValueError(
                    f"Effect texture {chain.resource_id}:{chain.resource_index} "
                    "is listed twice"
                )
            textures[key] = _upload_chain(gl, chain)
    except BaseException:
        for texture in textures.values():
            _delete_texture(gl, texture)
        raise
    return EffectTextures(
        tuple(reduced),
        textures,
        [
            lambda texture=texture: _delete_texture(gl, texture)
            for texture in textures.values()
        ],
    )


async def _response_bytes(
    url: str,
    signal: Any,
    fetcher: Callable[..., Any] | None,
) -> bytes:
    throw_if_aborted(signal)
    if fetcher is None:
        async with httpx.AsyncClient(follow_redirects=True) as client:
            response = await client.get(url)
        status = response.status_code
        body = response.content
    else:
        parameters = inspect.signature(fetcher).parameters
        response = fetcher(url, signal) if len(parameters) >= 2 else fetcher(url)
        if inspect.isawaitable(response):
            response = await response
        if isinstance(response, (bytes, bytearray, memoryview)):
            status, body = 200, bytes(response)
        else:
            status = getattr(
                response,
                "status_code",
                getattr(response, "status", None),
            )
            body = getattr(
                response,
                "content",
                getattr(response, "body", None),
            )
            if body is None and callable(getattr(response, "array_buffer", None)):
                body = await response.array_buffer()
    throw_if_aborted(signal)
    if type(status) is not int or not isinstance(body, (bytes, bytearray, memoryview)):
        raise TypeError("effect texture fetch must return status and bytes")
    if not 200 <= status < 300:
        raise RuntimeError(f"Effect texture {url} HTTP {status}")
    return bytes(body)


async def _json(
    url: str,
    signal: Any,
    fetcher: Callable[..., Any] | None,
) -> Mapping[str, Any]:
    body = await _response_bytes(url, signal, fetcher)
    try:
        value = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EffectFormatError(f"Effect texture JSON is invalid: {url}") from exc
    if not isinstance(value, Mapping):
        raise EffectFormatError(f"Effect texture JSON must be an object: {url}")
    return value


async def load_effect_resource_list(
    manifest_url: str,
    signal: Any,
    fetcher: Callable[..., Any] | None = None,
) -> Mapping[str, Any]:
    manifest = await _json(manifest_url, signal, fetcher)
    if manifest.get("schema") != "web-autoplay-page-resources-v1" or not isinstance(
        manifest.get("effects"), list
    ):
        raise ValueError("Unsupported effect resource manifest")
    return manifest


def _default_decode_image(
    data: bytes,
    width: int,
    height: int,
) -> EffectTextureImage:
    with Image.open(io.BytesIO(data)) as source:
        image = source.convert("RGBA")
    if image.size != (width, height):
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    if image.size != (width, height):
        raise ValueError("Effect texture image has unexpected dimensions")
    return EffectTextureImage(
        width,
        height,
        np.asarray(image, dtype=np.uint8),
    )


def _decodes(signals: DeviceSignals, tier: str) -> bool:
    return signals.s3tc if tier == "bc" else bool(getattr(signals, tier, False))


def _identity(
    choice: TextureChoice,
    as_published: bool,
    explicit: bool,
    signals: DeviceSignals,
    texture: EffectTextureSpec,
) -> _EffectTextureIdentity:
    mobile = texture.mobile
    return (
        choice.target,
        as_published,
        explicit,
        signals.mobile,
        None
        if mobile is None
        else (
            mobile.width,
            mobile.height,
            tuple(mobile.tiers.get(tier) for tier in _LARGE_TIERS),
        ),
        tuple((level.width, level.height, level.asset_url) for level in texture.levels),
        tuple(texture.tiers.get(tier) for tier in _LARGE_TIERS),
    )


async def load_effect_textures(
    gl: Any,
    manifest_url: str,
    *,
    signal: Any,
    cache: EffectTextureCache | None = None,
    manifest: Mapping[str, Any] | None = None,
    ids: Sequence[int] | None = None,
    full: bool = False,
    override: str | None = None,
    fetcher: Callable[..., Any] | None = None,
    decode_image: Callable[[bytes, int, int], Any] | None = None,
    device_environment: DeviceEnvironment | None = None,
) -> EffectTextures:
    """按设备 tier/mobile atlas/cache 语义装载 effect 纹理并上传。"""
    signals = read_device_signals(gl, device_environment)
    choice = choose_texture_target(signals, override)
    as_published = full or choice.compare
    explicit = override == choice.target
    resource_list = manifest or await load_effect_resource_list(
        manifest_url,
        signal,
        fetcher,
    )
    wanted = set(ids) if ids is not None else None
    lists: list[tuple[int, str, EffectTextureSpec]] = []
    seen_slots: set[tuple[int, int]] = set()
    for effect in resource_list.get("effects", []):
        if not isinstance(effect, Mapping):
            continue
        effect_id = effect.get("id")
        texture_info = effect.get("textures")
        if (
            type(effect_id) is not int
            or not isinstance(texture_info, Mapping)
            or not isinstance(texture_info.get("url"), str)
            or (wanted is not None and effect_id not in wanted)
        ):
            continue
        list_url = urljoin(manifest_url, str(texture_info["url"]))
        raw_list = await _json(list_url, signal, fetcher)
        if raw_list.get("schema") != "web-autoplay-effect-png-v1":
            raise ValueError(
                f"Unsupported effect texture list for resource {effect_id}"
            )
        parsed = parse_effect_texture_manifest(
            raw_list,
            manifest_url=list_url,
        )
        for texture in parsed.textures:
            slot = (effect_id, texture.resource_index)
            if slot in seen_slots:
                raise ValueError(
                    f"Effect texture {effect_id}:{texture.resource_index} "
                    "is listed twice"
                )
            seen_slots.add(slot)
            lists.append((effect_id, list_url, texture))

    groups: dict[_EffectTextureIdentity, list[tuple[int, EffectTextureSpec]]] = {}
    sources: dict[_EffectTextureIdentity, EffectTextureSpec] = {}
    for effect_id, _list_url, texture in lists:
        key = _identity(choice, as_published, explicit, signals, texture)
        groups.setdefault(key, []).append((effect_id, texture))
        sources.setdefault(key, texture)

    async def load_chain(
        effect_id: int,
        texture: EffectTextureSpec,
    ) -> tuple[EffectTextureLevels | EffectTextureKtx2, bool]:
        base = texture.levels[0]
        large = base.width * base.height > EFFECT_TEXTURE_AUTO_LIMIT

        def published(tier: str) -> bool:
            return tier in texture.tiers and _decodes(signals, tier)

        tier = None
        if not as_published:
            for candidate in _TARGET_TIERS[choice.target]:
                if published(candidate):
                    tier = candidate
                    break
            if tier is None and large and not explicit:
                tier = next(
                    (candidate for candidate in _LARGE_TIERS if published(candidate)),
                    None,
                )
        if tier is not None:
            mobile = (
                texture.mobile
                if signals.mobile
                and not explicit
                and texture.mobile is not None
                and tier in texture.mobile.tiers
                else None
            )
            if mobile is not None and (
                mobile.width <= 0
                or mobile.height <= 0
                or mobile.width > base.width
                or mobile.height > base.height
                or max(mobile.width, mobile.height) > 2048
            ):
                raise ValueError(
                    f"Effect texture {effect_id}:{texture.resource_index} "
                    "has invalid mobile dimensions"
                )
            url = mobile.tiers[tier] if mobile is not None else texture.tiers[tier]
            raw = await _response_bytes(url, signal, fetcher)
            try:
                image = parse_ktx2(raw)
            except ValueError as exc:
                raise EffectFormatError(
                    f"Effect texture {effect_id}:{texture.resource_index} "
                    f"{tier} is invalid KTX2"
                ) from exc
            expected_width = mobile.width if mobile is not None else base.width
            expected_height = mobile.height if mobile is not None else base.height
            if (
                image.width != expected_width
                or image.height != expected_height
                or len(image.levels)
                != (1 if mobile is not None else len(texture.levels))
            ):
                raise ValueError(
                    f"Effect texture {effect_id}:{texture.resource_index} "
                    f"{tier} tier disagrees with its images"
                )
            return (
                EffectTextureKtx2(
                    effect_id,
                    texture.resource_index,
                    tier,
                    raw,
                ),
                mobile is not None,
            )

        skip = 0
        shift = 0
        reduced = False
        if not as_published and not explicit and large:
            reduced = True
            if len(texture.levels) > 1:
                while (
                    skip < len(texture.levels) - 1
                    and texture.levels[skip].width * texture.levels[skip].height
                    > EFFECT_TEXTURE_AUTO_LIMIT
                ):
                    skip += 1
            else:
                while (
                    max(1, base.width >> shift) * max(1, base.height >> shift)
                    > EFFECT_TEXTURE_AUTO_LIMIT
                ):
                    shift += 1
        decode = decode_image or _default_decode_image
        levels: list[Any] = []
        for level in texture.levels[skip:]:
            width = max(1, level.width >> shift)
            height = max(1, level.height >> shift)
            data = await _response_bytes(level.asset_url, signal, fetcher)
            decoded = decode(data, width, height)
            if inspect.isawaitable(decoded):
                decoded = await decoded
            if (
                getattr(decoded, "width", None) != width
                or getattr(decoded, "height", None) != height
            ):
                raise ValueError(
                    f"Effect texture {effect_id}:{texture.resource_index} "
                    "has unexpected dimensions"
                )
            levels.append(decoded)
        return (
            EffectTextureLevels(
                effect_id,
                texture.resource_index,
                tuple(levels),
            ),
            reduced,
        )

    textures: dict[int, Any] = {}
    owners: list[Callable[[], None]] = []
    reduced_labels: list[str] = []
    try:
        for identity, slots in groups.items():
            cached = cache.get(identity) if cache is not None else None
            if cached is not None:
                cached.references += 1
                for effect_id, texture in slots:
                    textures[_texture_key(effect_id, texture.resource_index)] = (
                        cached.texture
                    )
                    if cached.reduced:
                        reduced_labels.append(f"{effect_id}:{texture.resource_index}")
                owners.append(
                    lambda entry=cached, cache=cache, identity=identity: (
                        _release_cached(entry, cache, identity)
                    )
                )
                continue
            first_effect, first_texture = slots[0]
            chain, reduced = await load_chain(first_effect, first_texture)
            uploaded = _upload_chain(gl, chain)
            if cache is None:
                for effect_id, texture in slots:
                    textures[_texture_key(effect_id, texture.resource_index)] = uploaded
                    if reduced:
                        reduced_labels.append(f"{effect_id}:{texture.resource_index}")
                owners.append(lambda texture=uploaded: _delete_texture(gl, texture))
            else:
                entry = EffectTextureCacheEntry(
                    texture=uploaded,
                    references=1,
                    reduced=reduced,
                    dispose=lambda texture=uploaded: _delete_texture(gl, texture),
                )
                cache[identity] = entry
                for effect_id, texture in slots:
                    textures[_texture_key(effect_id, texture.resource_index)] = uploaded
                    if reduced:
                        reduced_labels.append(f"{effect_id}:{texture.resource_index}")
                owners.append(
                    lambda entry=entry, cache=cache, identity=identity: _release_cached(
                        entry, cache, identity
                    )
                )
    except BaseException:
        for owner in reversed(owners):
            owner()
        raise
    return EffectTextures(
        tuple(reduced_labels),
        textures,
        owners,
    )


def _release_cached(
    entry: EffectTextureCacheEntry,
    cache: EffectTextureCache | None,
    identity: _EffectTextureIdentity,
) -> None:
    entry.references -= 1
    if entry.references > 0:
        return
    entry.dispose()
    if cache is not None:
        cache.pop(identity, None)


__all__ = [
    "EFFECT_TEXTURE_AUTO_LIMIT",
    "EffectTextureCache",
    "EffectTextureCacheEntry",
    "EffectTextureImage",
    "EffectTextureKtx2",
    "EffectTextureLevels",
    "EffectTextures",
    "create_effect_textures",
    "load_effect_resource_list",
    "load_effect_textures",
]
