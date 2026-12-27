"""落雪 ``render/frameHost.ts`` 的帧宿主语义。

本模块只负责一帧的上下文清理、背景/外置 Note 回调、pass 排序、depth snapshot
与 execution sequence，不解释具体资源或着色器。GL 目标采用与
``gpu/depthSnapshot.ts`` 结构化测试目标相同的 snake_case 方法面。
"""

from __future__ import annotations

import math
from typing import Any, TypeVar, Protocol
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Sequence

import numpy as np

from .draw_queue import (
    DEPTH_SNAPSHOT_FIRST_PASS,
    OrderedDraw,
    order_pass,
    render_pass,
)
from .gpu_depth_snapshot import DepthSnapshot, create_depth_snapshot

COLOR_BUFFER_BIT = 0x4000
DEPTH_BUFFER_BIT = 0x0100
STENCIL_BUFFER_BIT = 0x0400
SCISSOR_TEST = 0x0C11
CONTEXT_ATTRIBUTES: dict[str, bool] = {
    "alpha": False,
    "antialias": False,
    "depth": True,
    "stencil": True,
    "premultiplied_alpha": False,
}
_MAX_SAFE_INTEGER = (1 << 53) - 1
_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class SpeedOption:
    """速度下拉选项。"""

    value: str
    label: str


@dataclass(frozen=True, slots=True)
class FrameCamera:
    """一帧供背景、Stage 和 Note 读取的相机。"""

    viewport: tuple[int, int]
    camera_a: np.ndarray
    camera_b: np.ndarray
    view_projection: np.ndarray
    stage_environment: Any | None = None


@dataclass(frozen=True, slots=True)
class FrameEffectCamera:
    """Effect 所需的相机位置与上方向。"""

    position: Any
    up: Any


@dataclass(frozen=True, slots=True)
class FrameExternalInput:
    """调用外部 Note/Effect renderer 时的完整帧输入。"""

    seconds: float
    speed_row: float
    speed_multiplier: float
    playback_rate: float
    playback_epoch: int
    camera: FrameCamera
    environment: Any


@dataclass(slots=True)
class FrameDrawContext:
    """一次 pass 执行共享的绘制上下文。"""

    depth: Any | None = None


class FrameDraw(OrderedDraw, Protocol):
    """一条延迟到 pass 排序后执行的绘制。"""

    pass_index: int
    requires_depth_snapshot: bool
    source: object | None

    def draw(self, context: FrameDrawContext) -> Mapping[str, Any] | Any: ...


@dataclass(frozen=True, slots=True)
class FrameExternalFrame:
    """外部 renderer 为当前帧提交的绘制。"""

    entries: Sequence[FrameDraw]
    notes: int
    field_effects: Sequence[FrameDraw] | None = None


class FrameFieldEffects:
    """供 Stage 背景在自身 pass 中直接消费的 Field effects。"""

    def __init__(
        self,
        entries: Sequence[FrameDraw],
        draw: Callable[[FrameDraw, FrameDrawContext], int],
    ) -> None:
        self.entries = entries
        self._draw = draw

    def draw(self, entry: FrameDraw, context: FrameDrawContext) -> int:
        return self._draw(entry, context)


@dataclass(slots=True)
class FramePresentation:
    """页面与外置 renderer 共享的呈现状态。"""

    gl: Any
    canvas: Any
    _execution_sequence: Callable[[], int]
    _mark_resources_unknown: Callable[[], None]
    _mark_external_bindings_unknown: Callable[[], None]

    @property
    def execution_sequence(self) -> int:
        return self._execution_sequence()

    def mark_resources_unknown(self) -> None:
        self._mark_resources_unknown()

    def mark_external_bindings_unknown(self) -> None:
        self._mark_external_bindings_unknown()


@dataclass(frozen=True, slots=True)
class FrameRender:
    """一次 ``render`` 的计数结果。"""

    draws: int
    notes: int
    background_drawn: bool


@dataclass(frozen=True, slots=True)
class FrameHostOptions:
    """创建帧宿主的输入。"""

    canvas: Any
    environment: Any
    speed_options: Sequence[SpeedOption]
    evaluate_camera: Callable[[int, int], Any]


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
        return result if math.isfinite(result) else None
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return 0.0
    try:
        result = float(stripped)
    except ValueError:
        return None
    return result if math.isfinite(result) else None


def _check_draw(entry: FrameDraw) -> None:
    if render_pass(entry.pass_index) is None:
        raise ValueError(f"不支持的绘制 pass {entry.pass_index}")
    if type(entry.key) is not int or not 0 <= entry.key <= 0xFFFF:
        raise ValueError("绘制键必须是 0..0xffff 的整数")
    if not math.isfinite(entry.depth) or float(np.float32(entry.depth)) != entry.depth:
        raise ValueError("绘制深度必须是有限 binary32")
    if entry.requires_depth_snapshot and entry.pass_index < DEPTH_SNAPSHOT_FIRST_PASS:
        raise ValueError("深度快照只服务 pass 16 及之后")
    if not callable(getattr(entry, "draw", None)):
        raise TypeError("绘制项缺少 draw")


def _draw_count(entry: FrameDraw, context: FrameDrawContext) -> int:
    result = entry.draw(context)
    draws = (
        result.get("draws")
        if isinstance(result, Mapping)
        else getattr(result, "draws", None)
    )
    if type(draws) is not int or not 0 <= draws <= _MAX_SAFE_INTEGER:
        raise TypeError("绘制项必须同步返回绘制次数")
    return draws


class FrameHost:
    """与落雪 ``createFrameHost`` 同构的帧控制器。"""

    def __init__(self, options: FrameHostOptions) -> None:
        self.options = options
        self.canvas = options.canvas
        context_factory = getattr(self.canvas, "get_context", None)
        if context_factory is None:
            context_factory = getattr(self.canvas, "getContext", None)
        self._gl: Any = (
            context_factory("webgl2", CONTEXT_ATTRIBUTES)
            if context_factory is not None
            else None
        )
        if self._gl is None:
            raise RuntimeError("无法创建 WebGL2 上下文")

        self._sequence = 0
        self._disposed = False
        self._background: Callable[..., bool] | None = None
        self._reset_background_history = True
        self._playback_epoch = 0
        self._external: Callable[[FrameExternalInput], FrameExternalFrame] | None = None
        self._scenery: (
            Callable[[FrameCamera, float, float, float], Sequence[FrameDraw]] | None
        ) = None
        self._snapshot: DepthSnapshot | None = None
        self._presentation = FramePresentation(
            gl=self._gl,
            canvas=self.canvas,
            _execution_sequence=lambda: self._sequence,
            _mark_resources_unknown=self._mark_resources_unknown,
            _mark_external_bindings_unknown=self._mark_external_bindings_unknown,
        )

    @property
    def speed_options(self) -> Sequence[SpeedOption]:
        return self.options.speed_options

    def _live(self) -> None:
        if self._disposed:
            raise RuntimeError("FrameHost 已释放")

    def _mark_resources_unknown(self) -> None:
        self._sequence += 1

    def _mark_external_bindings_unknown(self) -> None:
        self._sequence += 1

    def _evaluate_camera(self) -> Any:
        evaluated = self.options.evaluate_camera(
            int(self.canvas.width),
            int(self.canvas.height),
        )
        viewport = getattr(evaluated, "viewport", None)
        if isinstance(viewport, tuple):
            width, height = viewport
        else:
            width = getattr(viewport, "width", self.canvas.width)
            height = getattr(viewport, "height", self.canvas.height)
        view_projection = getattr(
            evaluated,
            "view_projection",
            getattr(evaluated, "viewProjection", ()),
        )
        return evaluated, FrameCamera(
            viewport=(int(width), int(height)),
            camera_a=np.asarray(evaluated.view, dtype=np.float32),
            camera_b=np.asarray(evaluated.projection, dtype=np.float32),
            view_projection=np.asarray(view_projection, dtype=np.float32),
            stage_environment=getattr(evaluated, "stage_environment", None),
        )

    def read_camera(self) -> FrameCamera:
        self._live()
        return self._evaluate_camera()[1]

    def read_effect_camera(self) -> FrameEffectCamera:
        self._live()
        evaluated, _ = self._evaluate_camera()
        return FrameEffectCamera(evaluated.eye, evaluated.up)

    def with_presentation(self, action: Callable[[FramePresentation], _T]) -> _T:
        self._live()
        return action(self._presentation)

    def set_background_renderer(
        self,
        renderer: Callable[..., bool] | None,
    ) -> None:
        self._live()
        self._background = renderer
        self._reset_background_history = True

    def reset_background_history(self) -> None:
        self._live()
        self._playback_epoch += 1
        self._reset_background_history = True

    def set_external_note_renderer(
        self,
        renderer: Callable[[FrameExternalInput], FrameExternalFrame] | None,
    ) -> None:
        self._live()
        if renderer is not None and not callable(renderer):
            raise TypeError("External note renderer must be synchronous")
        self._external = renderer

    def set_scenery(
        self,
        scenery: (
            Callable[[FrameCamera, float, float, float], Sequence[FrameDraw]] | None
        ),
    ) -> None:
        self._live()
        if scenery is not None and not callable(scenery):
            raise TypeError("scenery must be callable or None")
        self._scenery = scenery

    def _clear_frame(self) -> None:
        gl = self._gl
        gl.disable(SCISSOR_TEST)
        gl.color_mask(True, True, True, True)
        gl.clear_color(0.0, 0.0, 0.0, 0.0)
        gl.clear(COLOR_BUFFER_BIT)
        gl.viewport(0, 0, int(self.canvas.width), int(self.canvas.height))
        gl.disable(SCISSOR_TEST)
        gl.depth_mask(True)
        gl.clear_depth(1.0)
        gl.stencil_mask(0xFF)
        gl.clear_stencil(0)
        gl.clear(DEPTH_BUFFER_BIT | STENCIL_BUFFER_BIT)

    def _run_passes(self, entries: Sequence[FrameDraw]) -> int:
        by_pass: dict[int, list[FrameDraw]] = {}
        for entry in entries:
            _check_draw(entry)
            by_pass.setdefault(entry.pass_index, []).append(entry)

        snapshot_needed = any(
            entry.requires_depth_snapshot is True for entry in entries
        )
        context = FrameDrawContext()
        draws = 0
        previous: object | None = None
        for pass_index in sorted(by_pass):
            if (
                snapshot_needed
                and context.depth is None
                and pass_index >= DEPTH_SNAPSHOT_FIRST_PASS
            ):
                self._snapshot = self._snapshot or create_depth_snapshot(self._gl)
                self._snapshot.capture()
                context.depth = self._snapshot.binding
                previous = None
            pass_info = render_pass(pass_index)
            assert pass_info is not None
            for entry in order_pass(by_pass[pass_index], pass_info.sort_mode):
                if entry.source is None or entry.source is not previous:
                    self._sequence += 1
                previous = entry.source
                draws += _draw_count(entry, context)
        return draws

    def render(
        self,
        seconds: float,
        speed_row: float,
        chart_seconds: float | None = None,
        speed_multiplier: float = 1,
        playback_rate: float = 1,
    ) -> FrameRender:
        self._live()
        if chart_seconds is None:
            chart_seconds = seconds
        seconds_number = _number(seconds)
        chart_seconds_number = _number(chart_seconds)
        speed_number = _number(speed_row)
        if seconds_number is None or seconds_number < 0:
            raise ValueError("预览音乐时间无效")
        if chart_seconds_number is None:
            raise ValueError("预览谱面时间无效")
        if speed_number is None or not any(
            _number(option.value) == speed_number
            for option in self.options.speed_options
        ):
            raise ValueError("预览流速选项无效")

        self._clear_frame()
        camera = self._evaluate_camera()[1]
        frame: FrameExternalFrame | None = None
        if self._external is not None:
            frame = self._external(
                FrameExternalInput(
                    seconds=chart_seconds_number,
                    speed_row=speed_number,
                    speed_multiplier=speed_multiplier,
                    playback_rate=playback_rate,
                    playback_epoch=self._playback_epoch,
                    camera=camera,
                    environment=self.options.environment,
                )
            )
            if (
                frame is None
                or isinstance(frame.entries, (str, bytes))
                or not isinstance(frame.entries, Sequence)
                or type(frame.notes) is not int
                or not 0 <= frame.notes <= _MAX_SAFE_INTEGER
            ):
                raise TypeError("外置帧无效")
            self._sequence += 1

        remaining_effects = frame.field_effects if frame is not None else None
        field_effect_draws = 0

        def take_field_effects() -> FrameFieldEffects | None:
            nonlocal field_effect_draws, remaining_effects
            entries = remaining_effects
            if not entries:
                return None
            for entry in entries:
                _check_draw(entry)
            remaining_effects = None

            def draw(entry: FrameDraw, context: FrameDrawContext) -> int:
                nonlocal field_effect_draws
                self._sequence += 1
                count = _draw_count(entry, context)
                field_effect_draws += count
                return count

            return FrameFieldEffects(entries, draw)

        background_drawn = False
        if self._background is not None:
            background_drawn = (
                self._background(
                    seconds_number,
                    self._presentation,
                    self._reset_background_history,
                    take_field_effects,
                )
                is True
            )
        if background_drawn:
            self._reset_background_history = False

        entries: list[FrameDraw] = []
        if self._scenery is not None:
            entries.extend(
                self._scenery(
                    camera,
                    chart_seconds_number,
                    speed_number,
                    speed_multiplier,
                )
            )
        if frame is not None:
            entries.extend(frame.entries)
        if remaining_effects:
            entries.extend(remaining_effects)

        return FrameRender(
            draws=field_effect_draws + self._run_passes(entries),
            notes=frame.notes if frame is not None else 0,
            background_drawn=background_drawn,
        )

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._background = None
        self._external = None
        self._scenery = None
        if self._snapshot is not None:
            self._snapshot.dispose()
        self._snapshot = None


def create_frame_host(options: FrameHostOptions) -> FrameHost:
    """创建帧宿主。"""
    return FrameHost(options)


__all__ = [
    "COLOR_BUFFER_BIT",
    "CONTEXT_ATTRIBUTES",
    "DEPTH_BUFFER_BIT",
    "SCISSOR_TEST",
    "STENCIL_BUFFER_BIT",
    "FrameCamera",
    "FrameDraw",
    "FrameDrawContext",
    "FrameEffectCamera",
    "FrameExternalFrame",
    "FrameExternalInput",
    "FrameFieldEffects",
    "FrameHost",
    "FrameHostOptions",
    "FramePresentation",
    "FrameRender",
    "SpeedOption",
    "create_frame_host",
]
