"""关闭 Stage 背景时仍需读取的 Stage 元数据。

参考页即使在“显示谱面背景”关闭时仍会准备 Stage，以便取得
``meta.notesFieldLine.id``；背景 renderer 随后直接返回，不绘制 Stage 场景。
本模块只读取该小段元数据，不下载 Stage 纹理档，也不解析模型、动画或后处理图。
"""

from __future__ import annotations

import json
import struct
import hashlib
import tempfile
from typing import Any, cast
from pathlib import Path
from dataclasses import dataclass
from collections.abc import Mapping
from typing_extensions import Self

import httpx

STAGE_ENGINE = "chunithm-stage"
_CACHE_SCHEMA = 1
# 2862/Stage 11 的 meta 在解压后约 5.2 KB；从 8 KiB 压缩前缀开始通常足够。
# 对 block/压缩实现不同的响应逐级扩大，仍只读取 CHUNPACK 头与 meta entry。
_PREFIX_SIZES = (8192, 16384, 32768, 65536, 131072, 262144)


class StageMetadataError(ValueError):
    """Stage 索引或 CHUNPACK 元数据不合法。"""


class _NeedMoreStageMetadata(StageMetadataError):
    """当前 Range 前缀尚未覆盖完整 meta entry。"""


@dataclass(frozen=True, slots=True)
class StageFieldMetadata:
    """只影响关闭背景时 Field 的 Stage 元数据。"""

    stage_id: int
    data_name: str
    name: str
    line_color_id: int
    line_color_name: str
    core_url: str
    compressed_prefix_bytes: int = 0
    core_bytes: int = 0

    @property
    def field_mask_shown(self) -> bool:
        """Stage 启用时页面把 Field mask 交给外部背景，本端不绘制 mask。"""
        return False

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": _CACHE_SCHEMA,
            "stage_id": self.stage_id,
            "data_name": self.data_name,
            "name": self.name,
            "line_color_id": self.line_color_id,
            "line_color_name": self.line_color_name,
            "core_url": self.core_url,
            "compressed_prefix_bytes": self.compressed_prefix_bytes,
            "core_bytes": self.core_bytes,
        }

    @classmethod
    def from_json(cls, raw: Mapping[str, Any]) -> Self:
        if raw.get("schema") != _CACHE_SCHEMA:
            raise StageMetadataError("Stage 元数据缓存版本不匹配")
        values = (
            raw.get("stage_id"),
            raw.get("data_name"),
            raw.get("name"),
            raw.get("line_color_id"),
            raw.get("line_color_name"),
            raw.get("core_url"),
        )
        if (
            type(values[0]) is not int
            or not isinstance(values[1], str)
            or not isinstance(values[2], str)
            or type(values[3]) is not int
            or not isinstance(values[4], str)
            or not isinstance(values[5], str)
            or values[0] < 0
            or values[3] < 0
        ):
            raise StageMetadataError("Stage 元数据缓存字段不合法")
        prefix_bytes = raw.get("compressed_prefix_bytes", 0)
        core_bytes = raw.get("core_bytes", 0)
        if type(prefix_bytes) is not int or type(core_bytes) is not int:
            raise StageMetadataError("Stage 元数据缓存大小字段不合法")
        return cls(
            stage_id=values[0],
            data_name=values[1],
            name=values[2],
            line_color_id=values[3],
            line_color_name=values[4],
            core_url=values[5],
            compressed_prefix_bytes=max(0, prefix_bytes),
            core_bytes=max(0, core_bytes),
        )


def _decode_json_object(data: bytes, label: str) -> Mapping[str, Any]:
    try:
        value = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StageMetadataError(f"{label} 不是 JSON") from exc
    if not isinstance(value, dict):
        raise StageMetadataError(f"{label} 顶层不是对象")
    return value


def stage_record(index_bytes: bytes, stage_id: int) -> tuple[str, int]:
    """从 ``stages.json`` 取得 Stage core URL 和声明字节数。"""
    index = _decode_json_object(index_bytes, "Stage 索引")
    stages = index.get("stages")
    if not isinstance(stages, dict):
        raise StageMetadataError("Stage 索引缺少 stages")
    record = stages.get(str(stage_id))
    if not isinstance(record, dict):
        raise StageMetadataError(f"Stage {stage_id} 不在索引中")
    core = record.get("core")
    core_bytes = record.get("bytes")
    if not isinstance(core, str) or not core:
        raise StageMetadataError(f"Stage {stage_id} 缺少 core URL")
    if type(core_bytes) is not int or core_bytes <= 0:
        raise StageMetadataError(f"Stage {stage_id} 缺少 core 大小")
    return core, core_bytes


def parse_stage_meta_prefix(
    data: bytes,
    *,
    expected_stage: int | None = None,
) -> Mapping[str, Any]:
    """从完整 CHUNPACK 或压缩响应的解压前缀中读取 ``meta`` entry。"""
    if len(data) < 12 or data[:8] != b"CHUNPACK":
        raise _NeedMoreStageMetadata("CHUNPACK 头部不完整")
    index_length = struct.unpack_from("<I", data, 8)[0]
    if index_length <= 0 or 12 + index_length > len(data):
        raise _NeedMoreStageMetadata("CHUNPACK 索引不完整")
    index = _decode_json_object(data[12 : 12 + index_length], "CHUNPACK 索引")
    if index.get("version") != 1 or index.get("engine") != STAGE_ENGINE:
        raise StageMetadataError(
            f"不支持的 Stage pack: {index.get('engine')}@{index.get('version')}"
        )
    entries = index.get("entries")
    if not isinstance(entries, list):
        raise StageMetadataError("CHUNPACK 索引缺少 entries")
    meta_entry = next(
        (
            entry
            for entry in entries
            if isinstance(entry, dict) and entry.get("name") == "meta"
        ),
        None,
    )
    if meta_entry is None or meta_entry.get("kind") != "stage":
        raise StageMetadataError("Stage pack 缺少 meta entry")
    offset = meta_entry.get("offset")
    length = meta_entry.get("length")
    if type(offset) is not int or type(length) is not int or offset < 0 or length <= 0:
        raise StageMetadataError("Stage meta entry 范围不合法")
    end = offset + length
    if end > len(data):
        raise _NeedMoreStageMetadata("Stage meta entry 不完整")
    meta = _decode_json_object(data[offset:end], "Stage meta")
    meta_id = meta.get("id")
    if type(meta_id) is not int or meta_id < 0:
        raise StageMetadataError("Stage meta 缺少 id")
    if expected_stage is not None and meta_id != expected_stage:
        raise StageMetadataError(f"Stage meta id 不匹配: {meta_id} != {expected_stage}")
    line = meta.get("notesFieldLine")
    if (
        not isinstance(line, dict)
        or type(line.get("id")) is not int
        or int(line["id"]) < 0
        or not isinstance(line.get("str"), str)
    ):
        raise StageMetadataError("Stage meta 缺少 notesFieldLine")
    data_name = meta.get("dataName")
    name = meta.get("name")
    if not isinstance(data_name, str) or not isinstance(name, str):
        raise StageMetadataError("Stage meta 缺少名称字段")
    return meta


def parse_stage_field_metadata(
    data: bytes,
    *,
    stage_id: int,
    core_url: str,
    core_bytes: int,
    compressed_prefix_bytes: int = 0,
) -> StageFieldMetadata:
    """把 CHUNPACK 前缀解析为 Field 所需的稳定元数据。"""
    meta = parse_stage_meta_prefix(data, expected_stage=stage_id)
    line = cast(Mapping[str, Any], meta["notesFieldLine"])
    return StageFieldMetadata(
        stage_id=stage_id,
        data_name=str(meta["dataName"]),
        name=str(meta["name"]),
        line_color_id=int(line["id"]),
        line_color_name=str(line["str"]),
        core_url=core_url,
        compressed_prefix_bytes=compressed_prefix_bytes,
        core_bytes=core_bytes,
    )


class StageMetadataStore:
    """只缓存 Stage 索引与 ``notesFieldLine``，不缓存 Stage 场景资源。"""

    def __init__(
        self,
        cache_dir: Path,
        *,
        client: httpx.Client | None = None,
        timeout_seconds: float = 60.0,
    ) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._client = client or httpx.Client(
            follow_redirects=True,
            timeout=timeout_seconds,
            headers={"Accept-Encoding": "br, gzip, deflate"},
        )
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _write_json(self, path: Path, value: Mapping[str, Any]) -> None:
        with tempfile.NamedTemporaryFile(
            dir=self.cache_dir,
            prefix=f".{path.name}.",
            delete=False,
        ) as temp:
            temp.write(
                json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
            )
            temporary = Path(temp.name)
        temporary.replace(path)

    def _index(self, stage_index_url: str, *, revalidate: bool = False) -> bytes:
        key = hashlib.sha256(stage_index_url.encode()).hexdigest()
        path = self.cache_dir / f"stage-index-{key}.json"
        if path.exists() and not revalidate:
            return path.read_bytes()
        try:
            response = self._client.get(stage_index_url)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise StageMetadataError("Stage 索引下载失败") from exc
        data = response.content
        # 先验证对象结构，避免把主页 HTML 写进永久缓存。
        _decode_json_object(data, "Stage 索引")
        with tempfile.NamedTemporaryFile(
            dir=self.cache_dir,
            prefix=".stage-index.",
            delete=False,
        ) as temp:
            temp.write(data)
            temporary = Path(temp.name)
        temporary.replace(path)
        return data

    def _metadata_cache_path(self, core_url: str) -> Path:
        key = hashlib.sha256(core_url.encode()).hexdigest()
        return self.cache_dir / f"stage-field-{key}.json"

    def _cached(
        self,
        path: Path,
        *,
        stage_id: int,
        core_url: str,
        core_bytes: int,
    ) -> StageFieldMetadata | None:
        if not path.exists():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return None
            value = StageFieldMetadata.from_json(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, StageMetadataError):
            return None
        if (
            value.stage_id != stage_id
            or value.core_url != core_url
            or value.core_bytes != core_bytes
        ):
            return None
        return value

    def _fetch_prefix(
        self,
        core_url: str,
        *,
        stage_id: int,
        core_bytes: int,
    ) -> StageFieldMetadata:
        for size in _PREFIX_SIZES:
            try:
                response = self._client.get(
                    core_url,
                    headers={"Range": f"bytes=0-{size - 1}"},
                )
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise StageMetadataError("Stage core 元数据下载失败") from exc
            try:
                data = response.content
            except httpx.DecodingError:
                # 某些代理会破坏截断的 br 流；扩大 Range，最终可退化为完整响应。
                continue
            try:
                return parse_stage_field_metadata(
                    data,
                    stage_id=stage_id,
                    core_url=core_url,
                    core_bytes=core_bytes,
                    compressed_prefix_bytes=size,
                )
            except _NeedMoreStageMetadata:
                continue
        raise StageMetadataError("Stage meta 超出允许的元数据前缀上限")

    def field_metadata(
        self,
        stage_index_url: str,
        stage_id: int,
        *,
        revalidate: bool = False,
    ) -> StageFieldMetadata:
        """取得关闭可见 Stage 后仍需使用的 line color 与 mask 语义。"""
        if stage_id < 0:
            raise StageMetadataError("stage id 不能为负")
        index = self._index(stage_index_url, revalidate=revalidate)
        core_url, core_bytes = stage_record(index, stage_id)
        path = self._metadata_cache_path(core_url)
        cached = self._cached(
            path,
            stage_id=stage_id,
            core_url=core_url,
            core_bytes=core_bytes,
        )
        if cached is not None and not revalidate:
            return cached
        value = self._fetch_prefix(
            core_url,
            stage_id=stage_id,
            core_bytes=core_bytes,
        )
        self._write_json(path, value.to_json())
        return value


__all__ = [
    "STAGE_ENGINE",
    "StageFieldMetadata",
    "StageMetadataError",
    "StageMetadataStore",
    "parse_stage_field_metadata",
    "parse_stage_meta_prefix",
    "stage_record",
]
