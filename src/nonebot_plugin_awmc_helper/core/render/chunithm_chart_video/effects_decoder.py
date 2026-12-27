"""落雪 AFB 运行时 effect 容器解码。

对应上游 ``effects/afb.ts``：

* 文件头是 ``CHUAFB01``、u32 JSON 索引长度和 ``ContainerIndex``；
* 原始 AFB 只保留 node graph 与 relocation 后仍被引用的 span；
* effect program 的字段仍以“原始资源偏移”访问，因此这里保留一份连续 backing
  bytes 和 offset→span 映射，避免把 node graph 转成另一套语义模型。

本模块只读取第三方运行时资源，不包含任何资源文件。
"""

from __future__ import annotations

import json
import hashlib
from typing import Any
from pathlib import Path
from dataclasses import dataclass
from urllib.parse import urljoin
from collections.abc import Mapping

import brotli

AFB_MAGIC = b"CHUAFB01"
EFFECT_MANIFEST_SCHEMA = "web-autoplay-page-resources-v1"
EFFECT_GRAPH_SCHEMA = "web-afb-runtime-reference-v1"
EFFECT_TEXTURE_SCHEMA = "web-autoplay-effect-png-v1"


class EffectFormatError(ValueError):
    """effect 容器或资源清单格式不合法。"""


@dataclass(frozen=True, slots=True)
class EffectMotion:
    offset: int
    type: int
    ordinal: int
    start: float
    end: float
    data: int | None


@dataclass(frozen=True, slots=True)
class EffectState:
    offset: int
    id: int
    flags: int
    coordinate_mode: int
    previous_state: int
    next_state: int
    motions: tuple[EffectMotion, ...]


@dataclass(frozen=True, slots=True)
class EffectElement:
    offset: int
    type: int
    data: int | None


@dataclass(frozen=True, slots=True)
class EffectNode:
    offset: int
    parent: int | None
    type: int
    id: int
    flags: int
    default_state: int
    controller: int
    settings: int | None
    elements: tuple[EffectElement, ...]
    states: tuple[EffectState, ...]
    children: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class EffectChunk:
    tag: str
    offset: int
    payload: int
    end: int


@dataclass(frozen=True, slots=True)
class EffectSpan:
    offset: int
    length: int
    payload: int


def _object(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise EffectFormatError(f"{label} 必须是对象")
    return value


def _array(value: object, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise EffectFormatError(f"{label} 必须是数组")
    return value


def _integer(value: object, label: str) -> int:
    if type(value) is not int:
        raise EffectFormatError(f"{label} 必须是整数")
    return value


def _number(value: object, label: str) -> float:
    if type(value) is int:
        return float(value)
    if type(value) is float:
        return value
    raise EffectFormatError(f"{label} 必须是数字")


class EffectResource:
    """一个 ``CHUAFB01`` 资源，以及按原始 offset 读取字段的视图。"""

    def __init__(self, data: bytes) -> None:
        backing = bytes(data)
        if len(backing) < 12 or backing[:8] != AFB_MAGIC:
            raise EffectFormatError("不是 CHUAFB01 effect 容器")
        index_length = int.from_bytes(backing[8:12], "little")
        if index_length > len(backing) - 12:
            raise EffectFormatError("effect 容器索引越界")
        try:
            raw_index = json.loads(backing[12 : 12 + index_length])
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise EffectFormatError("effect 容器索引不是 JSON") from exc
        index = _object(raw_index, "effect 容器索引")
        source = _object(index.get("source"), "effect source")
        graph = _object(index.get("graph"), "effect graph")

        self.id = _integer(source.get("id"), "source.id")
        self.layer_index = _integer(source.get("layerIndex"), "source.layerIndex")
        self.bytes = _integer(source.get("bytes"), "source.bytes")
        if self.bytes < 0:
            raise EffectFormatError("effect 原始资源长度不能为负")

        self.nodes = tuple(
            self._node(value) for value in _array(graph.get("nodes"), "graph.nodes")
        )
        self.roots = tuple(
            _integer(value, "graph.root")
            for value in _array(graph.get("roots"), "graph.roots")
        )
        self.chunks = tuple(
            EffectChunk(
                tag=str(_object(value, "graph.chunk").get("tag", "")),
                offset=_integer(
                    _object(value, "graph.chunk").get("offset"), "chunk.offset"
                ),
                payload=_integer(
                    _object(value, "graph.chunk").get("payload"), "chunk.payload"
                ),
                end=_integer(_object(value, "graph.chunk").get("end"), "chunk.end"),
            )
            for value in _array(graph.get("chunks"), "graph.chunks")
        )
        relocation_count = _integer(
            graph.get("relocationCount"),
            "graph.relocationCount",
        )

        self._backing = backing
        self._base = 12 + index_length
        self._spans = tuple(
            EffectSpan(
                offset=_integer(_object(value, "span").get("offset"), "span.offset"),
                length=_integer(_object(value, "span").get("length"), "span.length"),
                payload=_integer(_object(value, "span").get("payload"), "span.payload"),
            )
            for value in _array(index.get("spans"), "effect spans")
        )
        cursor = 0
        last_end = 0
        for span in self._spans:
            if (
                span.offset < last_end
                or span.length <= 0
                or span.offset + span.length > self.bytes
                or span.payload != cursor
            ):
                raise EffectFormatError("effect span 重叠、越界或未连续排列")
            cursor += span.length
            last_end = span.offset + span.length
        if self._base + cursor != len(backing):
            raise EffectFormatError("effect span payload 总长度不匹配")

        pointer_rows = _array(index.get("pointers"), "effect pointers")
        self._pointers: dict[int, int] = {}
        for value in pointer_rows:
            row = _array(value, "effect pointer")
            if len(row) != 2:
                raise EffectFormatError("effect pointer 必须是二元组")
            self._pointers[_integer(row[0], "pointer.offset")] = _integer(
                row[1],
                "pointer.target",
            )
        if len(self._pointers) != relocation_count:
            raise EffectFormatError("effect relocation 数量不匹配")

    @staticmethod
    def _motion(value: object) -> EffectMotion:
        motion = _object(value, "effect motion")
        data = motion.get("data")
        return EffectMotion(
            offset=_integer(motion.get("offset"), "motion.offset"),
            type=_integer(motion.get("type"), "motion.type"),
            ordinal=_integer(motion.get("ordinal"), "motion.ordinal"),
            start=_number(motion.get("start"), "motion.start"),
            end=_number(motion.get("end"), "motion.end"),
            data=None if data is None else _integer(data, "motion.data"),
        )

    @classmethod
    def _node(cls, value: object) -> EffectNode:
        node = _object(value, "effect node")
        parent = node.get("parent")
        settings = node.get("settings")
        states = tuple(
            EffectState(
                offset=_integer(
                    _object(raw, "node.state").get("offset"), "state.offset"
                ),
                id=_integer(_object(raw, "node.state").get("id"), "state.id"),
                flags=_integer(_object(raw, "node.state").get("flags"), "state.flags"),
                coordinate_mode=_integer(
                    _object(raw, "node.state").get("coordinateMode"),
                    "state.coordinateMode",
                ),
                previous_state=_integer(
                    _object(raw, "node.state").get("previousState"),
                    "state.previousState",
                ),
                next_state=_integer(
                    _object(raw, "node.state").get("nextState"),
                    "state.nextState",
                ),
                motions=tuple(
                    cls._motion(motion)
                    for motion in _array(
                        _object(raw, "node.state").get("motions"), "state.motions"
                    )
                ),
            )
            for raw in _array(node.get("states"), "node.states")
        )
        elements = tuple(
            EffectElement(
                offset=_integer(
                    _object(raw, "node.element").get("offset"), "element.offset"
                ),
                type=_integer(_object(raw, "node.element").get("type"), "element.type"),
                data=(
                    None
                    if _object(raw, "node.element").get("data") is None
                    else _integer(
                        _object(raw, "node.element").get("data"), "element.data"
                    )
                ),
            )
            for raw in _array(node.get("elements"), "node.elements")
        )
        return EffectNode(
            offset=_integer(node.get("offset"), "node.offset"),
            parent=None if parent is None else _integer(parent, "node.parent"),
            type=_integer(node.get("type"), "node.type"),
            id=_integer(node.get("id"), "node.id"),
            flags=_integer(node.get("flags"), "node.flags"),
            default_state=_integer(node.get("defaultState"), "node.defaultState"),
            controller=_integer(node.get("controller"), "node.controller"),
            settings=None if settings is None else _integer(settings, "node.settings"),
            elements=elements,
            states=states,
            children=tuple(
                _integer(value, "node.child")
                for value in _array(node.get("children"), "node.children")
            ),
        )

    def _locate(self, offset: int, count: int) -> int:
        if offset < 0 or count < 0 or offset > self.bytes - count:
            raise EffectFormatError(f"effect offset {offset} 超出资源")
        prefix = self._spans[0] if self._spans else None
        if prefix and prefix.offset == 0 and offset + count <= prefix.length:
            return self._base + offset
        low = 0
        high = len(self._spans) - 1
        while low <= high:
            middle = (low + high) // 2
            span = self._spans[middle]
            if offset < span.offset:
                high = middle - 1
            elif offset >= span.offset + span.length:
                low = middle + 1
            elif count <= span.offset + span.length - offset:
                return self._base + span.payload + offset - span.offset
            else:
                break
        raise EffectFormatError(f"effect offset {offset} 未被保留")

    def read(self, offset: int, count: int) -> bytes:
        at = self._locate(offset, count)
        return self._backing[at : at + count]

    def u32(self, offset: int) -> int:
        return int.from_bytes(self.read(offset, 4), "little")

    def i32(self, offset: int) -> int:
        return int.from_bytes(self.read(offset, 4), "little", signed=True)

    def f32(self, offset: int) -> float:
        import struct

        return struct.unpack("<f", self.read(offset, 4))[0]

    def pointer(self, offset: int, *, nullable: bool = False) -> int | None:
        raw = self.u32(offset)
        if nullable and raw == 0 and offset not in self._pointers:
            return None
        try:
            return self._pointers[offset]
        except KeyError as exc:
            raise EffectFormatError(f"effect pointer {offset} 未 relocation") from exc


@dataclass(frozen=True, slots=True)
class EffectManifestEntry:
    id: int
    graph_url: str
    graph_sha256: str
    textures_url: str | None
    textures_sha256: str | None


@dataclass(frozen=True, slots=True)
class EffectResourceManifest:
    entries: Mapping[int, EffectManifestEntry]
    bundle_urls: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class EffectTextureLevel:
    width: int
    height: int
    asset_url: str
    asset_sha256: str


@dataclass(frozen=True, slots=True)
class EffectTextureSpec:
    resource_index: int
    levels: tuple[EffectTextureLevel, ...]
    tiers: Mapping[str, str]
    mobile: "EffectTextureMobile | None" = None


@dataclass(frozen=True, slots=True)
class EffectTextureMobile:
    width: int
    height: int
    tiers: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class EffectTextureManifest:
    textures: tuple[EffectTextureSpec, ...]


def parse_effect_manifest(raw: Mapping[str, Any]) -> EffectResourceManifest:
    """解析 ``web-autoplay-page-resources-v1``，只接受需要 runtime graph 的项。"""
    if raw.get("schema") != EFFECT_MANIFEST_SCHEMA:
        raise EffectFormatError("不支持的 effect manifest schema")
    entries: dict[int, EffectManifestEntry] = {}
    for value in _array(raw.get("effects"), "effects"):
        effect = _object(value, "effect")
        effect_id = _integer(effect.get("id"), "effect.id")
        runtime = _object(effect.get("runtimeGraph"), "effect.runtimeGraph")
        schema = runtime.get("schema")
        if schema is not None and schema != EFFECT_GRAPH_SCHEMA:
            raise EffectFormatError(f"effect {effect_id} graph schema 不支持")
        graph_url = runtime.get("url")
        graph_sha = runtime.get("sha256")
        if not isinstance(graph_url, str) or not isinstance(graph_sha, str):
            raise EffectFormatError(f"effect {effect_id} graph URL/hash 缺失")
        texture_value = effect.get("textures")
        textures = (
            _object(texture_value, "effect.textures")
            if texture_value is not None
            else None
        )
        textures_url = textures.get("url") if textures else None
        textures_sha = textures.get("sha256") if textures else None
        if textures and (
            not isinstance(textures_url, str) or not isinstance(textures_sha, str)
        ):
            raise EffectFormatError(f"effect {effect_id} texture URL/hash 缺失")
        entries[effect_id] = EffectManifestEntry(
            id=effect_id,
            graph_url=graph_url,
            graph_sha256=graph_sha,
            textures_url=textures_url if isinstance(textures_url, str) else None,
            textures_sha256=textures_sha if isinstance(textures_sha, str) else None,
        )
    bundles_raw = raw.get("bundles", {})
    bundles = _object(bundles_raw, "bundles")
    bundle_urls = {
        str(name): url
        for name, url in bundles.items()
        if isinstance(name, str) and isinstance(url, str)
    }
    return EffectResourceManifest(entries=entries, bundle_urls=bundle_urls)


def decode_bundle(data: bytes) -> bytes:
    """effect bundle 使用 Brotli 压缩的 CHUNPACK；单个 graph 则原样返回。"""
    if data.startswith(b"CHUNPACK") or data.startswith(AFB_MAGIC):
        return data
    try:
        decoded = brotli.decompress(data)
    except brotli.error as exc:
        raise EffectFormatError("effect bundle 不是 Brotli 或原始资源") from exc
    return decoded


def parse_effect_texture_manifest(
    raw: Mapping[str, Any],
    *,
    manifest_url: str,
) -> EffectTextureManifest:
    """解析 ``web-autoplay-effect-png-v1``；只保留 image/mip 描述，不解码 PNG。

    纹理清单中的 ``levels[].asset.url`` 相对于清单自身，而不是 effects 根目录。
    这里立即转成与 ``resources.json.bundles`` key 一致的 canonical URL。
    """
    if raw.get("schema") != EFFECT_TEXTURE_SCHEMA:
        raise EffectFormatError("不支持的 effect texture manifest schema")
    textures: list[EffectTextureSpec] = []
    for value in _array(raw.get("textures"), "textures"):
        texture = _object(value, "texture")
        levels: list[EffectTextureLevel] = []
        for raw_level in _array(texture.get("levels"), "texture.levels"):
            level = _object(raw_level, "texture.level")
            asset = _object(level.get("asset"), "texture.level.asset")
            url = asset.get("url")
            if not isinstance(url, str):
                raise EffectFormatError("texture level asset URL 缺失")
            sha256 = asset.get("sha256")
            if not isinstance(sha256, str):
                raise EffectFormatError("texture level asset SHA-256 缺失")
            width = _integer(level.get("width"), "texture.level.width")
            height = _integer(level.get("height"), "texture.level.height")
            if width <= 0 or height <= 0:
                raise EffectFormatError("texture level 尺寸必须为正")
            levels.append(
                EffectTextureLevel(
                    width,
                    height,
                    urljoin(manifest_url, url),
                    sha256,
                )
            )
        if not levels:
            raise EffectFormatError("effect texture 没有 mip levels")
        raw_tiers = texture.get("tiers", {})
        tiers_raw = _object(raw_tiers, "texture.tiers")
        tiers: dict[str, str] = {}
        for name in ("astc", "etc2", "bc"):
            item = tiers_raw.get(name)
            if item is None:
                continue
            tier = _object(item, f"texture.tiers.{name}")
            url = tier.get("url")
            if not isinstance(url, str):
                raise EffectFormatError(f"texture tier {name} URL 缺失")
            tiers[name] = urljoin(manifest_url, url)
        mobile_value = texture.get("mobile")
        mobile = None
        if mobile_value is not None:
            mobile_raw = _object(mobile_value, "texture.mobile")
            mobile_width = _integer(
                mobile_raw.get("width"),
                "texture.mobile.width",
            )
            mobile_height = _integer(
                mobile_raw.get("height"),
                "texture.mobile.height",
            )
            mobile_tiers_raw = _object(
                mobile_raw.get("tiers"),
                "texture.mobile.tiers",
            )
            mobile_tiers: dict[str, str] = {}
            for name in ("astc", "etc2", "bc"):
                item = mobile_tiers_raw.get(name)
                if item is None:
                    continue
                tier = _object(item, f"texture.mobile.tiers.{name}")
                url = tier.get("url")
                if not isinstance(url, str):
                    raise EffectFormatError(f"texture mobile tier {name} URL 缺失")
                mobile_tiers[name] = urljoin(manifest_url, url)
            mobile = EffectTextureMobile(
                mobile_width,
                mobile_height,
                mobile_tiers,
            )
        textures.append(
            EffectTextureSpec(
                resource_index=_integer(
                    texture.get("resourceIndex"),
                    "texture.resourceIndex",
                ),
                levels=tuple(levels),
                tiers=tiers,
                mobile=mobile,
            )
        )
    return EffectTextureManifest(tuple(textures))


class EffectBundle:
    """一个 CHUNPACK effect bundle，按清单 URL 名称读取 graph 和 texture list。"""

    def __init__(self, data: bytes) -> None:
        if len(data) < 12 or data[:8] != b"CHUNPACK":
            raise EffectFormatError("effect bundle 不是 CHUNPACK")
        index_length = int.from_bytes(data[8:12], "little")
        try:
            raw_index = json.loads(data[12 : 12 + index_length])
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise EffectFormatError("effect CHUNPACK 索引不是 JSON") from exc
        index = _object(raw_index, "effect bundle 索引")
        self._data = data
        self._entries: dict[str, tuple[int, int, Mapping[str, Any]]] = {}
        for value in _array(index.get("entries"), "effect bundle entries"):
            entry = _object(value, "effect bundle entry")
            name = entry.get("name")
            offset = _integer(entry.get("offset"), "bundle.offset")
            length = _integer(entry.get("length"), "bundle.length")
            if (
                not isinstance(name, str)
                or offset < 0
                or length < 0
                or offset + length > len(data)
            ):
                raise EffectFormatError("effect bundle entry 不合法")
            self._entries[name] = (
                offset,
                length,
                _object(entry.get("meta", {}), "entry.meta"),
            )

    def read(self, name: str) -> bytes:
        try:
            offset, length, _meta = self._entries[name]
        except KeyError as exc:
            raise EffectFormatError(f"effect bundle 缺少 {name}") from exc
        return self._data[offset : offset + length]

    def read_verified(self, name: str, sha256: str) -> bytes:
        """读取 entry 并校验 manifest SHA-256。"""
        data = self.read(name)
        actual = hashlib.sha256(data).hexdigest()
        if actual != sha256:
            raise EffectFormatError(f"effect bundle entry {name} SHA-256 不匹配")
        return data

    def json(self, name: str) -> Mapping[str, Any]:
        try:
            value = json.loads(self.read(name))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise EffectFormatError(f"effect bundle {name} 不是 JSON") from exc
        return _object(value, name)

    def effect(
        self,
        manifest: EffectResourceManifest,
        effect_id: int,
    ) -> EffectResource:
        """从同一 metadata bundle 读取 graph。"""
        try:
            entry = manifest.entries[effect_id]
        except KeyError as exc:
            raise EffectFormatError(f"effect manifest 缺少 {effect_id}") from exc
        return EffectResource(self.read_verified(entry.graph_url, entry.graph_sha256))

    def textures(
        self,
        manifest: EffectResourceManifest,
        effect_id: int,
    ) -> EffectTextureManifest | None:
        """读取一个 effect 的纹理清单；没有纹理时返回 ``None``。"""
        try:
            entry = manifest.entries[effect_id]
        except KeyError as exc:
            raise EffectFormatError(f"effect manifest 缺少 {effect_id}") from exc
        if entry.textures_url is None:
            return None
        if entry.textures_sha256 is None:
            raise EffectFormatError(f"effect {effect_id} texture SHA-256 缺失")
        data = self.read_verified(entry.textures_url, entry.textures_sha256)
        try:
            raw = json.loads(data)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise EffectFormatError(
                f"effect texture {entry.textures_url} 不是 JSON"
            ) from exc
        return parse_effect_texture_manifest(
            _object(raw, entry.textures_url),
            manifest_url=entry.textures_url,
        )


def effect_id_for_graph(manifest: EffectResourceManifest, graph_url: str) -> int:
    """按清单中的相对 graph URL 反查 resource id。"""
    for effect_id, entry in manifest.entries.items():
        if entry.graph_url == graph_url:
            return effect_id
    raise EffectFormatError(f"manifest 没有 graph {graph_url}")


def load_local_effect_bundle(path: Path) -> EffectBundle:
    """测试/诊断入口：读取并解压本地 effect metadata bundle。"""
    return EffectBundle(decode_bundle(path.read_bytes()))


__all__ = [
    "AFB_MAGIC",
    "EFFECT_MANIFEST_SCHEMA",
    "EffectBundle",
    "EffectChunk",
    "EffectElement",
    "EffectFormatError",
    "EffectManifestEntry",
    "EffectMotion",
    "EffectNode",
    "EffectResource",
    "EffectResourceManifest",
    "EffectSpan",
    "EffectState",
    "EffectTextureLevel",
    "EffectTextureManifest",
    "EffectTextureMobile",
    "EffectTextureSpec",
    "decode_bundle",
    "effect_id_for_graph",
    "load_local_effect_bundle",
    "parse_effect_manifest",
    "parse_effect_texture_manifest",
]
