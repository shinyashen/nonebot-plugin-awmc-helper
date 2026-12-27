"""读取落雪中二引擎的 ``CHUNPACK`` 资源包和 KTX2 纹理索引。

这里只解析公开包格式，不包含任何上游渲染实现。资源内容由运行时下载并以
``bytes`` 交给本模块，测试不得依赖在线资源。
"""

from __future__ import annotations

import json
import struct
from types import MappingProxyType
from typing import Final
from dataclasses import dataclass
from collections.abc import Mapping, Callable

PACK_MAGIC: Final = b"CHUNPACK"
PACK_VERSION: Final = 1
KTX2_MAGIC: Final = bytes.fromhex("ab4b5458203230bb0d0a1a0a")

_PACK_ENTRY_KINDS: Final = frozenset(
    {"texture", "mesh", "shader", "stage", "effect", "hud", "sample", "table", "uvc"}
)
VK_FORMAT: Final = MappingProxyType(
    {
        "R8G8B8A8_UNORM": 37,
        "BC1_RGBA_UNORM": 133,
        "BC2_UNORM": 135,
        "BC3_UNORM": 137,
        "ETC2_R8G8B8_UNORM": 147,
        "ETC2_R8G8B8A8_UNORM": 151,
        "ASTC_4x4_UNORM": 157,
    }
)


class PackFormatError(ValueError):
    """资源包结构、版本或索引不合法。"""


class PackVersionError(PackFormatError):
    """资源包 engine/version 与调用方期待不一致。"""


class Ktx2FormatError(ValueError):
    """KTX2 结构或当前实现不支持的纹理形态。"""


@dataclass(frozen=True, slots=True)
class PackEntry:
    """``CHUNPACK`` 中的一项资源。"""

    name: str
    kind: str
    offset: int
    length: int
    meta: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class Pack:
    """已校验的资源包索引与原始字节。"""

    version: int
    engine: str
    entries: Mapping[str, PackEntry]
    data: bytes

    def read(self, name: str) -> bytes:
        """返回指定资源的独立字节副本。"""
        entry = self.entries.get(name)
        if entry is None:
            raise PackFormatError(f"资源不存在: {name}")
        return self.data[entry.offset : entry.offset + entry.length]

    def by_kind(self, kind: str) -> tuple[PackEntry, ...]:
        """按索引顺序返回指定类型的资源。"""
        return tuple(entry for entry in self.entries.values() if entry.kind == kind)


@dataclass(frozen=True, slots=True)
class Ktx2Level:
    """KTX2 mip level 的原始字节范围与逻辑尺寸。"""

    offset: int
    length: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class Ktx2Image:
    """当前渲染器需要的 KTX2 头信息与 mip 索引。"""

    vk_format: int
    width: int
    height: int
    faces: int
    levels: tuple[Ktx2Level, ...]
    data: bytes

    def read_level(self, index: int = 0) -> bytes:
        """返回指定 mip level 的原始 KTX2 payload。"""
        try:
            level = self.levels[index]
        except IndexError as error:
            raise Ktx2FormatError(f"KTX2 mip level 不存在: {index}") from error
        return self.data[level.offset : level.offset + level.length]


def read_pack(data: bytes, *, expected_engine: str = "chunithm") -> Pack:
    """解析并校验 ``CHUNPACK`` 资源包。"""
    if len(data) < 12 or data[:8] != PACK_MAGIC:
        raise PackFormatError("不是 CHUNPACK 文件")
    index_length = struct.unpack_from("<I", data, 8)[0]
    index_end = 12 + index_length
    if index_end > len(data):
        raise PackFormatError("CHUNPACK 索引越界")
    try:
        index = json.loads(data[12:index_end])
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PackFormatError("CHUNPACK 索引不是合法 JSON") from error
    if not isinstance(index, dict):
        raise PackFormatError("CHUNPACK 索引必须是对象")
    version = index.get("version")
    engine = index.get("engine")
    if version != PACK_VERSION:
        raise PackVersionError(f"不支持的 CHUNPACK 版本: {version!r}")
    if engine != expected_engine:
        raise PackVersionError(f"资源包引擎不匹配: {engine!r} != {expected_engine!r}")
    raw_entries = index.get("entries")
    if not isinstance(raw_entries, list):
        raise PackFormatError("CHUNPACK entries 必须是数组")

    entries: dict[str, PackEntry] = {}
    for raw in raw_entries:
        if not isinstance(raw, dict):
            raise PackFormatError("CHUNPACK entry 必须是对象")
        name = raw.get("name")
        kind = raw.get("kind")
        offset = raw.get("offset")
        length = raw.get("length")
        meta = raw.get("meta", {})
        if not isinstance(name, str) or not name:
            raise PackFormatError("CHUNPACK entry 缺少 name")
        if kind not in _PACK_ENTRY_KINDS:
            raise PackFormatError(f"未知资源类型: {kind!r}")
        if type(offset) is not int or type(length) is not int:
            raise PackFormatError(f"资源偏移不是整数: {name}")
        if offset < 0 or length < 0 or offset + length > len(data):
            raise PackFormatError(f"资源越界: {name}")
        if not isinstance(meta, dict):
            raise PackFormatError(f"资源 meta 必须是对象: {name}")
        if name in entries:
            raise PackFormatError(f"资源名重复: {name}")
        entries[name] = PackEntry(
            name=name,
            kind=kind,
            offset=offset,
            length=length,
            meta=meta,
        )
    return Pack(
        version=PACK_VERSION,
        engine=expected_engine,
        entries=entries,
        data=data,
    )


def parse_ktx2(data: bytes) -> Ktx2Image:
    """解析 KTX2 头部与 mip 索引，不解码或转码像素。"""
    if len(data) < 80 or data[:12] != KTX2_MAGIC:
        raise Ktx2FormatError("不是 KTX2 文件")
    vk_format = struct.unpack_from("<I", data, 12)[0]
    width, height = struct.unpack_from("<II", data, 20)
    depth = struct.unpack_from("<I", data, 28)[0]
    layer_count = struct.unpack_from("<I", data, 32)[0]
    faces = struct.unpack_from("<I", data, 36)[0]
    raw_level_count = struct.unpack_from("<I", data, 40)[0]
    level_count = max(1, raw_level_count)
    supercompression = struct.unpack_from("<I", data, 44)[0]
    if not width or not height:
        raise Ktx2FormatError("KTX2 尺寸不能为零")
    if depth or layer_count:
        raise Ktx2FormatError("暂不支持体积或数组 KTX2")
    if faces not in (1, 6) or (faces == 6 and width != height):
        raise Ktx2FormatError("KTX2 dimensions or faces 不合法")
    max_levels = max(width, height).bit_length()
    if level_count > max_levels:
        raise Ktx2FormatError("KTX2 mip level 数量不合法")
    if supercompression:
        raise Ktx2FormatError("暂不支持 KTX2 supercompression")

    level_index = 12 + 4 * 9 + 4 * 4 + 8 * 2
    level_index_end = level_index + level_count * 24
    if level_index_end > len(data):
        raise Ktx2FormatError("KTX2 mip 索引越界")
    levels: list[Ktx2Level] = []
    for index in range(level_count):
        offset, length = struct.unpack_from("<QQ", data, level_index + index * 24)
        if offset + length > len(data):
            raise Ktx2FormatError(f"KTX2 mip {index} 越界")
        levels.append(
            Ktx2Level(
                offset=int(offset),
                length=int(length),
                width=max(1, width >> index),
                height=max(1, height >> index),
            )
        )
    return Ktx2Image(
        vk_format=vk_format,
        width=width,
        height=height,
        faces=faces,
        levels=tuple(levels),
        data=data,
    )


def pack_slice(pack: Pack, name: str) -> bytes:
    """读取 pack 中指定 entry 的原始 payload。"""
    return pack.read(name)


def retain_pack_entries(
    pack: Pack,
    keep: Callable[[PackEntry], bool],
) -> Pack:
    """只保留 ``keep`` 选中的 entry，并按 16 字节对齐重新紧凑复制。"""
    retained: list[tuple[PackEntry, int]] = []
    end = 0
    for entry in pack.entries.values():
        if not keep(entry):
            continue
        offset = (end + 15) & ~15
        retained.append((entry, offset))
        end = offset + entry.length
    data = bytearray(end)
    entries: dict[str, PackEntry] = {}
    for entry, offset in retained:
        data[offset : offset + entry.length] = pack.read(entry.name)
        entries[entry.name] = PackEntry(
            name=entry.name,
            kind=entry.kind,
            offset=offset,
            length=entry.length,
            meta=entry.meta,
        )
    return Pack(
        version=pack.version,
        engine=pack.engine,
        entries=entries,
        data=bytes(data),
    )


__all__ = [
    "KTX2_MAGIC",
    "PACK_MAGIC",
    "VK_FORMAT",
    "Ktx2FormatError",
    "Ktx2Image",
    "Ktx2Level",
    "Pack",
    "PackEntry",
    "PackFormatError",
    "PackVersionError",
    "pack_slice",
    "parse_ktx2",
    "read_pack",
    "retain_pack_entries",
]
