"""把 Notes canonical packet 转换成现代 GL 可直接消费的纯绘制绑定。

本模块不做 GL 调用，只固化 draw 的 program/pass/key/depth、纹理 slot、sampler
key、uniform 与 UV 闭包。未知 pass、缺失纹理名、未同步动画 frame 和不可表达的
sampler/UV 都显式失败。
"""

from __future__ import annotations

import math
from typing import TypeAlias
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Iterable

import numpy as np

from .note_runtime import NoteInstance
from .uv_animation import UvTrack, UvAnimationError, sample_uv_track
from .note_material import NoteSampler, NoteMaterial

ScenePass: TypeAlias = int
SamplerKey: TypeAlias = tuple[int, int, int, int, int, int, int]
UvTransform: TypeAlias = tuple[float, float, float, float]
MaterialResolver: TypeAlias = Callable[[str, str], NoteMaterial]


class NoteGlBindingError(ValueError):
    """Material/packet 无法转换为现代 GL 绘制绑定。"""


@dataclass(frozen=True, slots=True)
class NoteGlBinding:
    """一条 packet 的完整 draw 准备结果。"""

    record: int
    model: str
    mesh: str
    program: str
    note_pass: int
    scene_pass: int
    key: int
    depth: float
    texture_names: tuple[str, ...]
    units: tuple[int, ...]
    sampler_keys: tuple[SamplerKey, ...]
    uniforms: Mapping[str, Mapping[str, object]]
    commands: tuple[tuple[int, int], ...]
    uv_tracks: tuple[UvTrack, ...]
    frame: float | None
    instance_uv_bytes: bool

    def uv_transform(self, frame: float | None = None) -> UvTransform | None:
        """返回 ``uUvOffsetScale``；无 UV material 返回 ``None``。"""
        selected = self.frame if frame is None else frame
        if not self.uv_tracks:
            return None
        if selected is None:
            raise NoteGlBindingError(
                f"{self.model} {self.mesh} 的 UV material 缺动画 frame"
            )
        transform: UvTransform | None = None
        for track in self.uv_tracks:
            try:
                transform = sample_uv_track(track, selected)
            except UvAnimationError as exc:
                raise NoteGlBindingError(
                    f"{self.model} {self.mesh} UV 采样失败：{exc}"
                ) from exc
        if transform is None:
            raise NoteGlBindingError(f"{self.model} {self.mesh} 没有可采样 UV track")
        return quantize_instance_uv(transform) if self.instance_uv_bytes else transform


def scene_pass_index(note_pass: int, key: int) -> ScenePass:
    """复刻 ``rendering/notes.ts`` 的 raw pass 到 scene pass 映射。"""
    if type(note_pass) is not int or type(key) is not int or not 0 <= key <= 0xFFFF:
        raise NoteGlBindingError("note pass/key 不合法")
    if note_pass == 0:
        return 8
    if note_pass == 1:
        return 12
    if note_pass == 2:
        return 16
    if note_pass == 3:
        return 4 if key < 0x8000 else 24
    raise NoteGlBindingError(f"不支持的 note pass {note_pass}")


def sampler_key(sampler: NoteSampler) -> SamplerKey:
    """可哈希的 sampler cache key；字段顺序与 pack 记录一致。"""
    if (
        sampler.address_u not in {1, 2, 3}
        or sampler.address_v not in {1, 2, 3}
        or sampler.min_filter not in {1, 2}
        or sampler.mag_filter not in {1, 2}
        or sampler.mip_filter not in {0, 1, 2}
        or sampler.max_mip_level != 0
        or sampler.max_anisotropy != 1
    ):
        raise NoteGlBindingError("sampler 记录超出 Notes GL 支持集")
    return (
        sampler.address_u,
        sampler.address_v,
        sampler.min_filter,
        sampler.mag_filter,
        sampler.mip_filter,
        sampler.max_mip_level,
        sampler.max_anisotropy,
    )


def _byte_word(value: float, index: int) -> float:
    scaled = float(np.float32(value * 254.0))
    biased = float(np.float32(scaled + 65535.0)) if index < 2 else scaled
    truncated = (
        math.trunc(biased)
        if math.isfinite(biased) and -2147483648 <= biased < 2147483648
        else -2147483648
    )
    remainder = int(math.fmod(truncated, 255))
    clamped = max(0, min(255, remainder))
    return float(np.float32(clamped / 255.0))


def quantize_instance_uv(values: UvTransform) -> UvTransform:
    """复刻 ``instanceUv.ts::instanceUvBytes`` 的逐分量量化。"""
    if len(values) != 4:
        raise NoteGlBindingError("instance UV transform 必须包含 4 项")
    return tuple(_byte_word(float(value), index) for index, value in enumerate(values))  # type: ignore[return-value]


def build_note_gl_binding(
    packet: NoteInstance,
    material: NoteMaterial,
    *,
    frame: float | None = None,
) -> NoteGlBinding:
    """按一个 canonical packet 生成 GL 绑定。"""
    if packet.model != material.model or packet.mesh != material.mesh:
        raise NoteGlBindingError("packet 与 material 的 model/mesh 不一致")
    if packet.pass_index != material.pass_index:
        raise NoteGlBindingError("packet 与 material 的 pass 不一致")
    if type(packet.key) is not int or not 0 <= packet.key <= 0xFFFF:
        raise NoteGlBindingError("packet key 不合法")
    if not math.isfinite(packet.depth):
        raise NoteGlBindingError("packet depth 必须是有限数")
    depth = float(np.float32(packet.depth))
    if depth != packet.depth:
        raise NoteGlBindingError("packet depth 必须是 binary32")
    if len(material.texture_names) != len(material.units):
        raise NoteGlBindingError("textureNames 与 units 数量不一致")
    texture_names = tuple(material.texture_names)
    if any(name is None for name in texture_names):
        raise NoteGlBindingError("现代 GL 路径要求每个 texture unit 都有 textureName")
    if len(material.samplers) != len(material.units):
        raise NoteGlBindingError("sampler 与 texture unit 数量不一致")
    selected_frame = packet.frame if frame is None else frame
    if material.uv is None:
        selected_frame = None
        tracks: tuple[UvTrack, ...] = ()
        uv_bytes = False
    else:
        if selected_frame is None:
            raise NoteGlBindingError(
                f"{packet.model} {packet.mesh} 的动画 material 缺 frame"
            )
        tracks = material.uv.tracks
        uv_bytes = material.uv.instance_uv_bytes
    return NoteGlBinding(
        record=packet.record,
        model=packet.model,
        mesh=packet.mesh,
        program=material.program,
        note_pass=material.pass_index,
        scene_pass=scene_pass_index(material.pass_index, packet.key),
        key=packet.key,
        depth=depth,
        texture_names=tuple(name for name in texture_names if name is not None),
        units=material.units,
        sampler_keys=tuple(sampler_key(sampler) for sampler in material.samplers),
        uniforms=material.uniforms,
        commands=material.commands,
        uv_tracks=tracks,
        frame=selected_frame,
        instance_uv_bytes=uv_bytes,
    )


def build_note_gl_bindings(
    packets: Iterable[NoteInstance],
    resolve_material: MaterialResolver,
) -> tuple[NoteGlBinding, ...]:
    """批量生成绑定，保持 packet 到达顺序。"""
    return tuple(
        build_note_gl_binding(
            packet,
            resolve_material(packet.model, packet.mesh),
        )
        for packet in packets
    )


__all__ = [
    "MaterialResolver",
    "NoteGlBinding",
    "NoteGlBindingError",
    "SamplerKey",
    "ScenePass",
    "UvTransform",
    "build_note_gl_binding",
    "build_note_gl_bindings",
    "quantize_instance_uv",
    "sampler_key",
    "scene_pass_index",
]
