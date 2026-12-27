"""Stage 页面回放到主 renderer ``StageFrameProvider`` 的生产适配层。

本模块只负责落雪 ``rendering/stage.ts`` 中一帧的调度与资源汇聚：

* 创建 field/base 双场景并交给 ``createStageRewind`` 回放；
* 应用页面亮度 held state、插值结果和相机节点发布；
* 解析 ``cameraScopes``、instance cameras、Rim、阴影与反射的相机/尺寸；
* 把 primitive、3D mesh、model、particle、star particle、ribbon 节点和
  已上传纹理交给帧编译器；
* 把页面后处理 filters、tick 与 reset 合同交给帧编译器。

具体 shader/program、skin palette、离屏 target 与最终 ``StageGpuFrame``
由 :class:`StageFrameCompiler` 生成。这样该模块不重复实现
``stage_gpu.py`` 的共享 GPU 状态，也不修改主 renderer 的既有合同。
"""

from __future__ import annotations

import math
from typing import Any, Protocol, cast
from dataclasses import field, dataclass
from collections.abc import Mapping, Callable, Sequence

import numpy as np

from .stage_gpu import StageGpuFrame, StageFrameProvider
from .stage_pack import StagePack
from .stage_runtime import (
    StageScene,
    StageRandom,
    StageLightGroups,
    StageSceneOptions,
    StageTraversalClock,
    live_nodes,
    create_stage_scene,
    stage_node_drawable,
)
from .stage_registry import STAGE_NODES, STAGE_MOTIONS
from .stage_snapshot import StageRewind, create_stage_rewind
from .stage_nodes_mesh import (
    SOLID_TYPE,
    PRIMITIVE_3D_TYPE,
    MULTI_PRIMITIVE_TYPE,
)
from .stage_nodes_post import stage_post_filters
from .stage_nodes_star import STAR_PARTICLE_TYPE, SCREEN_PARTICLE_TYPE
from .stage_nodes_basic import (
    FILL_TYPE,
    PRIMITIVE_TYPE,
    StageWind,
    stage_wind,
)
from .stage_nodes_light import (
    stage_lighting,
    stage_reflection_keys,
    stage_reflection_scenes,
)
from .stage_nodes_model import MODEL_TYPE, INSTANCED_TYPE
from .stage_nodes_ribbon import RIBBON_TYPE, RIBBON_102_TYPE
from .stage_nodes_shadow import stage_shadow_keys, stage_shadow_caster_scene
from .stage_presentation import (
    STAGE_SCENE_CREATE_ROLES,
    StageFieldHold,
    StageFramePlan,
    StageFieldOption,
    StageDiagnosticsState,
    StageReflectionSizing,
    StagePresentationClock,
    StagePresentationCameraPlan,
    stage_incoming_camera,
    stage_presentation_cameras,
    apply_stage_field_brightness,
    bind_stage_presentation_cameras,
)
from .stage_nodes_particle import PARTICLE_TYPE

_MODEL_TYPES = frozenset((MODEL_TYPE, INSTANCED_TYPE))
_PRIMITIVE_TYPES = frozenset((PRIMITIVE_TYPE, FILL_TYPE))
_SOLID_TYPES = frozenset((PRIMITIVE_3D_TYPE, SOLID_TYPE, MULTI_PRIMITIVE_TYPE))
_PARTICLE_TYPES = frozenset((PARTICLE_TYPE,))
_STAR_PARTICLE_TYPES = frozenset((STAR_PARTICLE_TYPE, SCREEN_PARTICLE_TYPE))
_RIBBON_TYPES = frozenset((RIBBON_TYPE, RIBBON_102_TYPE))


class StageFrameCompiler(Protocol):
    """把一帧 Stage CPU 状态编译成主 renderer 的 ``StageGpuFrame``。

    生产实现负责 shader、顶点缓冲、skin/instance buffer、shadow/rim/reflection
    离屏 target 与 post 资源的真实 GL 生命周期。``bind_context`` 和 ``dispose``
    与主 renderer 的 ``StageFrameProvider`` 生命周期同步。
    """

    def bind_context(
        self,
        *,
        context: Any,
        framebuffer: Any,
        gpu_gl: Any,
        device_state: Any,
        sampler_cache: Any,
        width: int,
        height: int,
    ) -> None: ...

    def compile_frame(
        self,
        request: "StageFrameRequest",
    ) -> "StageFrameResult | StageGpuFrame": ...

    def dispose(self) -> None: ...


@dataclass(frozen=True, slots=True)
class StageFrameResult:
    """帧编译器返回值；``skipped`` 用于页面 Stage 诊断消息。"""

    frame: StageGpuFrame
    skipped: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class StageEvaluatedScene:
    """一个已回放 scene 及其按渲染类别分组的可绘制节点。"""

    role: str
    scene: Any
    nodes: tuple[Any, ...]
    primitives2d: tuple[Any, ...]
    solids: tuple[Any, ...]
    models: tuple[Any, ...]
    particles: tuple[Any, ...]
    star_particles: tuple[Any, ...]
    ribbons: tuple[Any, ...]


@dataclass(frozen=True, slots=True)
class StageSurfaceResources:
    """帧编译器使用的 Stage pack 与已上传纹理集合。"""

    pack: StagePack
    textures: Mapping[str, Any]
    cube_textures: frozenset[Any]


@dataclass(frozen=True, slots=True)
class StageShadowRequest:
    """一条阴影 pass；``source_camera`` 已按页面规则选择。"""

    shadow: Mapping[str, Any]
    caster_scene: Any
    caster_role: str
    source_camera: dict[str, Any]
    instance_cameras: Mapping[str, dict[str, Any]]
    history_reset: bool


@dataclass(frozen=True, slots=True)
class StageReflectionRequest:
    """一条反射 pass 及其当前 viewport 下的 target 尺寸。"""

    reflection: Mapping[str, Any]
    source_scene: Any
    caster_scene: Any
    source_camera: dict[str, Any]
    camera: dict[str, Any]
    scopes: Mapping[Any, dict[str, Any]]
    reflected_scopes: Mapping[Any, dict[str, Any]]
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class StageRimRequest:
    """一条 Rim depth mask pass 的源场景、相机与尺寸合同。"""

    key: str
    scene: Any
    source: str
    source_camera: dict[str, Any]
    scope_cameras: Mapping[Any, dict[str, Any]]
    min_diff: float
    rim_mask: int
    mask_width: int
    mask_height: int


@dataclass(frozen=True, slots=True)
class StagePostRequest:
    """页面后处理单帧输入。"""

    filters: tuple[Mapping[str, Any], ...]
    tick: int
    reset: bool
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class StageWindRequest:
    """共享 wind 状态与本帧 Stage 图形时钟。"""

    state: StageWind
    graphics_clock: float


@dataclass(frozen=True, slots=True)
class StageFrameRequest:
    """Stage provider 交给帧编译器的完整一帧合同。"""

    plan: StageFramePlan
    field: StageEvaluatedScene
    base: StageEvaluatedScene
    cameras: StagePresentationCameraPlan
    resources: StageSurfaceResources
    lighting: Mapping[str, Any]
    wind: StageWindRequest
    shadows: tuple[StageShadowRequest, ...]
    reflections: tuple[StageReflectionRequest, ...]
    rims: tuple[StageRimRequest, ...]
    post: StagePostRequest
    shadow_keys: tuple[str, ...] = ()
    reflection_keys: tuple[str, ...] = ()


def _default_environment(width: int, height: int) -> dict[str, Any]:
    return {
        "eye": (0.0, 0.0, 1000.0),
        "target": (0.0, 0.0, 0.0),
        "up": (0.0, 1.0, 0.0),
        "roll_code": 0,
        "fov_code": 10922,
        "near": 1.0,
        "far": 10000.0,
        "aspect": width / max(1, height),
        "offset_x": 0.0,
        "offset_y": 0.0,
    }


def default_stage_incoming_camera(
    seconds: float,
    width: int,
    height: int,
) -> dict[str, Any]:
    """无宿主相机时的合法 Stage 输入，供独立回放和默认合同测试使用。"""
    identity = np.eye(4, dtype=np.float32).reshape(-1)
    return {
        "view": identity.copy(),
        "projection": identity.copy(),
        "view_projection": identity.copy(),
        "position": (0.0, 0.0, 0.0),
        "environment": _default_environment(width, height),
        "_seconds": float(seconds),
    }


def build_stage_presentation_scenes(
    pack: StagePack,
    *,
    environment: Mapping[str, Any],
    viewport: tuple[int, int],
    held_states: Mapping[int, Any],
) -> tuple[StageScene, StageScene]:
    """按落雪页面 ``build`` 的创建顺序返回 ``[field, base]`` 场景。"""
    traversal_clock = StageTraversalClock()

    def make(role: str) -> StageScene:
        spec = STAGE_SCENE_CREATE_ROLES[0 if role == "field" else 1]
        graph = pack.graphs[role]
        options = StageSceneOptions(
            graph=graph,
            random=StageRandom(),
            motions=STAGE_MOTIONS,
            nodes=cast(Any, STAGE_NODES),
            skip_unregistered=True,
            model=lambda ordinal, role=role: pack.model(role, ordinal),
            animation=lambda ordinal, role=role: pack.animation(role, ordinal),
            viewport=viewport,
            draw_index=spec.draw_index,
            target_scene=spec.target_scene,
            held_states=held_states if role == "field" else None,
            light_groups=StageLightGroups(spec.light_groups),
            traversal_clock=traversal_clock,
        )
        return create_stage_scene(options)

    scenes = (make("field"), make("base"))
    bind_stage_presentation_cameras(scenes, environment)
    return scenes


def select_stage_render_nodes(
    scene: Any,
) -> StageEvaluatedScene:
    """按节点类型聚合当前帧可绘制节点，状态求值仍由各 node behavior 保存。"""
    nodes = tuple(live_nodes(scene))
    groups: dict[int, list[Any]] = {kind: [] for kind in range(7)}
    for node in nodes:
        if not stage_node_drawable(node) or node.record is None:
            continue
        node_type = node.record.type
        if node_type in _PRIMITIVE_TYPES:
            groups[0].append(node)
        elif node_type in _SOLID_TYPES:
            groups[1].append(node)
        elif node_type in _MODEL_TYPES:
            groups[2].append(node)
        elif node_type in _PARTICLE_TYPES:
            groups[3].append(node)
        elif node_type in _STAR_PARTICLE_TYPES:
            groups[4].append(node)
        elif node_type in _RIBBON_TYPES:
            groups[5].append(node)
    role = str(getattr(scene.options, "target_scene", ""))
    if role == "MainScene":
        role = "field"
    elif role == "BgScene":
        role = "base"
    return StageEvaluatedScene(
        role=role,
        scene=scene,
        nodes=nodes,
        primitives2d=tuple(groups[0]),
        solids=tuple(groups[1]),
        models=tuple(groups[2]),
        particles=tuple(groups[3]),
        star_particles=tuple(groups[4]),
        ribbons=tuple(groups[5]),
    )


@dataclass(frozen=True, slots=True)
class _StageGpuBoundContext:
    context: Any
    framebuffer: Any
    gpu_gl: Any
    device_state: Any
    sampler_cache: Any
    width: int
    height: int


class StageGpuFrameProvider(StageFrameProvider):
    """把 Stage 页面回放接到主 renderer ``StageFrameProvider`` 接口。

    ``compiler`` 是唯一需要 GL shader 资源的实现。provider 自身完全同步，
    每帧都按上游顺序计算亮度 held state、rewind 插值、相机 scopes、反射尺寸、
    阴影/Rim 请求和 post reset；因此不会退化成只调用共享 evaluator。
    """

    def __init__(
        self,
        *,
        pack: StagePack | None = None,
        textures: Mapping[str, Any] | None = None,
        cube_textures: Sequence[Any] = (),
        compiler: StageFrameCompiler | None = None,
        read_camera: Callable[[float, int, int], Any] = (default_stage_incoming_camera),
        read_effect_position: Callable[[float, int, int], Any] | None = None,
        read_visible: Callable[[], bool] = lambda: True,
        read_field_value: Callable[[], str] = lambda: "0",
        read_field_options: Callable[[], Sequence[StageFieldOption]] = lambda: (),
        build_scenes: Callable[
            [
                Mapping[str, Any],
                tuple[int, int],
                Mapping[int, Any],
            ],
            Sequence[Any],
        ]
        | None = None,
    ) -> None:
        attached = pack is not None or textures is not None or compiler is not None
        if pack is not None and not isinstance(pack, StagePack):
            raise TypeError("Stage frame provider 需要 StagePack")
        if compiler is not None and not callable(
            getattr(compiler, "compile_frame", None)
        ):
            raise TypeError("Stage frame provider 需要 compile_frame 编译器")
        if attached and (pack is None or compiler is None or textures is None):
            raise TypeError(
                "Stage frame provider 挂载时需同时提供 pack/textures/compiler"
            )
        self.pack: StagePack | None = pack
        self.textures: dict[str, Any] = {} if textures is None else dict(textures)
        self.cube_textures = frozenset(cube_textures)
        self.compiler: StageFrameCompiler | None = compiler
        self._read_camera = read_camera
        self._read_effect_position = read_effect_position
        self._read_visible = read_visible
        self._read_field_value = read_field_value
        self._read_field_options = read_field_options
        self._build_scenes = build_scenes
        self._clock = StagePresentationClock()
        self._field = StageFieldHold()
        self._diagnostics = StageDiagnosticsState()
        if self.pack is not None:
            self._diagnostics.reset(self.pack.meta.id)
        self._reflection_sizing: dict[str, StageReflectionSizing] = {}
        self._rewind: StageRewind | None = None
        self._build_environment = _default_environment(1, 1)
        self._build_viewport = (1, 1)
        self._forced_reset = False
        self._disposed = False
        self._bound_context: _StageGpuBoundContext | None = None

    @property
    def rewind(self) -> StageRewind | None:
        return self._rewind

    @property
    def ready(self) -> bool:
        return self.pack is not None and self.compiler is not None

    @property
    def diagnostics(self) -> StageDiagnosticsState:
        return self._diagnostics

    @property
    def visible(self) -> bool:
        return bool(self._read_visible())

    @property
    def field_hold(self) -> StageFieldHold:
        return self._field

    def reset_history(self) -> None:
        """显式 seek、字段切换或重新开始时要求下一帧重置历史。"""
        self._forced_reset = True

    def bind_context(
        self,
        *,
        context: Any,
        framebuffer: Any,
        gpu_gl: Any,
        device_state: Any,
        sampler_cache: Any,
        width: int,
        height: int,
    ) -> None:
        if self._disposed:
            raise RuntimeError("Stage frame provider 已关闭")
        self._build_viewport = (int(width), int(height))
        self._bound_context = _StageGpuBoundContext(
            context=context,
            framebuffer=framebuffer,
            gpu_gl=gpu_gl,
            device_state=device_state,
            sampler_cache=sampler_cache,
            width=int(width),
            height=int(height),
        )
        if self.compiler is not None:
            self._bind_compiler()

    def _bind_compiler(self) -> None:
        binding = self._bound_context
        compiler = self.compiler
        if binding is None or compiler is None:
            return
        bind = getattr(compiler, "bind_context", None)
        if callable(bind):
            bind(
                context=binding.context,
                framebuffer=binding.framebuffer,
                gpu_gl=binding.gpu_gl,
                device_state=binding.device_state,
                sampler_cache=binding.sampler_cache,
                width=binding.width,
                height=binding.height,
            )

    def attach_presentation(
        self,
        *,
        pack: StagePack,
        textures: Mapping[str, Any],
        compiler: StageFrameCompiler,
        cube_textures: Sequence[Any] = (),
    ) -> None:
        """在异步 Stage 资源上传完成后挂载真实帧编译器。"""
        if self._disposed:
            raise RuntimeError("Stage frame provider 已关闭")
        if not isinstance(pack, StagePack):
            raise TypeError("Stage presentation 挂载需要 StagePack")
        if not isinstance(textures, Mapping):
            raise TypeError("Stage presentation 挂载需要已上传纹理映射")
        if not callable(getattr(compiler, "compile_frame", None)):
            raise TypeError("Stage presentation 挂载需要 compile_frame 编译器")
        self._release_attached()
        self.pack = pack
        self.textures = dict(textures)
        self.cube_textures = frozenset(cube_textures)
        self.compiler = compiler
        self._diagnostics.reset(pack.meta.id)
        self._rewind = None
        self._reflection_sizing.clear()
        self._forced_reset = True
        self._bind_compiler()

    def detach_presentation(self) -> None:
        """释放当前 compiler 与 GPU 派生状态；可重复调用。"""
        if self._disposed:
            return
        self._release_attached()
        self._rewind = None
        self._reflection_sizing.clear()
        self._forced_reset = True

    def _release_attached(self) -> None:
        compiler = self.compiler
        self.compiler = None
        self.pack = None
        self.textures = {}
        self.cube_textures = frozenset()
        if compiler is not None:
            dispose = getattr(compiler, "dispose", None)
            if callable(dispose):
                dispose()

    def _scene_builder(self):
        pack = self.pack
        if pack is None:
            raise RuntimeError("Stage frame provider 尚未挂载 StagePack")
        if self._build_scenes is None:
            return lambda environment, viewport, held: build_stage_presentation_scenes(
                pack,
                environment=environment,
                viewport=viewport,
                held_states=held,
            )
        return self._build_scenes

    def _create_rewind(self) -> StageRewind:
        builder = self._scene_builder()

        def build() -> Sequence[Any]:
            return builder(
                self._build_environment,
                self._build_viewport,
                self._field.held_states,
            )

        return create_stage_rewind(build)

    def camera_input(
        self,
        seconds: float,
        width: int,
        height: int,
    ) -> dict[str, Any]:
        frame = self._read_camera(seconds, width, height)
        if isinstance(frame, Mapping):
            position = frame.get("position")
        else:
            position = getattr(frame, "position", None)
        if position is None and self._read_effect_position is not None:
            position = self._read_effect_position(seconds, width, height)
        if position is None:
            position = (0.0, 0.0, 0.0)
        incoming = stage_incoming_camera(frame, position)
        incoming["environment"] = dict(incoming["environment"])
        incoming["environment"]["aspect"] = width / max(1, height)
        return incoming

    def _reflection_requests(
        self,
        cameras: StagePresentationCameraPlan,
        width: int,
        height: int,
        history_reset: bool,
        scenes: tuple[Any, ...],
        reflection_keys: tuple[str, ...] = (),
    ) -> tuple[StageReflectionRequest, ...]:
        active = {str(item.reflection["key"]) for item in cameras.reflections}
        declared = set(reflection_keys) | active
        for key in tuple(self._reflection_sizing):
            if key not in declared:
                self._reflection_sizing.pop(key, None)
            elif history_reset:
                self._reflection_sizing[key].reset()
        result: list[StageReflectionRequest] = []
        for plan in cameras.reflections:
            reflection = plan.reflection
            key = str(reflection["key"])
            sizing = self._reflection_sizing.get(key)
            if sizing is None:
                sizing = self._reflection_sizing[key] = StageReflectionSizing()
            size = sizing.update(
                width,
                height,
                int(reflection["size_mode"]),
                float(reflection.get("width", width)),
                float(reflection.get("height", height)),
            )
            source, casters = stage_reflection_scenes(
                dict(reflection),
                list(scenes),
            )
            result.append(
                StageReflectionRequest(
                    reflection=reflection,
                    source_scene=source,
                    caster_scene=casters,
                    source_camera=plan.source_camera,
                    camera=plan.camera,
                    scopes=plan.scopes,
                    reflected_scopes=plan.reflected_scopes,
                    width=size.width,
                    height=size.height,
                )
            )
        return tuple(result)

    def _shadow_requests(
        self,
        cameras: StagePresentationCameraPlan,
        scenes: tuple[Any, ...],
        history_reset: bool,
    ) -> tuple[StageShadowRequest, ...]:
        return tuple(
            _shadow_request_from_plan(
                plan,
                cameras,
                scenes,
                history_reset,
            )
            for plan in cameras.shadows
        )

    def _rim_requests(
        self,
        cameras: StagePresentationCameraPlan,
        width: int,
        height: int,
    ) -> tuple[StageRimRequest, ...]:
        return tuple(
            StageRimRequest(
                key=plan.key,
                scene=plan.scene,
                source=plan.source,
                source_camera=plan.source_camera,
                scope_cameras=plan.scope_cameras,
                min_diff=plan.min_diff,
                rim_mask=plan.rim_mask,
                mask_width=math.trunc(width / 8),
                mask_height=math.trunc(height / 8),
            )
            for plan in cameras.rims
        )

    def __call__(self, seconds: float) -> StageGpuFrame | None:
        if self._disposed:
            raise RuntimeError("Stage frame provider 已关闭")
        if not math.isfinite(float(seconds)):
            raise ValueError("Stage frame seconds 必须是有限数")
        if not self.visible:
            self._clock.skip()
            return None
        if not self.ready:
            return None
        pack = self.pack
        compiler = self.compiler
        assert pack is not None
        assert compiler is not None
        width = self._clock.viewport[0] if self._clock.viewport[0] else 0
        height = self._clock.viewport[1] if self._clock.viewport[1] else 0
        if width <= 0 or height <= 0:
            width, height = self._build_viewport
        resized = self._clock.viewport != (width, height)
        field_changed = self._field.update(
            self._read_field_value(),
            self._read_field_options(),
        )
        reset = self._forced_reset
        self._forced_reset = False
        plan = self._clock.plan(
            float(seconds),
            width,
            height,
            field_changed=field_changed,
            reset_history=reset,
        )
        if plan is None:
            return None
        incoming = self.camera_input(float(seconds), width, height)
        self._build_environment = dict(incoming["environment"])
        self._build_viewport = (width, height)
        if self._rewind is None:
            self._rewind = self._create_rewind()
        scenes = self._rewind.sample(
            plan.tick,
            plan.fraction,
            resized or field_changed,
        )
        if len(scenes) != 2:
            raise RuntimeError("Stage 回放必须同时返回 field 与 base 两个 scene")
        field_scene, base_scene = scenes
        scene_tuple = (field_scene, base_scene)
        field_nodes = live_nodes(field_scene)
        base_nodes = live_nodes(base_scene)
        if field_changed:
            apply_stage_field_brightness(
                field_scene,
                field_nodes,
                self._field,
            )
        cameras = stage_presentation_cameras(
            field_scene,
            base_scene,
            incoming,
        )
        reflection_keys = tuple(stage_reflection_keys(base_scene))
        shadow_keys = tuple(stage_shadow_keys(base_scene))
        history_reset = plan.history_reset
        reflections = self._reflection_requests(
            cameras,
            width,
            height,
            history_reset,
            scene_tuple,
            reflection_keys,
        )
        shadows = self._shadow_requests(
            cameras,
            scene_tuple,
            history_reset,
        )
        rims = self._rim_requests(cameras, width, height)
        if rims and any(item.mask_width < 1 or item.mask_height < 1 for item in rims):
            raise ValueError("Stage rim: empty depth scene")
        wind = StageWindRequest(
            state=stage_wind(base_scene),
            graphics_clock=plan.wind_clock,
        )
        post_filters = tuple(stage_post_filters(base_scene, list(base_nodes)))
        request = StageFrameRequest(
            plan=plan,
            field=select_stage_render_nodes(field_scene),
            base=select_stage_render_nodes(base_scene),
            cameras=cameras,
            resources=StageSurfaceResources(
                pack=pack,
                textures=self.textures,
                cube_textures=self.cube_textures,
            ),
            lighting=stage_lighting(base_scene),
            wind=wind,
            shadows=shadows,
            reflections=reflections,
            rims=rims,
            post=StagePostRequest(
                filters=post_filters,
                tick=plan.post_tick,
                reset=plan.post_reset,
                width=width,
                height=height,
            ),
            shadow_keys=shadow_keys,
            reflection_keys=reflection_keys,
        )
        compiled = compiler.compile_frame(request)
        if isinstance(compiled, StageFrameResult):
            frame = compiled.frame
            skipped = compiled.skipped
        else:
            frame = compiled
            skipped = {}
        if not isinstance(frame, StageGpuFrame):
            raise TypeError("Stage 帧编译器必须返回 StageFrameResult 或 StageGpuFrame")
        self._diagnostics.refresh(
            (field_scene.missing, base_scene.missing),
            {**{reason: reason for reason in cameras.missing}, **skipped},
        )
        return frame

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        try:
            self._release_attached()
        finally:
            self._bound_context = None
            self._rewind = None
            self._reflection_sizing.clear()

    def close(self) -> None:
        self.dispose()


def _shadow_request_from_plan(
    plan: Any,
    cameras: StagePresentationCameraPlan,
    scenes: tuple[Any, ...],
    history_reset: bool,
) -> StageShadowRequest:
    return StageShadowRequest(
        shadow=plan.shadow,
        caster_scene=stage_shadow_caster_scene(plan.shadow, list(scenes)),
        caster_role=("field" if plan.caster_scene is scenes[0] else "base"),
        source_camera=plan.source_camera,
        instance_cameras=cameras.instance_cameras,
        history_reset=history_reset,
    )


__all__ = [
    "StageEvaluatedScene",
    "StageFrameCompiler",
    "StageFrameRequest",
    "StageFrameResult",
    "StageGpuFrameProvider",
    "StagePostRequest",
    "StageReflectionRequest",
    "StageRimRequest",
    "StageShadowRequest",
    "StageSurfaceResources",
    "StageWindRequest",
    "build_stage_presentation_scenes",
    "default_stage_incoming_camera",
    "select_stage_render_nodes",
]
