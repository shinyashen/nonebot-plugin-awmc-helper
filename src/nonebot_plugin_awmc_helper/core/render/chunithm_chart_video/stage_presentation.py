"""Stage 页面表现层的无 GL 宿主合同。

对应落雪页面 ``rendering/stage.ts`` 与 ``useStagePresentation`` 中不依赖
WebGL 的资源选择、时钟复位、亮度状态、诊断与相机规划。真实纹理上传、
shadow/reflection/rim 目标和后处理执行仍由后续 GL 渲染器消费这里的结果。
"""

from __future__ import annotations

import json
import math
from typing import Any, cast
from dataclasses import dataclass
from urllib.parse import urljoin
from collections.abc import Mapping, Sequence

import numpy as np

from .stage_view import (
    stage_scene_camera_view,
    bind_stage_scene_cameras,
    stage_scene_camera_from_display,
)
from .stage_clock import stage_frame_for_seconds
from .stage_runtime import (
    StageHeldState,
    set_state,
    resolve_state,
)
from .stage_registry import STAGE_NODES, STAGE_MOTIONS
from .stage_collision import bind_stage_collisions
from .stage_nodes_post import bind_stage_blooms
from .stage_nodes_basic import bind_stage_wind
from .stage_nodes_light import (
    BASE_LIGHT_GROUPS,
    FIELD_LIGHT_GROUPS,
    stage_reflections,
    bind_stage_lighting,
    bind_stage_reflections,
    stage_rim_depth_scenes,
    stage_reflection_scenes,
    reflection_render_camera,
)
from .stage_nodes_model import bind_stage_instance_groups
from .stage_nodes_shadow import (
    stage_shadows,
    bind_stage_shadows,
    stage_shadow_caster_scene,
)
from .stage_scene_camera import bind_stage_coordinate_camera
from .stage_camera_scopes import stage_camera_scopes

FIELD_BRIGHTNESS_RECORD = 100


class StagePresentationError(ValueError):
    """Stage 页面资源索引或宿主状态不合法。"""


@dataclass(frozen=True, slots=True)
class StageFieldOption:
    value: str
    label: str
    state: int


@dataclass(frozen=True, slots=True)
class StageIndexEntry:
    stage_id: int
    name: str | None
    core: str
    tiers: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class StageIndex:
    engine: str
    field_options: tuple[StageFieldOption, ...]
    stages: Mapping[int, StageIndexEntry]


@dataclass(frozen=True, slots=True)
class StageTextureSignals:
    s3tc: bool = False
    astc: bool = False
    etc2: bool = False


@dataclass(frozen=True, slots=True)
class StageAssetRequest:
    record: StageIndexEntry
    tier: str
    core_url: str
    texture_url: str


@dataclass(frozen=True, slots=True)
class StageFramePlan:
    width: int
    height: int
    frame: float
    tick: int
    fraction: float
    field_changed: bool
    history_reset: bool
    wind_clock: float
    post_tick: int
    post_reset: bool


@dataclass(slots=True)
class StagePresentationClock:
    """页面重复绘制与隐藏恢复时共享的 tick/复位状态。"""

    viewport: tuple[int, int] = (0, 0)
    previous_tick: int | None = None

    def skip(self) -> None:
        """隐藏背景既不采样也不保留旧 tick，恢复后必须重置历史。"""
        self.previous_tick = None

    def plan(
        self,
        seconds: float,
        width: int,
        height: int,
        *,
        field_changed: bool = False,
        reset_history: bool = False,
        visible: bool = True,
    ) -> StageFramePlan | None:
        if not visible:
            self.skip()
            return None
        resized = self.viewport != (width, height)
        if resized:
            self.viewport = (width, height)
        frame = stage_frame_for_seconds(seconds)
        tick = math.floor(frame)
        fraction = frame - tick
        history_reset = (
            reset_history
            or resized
            or field_changed
            or self.previous_tick is None
            or tick < self.previous_tick
        )
        self.previous_tick = tick
        return StageFramePlan(
            width=width,
            height=height,
            frame=frame,
            tick=tick,
            fraction=fraction,
            field_changed=field_changed,
            history_reset=history_reset,
            wind_clock=frame,
            post_tick=tick,
            post_reset=history_reset,
        )


@dataclass(slots=True)
class StageFieldHold:
    """把页面的亮度标签转换为 Field scene 的 100 号节点状态。"""

    label: str | None = None
    held: StageHeldState | None = None

    def update(
        self,
        label: str,
        options: Sequence[StageFieldOption],
    ) -> bool:
        if label == self.label:
            return False
        self.label = label
        option = next(
            (candidate for candidate in options if candidate.label == label),
            None,
        )
        self.held = StageHeldState(option.state, -1) if option is not None else None
        return True

    @property
    def held_states(self) -> dict[int, StageHeldState]:
        return {} if self.held is None else {FIELD_BRIGHTNESS_RECORD: self.held}


@dataclass(frozen=True, slots=True)
class StageSceneRoleSpec:
    role: str
    target_scene: str
    draw_index: int
    light_groups: tuple[int, ...]
    capture_alpha: bool
    defer_front: bool
    create_order: int
    draw_order: int


STAGE_SCENE_CREATE_ROLES = (
    StageSceneRoleSpec(
        "field",
        "MainScene",
        0,
        FIELD_LIGHT_GROUPS,
        False,
        False,
        0,
        1,
    ),
    StageSceneRoleSpec(
        "base",
        "BgScene",
        16,
        BASE_LIGHT_GROUPS,
        True,
        True,
        1,
        0,
    ),
)
STAGE_SCENE_ROLES = {spec.role: spec for spec in STAGE_SCENE_CREATE_ROLES}


@dataclass(frozen=True, slots=True)
class StageReflectionCameraPlan:
    reflection: Mapping[str, Any]
    source_scene: Any
    caster_scene: Any
    source_camera: dict[str, Any]
    cull_projection: np.ndarray
    camera: dict[str, Any]
    scopes: Mapping[Any, dict[str, Any]]
    reflected_scopes: Mapping[Any, dict[str, Any]]


@dataclass(frozen=True, slots=True)
class StageRimCameraPlan:
    key: str
    scene: Any
    source: str
    source_camera: dict[str, Any]
    scope_incoming: dict[str, Any]
    scope_cameras: Mapping[Any, dict[str, Any]]
    min_diff: float
    rim_mask: int


@dataclass(frozen=True, slots=True)
class StageShadowCameraPlan:
    shadow: Mapping[str, Any]
    caster_scene: Any
    caster_role: str
    source_camera: dict[str, Any]


@dataclass(frozen=True, slots=True)
class StagePresentationCameraPlan:
    default_camera: dict[str, Any]
    base_camera: dict[str, Any]
    field_camera: dict[str, Any]
    instance_cameras: Mapping[str, dict[str, Any]]
    draw_cameras: Mapping[str, dict[str, Any]]
    field_scopes: Mapping[Any, dict[str, Any]]
    base_scopes: Mapping[Any, dict[str, Any]]
    reflections: tuple[StageReflectionCameraPlan, ...]
    rims: tuple[StageRimCameraPlan, ...]
    shadows: tuple[StageShadowCameraPlan, ...]
    missing: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StageReflectionSize:
    width: int
    height: int


@dataclass(slots=True)
class StageReflectionSizing:
    _state: tuple[int, float, float, StageReflectionSize] | None = None

    def update(
        self,
        width: float,
        height: float,
        mode: int,
        custom_width: float,
        custom_height: float,
    ) -> StageReflectionSize:
        if (
            self._state is None
            or mode != self._state[0]
            or custom_width != self._state[1]
            or custom_height != self._state[2]
        ):
            self._state = (
                mode,
                custom_width,
                custom_height,
                stage_reflection_size(
                    width,
                    height,
                    mode,
                    custom_width,
                    custom_height,
                ),
            )
        return self._state[3]

    def reset(self) -> None:
        self._state = None


@dataclass(frozen=True, slots=True)
class StageDiagnosticsSnapshot:
    """页面或离线后端可公开读取的 Stage 诊断快照。

    浏览器页面把同一组消息写到 ``canvas.dataset.stageMissing``；offline
    ``ChunithmGlRenderer`` 没有 canvas dataset，因此 service 在结果对象中返回
    本快照作为等价公开状态。
    """

    stage_id: int | None
    listed_key: str
    messages: tuple[str, ...]
    scene_missing: tuple[str, ...]
    skipped: tuple[tuple[str, str], ...]


@dataclass(slots=True)
class StageDiagnosticsState:
    listed_key: str = ""
    stage_id: int | None = None
    scene_missing: tuple[str, ...] = ()
    skipped: tuple[tuple[str, str], ...] = ()

    def reset(self, stage_id: int | None) -> None:
        """新 Stage 资源挂载时清掉上一 Stage 的诊断。"""
        self.stage_id = stage_id
        self.listed_key = ""
        self.scene_missing = ()
        self.skipped = ()

    def read(self) -> StageDiagnosticsSnapshot:
        messages = tuple(self.listed_key.splitlines()) if self.listed_key else ()
        return StageDiagnosticsSnapshot(
            stage_id=self.stage_id,
            listed_key=self.listed_key,
            messages=messages,
            scene_missing=self.scene_missing,
            skipped=self.skipped,
        )

    def refresh(
        self,
        scene_missing: Sequence[set[str] | frozenset[str]],
        skipped: Mapping[str, str] | set[str],
    ) -> tuple[str, bool]:
        scene_values = tuple(
            sorted({str(reason) for missing in scene_missing for reason in missing})
        )
        values = set(scene_values)
        if isinstance(skipped, Mapping):
            pairs = tuple(
                sorted((str(key), str(value)) for key, value in skipped.items())
            )
            values.update(value for _key, value in pairs)
        else:
            pairs = tuple((value, value) for value in sorted(map(str, skipped)))
            values.update(value for _key, value in pairs)
        key = "\n".join(sorted(value for value in values if value))
        changed = key != self.listed_key
        self.listed_key = key
        self.scene_missing = scene_values
        self.skipped = pairs
        return key, changed


@dataclass(slots=True)
class StagePresentationState:
    """对应 ``useStagePresentation`` 暴露给页面的纯状态。"""

    base: str | None
    show_background: bool = True
    field_value: str = "0"
    field_options: tuple[StageFieldOption, ...] = ()
    status: str = "loading"
    error: str | None = None
    stage_id: int | None = None
    _load_token: int = 0

    @property
    def enabled(self) -> bool:
        return self.base is not None

    def select_background(self, value: bool) -> None:
        self.show_background = bool(value)

    def select_field(self, value: str) -> bool:
        if any(option.value == value for option in self.field_options):
            self.field_value = value
            return True
        return False

    def set_options(self, options: Sequence[StageFieldOption]) -> None:
        self.field_options = tuple(options)

    def is_current(self, token: int) -> bool:
        return token == self._load_token

    def update_options(
        self,
        options: Sequence[StageFieldOption],
        *,
        token: int | None = None,
    ) -> bool:
        if token is not None and token != self._load_token:
            return False
        self.set_options(options)
        return True

    def begin_load(self) -> int:
        self._load_token += 1
        self.status = "loading"
        self.error = None
        self.field_options = ()
        return self._load_token

    def finish_load(
        self,
        index: StageIndex,
        stage_id: int,
        token: int | None = None,
    ) -> bool:
        if token is not None and token != self._load_token:
            return False
        self.stage_id = stage_id
        self.field_options = index.field_options
        self.status = "ready"
        self.error = None
        return True

    def fail_load(
        self,
        error: object,
        *,
        aborted: bool = False,
        token: int | None = None,
    ) -> bool:
        if aborted or (token is not None and token != self._load_token):
            return False
        self.status = "error"
        self.error = str(error)
        return True


def _mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise StagePresentationError(f"{label} 必须是对象")
    return value


def _sequence(value: object, label: str) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise StagePresentationError(f"{label} 必须是数组")
    return value


def _environment_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return cast(dict[str, Any], value)
    if value is None:
        raise StagePresentationError("Stage camera environment 缺失")
    try:
        return {
            "eye": tuple(value.eye),
            "target": tuple(value.target),
            "up": tuple(value.up),
            "fov_code": int(value.fov_code),
            "near": float(value.near),
            "far": float(value.far),
            "aspect": float(value.aspect),
            "roll_code": int(value.roll_code),
            "offset_x": float(value.offset_x),
            "offset_y": float(value.offset_y),
        }
    except (AttributeError, TypeError, ValueError) as exc:
        raise StagePresentationError("Stage camera environment 字段不合法") from exc


def parse_stage_index(data: bytes | str | Mapping[str, Any]) -> StageIndex:
    """读取页面 ``stages.json``；字段与页面构建器使用的字段一致。"""
    if isinstance(data, Mapping):
        raw: Mapping[str, Any] = data
    else:
        try:
            decoded = json.loads(data)
        except (
            TypeError,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ) as exc:
            raise StagePresentationError("Stage 索引不是 JSON") from exc
        raw = _mapping(decoded, "Stage 索引")
    engine = raw.get("engine")
    if not isinstance(engine, str):
        raise StagePresentationError("Stage 索引缺少 engine")
    raw_options = raw.get("fieldOptions", [])
    options = _sequence(raw_options, "Stage fieldOptions")
    parsed_options: list[StageFieldOption] = []
    for item in options:
        option = _mapping(item, "Stage field option")
        label = option.get("label")
        state = option.get("state")
        if not isinstance(label, str) or type(state) is not int:
            raise StagePresentationError("Stage field option 字段不合法")
        parsed_options.append(StageFieldOption(label, label, int(state)))
    raw_stages = _mapping(raw.get("stages"), "Stage stages")
    stages: dict[int, StageIndexEntry] = {}
    for key, item in raw_stages.items():
        if not isinstance(key, str) or not key.isdigit():
            raise StagePresentationError("Stage id 必须是十进制整数")
        stage_id = int(key)
        record = _mapping(item, f"Stage {stage_id}")
        core = record.get("core")
        name = record.get("name")
        raw_tiers = _mapping(record.get("tiers"), "Stage tiers")
        if (
            not isinstance(core, str)
            or (name is not None and not isinstance(name, str))
            or any(
                not isinstance(tier, str) or not isinstance(url, str)
                for tier, url in raw_tiers.items()
            )
        ):
            raise StagePresentationError(f"Stage {stage_id} 字段不合法")
        stages[stage_id] = StageIndexEntry(
            stage_id=stage_id,
            name=name,
            core=core,
            tiers={str(tier): str(url) for tier, url in raw_tiers.items()},
        )
    return StageIndex(engine, tuple(parsed_options), stages)


def stage_index_http_error(status: int) -> str:
    return f"Stage index: {status}"


def stage_pack_http_error(url: str, status: int) -> str:
    return f"Stage pack {url}: {status}"


def select_stage_record(
    index: StageIndex,
    stage_id: int | None,
) -> StageIndexEntry:
    if stage_id is None:
        raise StagePresentationError("No stage pack for stage none")
    record = index.stages.get(stage_id)
    if record is None:
        raise StagePresentationError(f"No stage pack for stage {stage_id}")
    return record


def select_stage_texture_tier(
    record: StageIndexEntry,
    signals: StageTextureSignals,
) -> str:
    if "bc" in record.tiers and signals.s3tc:
        return "bc"
    if "astc" in record.tiers and signals.astc:
        return "astc"
    if "etc2" in record.tiers and signals.etc2:
        return "etc2"
    if "rgba8" not in record.tiers:
        raise StagePresentationError(
            f"Stage {record.stage_id} has no rgba8 texture tier"
        )
    return "rgba8"


def stage_asset_url(
    current_url: str,
    base: str,
    asset: str,
) -> str:
    return urljoin(urljoin(current_url, base), asset)


def stage_asset_request(
    index: StageIndex,
    stage_id: int | None,
    base: str,
    current_url: str,
    signals: StageTextureSignals,
) -> StageAssetRequest:
    record = select_stage_record(index, stage_id)
    tier = select_stage_texture_tier(record, signals)
    return StageAssetRequest(
        record=record,
        tier=tier,
        core_url=stage_asset_url(
            current_url,
            base,
            record.core,
        ),
        texture_url=stage_asset_url(
            current_url,
            base,
            record.tiers[tier],
        ),
    )


def bind_stage_presentation_cameras(
    scenes: Sequence[Any],
    environment: Any,
) -> None:
    """按页面 ``build`` 顺序绑定双场景共享的相机、灯光、反射与渲染状态。"""
    ordered = tuple(scenes)
    shared_environment = dict(_environment_mapping(environment))
    bind_stage_coordinate_camera(ordered, shared_environment)
    bind_stage_scene_cameras(ordered, shared_environment)
    bind_stage_collisions(ordered)
    bind_stage_instance_groups(ordered)
    bind_stage_lighting(ordered)
    bind_stage_reflections(ordered)
    bind_stage_shadows(ordered)
    bind_stage_wind(ordered)
    bind_stage_blooms(ordered)


def stage_incoming_camera(
    frame: Any,
    position: Any,
) -> dict[str, Any]:
    """把 FrameCamera 或其映射转成页面传入 Stage 的 row-vector 相机。"""
    if isinstance(frame, Mapping):
        view = frame.get("view", frame.get("camera_a"))
        projection = frame.get("projection", frame.get("camera_b"))
        view_projection = frame.get(
            "view_projection",
            frame.get("viewProjection"),
        )
        environment = frame.get(
            "environment",
            frame.get("stage_environment"),
        )
    else:
        view = getattr(frame, "view", getattr(frame, "camera_a", None))
        projection = getattr(
            frame,
            "projection",
            getattr(frame, "camera_b", None),
        )
        view_projection = getattr(
            frame,
            "view_projection",
            getattr(frame, "viewProjection", None),
        )
        environment = getattr(frame, "stage_environment", None)
    if view is None or projection is None or view_projection is None:
        raise StagePresentationError("Stage incoming camera 缺少矩阵")
    return {
        "view": np.asarray(view, dtype=np.float32),
        "projection": np.asarray(projection, dtype=np.float32),
        "view_projection": np.asarray(view_projection, dtype=np.float32),
        "position": position,
        "environment": _environment_mapping(environment),
    }


def stage_presentation_cameras(
    field_scene: Any,
    base_scene: Any,
    incoming: Mapping[str, Any],
) -> StagePresentationCameraPlan:
    """解析背景、字段、反射、Rim 与阴影使用的相机，不触碰 GL 对象。"""
    incoming_camera = dict(incoming)
    environment = _environment_mapping(incoming_camera["environment"])
    incoming_camera["environment"] = environment
    default_camera = stage_scene_camera_from_display(environment)
    base_camera = stage_scene_camera_view(base_scene) or default_camera
    field_camera = stage_scene_camera_view(field_scene) or default_camera
    instance_cameras: dict[str, dict[str, Any]] = {
        "MainScene": field_camera,
        "BgScene": base_camera,
    }
    reflection_lights = stage_reflections(base_scene)
    for reflection in reflection_lights:
        source, _casters = stage_reflection_scenes(
            reflection,
            [field_scene, base_scene],
        )
        instance_cameras[str(reflection["key"])] = stage_scene_camera_view(
            base_scene,
            1.0,
            str(reflection["key"]),
        ) or (field_camera if source is field_scene else base_camera)
    draw_cameras = dict(instance_cameras)
    field_scopes = stage_camera_scopes(
        field_scene,
        incoming_camera,
        1.0,
        draw_cameras,
    )
    base_scopes = stage_camera_scopes(
        base_scene,
        incoming_camera,
        1.0,
        draw_cameras,
    )
    reflected_plans: list[StageReflectionCameraPlan] = []
    for reflection in reflection_lights:
        source, casters = stage_reflection_scenes(
            reflection,
            [field_scene, base_scene],
        )
        source_camera = field_camera if source is field_scene else base_camera
        reflected_camera = stage_scene_camera_view(
            source, 0.5
        ) or stage_scene_camera_from_display(environment, 0.5)
        cull_projection = reflected_camera["projection"]
        scope_seed = incoming_camera if source is casters else source_camera
        if scope_seed is incoming_camera:
            scopes = field_scopes if casters is field_scene else base_scopes
        else:
            scopes = stage_camera_scopes(
                casters,
                scope_seed,
                1.0,
                dict(draw_cameras),
            )
        half_far_scopes = stage_camera_scopes(
            casters,
            scope_seed,
            0.5,
            dict(draw_cameras),
        )
        cached_reflections: dict[int, dict[str, Any]] = {}
        reflected_scopes: dict[Any, dict[str, Any]] = {}
        for node, scoped_camera in scopes.items():
            reflected = cached_reflections.get(id(scoped_camera))
            if reflected is None:
                projection = (
                    cull_projection
                    if scoped_camera is scope_seed
                    else half_far_scopes[node]["projection"]
                )
                reflected = reflection_render_camera(
                    scoped_camera,
                    projection,
                    reflection["plane"],
                )
                cached_reflections[id(scoped_camera)] = reflected
            reflected_scopes[node] = reflected
        reflected_plans.append(
            StageReflectionCameraPlan(
                reflection=reflection,
                source_scene=source,
                caster_scene=casters,
                source_camera=source_camera,
                cull_projection=cull_projection,
                camera=reflection_render_camera(
                    source_camera,
                    cull_projection,
                    reflection["plane"],
                ),
                scopes=scopes,
                reflected_scopes=reflected_scopes,
            )
        )
    missing: list[str] = []
    rim_plans: list[StageRimCameraPlan] = []
    for rim in stage_rim_depth_scenes(base_scene):
        source = str(rim.get("source") or "")
        if not source:
            source = "BgScene" if rim.get("scene") is base_scene else "MainScene"
        source_camera = draw_cameras.get(source)
        if source_camera is None:
            missing.append(f"Stage rim: unavailable source scene {source}")
            continue
        scope_incoming = {
            **source_camera,
            "environment": (
                environment if source == "MainScene" else source_camera["environment"]
            ),
        }
        rim_light = rim["light"]
        rim_plans.append(
            StageRimCameraPlan(
                key=str(rim["key"]),
                scene=rim["scene"],
                source=source,
                source_camera=source_camera,
                scope_incoming=scope_incoming,
                scope_cameras=stage_camera_scopes(
                    field_scene,
                    scope_incoming,
                ),
                min_diff=float(rim["min_diff"]),
                rim_mask=int(rim_light["rim_mask"]),
            )
        )
    shadow_plans: list[StageShadowCameraPlan] = []
    for shadow in stage_shadows(base_scene):
        caster = stage_shadow_caster_scene(
            shadow,
            [field_scene, base_scene],
        )
        shadow_plans.append(
            StageShadowCameraPlan(
                shadow=shadow,
                caster_scene=caster,
                caster_role=("field" if caster is field_scene else "base"),
                # Shadow lights leave source empty and use MainScene's field camera.
                source_camera=field_camera,
            )
        )
    return StagePresentationCameraPlan(
        default_camera=default_camera,
        base_camera=base_camera,
        field_camera=field_camera,
        instance_cameras=instance_cameras,
        draw_cameras=draw_cameras,
        field_scopes=field_scopes,
        base_scopes=base_scopes,
        reflections=tuple(reflected_plans),
        rims=tuple(rim_plans),
        shadows=tuple(shadow_plans),
        missing=tuple(missing),
    )


def stage_reflection_size(
    width: float,
    height: float,
    size_mode: int,
    custom_width: float | None = None,
    custom_height: float | None = None,
) -> StageReflectionSize:
    custom_w = width if custom_width is None else custom_width
    custom_h = height if custom_height is None else custom_height

    def bound(value: float) -> int:
        return max(16, min(8192, math.trunc(value)))

    if size_mode == 0:
        return StageReflectionSize(
            bound(custom_w),
            bound(custom_h),
        )
    return StageReflectionSize(
        bound(width / size_mode),
        bound(height / size_mode),
    )


def apply_stage_field_brightness(
    scene: Any,
    nodes: Sequence[Any],
    hold: StageFieldHold,
) -> int:
    """把亮度选项作为静态节点状态变更应用；动作实例保持原 delta。"""
    if hold.held is None:
        return 0
    updated = 0
    for node in nodes:
        record = node.record
        if record is None or record.id != FIELD_BRIGHTNESS_RECORD:
            continue
        index = resolve_state(node, hold.held.state, False)
        if node.state_index != index:
            set_state(node, index, True)
            for motion in node.graveyard:
                dispose = getattr(motion, "dispose", None)
                if dispose is not None:
                    dispose(node)
            node.graveyard.clear()
        behavior = STAGE_NODES.get(record.type)
        if behavior is None:
            raise StagePresentationError(
                f"Stage brightness node behavior {record.type}"
            )
        update = getattr(behavior, "update", None)
        delta = node.delta
        node.delta = 0.0
        if update is not None:
            update(node)
        node.delta = delta
        updated += 1
    return updated


def stage_presentation_registry() -> tuple[
    tuple[int, ...],
    tuple[int, ...],
]:
    """为调试/宿主核对导出当前注册的 motion 与 node type。"""
    return (
        tuple(sorted(STAGE_MOTIONS)),
        tuple(sorted(STAGE_NODES)),
    )


__all__ = [
    "FIELD_BRIGHTNESS_RECORD",
    "STAGE_SCENE_CREATE_ROLES",
    "STAGE_SCENE_ROLES",
    "StageAssetRequest",
    "StageDiagnosticsSnapshot",
    "StageDiagnosticsState",
    "StageFieldHold",
    "StageFieldOption",
    "StageFramePlan",
    "StageIndex",
    "StageIndexEntry",
    "StagePresentationCameraPlan",
    "StagePresentationClock",
    "StagePresentationError",
    "StagePresentationState",
    "StageReflectionCameraPlan",
    "StageReflectionSize",
    "StageReflectionSizing",
    "StageRimCameraPlan",
    "StageSceneRoleSpec",
    "StageShadowCameraPlan",
    "StageTextureSignals",
    "apply_stage_field_brightness",
    "bind_stage_presentation_cameras",
    "parse_stage_index",
    "select_stage_record",
    "select_stage_texture_tier",
    "stage_asset_request",
    "stage_asset_url",
    "stage_incoming_camera",
    "stage_index_http_error",
    "stage_pack_http_error",
    "stage_presentation_cameras",
    "stage_presentation_registry",
    "stage_reflection_size",
]
