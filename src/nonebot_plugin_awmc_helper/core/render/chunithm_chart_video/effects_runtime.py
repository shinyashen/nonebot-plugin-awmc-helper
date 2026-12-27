"""AFB effect instance tree、playback、确定性 seek 与 draw packet。

对应上游 ``effects/instance.ts`` 与 ``effects/schedule.ts``。一个动画 step 固定推进
``delta=0.5``（120 Hz）。随机流由同一 step 内所有 live instance 按 player、
creation 顺序共享，不能给每个实例独立种子；因此任意 seek 都从最早 creation step
重建，确保与顺序播放一致。
"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import field, dataclass
from collections.abc import Mapping, Callable, Sequence

from .effects_math import f32, identity, request_matrix
from .effects_decoder import EffectNode, EffectResource
from .effects_program import (
    NodeProgram,
    ParticleDraw,
    EffectProgram,
    PrimitiveDraw,
    TextureBinding,
    EffectDrawPrograms,
    UnsupportedEffectProgram,
    read_effect_program,
    effects_draw_programs,
)
from .gpu_device_state import DeviceStateSet
from .effects_animation import (
    EffectCamera,
    EffectStreams,
    ParticleState,
    AnimationState,
    ParticleProgram,
    AnimationProgram,
    advance_particle,
    create_animation,
    advance_animation,
    particle_draw_range,
    advance_effect_random,
    create_particle_state,
    read_particle_program,
    particle_frame_parameters,
)

# 上游 effects/players.ts::PLAYER_ORDER。只影响 step 内实例和随机消耗顺序。
PLAYER_ORDER = (
    23,
    24,
    25,
    26,
    27,
    28,
    29,
    30,
    31,
    32,
    33,
    34,
    35,
    36,
    37,
    38,
    39,
    40,
    41,
    42,
    45,
    60,
    2,
    3,
    4,
    5,
    6,
    7,
    8,
    14,
    15,
    16,
    17,
    18,
    19,
    20,
    21,
    22,
    48,
    44,
    50,
    51,
    62,
    63,
)
_PLAYER_RANK = {resource_id: rank for rank, resource_id in enumerate(PLAYER_ORDER)}


def effect_player_rank(resource_id: int) -> int:
    """返回 effect scheduler 排序使用的 player rank；未知资源排在最后。"""
    return _PLAYER_RANK.get(resource_id, 0xFFFF)


# 上游 effects/players.ts::LAYERS。resource 的 layerParameter 决定
# publishedLayers 从哪一层开始向子树继承，不能退化成 node 的静态 layer。
EFFECT_PLAYER_LAYERS = {
    14: 0,
    15: 0,
    16: 0,
    17: 0,
    18: 0,
    19: 0,
    20: 0,
    21: 0,
    51: 0,
    43: 12,
    2: 30,
    3: 30,
    4: 30,
    5: 30,
    6: 30,
    7: 30,
    8: 30,
    45: 30,
    48: 30,
    60: 30,
    23: 33,
    24: 33,
    25: 33,
    26: 33,
    27: 33,
    28: 33,
    29: 33,
    30: 33,
    31: 33,
    32: 33,
    33: 33,
    34: 33,
    35: 33,
    36: 33,
    37: 33,
    38: 33,
    39: 33,
    40: 33,
    41: 33,
    42: 33,
    62: 33,
    63: 33,
    22: 34,
    44: 34,
    50: 34,
}
_FLAG_HIDDEN = 8
_STEP_DELTA = 0.5


def effect_player_layer(resource_id: int) -> int:
    """上游 ``effects/players.ts::effectPlayerLayer``。"""
    try:
        return EFFECT_PLAYER_LAYERS[resource_id]
    except KeyError as exc:
        raise UnsupportedEffectProgram(
            f"effect resource {resource_id} 没有 player layer"
        ) from exc


@dataclass(frozen=True, slots=True)
class EffectMove:
    """实例从 ``step`` 起使用的新位置。"""

    step: int
    position: tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class ParallelLight:
    """上游 ``SimpleParallelLight``：方向与漫反射颜色。"""

    direction: tuple[float, float, float]
    diffuse: tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class EffectMaterialState:
    """上游 ``DeviceStateSet`` 的合法 solid-fill/stencil-free 子集。

    默认值等同 ``renderState.ts::blended``；packet 可用该对象完整覆盖 material
    class 的 blend、depth、cull、color-mask 与 alpha-test 状态。由于 Getter 的
    ``BLEND_COLOR`` 在合法 factor 表中不会被引用，它只保留常量契约而不提交
    ``glBlendColor``。
    """

    additive: bool
    alpha_reference: int
    depth_test: bool = True
    depth_write: bool = False
    alpha_test: bool = False
    depth_func: int = 4
    blend: bool = True
    source_rgb: int = 5
    destination_rgb: int | None = None
    separate_alpha: bool = False
    source_alpha: int | None = None
    destination_alpha: int | None = None
    blend_equation_rgb: int = 1
    blend_equation_alpha: int | None = None
    blend_color: int = 4_278_321_666
    cull: int = 1
    color_mask: int = 15
    alpha_func: int = 5
    depth_bias_bits: int = 0x8000_0000

    def __post_init__(self) -> None:
        if not 0 <= self.alpha_reference <= 255:
            raise ValueError("alpha_reference 必须在 0..255")
        if not 1 <= self.depth_func <= 8 or not 1 <= self.alpha_func <= 8:
            raise ValueError("depth/alpha comparison function 必须在 1..8")
        if not 1 <= self.source_rgb <= 11:
            raise ValueError("source_rgb blend factor 必须在 1..11")
        destination_rgb = (
            (2 if self.additive else 6)
            if self.destination_rgb is None
            else self.destination_rgb
        )
        if not 1 <= destination_rgb <= 11:
            raise ValueError("destination_rgb blend factor 必须在 1..11")
        if self.separate_alpha:
            source_alpha = (
                self.source_rgb if self.source_alpha is None else self.source_alpha
            )
            destination_alpha = (
                destination_rgb
                if self.destination_alpha is None
                else self.destination_alpha
            )
            if not 1 <= source_alpha <= 11 or not 1 <= destination_alpha <= 11:
                raise ValueError("alpha blend factor 必须在 1..11")
        if not 1 <= self.blend_equation_rgb <= 5:
            raise ValueError("blend equation 必须在 1..5")
        equation_alpha = (
            self.blend_equation_rgb
            if self.blend_equation_alpha is None
            else self.blend_equation_alpha
        )
        if not 1 <= equation_alpha <= 5:
            raise ValueError("alpha blend equation 必须在 1..5")
        if not 1 <= self.cull <= 3:
            raise ValueError("cull mode 必须在 1..3")
        if not 0 <= self.color_mask <= 15:
            raise ValueError("color mask 必须在 0..15")
        if not 0 <= self.depth_bias_bits <= 0xFFFF_FFFF:
            raise ValueError("depth bias bits 必须是无符号 32 位")
        for name in (
            "depth_test",
            "depth_write",
            "alpha_test",
            "blend",
            "separate_alpha",
        ):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"{name} 必须是 bool")

    @property
    def destination_blend(self) -> int:
        return (
            (2 if self.additive else 6)
            if self.destination_rgb is None
            else self.destination_rgb
        )


# 上游类型名；保留 EffectMaterialState 以兼容上一轮已落地的调用方。
EffectDeviceState = EffectMaterialState


@dataclass(frozen=True, slots=True)
class EffectSamplerState:
    """publish 后供 effect renderer 使用的规范化 sampler 状态。"""

    address_u: int
    address_v: int
    min_filter: int
    mag_filter: int
    mip_filter: int
    max_mip_level: int = 0
    max_anisotropy: int = 1


@dataclass(frozen=True, slots=True)
class EffectBinding:
    """publish 后的一次纹理引用与 sampler 状态。"""

    resource_index: int
    sampler: EffectSamplerState


@dataclass(frozen=True, slots=True)
class EffectCreation:
    instance_id: int
    animation: int
    display_state: int
    position: tuple[float, float, float]
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    mirror: bool = False


@dataclass(frozen=True, slots=True)
class EffectConsumption:
    """一次节点出生前保存的 effect/particle 随机流状态。"""

    entry: int
    step: int
    low: int
    high: int
    crt: int


@dataclass(frozen=True, slots=True)
class EffectInstanceSpec:
    """一个已通过 group admission 的 effect row。"""

    resource_id: int
    created_step: int
    end_step: int
    creation: EffectCreation
    reveal_step: int | None = None
    moves: tuple[EffectMove, ...] = ()
    end_reason: int = 0
    group: int = 0
    consumption: tuple[EffectConsumption, ...] = ()

    @property
    def reveal(self) -> int:
        return self.created_step if self.reveal_step is None else self.reveal_step


@dataclass(slots=True)
class PrimitivePacket:
    resource_id: int
    instance_id: int
    interpolation_key: str
    node: NodeProgram
    draw: PrimitiveDraw
    """列优先转置后的 world matrix，和上游 packet 字段一致。"""
    world_matrix: tuple[float, ...]
    sort_position: tuple[float, float, float]
    # 每顶点第 4 个值是上游 Float32Array 视图中的 packed RGBA word。Python
    # float 会规范化 NaN payload，因此该位置必须保留原始 u32。
    vertices: tuple[float | int, ...]
    texture_offsets: tuple[float, ...]
    secondary_uv: tuple[float, ...]
    bindings: tuple[TextureBinding | EffectBinding, ...]
    layer: int
    priority: int
    order_key: int
    pass_index: int
    interpolated_positions: tuple[float, ...] | None = None
    interpolated_colors: tuple[float, ...] | None = None
    interpolated_normals: tuple[float, ...] | None = None
    interpolated_material_context: bytes | None = None
    frame: Any | None = None
    shadow: bool = False
    scene_mask: int = 1
    topology: str | None = None
    point_size: float | None = None
    normal_lights: tuple[ParallelLight, ...] | None = None
    state: EffectMaterialState | DeviceStateSet | None = None
    indices: tuple[int, ...] | None = None

    @property
    def kind(self) -> str:
        return "simple"


@dataclass(slots=True)
class ParticlePacket:
    resource_id: int
    instance_id: int
    interpolation_key: str
    node: NodeProgram
    draw: ParticleDraw
    world_matrix: tuple[float, ...]
    parameters: tuple[float, ...]
    births: tuple[float, ...] | None
    start: int
    count: int
    ring_index: int
    layer: int
    priority: int
    order_key: int
    pass_index: int
    frame: Any | None = None
    shadow: bool = False
    scene_mask: int = 1
    soft_edge_distance: float | None = None
    rgb_scale: float = 1.0
    refraction_mode: int | None = None
    refraction_parameter: float = 0.0
    material_fog: bool | None = None
    state: EffectMaterialState | DeviceStateSet | None = None
    # 公开 packet 可直接提供上游 aTangent 展开流（每粒子 16 float）；缺省时
    # 使用 renderer 由 ring_index/start 取出确定性 ring。
    tangents: Any | None = None
    # publish 后的规范化绑定；缺省时 renderer 从 draw.binding 取 raw 状态。
    bindings: tuple[TextureBinding | EffectBinding, ...] | None = None

    @property
    def kind(self) -> str:
        return "particle"


@dataclass(slots=True)
class BillboardPacket:
    """上游 ``EffectBillboardPacket``：实例化视图四边形。"""

    resource_id: int
    instance_id: int
    interpolation_key: str
    node: NodeProgram
    draw: PrimitiveDraw
    world_matrix: tuple[float, ...]
    sort_position: tuple[float, float, float]
    texture_offsets: tuple[float, ...]
    bindings: tuple[TextureBinding, ...]
    instances: tuple[float, ...]
    layer: int
    priority: int
    order_key: int
    pass_index: int
    normal_lights: tuple[ParallelLight, ...] | None = None
    frame: Any | None = None
    shadow: bool = False
    scene_mask: int = 1
    interpolated_material_context: bytes | None = None
    state: EffectMaterialState | DeviceStateSet | None = None

    @property
    def kind(self) -> str:
        return "billboard"


EffectPacket = PrimitivePacket | ParticlePacket | BillboardPacket


@dataclass(slots=True)
class _RuntimeNode:
    program: NodeProgram
    ordinal: int
    tree_index: int
    animation_program: AnimationProgram | None = None
    state: AnimationState | None = None
    particle_program: ParticleProgram | None = None
    particle_state: ParticleState | None = None
    age: float = 0.0
    killed: bool = False
    pending_children: bool = True
    updated: bool = False
    command_emitted: bool = False
    has_vertices: bool = False
    children: list[int] = field(default_factory=list)
    schedule_started: list[bool] = field(default_factory=list)
    schedule_remaining: list[int] = field(default_factory=list)
    schedule_next_time: list[float] = field(default_factory=list)
    schedule_ordinal: list[int] = field(default_factory=list)
    matrix: list[float] = field(default_factory=identity)
    vertices: list[float | int] | None = None
    color: int = 0


@dataclass(slots=True)
class _RuntimeInstance:
    spec: EffectInstanceSpec
    resource: EffectResource
    program: EffectProgram
    draws: EffectDrawPrograms
    display: Any
    nodes: list[_RuntimeNode] = field(default_factory=list)
    root: int = -1
    built: bool = False
    hidden: bool = False
    move_cursor: int = 0
    birth_cursor: int = 0
    position: tuple[float, float, float] | None = None

    @property
    def instance_id(self) -> int:
        return self.spec.creation.instance_id

    @property
    def order(self) -> int:
        return _PLAYER_RANK.get(self.resource.id, 0xFFFF)


class EffectRuntime:
    """严格 effect runtime；任一资源或程序超出支持集时立即失败。"""

    def __init__(
        self,
        resources: Mapping[int, EffectResource],
        *,
        maximum_particles: int = 10_000,
        camera: EffectCamera | None = None,
        layer_parameters: Mapping[int, int | None] | None = None,
        scene_mask: int = 1,
    ) -> None:
        self.resources = dict(resources)
        self.maximum_particles = maximum_particles
        self.camera = camera or EffectCamera()
        self.layer_parameters = dict(layer_parameters or {})
        if type(scene_mask) is not int or scene_mask < 0:
            raise ValueError("effect sceneMask 必须是非负整数")
        self.scene_mask = scene_mask
        self._programs: dict[int, tuple[EffectProgram, EffectDrawPrograms]] = {}
        for resource_id, resource in self.resources.items():
            program = read_effect_program(resource)
            self._programs[resource_id] = (program, effects_draw_programs(program))
        self.last_step: int | None = None

    def packets_at(
        self,
        step: int,
        specs: Sequence[EffectInstanceSpec],
    ) -> list[EffectPacket]:
        return _ScheduleSimulation(self, specs).packets_at(step)

    def playback(self, specs: Sequence[EffectInstanceSpec]) -> EffectPlayback:
        return EffectPlayback(self, specs)

    def _create_instance(self, spec: EffectInstanceSpec) -> _RuntimeInstance:
        try:
            program, draws = self._programs[spec.resource_id]
        except KeyError as exc:
            raise UnsupportedEffectProgram(
                f"effect resource {spec.resource_id} 未加载"
            ) from exc
        display = program.display(
            spec.creation.animation,
            spec.creation.display_state,
        )
        return _RuntimeInstance(
            spec=spec,
            resource=program.resource,
            program=program,
            draws=draws,
            display=display,
            hidden=spec.created_step < spec.reveal,
        )


class EffectPlayback:
    """顺序播放适配器；前进 1 step 复用状态，seek 自动重建。"""

    def __init__(
        self,
        runtime: EffectRuntime,
        specs: Sequence[EffectInstanceSpec],
    ) -> None:
        self.runtime = runtime
        self.specs = tuple(specs)
        self._simulation = _ScheduleSimulation(runtime, self.specs)

    def advance_to(self, step: int) -> list[EffectPacket]:
        if step < self._simulation.step:
            self._simulation = _ScheduleSimulation(self.runtime, self.specs)
        return self._simulation.packets_at(step)

    def packets_at(self, step: int) -> list[EffectPacket]:
        return self.advance_to(step)


class _ScheduleSimulation:
    def __init__(
        self,
        runtime: EffectRuntime,
        specs: Sequence[EffectInstanceSpec],
        *,
        delta: float = _STEP_DELTA,
        activate: Callable[[EffectInstanceSpec], _RuntimeInstance] | None = None,
        update_spec: Callable[
            [EffectInstanceSpec, EffectInstanceSpec], EffectInstanceSpec
        ]
        | None = None,
    ) -> None:
        self.runtime = runtime
        self.specs = tuple(specs)
        self.delta = delta
        self._activate_spec = activate
        self._update_spec = update_spec
        self.live: dict[int, _RuntimeInstance] = {}
        # 落雪 ``effects/schedule.ts`` 的自动谱面 scheduler 从零开始；``1,0,1``
        # 仅属于实时游玩 ``chart/play/effects.ts`` 的独立随机流。
        self.streams = EffectStreams(0, 0, 0)
        # 上游 scheduler 的 current 从 -1 开始；首个 effect 创建较晚时，渲染仍必须
        # 能从 step 0 顺序推进到它，而不是把 min(created)-1 当作不可回退起点。
        self.step = -1

    def packets_at(self, target: int) -> list[EffectPacket]:
        if target < self.step:
            raise ValueError("EffectPlayback 不能直接后退，请重建 simulation")
        packets: list[EffectPacket] = []
        for step in range(self.step + 1, target + 1):
            packets = []
            self._run_step(step, packets.append)
        self.step = target
        packets.sort(
            key=lambda packet: (
                _PLAYER_RANK.get(packet.resource_id, 0xFFFF),
                packet.instance_id,
                packet.pass_index,
                packet.order_key,
            )
        )
        self.runtime.last_step = target
        return packets

    @staticmethod
    def _is_live(instance: _RuntimeInstance) -> bool:
        return not instance.built or instance.root >= 0

    def _activate(self, spec: EffectInstanceSpec) -> _RuntimeInstance:
        if self._activate_spec is not None:
            return self._activate_spec(spec)
        return self.runtime._create_instance(spec)

    def _settle(
        self,
        instance: _RuntimeInstance,
        step: int,
        sink: Callable[[EffectPacket], None] | None,
    ) -> bool:
        self._prepare(instance, step)
        self._build(instance)
        self._animate(instance)
        if sink is not None:
            for packet in self._collect(instance):
                sink(packet)
        self._finish(instance)
        return instance.spec.end_step > step + 1 and self._is_live(instance)

    def _creation_order(
        self,
        specs: Sequence[EffectInstanceSpec],
    ) -> list[EffectInstanceSpec]:
        indexed = list(enumerate(specs))
        indexed.sort(key=lambda item: (item[1].created_step, item[0]))
        return [spec for _index, spec in indexed]

    def _sort_live(self) -> None:
        order = {
            spec.creation.instance_id: rank
            for rank, spec in enumerate(self._creation_order(self.specs))
        }
        self.live = dict(
            sorted(
                self.live.items(),
                key=lambda item: (
                    item[1].order,
                    order.get(item[0], 0xFFFF),
                ),
            )
        )

    def _run_step(
        self,
        step: int,
        sink: Callable[[EffectPacket], None] | None = None,
        *,
        activate: bool = True,
    ) -> list[EffectPacket]:
        collected: list[EffectPacket] = []
        emit = sink if sink is not None else collected.append
        if activate:
            existing = set(self.live)
            for spec in self._creation_order(self.specs):
                instance_id = spec.creation.instance_id
                if (
                    spec.created_step <= step
                    and spec.end_step > step
                    and instance_id not in existing
                ):
                    self.live[instance_id] = self._activate(spec)
                    existing.add(instance_id)
        kept: dict[int, _RuntimeInstance] = {}
        creation_rank = {
            spec.creation.instance_id: index
            for index, spec in enumerate(self._creation_order(self.specs))
        }
        # 上游按 PLAYER_ORDER 分槽；每个槽先 prepare 全部 live，再逐实例 settle。
        # prepare/build 与 animate 都可能推进共享随机流，这两个顺序不能互换。
        by_player: dict[int, list[_RuntimeInstance]] = {}
        for instance in self.live.values():
            slot = _PLAYER_RANK.get(instance.spec.resource_id, 0xFFFF)
            by_player.setdefault(slot, []).append(instance)
        for slot in sorted(by_player):
            instances = sorted(
                by_player[slot],
                key=lambda item: creation_rank.get(item.instance_id, 0xFFFF),
            )
            for instance in instances:
                self._prepare(instance, step)
                self._build(instance)
            for instance in instances:
                if instance.spec.end_step <= step:
                    continue
                self._animate(instance)
                if sink is not None:
                    for packet in self._collect(instance):
                        emit(packet)
                self._finish(instance)
                if instance.spec.end_step > step + 1 and self._is_live(instance):
                    kept[instance.instance_id] = instance
        self.live = kept
        self._sort_live()
        return collected

    def rebuild(self, target: int) -> None:
        """重建到 ``target - 1``；目标步由后续 ``_run_step`` 统一提交。"""
        last = target - 1
        self.live = {}
        self.step = last
        if last < 0:
            return
        for spec in self._creation_order(self.specs):
            if spec.created_step > last or spec.end_step <= last:
                continue
            instance = self._activate(spec)
            alive = True
            for step in range(spec.created_step, last + 1):
                self._prepare(instance, step)
                self._build(instance)
                self._animate(instance)
                self._finish(instance)
                alive = instance.spec.end_step > step + 1 and self._is_live(instance)
                if not alive:
                    break
            if alive:
                self.live[instance.instance_id] = instance
        self._sort_live()

    def update_specs(
        self,
        specs: Sequence[EffectInstanceSpec],
        current: int,
        sink_at_step: Callable[[int], Callable[[EffectPacket], None] | None],
    ) -> None:
        """保留 live tree、迁移 move 游标，并只把新增实例补发到当前步。"""
        previous_ids = {spec.creation.instance_id for spec in self.specs}
        self.specs = tuple(specs)
        by_id = {spec.creation.instance_id: spec for spec in self.specs}
        for instance_id, instance in self.live.items():
            following = by_id.get(instance_id)
            if following is not None:
                # move_cursor 是 consume 游标而不是行号；重排谱面行不重置它。
                instance.spec = (
                    self._update_spec(instance.spec, following)
                    if self._update_spec is not None
                    else following
                )
        self._sort_live()
        additions = [
            spec
            for spec in self._creation_order(self.specs)
            if spec.creation.instance_id not in previous_ids
            and spec.created_step <= current
            and spec.end_step > spec.created_step
        ]
        for spec in additions:
            instance = self._activate(spec)
            alive = True
            for step in range(spec.created_step, current + 1):
                sink = sink_at_step(step)
                alive = self._settle(instance, step, sink)
                if not alive:
                    break
            if alive:
                self.live[instance.instance_id] = instance
        self._sort_live()

    @property
    def live_count(self) -> int:
        return len(self.live)

    def _prepare(self, instance: _RuntimeInstance, step: int) -> None:
        spec = instance.spec
        while (
            instance.move_cursor < len(spec.moves)
            and spec.moves[instance.move_cursor].step <= step
        ):
            position = spec.moves[instance.move_cursor].position
            instance.position = position
            instance.move_cursor += 1
        instance.hidden = step > spec.created_step and step < spec.reveal
        if step == spec.reveal and spec.reveal > spec.created_step:
            self._set_display_state(instance, 0)
        cursor = int(getattr(instance, "birth_cursor", 0))
        while cursor < len(spec.consumption) and spec.consumption[cursor].step < step:
            cursor += 1
        if cursor < len(spec.consumption) and spec.consumption[cursor].step == step:
            consumption = spec.consumption[cursor]
            self.streams.low = consumption.low
            self.streams.high = consumption.high
            self.streams.crt = consumption.crt
        instance.birth_cursor = cursor

    def _set_display_state(
        self,
        instance: _RuntimeInstance,
        requested: int,
    ) -> None:
        if instance.root < 0:
            return
        source = next(
            (
                node
                for node in instance.resource.nodes
                if node.id == instance.spec.creation.animation
            ),
            None,
        )
        if source is None:
            return
        selected = next(
            (state for state in source.states if state.id == requested),
            next(
                (state for state in source.states if state.id == source.default_state),
                None,
            ),
        )
        if selected is None:
            return
        instance.display = instance.program.display(
            instance.spec.creation.animation,
            selected.id,
        )
        instance.nodes[instance.root].command_emitted = False

    def _bound_matrix(self, instance: _RuntimeInstance) -> list[float]:
        position = instance.position or instance.spec.creation.position
        return request_matrix(
            position,
            instance.spec.creation.scale,
            instance.spec.creation.mirror,
        )

    def _build(self, instance: _RuntimeInstance) -> None:
        if instance.hidden:
            return
        if not instance.built:
            instance.root = self._new_node(
                instance,
                instance.display.root,
                delta=self.delta,
                ordinal=0,
            )
            instance.built = True
        if instance.root < 0:
            return
        stack = [instance.root]
        while stack:
            slot = stack.pop()
            node = instance.nodes[slot]
            if node.killed:
                continue
            if node.pending_children:
                self._start_children(instance, slot)
            stack.extend(reversed(node.children))

    def _start_children(
        self,
        instance: _RuntimeInstance,
        slot: int,
    ) -> None:
        node = instance.nodes[slot]
        commanded = (
            node.program.offset == instance.display.root.offset
            and node.command_emitted
            and instance.display.child is not None
        )
        definitions = (
            (instance.display.child,)
            if commanded and instance.display.child is not None
            else node.program.auto_children
        )
        deferred = False
        for definition_index, child_offset in enumerate(definitions):
            child = (
                child_offset
                if isinstance(child_offset, NodeProgram)
                else instance.program.node(child_offset)
            )
            interval = child.interval
            emissions = 1
            if not commanded and node.schedule_started[definition_index]:
                if node.schedule_remaining[definition_index] == 0 or interval < 0:
                    continue
                if node.age <= node.schedule_next_time[definition_index]:
                    deferred = True
                    continue
                emissions = min(
                    node.schedule_remaining[definition_index],
                    max(
                        1,
                        math.trunc(
                            f32(
                                f32(
                                    node.age - node.schedule_next_time[definition_index]
                                )
                                / interval
                            )
                        )
                        if interval > 0
                        else 1,
                    ),
                )
                advance_effect_random(self.streams)
            if not commanded and node.age < child.start:
                deferred = True
                continue
            count = 1 if commanded else child.count
            for creation_index in range(count * emissions):
                ordinal = (
                    creation_index
                    if commanded
                    else node.schedule_ordinal[definition_index]
                )
                node.children.append(
                    self._new_node(
                        instance,
                        child,
                        delta=self.delta,
                        ordinal=ordinal,
                    )
                )
                if not commanded:
                    node.schedule_ordinal[definition_index] += 1
            if not commanded:
                node.schedule_next_time[definition_index] = f32(
                    (
                        child.start
                        if not node.schedule_started[definition_index]
                        and child.start > 0
                        else node.age
                    )
                    + interval
                )
                node.schedule_started[definition_index] = True
                node.schedule_remaining[definition_index] -= emissions
                if node.schedule_remaining[definition_index] > 0 and interval >= 0:
                    deferred = True
        node.pending_children = deferred

    def _new_node(
        self,
        instance: _RuntimeInstance,
        definition: NodeProgram,
        *,
        delta: float,
        ordinal: int,
    ) -> int:
        source: EffectNode = instance.resource.nodes[definition.index]
        node = _RuntimeNode(
            program=definition,
            ordinal=ordinal,
            tree_index=len(instance.nodes),
            color=definition.color if definition.has_color else 0,
            schedule_started=[False] * len(definition.auto_children),
            schedule_remaining=[
                child.emissions
                for child in (
                    instance.program.node(offset) for offset in definition.auto_children
                )
            ],
            schedule_next_time=[0.0] * len(definition.auto_children),
            schedule_ordinal=[0] * len(definition.auto_children),
        )
        if definition.animated:
            animation = instance.program.animation(source)
            node.animation_program = animation
            node.state = create_animation(animation, self.streams, delta)
            if definition.type in {100, 204}:
                size = (
                    36
                    if definition.type == 100
                    else (animation.geometry.count * 6 if animation.geometry else 0)
                )
                node.vertices = [0.0] * size
        if definition.type == 6_001_008:
            if source.settings is None:
                raise UnsupportedEffectProgram("particle settings 缺失")
            particle_program = read_particle_program(
                instance.resource,
                source.settings,
            )
            particle_state, self.streams.crt = create_particle_state(
                particle_program,
                self.streams.crt,
                self.runtime.maximum_particles,
            )
            node.particle_program = particle_program
            node.particle_state = particle_state
        instance.nodes.append(node)
        return len(instance.nodes) - 1

    def _animate(self, instance: _RuntimeInstance) -> None:
        if instance.root < 0 or instance.hidden:
            return
        root_matrix = self._bound_matrix(instance)
        stack = [(instance.root, root_matrix, 0xFFFFFFFF)]
        while stack:
            slot, parent_matrix, parent_color = stack.pop()
            node = instance.nodes[slot]
            if node.killed:
                continue
            source = parent_matrix
            if node.program.translation_only:
                source = identity()
                source[12:15] = parent_matrix[12:15]
            if (
                node.program.offset == instance.display.root.offset
                and instance.display.child is not None
                and not node.command_emitted
            ):
                node.command_emitted = True
                node.pending_children = True
            matrix = list(source)
            if node.state is not None and node.animation_program is not None:
                node.state, matrix, vertices = advance_animation(
                    node.animation_program,
                    node.state,
                    delta=self.delta,
                    parent_matrix=source,
                    parent_color=parent_color,
                    camera=self.runtime.camera,
                    instance_ordinal=node.ordinal,
                    streams=self.streams,
                )
                node.matrix = matrix
                if node.program.has_color:
                    node.color = node.state.color
                if vertices is not None and node.vertices is not None:
                    node.vertices = list(vertices)
                    node.has_vertices = True
            else:
                node.matrix = matrix
            if node.particle_state is not None and node.particle_program is not None:
                advance_particle(
                    node.particle_program,
                    node.particle_state,
                    node.age,
                    node.matrix,
                )
            node.updated = True
            next_color = node.color if node.program.has_color else parent_color
            for child in reversed(node.children):
                stack.append((child, node.matrix, next_color))

    def _collect(self, instance: _RuntimeInstance) -> list[EffectPacket]:
        if instance.root < 0 or instance.hidden:
            return []
        packets: list[EffectPacket] = []
        stack = [instance.root]
        while stack:
            slot = stack.pop()
            node = instance.nodes[slot]
            if node.killed:
                continue
            if node.updated and not node.program.flags & _FLAG_HIDDEN:
                if node.vertices is not None and node.has_vertices:
                    packets.append(self._primitive_packet(instance, node))
                if node.particle_state is not None:
                    packet = self._particle_packet(instance, node)
                    if packet is not None:
                        packets.append(packet)
            stack.extend(reversed(node.children))
        return packets

    def _order(
        self, instance: _RuntimeInstance, node: NodeProgram
    ) -> tuple[int, int, int]:
        priority = (node.priority_source << 24) >> 24
        layer_parameter = self.runtime.layer_parameters.get(instance.resource.id)
        if layer_parameter is None:
            draw = (
                instance.draws.particle(node)
                if node.type == 6_001_008
                else instance.draws.primitive(node)
            )
            layer = draw.layer
        else:
            layer = instance.program.published_layers(layer_parameter)[node.index]
        return layer, priority, _order_key(layer, priority)

    def _selected_ordinal(
        self,
        node: _RuntimeNode,
        element_offset: int,
    ) -> int:
        if node.animation_program is None or node.state is None:
            return 0
        for motion, state in zip(
            reversed(node.animation_program.motions),
            reversed(node.state.motions),
            strict=False,
        ):
            if motion.type == 700 and motion.data["element_offset"] == element_offset:
                return state.selection
        return 0

    def _primitive_packet(
        self,
        instance: _RuntimeInstance,
        node: _RuntimeNode,
    ) -> PrimitivePacket:
        draw = instance.draws.primitive(node.program)
        bindings: list[TextureBinding] = []
        texture_offsets = [0.0] * 6
        for unit, element_offset in enumerate(draw.element_offsets):
            slot = draw.slots[unit]
            ordinal = self._selected_ordinal(node, element_offset)
            if not 0 <= ordinal < len(slot):
                raise UnsupportedEffectProgram(
                    f"texture {element_offset} reference {ordinal} 越界"
                )
            bindings.append(slot[ordinal])
            if (
                node.animation_program is not None
                and node.state is not None
                and node.state.texture_offsets is not None
            ):
                elements = node.animation_program.elements_300
                if element_offset in elements:
                    index = elements.index(element_offset)
                    texture_offsets[unit * 2] = node.state.texture_offsets[index * 2]
                    texture_offsets[unit * 2 + 1] = node.state.texture_offsets[
                        index * 2 + 1
                    ]
        secondary_uv = [0.0] * 12
        if draw.layout == 5:
            if (
                node.animation_program is None
                or node.state is None
                or node.state.texture_uvs is None
            ):
                raise UnsupportedEffectProgram("第二纹理 UV rectangle 缺失")
            elements = node.animation_program.elements_300
            if draw.element_offsets[1] not in elements:
                raise UnsupportedEffectProgram("第二纹理 element 缺失")
            index = elements.index(draw.element_offsets[1])
            rect = node.state.texture_uvs[index * 4 : index * 4 + 4]
            secondary_uv[:] = [
                rect[0],
                rect[1],
                rect[0],
                rect[3],
                rect[2],
                rect[1],
                rect[2],
                rect[1],
                rect[0],
                rect[3],
                rect[2],
                rect[3],
            ]
        layer, priority, order = self._order(instance, node.program)
        if node.vertices is None:
            raise UnsupportedEffectProgram("primitive vertices 缺失")
        world_matrix = _transpose(node.matrix)
        return PrimitivePacket(
            resource_id=instance.resource.id,
            instance_id=instance.instance_id,
            interpolation_key=(
                f"{instance.instance_id}/{node.tree_index}/{node.ordinal}/"
                f"{node.program.offset}"
            ),
            node=node.program,
            draw=draw,
            world_matrix=world_matrix,
            sort_position=(
                world_matrix[3],
                world_matrix[7],
                world_matrix[11],
            ),
            vertices=tuple(node.vertices),
            texture_offsets=tuple(texture_offsets),
            secondary_uv=tuple(secondary_uv),
            bindings=tuple(bindings),
            layer=layer,
            priority=priority,
            order_key=order,
            scene_mask=self.runtime.scene_mask,
            pass_index=_pass(
                draw.material.feature_word96,
                draw.material.feature_word100,
                order,
            ),
        )

    def _particle_packet(
        self,
        instance: _RuntimeInstance,
        node: _RuntimeNode,
    ) -> ParticlePacket | None:
        if node.particle_program is None or node.particle_state is None:
            return None
        draw = instance.draws.particle(node.program)
        start, count, ring, shader_time = particle_draw_range(
            node.particle_program,
            node.particle_state.time,
            self.runtime.maximum_particles,
        )
        if count == 0:
            return None
        layer, priority, order = self._order(instance, node.program)
        parameters = particle_frame_parameters(
            node.particle_program,
            node.particle_state,
            shader_time,
            node.color,
        )
        return ParticlePacket(
            resource_id=instance.resource.id,
            instance_id=instance.instance_id,
            interpolation_key=(
                f"{instance.instance_id}/{node.tree_index}/{node.ordinal}/"
                f"{node.program.offset}"
            ),
            node=node.program,
            draw=draw,
            world_matrix=_transpose(node.particle_state.matrix),
            parameters=tuple(parameters),
            births=(
                tuple(node.particle_state.births)
                if node.particle_state.births is not None
                else None
            ),
            start=start,
            count=count,
            ring_index=ring,
            layer=layer,
            priority=priority,
            order_key=order,
            scene_mask=self.runtime.scene_mask,
            pass_index=_particle_pass(draw.feature_word144, order),
            soft_edge_distance=draw.soft_edge_distance,
            rgb_scale=draw.rgb_scale,
            refraction_mode=draw.refraction_mode,
            refraction_parameter=draw.refraction_parameter,
            material_fog=(draw.feature_word144 & 0x4000) == 0,
        )

    def _finish(self, instance: _RuntimeInstance) -> None:
        if instance.root < 0:
            return
        if not instance.hidden:
            stack = [instance.root]
            while stack:
                slot = stack.pop()
                node = instance.nodes[slot]
                if node.killed:
                    continue
                node.age = f32(node.age + self.delta)
                if node.program.life >= 0 and node.age >= node.program.life:
                    node.killed = True
                stack.extend(node.children)
        if instance.nodes[instance.root].killed:
            instance.root = -1
            return

        def prune(slot: int) -> None:
            node = instance.nodes[slot]
            node.children = [
                child for child in node.children if not instance.nodes[child].killed
            ]
            for child in node.children:
                prune(child)

        prune(instance.root)


def _transpose(matrix: Sequence[float]) -> tuple[float, ...]:
    return tuple(matrix[column * 4 + row] for row in range(4) for column in range(4))


def _order_key(layer: int, priority: int) -> int:
    return (
        (0x8000 if layer != 0 else 0) | ((layer & 0x7F) << 8) | ((priority + 128) & 255)
    )


def _pass(feature96: int, feature100: int, key: int) -> int:
    kind = 2 if feature96 & 0x20 else 1 if feature96 & 0x40 else 0
    if feature96 & 0x80:
        kind = 3
    if feature96 & 0x2000:
        kind = 4
    user = (feature100 >> 25) & 15
    if user == 0:
        if kind < 3:
            return (8, 12, 16)[kind]
        if kind == 3:
            return 4 if key < 0x8000 else 24
    raise UnsupportedEffectProgram(f"primitive pass flags={feature96} user={user}")


def _particle_pass(feature144: int, key: int) -> int:
    kind = 2 if feature144 & 0x20 else 1 if feature144 & 0x40 else 0
    if feature144 & 0x80:
        kind = 3
    if feature144 & 0x2000:
        kind = 4
    if kind < 3:
        return (8, 12, 16)[kind]
    if kind == 3:
        return 4 if key < 0x8000 else 24
    raise UnsupportedEffectProgram(f"particle pass {feature144}")


__all__ = [
    "EFFECT_PLAYER_LAYERS",
    "PLAYER_ORDER",
    "BillboardPacket",
    "EffectBinding",
    "EffectConsumption",
    "EffectCreation",
    "EffectDeviceState",
    "EffectInstanceSpec",
    "EffectMaterialState",
    "EffectMove",
    "EffectPacket",
    "EffectPlayback",
    "EffectRuntime",
    "EffectSamplerState",
    "ParallelLight",
    "ParticlePacket",
    "PrimitivePacket",
    "effect_player_layer",
    "effect_player_rank",
]
