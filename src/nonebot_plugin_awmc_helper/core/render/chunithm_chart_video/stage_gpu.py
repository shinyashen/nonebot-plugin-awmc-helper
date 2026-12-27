"""Stage 绘制的共享 GPU 状态、sampler 与 snapshot 执行层。

对应落雪 ``stage/render/stageRenderer.ts`` 中与具体 shader 资源无关的公共合同：

* ``createDeviceState`` / ``mirrorDeviceState`` 提交固定功能状态；
* ``createStageSamplerState`` 按 backing image 先同步、再查缓存并保留 ``lodBias``；
* 首个 refraction 绘制消费主 renderer 提供的共享 ``ColorSnapshot``；
* mirror pass 使用镜像 cull 状态，且不绑定反射纹理。

Stage 节点/模型求值仍在 ``stage_*`` 模块中完成；本模块只接收已经准备的
``StageGpuDraw``，从而不修改并行中的 Stage runtime。
"""

from __future__ import annotations

import math
from typing import Any, Protocol
from dataclasses import field, replace, dataclass
from collections.abc import Mapping

import numpy as np

from .draw_queue import (
    PASS_SORT_MODES,
    DEPTH_SNAPSHOT_FIRST_PASS,
    order_pass,
)
from .gpu_moderngl import ModernglGpuRuntime
from .gpu_samplers import (
    SamplerCache,
    StageSamplerState,
    create_stage_sampler_state,
)
from .gpu_snapshot import SnapshotBinding
from .gpu_uniforms import (
    UniformScratch,
    AppliedUniforms,
    resolve_uniforms,
    apply_program_uniforms,
    create_uniform_scratch,
)
from .gpu_device_state import (
    DEVICE_UNIFORMS,
    DeviceState,
    DeviceStateSet,
    mirror_device_state,
    assert_device_uniforms,
)
from .gpu_color_snapshot import ColorSnapshot, create_color_snapshot
from .gpu_depth_snapshot import DepthSnapshot, create_depth_snapshot


class StageDrawExecutor(Protocol):
    def __call__(self, context: "StageDrawContext") -> None: ...


@dataclass(frozen=True, slots=True)
class StageSamplerSlot:
    """一条 Stage material 的 sampler 绑定。"""

    unit: int
    image: str
    state: Mapping[str, Any] | Any
    texture: Any | None = None


@dataclass(frozen=True, slots=True)
class StageReflectionBinding:
    """非 mirror pass 可采样的反射纹理与 sampler unit。"""

    texture: Any
    unit: int = 7


@dataclass(frozen=True, slots=True)
class StageDrawContext:
    """传给 shader/material 执行器的每 draw 环境。"""

    depth: SnapshotBinding | None
    color: SnapshotBinding | None
    lod_bias: Mapping[int, float]
    mirror: bool
    clip_plane: tuple[float, float, float, float] | None


@dataclass(frozen=True, slots=True)
class StageGpuDraw:
    """已经完成 Stage CPU 求值、等待共享 GPU 状态提交的一条绘制。"""

    label: str
    pass_index: int
    key: int
    depth: float
    program: Any
    state: DeviceStateSet
    executor: StageDrawExecutor
    uniforms: Mapping[str, Any] = field(default_factory=dict)
    textures: Mapping[int, Any] = field(default_factory=dict)
    sampler_slots: tuple[StageSamplerSlot, ...] = ()
    clear_sampler_units: tuple[int, ...] = ()
    lod_bias_uniforms: tuple[tuple[str, int], ...] = ()
    lod_bias_pair_uniform: tuple[str, int, int] | None = None
    lod_bias_array_uniform: tuple[str, tuple[int, ...]] | None = None
    reflection: StageReflectionBinding | None = None
    scene_depth_unit: int | None = None
    scene_color_unit: int | None = None
    requires_depth_snapshot: bool = False
    requires_color_snapshot: bool = False
    mirror: bool = False
    mirror_clip_plane: tuple[float, float, float, float] | None = None


@dataclass(frozen=True, slots=True)
class StageMirrorPass:
    """Stage reflection 使用的镜像 pass。"""

    clip_plane: tuple[float, float, float, float]
    draws: tuple[StageGpuDraw, ...] = ()
    width: int = 0
    height: int = 0
    hdr: bool = False


@dataclass(frozen=True, slots=True)
class StageGpuFrame:
    """一帧 Stage 主 pass 与可选 mirror/reflection pass。"""

    draws: tuple[StageGpuDraw, ...]
    mirror: StageMirrorPass | None = None


class StageReflectionTarget:
    """复用主 GL context 的 Stage reflection 离屏 colour/depth target。"""

    def __init__(self, gpu_gl: ModernglGpuRuntime) -> None:
        self._context = gpu_gl.context
        self._main_framebuffer = gpu_gl.framebuffer
        self._texture: Any | None = None
        self._framebuffer: Any | None = None
        self._depth: Any | None = None
        self._width = 0
        self._height = 0
        self._hdr = False

    def _release_target(self) -> None:
        for value in (self._framebuffer, self._depth, self._texture):
            release = getattr(value, "release", None)
            if callable(release):
                release()
        self._texture = None
        self._framebuffer = None
        self._depth = None
        self._width = self._height = 0

    def begin(self, width: int, height: int, hdr: bool = False) -> Any:
        if width < 1 or height < 1:
            raise ValueError("Stage reflection target size must be positive")
        if (
            self._texture is None
            or width != self._width
            or height != self._height
            or hdr != self._hdr
        ):
            self._release_target()
            texture = self._context.texture(
                (width, height),
                4,
                dtype="f2" if hdr else "f1",
            )
            depth = self._context.depth_renderbuffer((width, height))
            framebuffer = self._context.framebuffer(
                color_attachments=[texture],
                depth_attachment=depth,
            )
            self._texture = texture
            self._depth = depth
            self._framebuffer = framebuffer
            self._width = width
            self._height = height
            self._hdr = hdr
        texture = self._texture
        framebuffer = self._framebuffer
        if texture is None or framebuffer is None:
            raise RuntimeError("Stage reflection target is not allocated")
        framebuffer.use()
        framebuffer.clear(0.0, 0.0, 0.0, 1.0, depth=1.0)
        return texture

    def finish(self) -> None:
        self._main_framebuffer.use()

    def dispose(self) -> None:
        self._release_target()


class StageFrameProvider(Protocol):
    """主 renderer 注入的 Stage 帧提供者扩展点。

    提供者可实现 ``bind_context`` 取得主 GL context 与共享 GPU 对象，并按时间返回
    :class:`StageGpuFrame`；``ChunithmGlRenderer`` 在关闭时会调用可选的
    ``dispose``/``close``。
    """

    def bind_context(
        self,
        *,
        context: Any,
        framebuffer: Any,
        gpu_gl: ModernglGpuRuntime,
        device_state: DeviceState,
        sampler_cache: SamplerCache,
        width: int,
        height: int,
    ) -> None: ...

    def __call__(self, seconds: float) -> StageGpuFrame | None: ...

    def dispose(self) -> None: ...


class StageGpuRenderer:
    """Stage 与主 renderer 共享 DeviceState/SamplerCache 的执行器。"""

    def __init__(
        self,
        gpu_gl: ModernglGpuRuntime,
        device_state: DeviceState,
        sampler_cache: SamplerCache,
    ) -> None:
        self._gpu_gl = gpu_gl
        self._device_state = device_state
        self._sampler_cache = sampler_cache
        self._sampler_state: StageSamplerState = create_stage_sampler_state(
            gpu_gl.sampler
        )
        self._reflection_target = StageReflectionTarget(gpu_gl)
        self._mirror_depth_snapshot: DepthSnapshot | None = None
        self._mirror_color_snapshot: ColorSnapshot | None = None
        self._applied_uniforms: AppliedUniforms = {}
        self._uniform_scratch: UniformScratch = create_uniform_scratch()

    def prepare(self, frame: StageGpuFrame) -> tuple[StageGpuDraw, ...]:
        """校验并展开主 pass 与 mirror pass。"""
        result: list[StageGpuDraw] = []
        for draw in frame.draws:
            self._validate(draw)
            result.append(replace(draw, mirror=False, mirror_clip_plane=None))
        if frame.mirror is not None:
            plane = frame.mirror.clip_plane
            if len(plane) != 4 or not all(
                math.isfinite(float(value)) for value in plane
            ):
                raise ValueError("Stage mirror clip plane 必须是 4 个有限数")
            mirrored = frame.mirror.draws or frame.draws
            for draw in mirrored:
                self._validate(draw)
                result.append(
                    replace(
                        draw,
                        mirror=True,
                        mirror_clip_plane=(
                            float(plane[0]),
                            float(plane[1]),
                            float(plane[2]),
                            float(plane[3]),
                        ),
                    )
                )
        return tuple(result)

    def prepare_frame(
        self,
        frame: StageGpuFrame,
        *,
        width: int,
        height: int,
        depth: SnapshotBinding | None = None,
        color: SnapshotBinding | None = None,
    ) -> tuple[StageGpuDraw, ...]:
        """先执行 reflection mirror 离屏预 pass，再返回主 pass draws。

        与 ``prepare`` 的兼容展开不同，主渲染路径使用本方法保证反射 texture
        在同帧任何主 draw 之前已经完成，并让主 pass 的 reflection binding 指向
        该离屏 target。
        """
        main = tuple(
            replace(
                draw,
                mirror=False,
                mirror_clip_plane=None,
            )
            for draw in frame.draws
        )
        for draw in main:
            self._validate(draw)
        mirror = frame.mirror
        if mirror is None:
            return main
        plane = mirror.clip_plane
        if len(plane) != 4 or not all(math.isfinite(float(value)) for value in plane):
            raise ValueError("Stage mirror clip plane 必须是 4 个有限数")
        target_width = mirror.width or width
        target_height = mirror.height or height
        texture = self._reflection_target.begin(
            target_width,
            target_height,
            mirror.hdr,
        )
        try:
            mirrored_draws = tuple(
                replace(
                    draw,
                    mirror=True,
                    mirror_clip_plane=tuple(float(value) for value in plane),
                )
                for draw in (mirror.draws or main)
            )
            for draw in mirrored_draws:
                self._validate(draw)
                if (
                    draw.requires_depth_snapshot
                    and draw.pass_index < DEPTH_SNAPSHOT_FIRST_PASS
                ):
                    raise ValueError("深度快照只服务 pass 16 及之后")
            depth_needed = any(draw.requires_depth_snapshot for draw in mirrored_draws)
            by_pass: dict[int, list[StageGpuDraw]] = {}
            for draw in mirrored_draws:
                by_pass.setdefault(draw.pass_index, []).append(draw)
            # mirror 目标拥有独立 framebuffer；主场景传入的 binding 不能跨目标复用。
            mirror_depth: SnapshotBinding | None = None
            mirror_color: SnapshotBinding | None = None
            for pass_index in sorted(by_pass):
                if (
                    depth_needed
                    and mirror_depth is None
                    and pass_index >= DEPTH_SNAPSHOT_FIRST_PASS
                ):
                    mirror_depth = self._capture_mirror_depth(
                        target_width,
                        target_height,
                    )
                for draw in order_pass(
                    by_pass[pass_index],
                    PASS_SORT_MODES[pass_index],
                ):
                    if draw.requires_color_snapshot and mirror_color is None:
                        mirror_color = self._capture_mirror_color()
                    self.draw(
                        draw,
                        depth=mirror_depth,
                        color=mirror_color,
                    )
        finally:
            self._reflection_target.finish()
        resource = StageReflectionBinding(texture)
        return tuple(
            replace(draw, reflection=resource) if draw.reflection is not None else draw
            for draw in main
        )

    def _capture_mirror_depth(
        self,
        width: int,
        height: int,
    ) -> SnapshotBinding:
        gpu_gl = getattr(self, "_gpu_gl", None)
        context = getattr(gpu_gl, "context", None)
        if context is None:
            raise RuntimeError("Stage mirror depth snapshot 缺少 GPU context")
        snapshot = getattr(self, "_mirror_depth_snapshot", None)
        if snapshot is None:
            snapshot = create_depth_snapshot(context)
            self._mirror_depth_snapshot = snapshot
        source = getattr(context, "fbo", None)
        if source is None and hasattr(context, "get_parameter"):
            source = context.get_parameter(context.DRAW_FRAMEBUFFER_BINDING)
        snapshot.capture(source, width, height)
        return snapshot.binding

    def _capture_mirror_color(self) -> SnapshotBinding:
        gpu_gl = getattr(self, "_gpu_gl", None)
        context = getattr(gpu_gl, "context", None)
        if context is None:
            raise RuntimeError("Stage mirror color snapshot 缺少 GPU context")
        snapshot = getattr(self, "_mirror_color_snapshot", None)
        if snapshot is None:
            snapshot = create_color_snapshot(context)
            self._mirror_color_snapshot = snapshot
        snapshot.capture()
        return snapshot.binding

    @staticmethod
    def _validate(draw: StageGpuDraw) -> None:
        if draw.pass_index not in PASS_SORT_MODES:
            raise ValueError(f"Stage pass_index 不受支持：{draw.pass_index}")
        if type(draw.key) is not int or not 0 <= draw.key <= 0xFFFF:
            raise ValueError("Stage key 必须是 0..0xffff 的整数")
        if not math.isfinite(draw.depth) or float(np.float32(draw.depth)) != draw.depth:
            raise ValueError("Stage depth 必须是有限 binary32")
        if not callable(draw.executor):
            raise TypeError("Stage draw 缺少 executor")
        if not isinstance(draw.state, DeviceStateSet):
            raise TypeError("Stage draw.state 必须是 DeviceStateSet")

    def _sampler_lods(
        self,
        draw: StageGpuDraw,
    ) -> tuple[dict[int, Any], dict[int, float]]:
        # 与 stageRenderer.ts 相同：先按 material slot 顺序同步共享 backing image，
        # 再查询当前参数，避免同一 draw 后槽依赖前槽尚未传播的继承状态。
        for slot in draw.sampler_slots:
            self._sampler_state.synchronize(
                self._gpu_gl.sampler,
                slot.image,
                slot.state,
                f"{draw.label} texture {slot.image}",
            )
        samplers: dict[int, Any] = {}
        lods: dict[int, float] = {}
        for slot in draw.sampler_slots:
            current = self._sampler_state.current(
                self._gpu_gl.sampler,
                slot.image,
                f"{draw.label} texture {slot.image}",
            )
            samplers[slot.unit] = self._sampler_cache.sampler_for(
                current.parameters,
                f"{draw.label} texture {slot.image}",
            )
            lods[slot.unit] = float(current.lod_bias)
        return samplers, lods

    def draw(
        self,
        draw: StageGpuDraw,
        *,
        depth: SnapshotBinding | None = None,
        color: SnapshotBinding | None = None,
    ) -> int:
        """提交一条 Stage draw；mirror pass 实际使用 ``mirrorDeviceState``。"""
        self._validate(draw)
        target = self._gpu_gl.uniform
        extra = (
            "clipEnabled",
            "clipPlane",
            "reflectionEnabled",
            *DEVICE_UNIFORMS,
            *(name for name, _unit in draw.lod_bias_uniforms),
            *(
                (draw.lod_bias_pair_uniform[0],)
                if draw.lod_bias_pair_uniform is not None
                else ()
            ),
            *(
                (draw.lod_bias_array_uniform[0],)
                if draw.lod_bias_array_uniform is not None
                else ()
            ),
        )
        locations = resolve_uniforms(
            target,
            draw.program,
            draw.uniforms,
            extra,
        )
        samplers, lods = self._sampler_lods(draw)
        selected_state = mirror_device_state(draw.state) if draw.mirror else draw.state
        assert_device_uniforms(selected_state, locations, draw.label)
        self._device_state.apply(selected_state, draw.program, locations)
        apply_program_uniforms(
            target,
            self._applied_uniforms,
            draw.program,
            locations,
            draw.uniforms,
            self._uniform_scratch,
        )

        clip_location = locations.get("clipEnabled")
        target.uniform1i(
            clip_location,
            int(draw.mirror and draw.mirror_clip_plane is not None),
        )
        if draw.mirror_clip_plane is not None:
            target.uniform4fv(
                locations.get("clipPlane"),
                draw.mirror_clip_plane,
            )
        reflection_allowed = draw.reflection is not None and not draw.mirror
        target.uniform1i(
            locations.get("reflectionEnabled"),
            int(reflection_allowed),
        )
        for name, unit in draw.lod_bias_uniforms:
            target.uniform1f(
                locations.get(name),
                lods.get(unit, 0.0),
            )
        if draw.lod_bias_pair_uniform is not None:
            name, first, second = draw.lod_bias_pair_uniform
            target.uniform2fv(
                locations.get(name),
                (
                    lods.get(first, 0.0),
                    lods.get(second, 0.0),
                ),
            )
        if draw.lod_bias_array_uniform is not None:
            name, units = draw.lod_bias_array_uniform
            target.uniform1fv(
                locations.get(name),
                tuple(lods.get(unit, 0.0) for unit in units),
            )

        touched: set[int] = set()
        for unit, texture in draw.textures.items():
            target.active_texture(target.TEXTURE0 + unit)
            target.bind_texture(target.TEXTURE_2D, texture)
            touched.add(unit)
        for slot in draw.sampler_slots:
            if slot.texture is not None:
                target.active_texture(target.TEXTURE0 + slot.unit)
                target.bind_texture(target.TEXTURE_2D, slot.texture)
                touched.add(slot.unit)
            target.bind_sampler(slot.unit, samplers[slot.unit])
            touched.add(slot.unit)
        for unit in draw.clear_sampler_units:
            target.bind_sampler(unit, None)
            touched.add(unit)
        if reflection_allowed:
            assert draw.reflection is not None
            target.active_texture(target.TEXTURE0 + draw.reflection.unit)
            target.bind_texture(target.TEXTURE_2D, draw.reflection.texture)
            target.bind_sampler(draw.reflection.unit, None)
            touched.add(draw.reflection.unit)
        if draw.requires_depth_snapshot:
            if depth is None:
                raise RuntimeError(f"{draw.label} 缺少共享深度快照")
            if draw.scene_depth_unit is not None:
                target.active_texture(target.TEXTURE0 + draw.scene_depth_unit)
                target.bind_texture(target.TEXTURE_2D, depth.texture)
                target.bind_sampler(draw.scene_depth_unit, depth.sampler)
                touched.add(draw.scene_depth_unit)
        if draw.requires_color_snapshot:
            if color is None:
                raise RuntimeError(f"{draw.label} 缺少共享颜色快照")
            if draw.scene_color_unit is not None:
                target.active_texture(target.TEXTURE0 + draw.scene_color_unit)
                target.bind_texture(target.TEXTURE_2D, color.texture)
                target.bind_sampler(draw.scene_color_unit, color.sampler)
                touched.add(draw.scene_color_unit)

        draw.executor(
            StageDrawContext(
                depth=depth,
                color=color,
                lod_bias=lods,
                mirror=draw.mirror,
                clip_plane=draw.mirror_clip_plane,
            )
        )

        for unit in sorted(touched):
            target.bind_sampler(unit, None)
        for unit in range(13):
            target.bind_sampler(unit, None)
        return 1

    def close(self) -> None:
        """释放缓存状态；共享 DeviceState/SamplerCache 由主 renderer 持有。"""
        self._sampler_state.clear()
        self._applied_uniforms.clear()
        self._reflection_target.dispose()
        mirror_depth = getattr(self, "_mirror_depth_snapshot", None)
        if mirror_depth is not None:
            mirror_depth.dispose()
            self._mirror_depth_snapshot = None
        mirror_color = getattr(self, "_mirror_color_snapshot", None)
        if mirror_color is not None:
            mirror_color.dispose()
            self._mirror_color_snapshot = None
        self._device_state.invalidate()


__all__ = [
    "StageDrawContext",
    "StageDrawExecutor",
    "StageFrameProvider",
    "StageGpuDraw",
    "StageGpuFrame",
    "StageGpuRenderer",
    "StageMirrorPass",
    "StageReflectionBinding",
    "StageReflectionTarget",
    "StageSamplerSlot",
]
