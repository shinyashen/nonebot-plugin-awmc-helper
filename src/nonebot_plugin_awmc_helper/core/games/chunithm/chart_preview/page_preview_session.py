"""落雪页面 ``runtime/session.ts`` 的 Python 异步会话状态机。

浏览器 DOM、Worker、WebGL 和 AudioContext 均由调用方注入端口；本模块保留初始化、
取消、时钟、scrub、FPS 节流、隐藏页轮询与 B timing supersede 的完整状态语义。
"""

from __future__ import annotations

import math
import time
import asyncio
import inspect
from typing import Any
from dataclasses import field, dataclass
from collections.abc import Mapping, Callable

from .abort import (
    AbortError,
    AbortController,
    throw_if_aborted,
    create_abort_scope,
)
from .chart_load import LoadChartOptions, open_chart_session
from .chart_input import load_chart_input as default_load_chart_input
from .play_player import PlayerOptions
from .page_options import (
    JUDGE_TIMING_OPTIONS,
    JUDGE_DISPLAY_OPTIONS,
    JUDGE_POSITION_OPTIONS,
    DEFAULT_JUDGE_TIMING_ROW,
    DEFAULT_JUDGE_DISPLAY_ROW,
    DEFAULT_JUDGE_POSITION_ROW,
)
from .play_session import create_play_session
from .preview_live_state import (
    PreviewLiveState,
    PreviewFrameStats,
    create_preview_live_state,
)
from .lxchu_note_visibility import step_for_seconds
from ....render.chunithm_chart_video.play_timing import (
    PLAY_TIMING_OPTIONS,
    DEFAULT_PLAY_TIMING_ROW,
    play_timing_seconds,
)

HIDDEN_POLL_MILLISECONDS = 100
MAX_BIND_DIFFICULTY = 3
LIVE_SLACK_STEPS = 60

RESULT_TEXT = {
    "critical": (0, 8, 9),
    "justice": (1, 2, 3),
    "attack": (4, 5, 6),
    "miss": 7,
    "timing_only": (12, 10, 11),
}


class PreviewSessionRangeError(ValueError):
    name = "RangeError"


def _seconds_for_step(step: int) -> float:
    return step / 120.0


def _attr(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        try:
            return getattr(value, name)
        except AttributeError:
            continue
    return default


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _resolve_factory(value: Any) -> Any:
    if not callable(value):
        return value
    return await _maybe_await(value())


def _call(value: Any, name: str, *args: Any) -> Any:
    callback = _attr(value, name)
    if callable(callback):
        return callback(*args)
    return None


@dataclass(slots=True)
class PreviewWarmState:
    playing: bool
    busy: bool
    blocked_until: float


@dataclass(frozen=True, slots=True)
class LoopRange:
    start: float
    end: float


@dataclass(frozen=True, slots=True)
class PlaySettings:
    input_device: str
    key_bindings: Any = None
    ground_height: int = 17
    flick_needs_motion: bool = True

    @property
    def inputDevice(self) -> str:
        return self.input_device

    @property
    def keyBindings(self) -> Any:
        return self.key_bindings

    @property
    def groundHeight(self) -> int:
        return self.ground_height

    @property
    def flickNeedsMotion(self) -> bool:
        return self.flick_needs_motion


@dataclass(frozen=True, slots=True)
class NoteHostRequest:
    session: "PagePreviewSession"
    canvas: Any
    field: Any
    scene: Any
    speed_row: int
    chart: Any
    first: Any
    session_worker: Any
    take_pack: Callable[[], Any]
    effects: Any
    judge_position_offset: Callable[[], float]
    critical_display_row: Callable[[], int]
    base: str
    signal: Any
    on_change: Callable[[], None]
    live: Callable[[Any], Any]
    live_effects: Callable[[], Any]

    @property
    def speedRow(self) -> int:
        return self.speed_row

    @property
    def takePack(self) -> Callable[[], Any]:
        return self.take_pack

    @property
    def judgePositionOffset(self) -> Callable[[], float]:
        return self.judge_position_offset

    @property
    def criticalDisplayRow(self) -> Callable[[], int]:
        return self.critical_display_row

    @property
    def onChange(self) -> Callable[[], None]:
        return self.on_change

    @property
    def liveEffects(self) -> Callable[[], Any]:
        return self.live_effects


@dataclass(slots=True)
class PreviewSessionOptions:
    asset_base: str
    music_id: int
    initial_seconds: float
    ui: Any
    live: PreviewLiveState = field(default_factory=create_preview_live_state)
    canvas: Any = None
    canvas_width: int = 640
    canvas_height: int = 360
    difficulty: int | None = None
    initial_speed_row: int | None = None
    playback_speed: float = 1.0
    always_keep_hi_speed: bool = False
    initial_play_timing_row: int | None = None
    initial_judge_timing_row: int | None = None
    initial_judge_position_row: int | None = None
    initial_critical_display_row: int | None = None
    mirror: bool = False
    initial_wall_raw_id: int | None = None
    initial_divider_row: int | None = None
    resolution: Any = "auto"
    fps_limit: float = 0.0
    music_offset: float = 0.0
    sound_offset: float = 0.0
    music_volume: float = 0.8
    sound_volume: float = 0.6
    field_mask_presentation: str | None = None
    prepare_presentation: Callable[..., Any] | None = None
    set_controls: Callable[[Any], None] | None = None
    load_chart_input: Callable[..., Any] = default_load_chart_input
    open_chart_session: Callable[[Any], Any] | None = None
    load_field_pack: Callable[..., Any] | None = None
    create_frame_host: Callable[..., Any] | None = None
    create_note_host: Callable[..., Any] | None = None
    create_field: Callable[..., Any] | None = None
    create_hud: Callable[..., Any] | None = None
    load_effects: Callable[..., Any] | None = None
    create_audio: Callable[..., Any] | None = None
    create_overview: Callable[..., Any] | None = None
    now_ms: Callable[[], float] = lambda: time.perf_counter() * 1000.0
    request_frame: Callable[[Callable[[float], None]], Any] | None = None
    cancel_frame: Callable[[Any], None] | None = None
    set_interval: Callable[[Callable[[], None], int], Any] | None = None
    clear_interval: Callable[[Any], None] | None = None
    visibility_state: Callable[[], str] = lambda: "visible"
    subscribe_visibility: Callable[[Callable[[], None]], Callable[[], None]] | None = (
        None
    )
    viewport: Any = None


class _NullViewport:
    def select_resolution(self, value: Any) -> None:
        return None

    def resize(self) -> None:
        return None

    def apply(self) -> None:
        return None

    def dispose(self) -> None:
        return None


class _NullHud:
    scrolling = False

    def draw(self, _step: int, _text_seconds: float) -> None:
        return None

    def replace_chart(self, _song: Any, _timeline: Any) -> None:
        return None

    def read_values_from(self, _play: Any) -> None:
        return None

    def select_speed(self, _row: int) -> None:
        return None

    def select_mirror(self, _mirror: bool) -> None:
        return None

    def dispose(self) -> None:
        return None


class _NullFrameHost:
    speed_options: tuple[dict[str, str], ...] = (
        {"value": "0", "label": "1"},
        {"value": "28", "label": "8"},
    )

    def render(self, *_args: Any) -> Any:
        return None

    def reset_background_history(self) -> None:
        return None

    def set_scenery(self, _value: Any) -> None:
        return None

    def dispose(self) -> None:
        return None


class _NullFieldPack:
    dividers = type(
        "Dividers",
        (),
        {
            "rows": (
                {"value": "0", "label": "关闭"},
                {"value": "2", "label": "4 分割"},
            ),
            "default_row": 2,
            "default_color": 8,
        },
    )()
    wall = type(
        "Wall",
        (),
        {"positions": ({"raw_id": 0, "number": 1},)},
    )()


class PagePreviewSession:
    def __init__(self, options: PreviewSessionOptions) -> None:
        self.options = options
        self.ui = options.ui
        self.live = options.live
        self._lifetime = AbortController()
        self._valid = lambda: not self._lifetime.signal.aborted
        # 上游直接调用全局 performance.now；注入端口保持可替换，便于宿主换时钟。
        self._now = lambda: options.now_ms()

        judge_position = (
            DEFAULT_JUDGE_POSITION_ROW
            if options.initial_judge_position_row is None
            else int(options.initial_judge_position_row)
        )
        if not 0 <= judge_position < len(JUDGE_POSITION_OPTIONS):
            raise PreviewSessionRangeError("Invalid initial judge position option")
        critical_display = (
            DEFAULT_JUDGE_DISPLAY_ROW
            if options.initial_critical_display_row is None
            else int(options.initial_critical_display_row)
        )
        if not 0 <= critical_display < len(JUDGE_DISPLAY_OPTIONS):
            raise PreviewSessionRangeError("Invalid initial critical display option")

        self._judge_position_row = judge_position
        self._critical_display_row = critical_display
        self._judge_timing_row = (
            DEFAULT_JUDGE_TIMING_ROW
            if options.initial_judge_timing_row is None
            else int(options.initial_judge_timing_row)
        )
        self._applied_judge_timing_row = self._judge_timing_row
        self._play_timing_row = (
            DEFAULT_PLAY_TIMING_ROW
            if options.initial_play_timing_row is None
            else int(options.initial_play_timing_row)
        )
        self._play_timing = play_timing_seconds(self._play_timing_row)

        self._frame_host: Any = None
        self._field: Any = None
        self._notes: Any = None
        self._chart_session: Any = None
        self._chart_input: Any = None
        self._effect_host: Any = None
        self._hud: Any = None
        self._hud_started_at = 0.0
        self._music: Any = None
        self._audio: Any = None
        self._release_presentation: Callable[[], None] | None = None
        self._requested_difficulty = options.difficulty
        self._requested_chart_seconds = options.initial_seconds
        self._pending_difficulty = False
        self._changing_difficulty = False
        self._change_revision = 0
        self._change_controller: AbortController | None = None
        self._timing_controller: AbortController | None = None
        self._speed_row = 0
        self._mirror = bool(options.mirror)
        self._playback_speed = float(options.playback_speed)
        self._audible_rate = self._playback_speed
        self._always_keep_hi_speed = bool(options.always_keep_hi_speed)
        self._wall_raw_id = 0
        self._divider_row = (
            2
            if options.initial_divider_row is None
            else int(options.initial_divider_row)
        )
        self._divider_color = 0
        self._divider_options: Any = None
        self._duration_seconds = math.inf
        self._seconds = float(options.initial_seconds)
        self._play_mode = False
        self._surface: Any = None
        self._calibration_tap: Callable[[float], None] | None = None
        self._play: Any = None
        self._light_writer: Callable[[Any], None] | None = None
        self._slider_lights: Any = None
        self._browser_controls: Any = None
        self._live_input: dict[str, Any] | None = None
        self._clock = {
            "performance": 0.0,
            "seconds": 0.0,
            "rate": 1.0,
            "playing": False,
        }
        self._input_timer: Any = None
        self._play_settings: PlaySettings | None = None
        self._desired_playing = False
        self._loop_range: LoopRange | None = None
        self._scrubbing: dict[str, Any] | None = None
        self._frame: Any = None
        self._hidden_timer: Any = None
        self._fps_limit = float(options.fps_limit)
        self._next_draw_time = 0.0
        self._ready = False
        self._capturing = False
        self._warm_state = PreviewWarmState(False, True, 0.0)
        self._previous_frame_time = 0.0
        self._display_interval = 1000.0 / 60.0
        self._fps_sample_start: float | None = None
        self._rendered_frames = 0
        self._frame_callbacks = 0
        self._frame_work_ms = 0.0
        self._maximum_frame_work_ms = 0.0
        self._visibility_unsubscribe: Callable[[], None] | None = None
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        self._viewport = options.viewport or _NullViewport()
        self._init_task: asyncio.Task[None] | None = None
        self._ready_event = asyncio.Event()
        self._init_future: asyncio.Future[None] | None = None
        self._disposed = False

        self._ui("set_status", "loading")
        self._ui("set_error", None)
        self._ui("set_playing", False)
        self._ui("set_seeking", False)
        self.live.set_seconds(self._seconds)
        if options.subscribe_visibility is not None:
            self._visibility_unsubscribe = options.subscribe_visibility(
                self._visibility_changed
            )
        if options.set_controls is not None:
            options.set_controls(self)

    # ---- helpers -----------------------------------------------------

    def _ui(self, name: str, *args: Any) -> None:
        aliases = {
            "set_status": ("set_status", "setStatus"),
            "set_error": ("set_error", "setError"),
            "set_playing": ("set_playing", "setPlaying"),
            "set_seeking": ("set_seeking", "setSeeking"),
            "set_live_sounds_muted": (
                "set_live_sounds_muted",
                "setLiveSoundsMuted",
            ),
            "set_changing_difficulty": (
                "set_changing_difficulty",
                "setChangingDifficulty",
            ),
            "set_duration_seconds": (
                "set_duration_seconds",
                "setDurationSeconds",
            ),
            "set_speed_options": ("set_speed_options", "setSpeedOptions"),
            "set_speed_value": ("set_speed_value", "setSpeedValue"),
            "set_play_timing_value": (
                "set_play_timing_value",
                "setPlayTimingValue",
            ),
            "set_judge_timing_value": (
                "set_judge_timing_value",
                "setJudgeTimingValue",
            ),
            "set_judge_position_value": (
                "set_judge_position_value",
                "setJudgePositionValue",
            ),
            "set_critical_display_value": (
                "set_critical_display_value",
                "setCriticalDisplayValue",
            ),
            "set_field_wall_options": (
                "set_field_wall_options",
                "setFieldWallOptions",
            ),
            "set_field_wall_value": (
                "set_field_wall_value",
                "setFieldWallValue",
            ),
            "set_divider_options": (
                "set_divider_options",
                "setDividerOptions",
            ),
            "set_divider_value": ("set_divider_value", "setDividerValue"),
            "set_difficulty_options": (
                "set_difficulty_options",
                "setDifficultyOptions",
            ),
            "set_difficulty_value": (
                "set_difficulty_value",
                "setDifficultyValue",
            ),
        }.get(name, (name,))
        callback = _attr(self.ui, *aliases)
        if callable(callback):
            callback(*args)

    def _start_task(self, awaitable: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(_maybe_await(awaitable))
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)
        return task

    def start(self) -> None:
        if self._init_task is None and not self._disposed:
            loop = asyncio.get_running_loop()
            self._init_future = loop.create_future()
            self._init_task = asyncio.create_task(self._initialize())

    async def wait_ready(self) -> None:
        self.start()
        await self._ready_event.wait()
        if (
            self._init_future is not None
            and self._init_future.done()
            and not self._init_future.cancelled()
        ):
            self._init_future.result()

    async def settle(self) -> None:
        """等待当前已排队的异步初始化/激活任务推进一轮。"""
        for _ in range(4):
            if self._pending_tasks:
                await asyncio.gather(
                    *tuple(self._pending_tasks),
                    return_exceptions=True,
                )
            await asyncio.sleep(0)

    def _request_frame_default(
        self,
        callback: Callable[[float], None],
    ) -> asyncio.Handle:
        return asyncio.get_running_loop().call_soon(lambda: callback(self._now()))

    def _cancel_frame_default(self, frame: Any) -> None:
        if hasattr(frame, "cancel"):
            frame.cancel()
        elif callable(self.options.cancel_frame):
            self.options.cancel_frame(frame)

    def _request(self, redraw: bool = True) -> None:
        if redraw:
            self._next_draw_time = 0.0
        if not self._valid() or self._frame is not None or self._capturing:
            return
        request = self.options.request_frame or self._request_frame_default
        self._frame = request(self._tick)

    def _cancel_input_wake(self) -> None:
        if self._input_timer is not None:
            clear = self.options.clear_interval
            if clear is not None:
                clear(self._input_timer)
            elif hasattr(self._input_timer, "cancel"):
                self._input_timer.cancel()
            self._input_timer = None

    def _reset_fps(self) -> None:
        self._fps_sample_start = None
        self._rendered_frames = 0
        self._frame_callbacks = 0
        self._frame_work_ms = 0.0
        self._maximum_frame_work_ms = 0.0
        self.live.set_frame_stats(None)

    def _read_warm_state(self) -> PreviewWarmState:
        self._warm_state = PreviewWarmState(
            playing=self._desired_playing,
            busy=(
                not self._ready
                or self._capturing
                or self._changing_difficulty
                or self._scrubbing is not None
                or self.visibility == "hidden"
            ),
            blocked_until=self._warm_state.blocked_until,
        )
        return self._warm_state

    def _draw(
        self,
        at: float,
        text_seconds: float | None = None,
    ) -> None:
        if self._frame_host is None:
            return
        _call(self._viewport, "apply")
        note_duration = _attr(
            self._notes,
            "timeline",
            default=None,
        )
        fallback_duration = _attr(
            note_duration,
            "duration",
            default=math.inf,
        )
        limit = (
            self._duration_seconds
            if math.isfinite(self._duration_seconds)
            else fallback_duration
        )
        clamped = max(0.0, min(at, float(limit)))
        chart_seconds = clamped - self._play_timing
        _call(
            self._frame_host,
            "render",
            clamped,
            self._speed_row,
            chart_seconds,
            (1.0 / self._audible_rate) if self._always_keep_hi_speed else 1.0,
            self._audible_rate,
        )
        if text_seconds is None:
            text_seconds = (self._now() - self._hud_started_at) / 1000.0
        _call(
            self._hud,
            "draw",
            step_for_seconds(chart_seconds),
            text_seconds,
        )
        self.live.set_seconds(clamped)

    def _present(self, at: float) -> None:
        if self.visibility == "hidden":
            return
        self._draw(at)
        if not self._desired_playing:
            self._reset_fps()
            return
        self._rendered_frames += 1

    def _play_step(self, at: float) -> int:
        return step_for_seconds(at - self._play_timing)

    def _read_input_clock(self, state: Any) -> None:
        position = state.position
        playing = (
            bool(state.intended_playing)
            and position.phase == "playing"
            and state.requested_seconds is None
        )
        if playing and not self._clock["playing"]:
            self._sync_browser_controls()
        self._clock["performance"] = position.performance_time
        self._clock["seconds"] = position.buffer_seconds
        self._clock["rate"] = position.playback_rate
        self._clock["playing"] = playing

    def _input_seconds(self, timestamp_ms: float) -> float:
        return (
            self._clock["seconds"]
            + ((timestamp_ms - self._clock["performance"]) / 1000.0)
            * self._clock["rate"]
            - self._play_timing
        )

    def _sync_browser_controls(self) -> None:
        play = self._play
        if (
            play is not None
            and getattr(play, "playing", False)
            and self._surface is None
        ):
            seed = _attr(self._browser_controls, "snapshot")
            if callable(seed):
                play.seed_controls(seed())

    def _wake_for_input(self) -> None:
        if self._play is None:
            return
        step = getattr(self._play, "pending_input_step", None)
        if (
            step is None
            or self._input_timer is not None
            or not self._clock["playing"]
            or not self._desired_playing
        ):
            return
        seconds_left = _seconds_for_step(step) - self._input_seconds(self._now())
        delay_ms = max(
            0,
            math.ceil((seconds_left * 1000.0) / self._clock["rate"]),
        )
        setter = self.options.set_interval
        callback = self._flush_input
        if setter is not None:
            # 单次唤醒复用 interval 端口；回调会自动清空自身。
            self._input_timer = setter(callback, delay_ms)
        else:
            handle = asyncio.get_running_loop().call_later(
                delay_ms / 1000.0,
                callback,
            )
            self._input_timer = handle

    def _flush_input(self) -> None:
        self._input_timer = None
        if (
            self._play is None
            or not getattr(self._play, "playing", False)
            or getattr(self._play, "pending_input_step", None) is None
            or not self._desired_playing
            or self._audio is None
            or not bool(_attr(self._audio, "running"))
            or self._music is None
        ):
            return
        try:
            state = self._music.poll()
            self._read_input_clock(state)
            if not self._clock["playing"] or state.transitioning:
                return
            at = state.position.buffer_seconds
            limit = (
                self._loop_range.end
                if self._loop_range is not None
                else self._duration_seconds
            )
            if at >= limit:
                return
            self._audio.update_sfx(
                state,
                self._play_timing,
                True,
            )
            self._play.advance(self._play_step(at))
            self._wake_for_input()
        except BaseException as cause:
            from ....render.chunithm_chart_video.audio_music import (
                is_music_output_pending,
            )

            if not is_music_output_pending(cause):
                self._fail(cause)

    def _restart_play_at(self, at: float) -> None:
        self._cancel_input_wake()
        self._clock["playing"] = False
        if self._slider_lights is not None:
            _call(self._slider_lights, "reset")
        if self._play is not None:
            self._play.restart(self._play_step(at))

    def _result_text(self, judgment: Any) -> int | None:
        grade = int(judgment.grade)
        timing = (
            0 if not judgment.timing or grade == 4 else 1 if judgment.timing < 0 else 2
        )
        if grade == 0:
            return int(RESULT_TEXT["miss"])
        if grade == 1:
            return int(RESULT_TEXT["attack"][timing])
        if grade == 2:
            return int(RESULT_TEXT["justice"][timing])
        state = (
            RESULT_TEXT["critical"][0],
            RESULT_TEXT["critical"][timing],
            RESULT_TEXT["timing_only"][timing],
        )[self._critical_display_row]
        return None if state == RESULT_TEXT["timing_only"][0] else int(state)

    def _live_for(self, chart: Any) -> Any:
        self._cancel_input_wake()
        requested = self._live_input or {
            "chart": self._chart_input,
            "judge": self._applied_judge_timing_row,
        }
        if self._slider_lights is not None:
            _call(self._slider_lights, "reset")
        audio = self._audio
        next_play = create_play_session(
            {
                "chart": chart,
                "config": _attr(requested["chart"], "config"),
                "difficulty": min(
                    int(_attr(requested["chart"], "difficulty", default=3)),
                    MAX_BIND_DIFFICULTY,
                ),
                "judge_timing_row": requested["judge"],
                "sounds": lambda: _attr(audio, "live_sounds", default=None),
                "slider_lights": self._slider_lights,
                "text": self._result_text,
                "options": lambda: PlayerOptions(
                    surface=self._surface,
                    touch_mode=(
                        self._play_settings is not None
                        and self._play_settings.input_device == "touch"
                    ),
                    flick_needs_motion=(
                        self._play_settings is None
                        or self._play_settings.input_device != "touch"
                        or self._play_settings.flick_needs_motion
                    ),
                ),
            }
        )
        if (
            self._mirror != bool(_attr(requested["chart"], "mirror", default=False))
            and _attr(chart, "mirrored", default=None) is not None
        ):
            next_play.select_score(
                _attr(_attr(chart, "mirrored"), "score"),
                0,
            )
        next_play.stats.subscribe(
            lambda: self.live.set_play_stats(
                next_play.stats.get_snapshot()
                if getattr(next_play, "playing", False)
                else None
            )
        )
        self._play = next_play
        if self._play_mode:
            next_play.set_playing(True, self._play_step(self._seconds))
            self._sync_browser_controls()
            _call(
                self._hud,
                "read_values_from",
                next_play.hud_values,
            )
        return next_play.live

    # ---- lifecycle ---------------------------------------------------

    def _default_open_session(self, chart: Any) -> Any:
        if self.options.open_chart_session is not None:
            return self.options.open_chart_session(chart)
        return open_chart_session(
            _attr(chart, "bytes"),
            LoadChartOptions(
                difficulty=int(_attr(chart, "difficulty", default=3)),
                mirror=bool(_attr(chart, "mirror", default=False)),
                musicId=int(
                    _attr(
                        chart,
                        "music_id",
                        "musicId",
                        default=self.options.music_id,
                    )
                ),
                config=_attr(chart, "config", default=b""),
                includeMirror=True,
            ),
        )

    async def _load_chart_task(self) -> Any:
        loader = self.options.load_chart_input
        try:
            value = loader(
                asset_base=self.options.asset_base,
                music_id=self.options.music_id,
                difficulty=self.options.difficulty,
                mirror=self.options.mirror,
                signal=self._lifetime.signal,
            )
        except TypeError:
            value = loader()
        return await _maybe_await(value)

    async def _compute_first(
        self,
        chart: Any,
        initial_row: int,
    ) -> Any:
        if not self._valid():
            raise AbortError("The page was left")
        worker = self._default_open_session(chart)
        self._chart_session = worker
        try:
            compute = _attr(worker, "compute")
            return await _maybe_await(
                compute(
                    initial_row,
                    self._lifetime.signal,
                    self._judge_timing_row,
                )
            )
        finally:
            _call(worker, "dispose")
            self._chart_session = None

    def _make_field_pack(self) -> Any:
        loader = self.options.load_field_pack
        if loader is None:
            return _NullFieldPack()
        return loader(self.options.asset_base, self._lifetime.signal)

    def _make_frame_host(self, field_pack: Any) -> Any:
        if self.options.create_frame_host is not None:
            return self.options.create_frame_host(self, field_pack)
        return _NullFrameHost()

    def _make_audio(self) -> Any:
        if self.options.create_audio is None:
            raise RuntimeError("create_audio factory is required")
        return self.options.create_audio(self)

    async def _music_ready(self, audio: Any) -> Any:
        ready = _attr(audio, "ready")
        if callable(ready):
            ready = ready()
        if inspect.isawaitable(ready):
            ready = await ready
        if ready is not None:
            return ready
        return _attr(audio, "music")

    def _forward_task(self, awaitable: Any, name: str) -> asyncio.Future[Any]:
        outer: asyncio.Future[Any] = asyncio.get_running_loop().create_future()

        async def run() -> None:
            try:
                value = await _maybe_await(awaitable)
            except BaseException as exc:
                if not outer.done():
                    outer.set_exception(exc)
            else:
                if not outer.done():
                    outer.set_result(value)

        self._start_task(run())
        return outer

    async def _initialize(self) -> None:
        assert self._init_future is not None
        try:
            initial_row = (
                28
                if self.options.initial_speed_row is None
                else int(self.options.initial_speed_row)
            )
            chart_ready = self._start_task(self._load_chart_task())

            async def update_difficulty() -> None:
                try:
                    chart = await chart_ready
                except BaseException:
                    return
                if not self._valid():
                    return
                self._ui(
                    "set_difficulty_options",
                    _attr(chart, "difficulties", default=()),
                )
                self._ui(
                    "set_difficulty_value",
                    str(_attr(chart, "difficulty", default="")),
                )

            self._start_task(update_difficulty())

            async def compute_first_task() -> Any:
                chart = await chart_ready
                return await self._compute_first(chart, initial_row)

            first_ready = self._start_task(compute_first_task())
            field_ready = self._start_task(_maybe_await(self._make_field_pack()))
            audio = await _maybe_await(self._make_audio())
            self._audio = audio
            music_ready = self._start_task(self._music_ready(audio))

            field_pack = await field_ready
            if not self._valid():
                return
            dividers = _attr(field_pack, "dividers", default=_NullFieldPack().dividers)
            rows = _attr(dividers, "rows", default=()) or ()
            self._divider_options = field_pack
            divider_row = (
                self._divider_row
                if self.options.initial_divider_row is not None
                else int(_attr(dividers, "default_row", default=2))
            )
            if not any(
                int(_attr(row, "value", default=-1)) == divider_row for row in rows
            ):
                raise PreviewSessionRangeError("Invalid initial field divider option")
            self._divider_row = divider_row
            self._divider_color = int(_attr(dividers, "default_color", default=0))
            if self._slider_lights is not None:
                _call(
                    self._slider_lights,
                    "select_divider",
                    divider_row,
                )
            frame_host = await _maybe_await(self._make_frame_host(field_pack))
            self._frame_host = frame_host
            wall = _attr(field_pack, "wall", default=None)
            wall_positions = _attr(wall, "positions", default=()) or ()
            self._wall_raw_id = (
                0
                if self.options.initial_wall_raw_id is None
                else int(self.options.initial_wall_raw_id)
            )

            stage_future: asyncio.Future[Any] | None = None
            duration_future: asyncio.Future[Any] | None = None
            if self.options.prepare_presentation is not None:
                stage_future = asyncio.get_running_loop().create_future()
                duration_future = asyncio.get_running_loop().create_future()

                def set_divider_color(color: int) -> None:
                    self._divider_color = int(color)
                    self._request()

                prepared = self.options.prepare_presentation(
                    frame_host,
                    stage_future,
                    self._lifetime.signal,
                    set_divider_color,
                    duration_future,
                    self._read_warm_state,
                )

                async def finish_prepare() -> None:
                    try:
                        release = await _maybe_await(prepared)
                    except BaseException as exc:
                        self._fail(exc)
                        return
                    if not self._valid():
                        release()
                    else:
                        self._release_presentation = release
                        self._request()

                self._start_task(finish_prepare())

            speed_options = (
                _attr(
                    frame_host,
                    "speed_options",
                    "speedOptions",
                    default=(),
                )
                or ()
            )
            self._ui("set_speed_options", speed_options)
            selected = next(
                (
                    option
                    for option in speed_options
                    if int(_attr(option, "value", default=-1)) == initial_row
                ),
                None,
            )
            if selected is None:
                raise PreviewSessionRangeError(
                    "speedRow is outside the scene's option rows"
                )
            self._speed_row = initial_row
            self._ui(
                "set_speed_value",
                _attr(selected, "value"),
            )
            self._ui(
                "set_play_timing_value",
                str(self._play_timing_row),
            )
            self._ui(
                "set_judge_timing_value",
                str(self._judge_timing_row),
            )
            self._ui(
                "set_judge_position_value",
                str(self._judge_position_row),
            )
            self._ui(
                "set_critical_display_value",
                str(self._critical_display_row),
            )
            self._ui(
                "set_field_wall_options",
                [
                    {
                        "value": str(
                            _attr(
                                item,
                                "raw_id",
                                "rawId",
                            )
                        ),
                        "label": str(_attr(item, "number")),
                    }
                    for item in wall_positions
                ],
            )
            self._ui(
                "set_field_wall_value",
                str(self._wall_raw_id),
            )
            self._ui(
                "set_divider_options",
                [dict(row) for row in rows],
            )
            self._ui(
                "set_divider_value",
                str(self._divider_row),
            )
            if not self._valid():
                return

            effects_task: asyncio.Task[Any] | None = None
            if self.options.load_effects is not None:
                effects_task = self._start_task(
                    self.options.load_effects(
                        self,
                        chart_ready,
                        first_ready,
                        frame_host,
                    )
                )

            chart = await chart_ready
            if not self._valid():
                return
            if stage_future is not None and not stage_future.done():
                stage_future.set_result(_attr(chart, "stage", default=None))
            self._live_input = {
                "chart": chart,
                "judge": self._judge_timing_row,
            }
            if self.options.create_note_host is None:
                raise RuntimeError("create_note_host factory is required")
            note_host = await _maybe_await(
                self.options.create_note_host(
                    NoteHostRequest(
                        session=self,
                        canvas=self.options.canvas,
                        field=field_pack,
                        scene=frame_host,
                        speed_row=self._speed_row,
                        chart=chart,
                        first=first_ready,
                        session_worker=self._chart_session,
                        take_pack=lambda: None,
                        effects=effects_task,
                        judge_position_offset=lambda: float(
                            JUDGE_POSITION_OPTIONS[self._judge_position_row].offset
                        ),
                        critical_display_row=lambda: self._critical_display_row,
                        base=self.options.asset_base,
                        signal=self._lifetime.signal,
                        on_change=self._request,
                        live=self._live_for,
                        live_effects=lambda: (
                            getattr(self._play, "effects", None)
                            if not self._capturing
                            and self._play is not None
                            and getattr(self._play, "playing", False)
                            else None
                        ),
                    )
                )
            )
            if not self._valid():
                _call(note_host, "dispose")
                return
            self._notes = note_host
            if self._play_mode:
                _call(note_host, "set_live_slack", LIVE_SLACK_STEPS)
            if self._mirror != bool(self.options.mirror):
                _call(note_host, "select_mirror", self._mirror)
            if self.options.create_overview is not None:
                overview = self.options.create_overview(
                    _attr(note_host, "timeline"),
                    _attr(note_host, "score"),
                )
            else:
                overview = {
                    "timeline": _attr(note_host, "timeline"),
                    "score": _attr(note_host, "score"),
                }
            self.live.set_chart(overview)

            if self.options.create_field is not None:
                field = await _maybe_await(
                    self.options.create_field(self, note_host, field_pack)
                )
                if not self._valid():
                    _call(field, "dispose")
                    return
                self._field = field
                _call(frame_host, "set_scenery", field)

            if self.options.create_hud is not None:
                hud = await _maybe_await(
                    self.options.create_hud(
                        self,
                        self.options.asset_base,
                        chart,
                        note_host,
                    )
                )
                self._hud = hud
            else:
                self._hud = _NullHud()
            if self._play_mode and self._play is not None:
                _call(
                    self._hud,
                    "read_values_from",
                    self._play.hud_values,
                )
            self._hud_started_at = self._now()

            loaded_music = await music_ready
            if not self._valid():
                return
            self._music = loaded_music
            self._duration_seconds = float(
                _attr(loaded_music, "duration_seconds", "durationSeconds")
            )
            self._seconds = min(self._seconds, self._duration_seconds)
            _call(loaded_music, "seek", self._seconds)
            _call(loaded_music, "set_playback_rate", self._playback_speed)
            self._audible_rate = self._playback_speed
            self._ui(
                "set_duration_seconds",
                self._duration_seconds,
            )
            if duration_future is not None and not duration_future.done():
                duration_future.set_result(self._duration_seconds)

            _call(self._viewport, "resize")
            self._ready = True
            self._draw(self._seconds)
            self._draw(self._seconds)
            connect = _attr(self._audio, "connect_sfx")
            if callable(connect):
                await _maybe_await(connect(_attr(note_host, "timeline")))
            else:
                await self._audio_wait(note_host)
            if not self._valid():
                return
            if effects_task is not None:
                try:
                    effect_host = await effects_task
                    self._effect_host = effect_host
                    if self._play_mode and effect_host is not None:
                        ensure = _attr(effect_host, "ensure_effects")
                        if callable(ensure):
                            await _maybe_await(
                                ensure(
                                    _attr(note_host, "effects"),
                                    True,
                                )
                            )
                except BaseException as exc:
                    self._fail(exc)
                    return
            if not self._valid():
                return
            self._chart_input = chart
            self._ui("set_status", "ready")
            self._ready_event.set()
            if not self._init_future.done():
                self._init_future.set_result(None)
            if self._pending_difficulty:
                self._start_task(self._change_difficulty())
            else:
                self._start_task(self._change_judge_timing())
        except BaseException as exc:
            if not isinstance(exc, AbortError):
                self._fail(exc)
            elif not self._init_future.done():
                self._init_future.set_exception(exc)
            self._ready_event.set()

    async def _audio_wait(self, note_host: Any) -> None:
        connect = _attr(self._audio, "connect_sfx")
        if callable(connect):
            await _maybe_await(connect(_attr(note_host, "timeline")))

    # ---- frame loop --------------------------------------------------

    def _poll_music(self) -> Any:
        return self._music.poll()

    def _tick(self, timestamp: float) -> None:
        self._frame = None
        if (
            not self._valid()
            or not self._ready
            or self._capturing
            or self._changing_difficulty
        ):
            return
        started = self._now()
        if self._desired_playing and self._previous_frame_time:
            gap = timestamp - self._previous_frame_time
            if 0 < gap < self._display_interval:
                self._display_interval = gap
            if gap > self._display_interval * 1.5:
                self._warm_state.blocked_until = started + 200.0
        self._previous_frame_time = timestamp if self._desired_playing else 0.0
        try:
            from ....render.chunithm_chart_video.audio_music import (
                is_music_output_pending,
            )

            audio_running = self._audio is not None and bool(
                _attr(self._audio, "running")
            )
            if (
                self._music is not None
                and audio_running
                and self._scrubbing is not None
            ):
                state = self._poll_music()
                self._audible_rate = state.position.playback_rate
                self._ui("set_seeking", state.transitioning)
                if state.needs_frame:
                    self._request()
                self._present(float(self._scrubbing["seconds"]))
            elif self._music is not None and audio_running:
                state = self._poll_music()
                self._audible_rate = state.position.playback_rate
                if (
                    self._loop_range is not None
                    and self._desired_playing
                    and not state.transitioning
                    and (
                        state.position.phase == "ended"
                        or state.position.buffer_seconds >= self._loop_range.end
                    )
                ):
                    _call(self._music, "seek", self._loop_range.start)
                    _call(self._music, "play")
                    _call(self._audio, "pause_sfx")
                    _call(
                        self._frame_host,
                        "reset_background_history",
                    )
                    self._seconds = self._loop_range.start
                    self._restart_play_at(self._seconds)
                    self._present(self._seconds)
                    self._request()
                    return
                _call(
                    self._audio,
                    "update_sfx",
                    state,
                    self._play_timing,
                    self._play is not None
                    and bool(getattr(self._play, "playing", False)),
                )
                self._read_input_clock(state)
                if (
                    not state.transitioning
                    and state.requested_seconds is None
                    and state.position.buffer_seconds >= self._duration_seconds
                ):
                    _call(self._music, "pause")
                    _call(self._audio, "pause_sfx")
                    self._desired_playing = False
                    self._ui("set_playing", False)
                    self._seconds = self._duration_seconds
                    if self._play is not None and getattr(
                        self._play,
                        "playing",
                        False,
                    ):
                        self._play.advance(
                            self._play_step(self._seconds),
                            True,
                        )
                    if self._slider_lights is not None:
                        _call(self._slider_lights, "reset")
                    self._present(self._seconds)
                    if state.position.phase == "playing" or bool(
                        _attr(self._hud, "scrolling", default=False)
                    ):
                        self._request()
                    return
                self._desired_playing = bool(state.intended_playing)
                self._ui("set_playing", self._desired_playing)
                self._ui("set_seeking", state.transitioning)
                self._seconds = (
                    state.requested_seconds
                    if state.requested_seconds is not None
                    else state.position.buffer_seconds
                )
                if (
                    self._play is not None
                    and getattr(self._play, "playing", False)
                    and self._desired_playing
                    and not state.transitioning
                ):
                    self._play.advance(self._play_step(self._seconds))
                if (
                    not self._fps_limit
                    or not self._desired_playing
                    or state.transitioning
                    or timestamp >= self._next_draw_time
                ):
                    self._present(self._seconds)
                    if self._fps_limit:
                        interval = 1000.0 / self._fps_limit
                        self._next_draw_time = (
                            timestamp
                            + interval
                            - ((timestamp - self._next_draw_time) % interval)
                            if self._next_draw_time > 0
                            and timestamp >= self._next_draw_time
                            else timestamp + interval
                        )
                if state.needs_frame:
                    self._request(False)
            else:
                self._present(
                    float(self._scrubbing["seconds"])
                    if self._scrubbing is not None
                    else self._seconds
                )
            if bool(_attr(self._hud, "scrolling", default=False)):
                self._request(False)
        except BaseException as cause:
            from ....render.chunithm_chart_video.audio_music import (
                is_music_output_pending,
            )

            if is_music_output_pending(cause):
                self._request()
            else:
                self._fail(cause)
        finally:
            now = self._now()
            work_ms = max(0.0, now - started)
            budget = (
                max(self._display_interval, 1000.0 / self._fps_limit)
                if self._fps_limit
                else self._display_interval
            )
            if work_ms > budget * 0.7:
                self._warm_state.blocked_until = now + 200.0
            if self._valid() and self._desired_playing and self.visibility != "hidden":
                if self._fps_sample_start is None:
                    self._fps_sample_start = now
                    self._rendered_frames = 0
                else:
                    self._frame_callbacks += 1
                    self._frame_work_ms += work_ms
                    self._maximum_frame_work_ms = max(
                        self._maximum_frame_work_ms,
                        work_ms,
                    )
                    elapsed = now - self._fps_sample_start
                    if elapsed >= 1000.0:
                        self.live.set_frame_stats(
                            PreviewFrameStats(
                                fps=round((self._rendered_frames * 1000.0) / elapsed),
                                callbacks_per_second=round(
                                    (self._frame_callbacks * 1000.0) / elapsed
                                ),
                                average_work_ms=(
                                    self._frame_work_ms / self._frame_callbacks
                                ),
                                maximum_work_ms=self._maximum_frame_work_ms,
                                width=self.options.canvas_width,
                                height=self.options.canvas_height,
                            )
                        )
                        self._fps_sample_start = now
                        self._rendered_frames = 0
                        self._frame_callbacks = 0
                        self._frame_work_ms = 0.0
                        self._maximum_frame_work_ms = 0.0

    def _visibility_changed(self) -> None:
        self._reset_fps()
        clear = self.options.clear_interval
        if self._hidden_timer is not None and clear is not None:
            clear(self._hidden_timer)
        self._hidden_timer = None
        if self.visibility != "hidden":
            self._request()
            return
        if self._play_mode:
            self._focus_lost()

        def poll_hidden() -> None:
            if not self._desired_playing:
                return
            if self._frame is not None:
                cancel = self.options.cancel_frame or self._cancel_frame_default
                cancel(self._frame)
                self._frame = None
            self._tick(self._now())

        setter = self.options.set_interval
        if setter is not None:
            self._hidden_timer = setter(
                poll_hidden,
                HIDDEN_POLL_MILLISECONDS,
            )

    def set_visibility(self, state: str) -> None:
        """由宿主驱动页面可见性状态变化（等价 DOM visibilitychange）。"""
        self._visibility = state
        self._visibility_changed()

    @property
    def visibility(self) -> str:  # type: ignore[override]
        return getattr(self, "_visibility", self.options.visibility_state())

    # ---- controls ----------------------------------------------------

    def _fail(self, cause: BaseException) -> None:
        if not self._valid():
            return
        if getattr(cause, "name", None) == "AbortError":
            return
        self._lifetime.abort(cause)
        self._release()
        self._ui("set_playing", False)
        self._ui("set_seeking", False)
        self._ui("set_error", str(cause))
        self._ui("set_status", "error")
        if self._init_future is not None and not self._init_future.done():
            self._init_future.set_exception(cause)

    def _release(self) -> None:
        self._cancel_input_wake()
        self._reset_fps()
        if self._change_controller is not None:
            self._change_controller.abort()
        _call(self._viewport, "dispose")
        if self._visibility_unsubscribe is not None:
            self._visibility_unsubscribe()
            self._visibility_unsubscribe = None
        if self._hidden_timer is not None:
            clear = self.options.clear_interval
            if clear is not None:
                clear(self._hidden_timer)
            self._hidden_timer = None
        if self._frame is not None:
            cancel = self.options.cancel_frame or self._cancel_frame_default
            cancel(self._frame)
            self._frame = None
        if self._light_writer is not None:
            self._light_writer(None)
            self._light_writer = None
        self._slider_lights = None
        if self.options.set_controls is not None:
            self.options.set_controls(None)
        if self._release_presentation is not None:
            self._release_presentation()
            self._release_presentation = None
        _call(self._hud, "dispose")
        self._hud = None
        _call(self._field, "dispose")
        self._field = None
        _call(self._notes, "dispose")
        self._notes = None
        _call(self._chart_session, "dispose")
        self._chart_session = None
        if self._audio is not None:
            _call(self._audio, "dispose")
            self._audio = None
        self._music = None
        _call(self._frame_host, "dispose")
        self._frame_host = None
        self._ready = False

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._lifetime.abort()
        self._release()

    def _focus_lost(self) -> None:
        releases = _call(self._browser_controls, "release_all")
        if self._clock["playing"] and releases and self._play is not None:
            self._play.control(
                releases,
                self._clock["seconds"] - self._play_timing,
            )
        if self._play_mode:
            self.pause()

    def _schedule_judge_timing(self) -> None:
        self._start_task(self._change_judge_timing())

    async def _change_judge_timing(self) -> None:
        if self._timing_controller is not None:
            self._timing_controller.abort()
            self._timing_controller = None
        if (
            not self._ready
            or self._chart_input is None
            or self._notes is None
            or self._hud is None
            or self._audio is None
            or self._capturing
            or self._changing_difficulty
            or self._applied_judge_timing_row == self._judge_timing_row
        ):
            return
        row = self._judge_timing_row
        controller = AbortController()
        self._timing_controller = controller
        scope = create_abort_scope([self._lifetime.signal, controller.signal])
        worker = self._default_open_session(self._chart_input)

        def cancel() -> None:
            _call(worker, "dispose")

        remove = scope.signal.add_callback(cancel)
        try:
            compute = _attr(worker, "compute")
            next_chart = await _maybe_await(
                compute(
                    self._speed_row,
                    scope.signal,
                    row,
                )
            )
            throw_if_aborted(scope.signal)
            if self._effect_host is not None:
                ensure = _attr(self._effect_host, "ensure_effects")
                if callable(ensure):
                    mirrored = _attr(next_chart, "mirrored", default=None)
                    await _maybe_await(
                        ensure(
                            [
                                _attr(next_chart, "effects"),
                                _attr(mirrored, "effects"),
                            ]
                            if mirrored is not None
                            else _attr(next_chart, "effects")
                        )
                    )
            throw_if_aborted(scope.signal)
            if self._capturing:
                return
            self._live_input = {"chart": self._chart_input, "judge": row}
            _call(
                self._notes,
                "replace_chart",
                next_chart,
                bool(_attr(self._chart_input, "mirror", default=False)),
            )
            _call(self._notes, "select_mirror", self._mirror)
            _call(
                self._hud,
                "replace_chart",
                _attr(self._chart_input, "song", default=None),
                _attr(next_chart, "timeline"),
            )
            replace_sfx = _attr(self._audio, "replace_sfx")
            if callable(replace_sfx):
                replace_sfx(_attr(next_chart, "timeline"))
            if self.options.create_overview is not None:
                overview = self.options.create_overview(
                    _attr(next_chart, "timeline"),
                    _attr(next_chart, "score"),
                )
            else:
                overview = {
                    "timeline": _attr(next_chart, "timeline"),
                    "score": _attr(next_chart, "score"),
                }
            self.live.set_chart(overview)
            self._applied_judge_timing_row = row
            self._request()
        except BaseException as cause:
            if not getattr(cause, "name", None) == "AbortError":
                raise
        finally:
            remove()
            _call(worker, "dispose")
            scope.dispose()
            if self._timing_controller is controller:
                self._timing_controller = None

    async def _change_difficulty(self) -> None:
        if (
            not self._ready
            or self._chart_input is None
            or self._notes is None
            or self._hud is None
            or self._audio is None
            or self._music is None
            or self._capturing
        ):
            return
        self._pending_difficulty = False
        if self._timing_controller is not None:
            self._timing_controller.abort()
            self._timing_controller = None
        timing_row = self._judge_timing_row
        original = self._chart_input
        difficulties = _attr(original, "difficulties", default=()) or ()
        requested = self._requested_difficulty
        if requested is None or not any(
            int(_attr(item, "value", default=-1)) == int(requested)
            for item in difficulties
        ):
            selected = (
                int(_attr(difficulties[-1], "value"))
                if difficulties
                else int(_attr(original, "difficulty", default=3))
            )
        else:
            selected = int(requested)
        if self._change_controller is not None:
            self._change_controller.abort()
        revision = self._change_revision + 1
        self._change_revision = revision
        controller = AbortController()
        self._change_controller = controller
        scope = create_abort_scope([self._lifetime.signal, controller.signal])
        self._changing_difficulty = True
        self._cancel_input_wake()
        if self._slider_lights is not None:
            _call(self._slider_lights, "reset")
        self._reset_fps()
        self._ui("set_changing_difficulty", True)
        self._desired_playing = False
        self._clock["playing"] = False
        self._scrubbing = None
        _call(self._music, "pause")
        _call(self._audio, "pause_sfx")
        self._ui("set_playing", False)
        self._ui("set_seeking", False)
        if self._frame is not None:
            cancel = self.options.cancel_frame or self._cancel_frame_default
            cancel(self._frame)
            self._frame = None
        next_input = dict(original) if isinstance(original, Mapping) else original
        if isinstance(next_input, dict):
            next_input["difficulty"] = selected
            next_input["mirror"] = self._mirror
        worker = self._default_open_session(next_input)
        try:
            compute = _attr(worker, "compute")
            next_chart = await _maybe_await(
                compute(
                    self._speed_row,
                    scope.signal,
                    timing_row,
                )
            )
            throw_if_aborted(scope.signal)
            if self._effect_host is not None:
                ensure = _attr(self._effect_host, "ensure_effects")
                if callable(ensure):
                    await _maybe_await(ensure(_attr(next_chart, "effects")))
            throw_if_aborted(scope.signal)
            connect = _attr(self._audio, "connect_sfx")
            if callable(connect):
                await _maybe_await(connect(_attr(next_chart, "timeline")))
            throw_if_aborted(scope.signal)
            self._seconds = min(
                self._requested_chart_seconds,
                self._duration_seconds,
            )
            self._live_input = {
                "chart": next_input,
                "judge": timing_row,
            }
            _call(
                self._notes,
                "replace_chart",
                next_chart,
                bool(_attr(next_input, "mirror", default=False)),
            )
            _call(self._notes, "select_mirror", self._mirror)
            _call(
                self._hud,
                "replace_chart",
                _attr(next_input, "song", default=None),
                _attr(next_chart, "timeline"),
            )
            self._chart_input = next_input
            self._applied_judge_timing_row = timing_row
            if self.options.create_overview is not None:
                overview = self.options.create_overview(
                    _attr(next_chart, "timeline"),
                    _attr(next_chart, "score"),
                )
            else:
                overview = {
                    "timeline": _attr(next_chart, "timeline"),
                    "score": _attr(next_chart, "score"),
                }
            self.live.set_chart(overview)
            self._ui("set_difficulty_value", str(selected))
            _call(self._music, "seek", self._seconds)
            _call(self._frame_host, "reset_background_history")
            self._draw(self._seconds)
        except BaseException as cause:
            if not getattr(cause, "name", None) == "AbortError":
                self._fail(cause)
        finally:
            scope.dispose()
            _call(worker, "dispose")
            if revision == self._change_revision and self._valid():
                self._change_controller = None
                self._changing_difficulty = False
                self._ui("set_changing_difficulty", False)
                self._start_task(self._change_judge_timing())
                self._request()

    def toggle(self) -> None:
        if (
            self._music is None
            or self._audio is None
            or self._changing_difficulty
            or self._capturing
        ):
            return
        self._reset_fps()
        if self._scrubbing is not None:
            self._seconds = float(self._scrubbing["seconds"])
            self._scrubbing = None
            _call(self._frame_host, "reset_background_history")
            self._restart_play_at(self._seconds)
            _call(self._music, "seek", self._seconds)
            self.live.set_seconds(self._seconds)
        self._desired_playing = not self._desired_playing
        if self._desired_playing and (
            self.live.time.get_snapshot() >= self._duration_seconds
            or (self._play is not None and bool(getattr(self._play, "finished", False)))
        ):
            self._seconds = 0.0
            self._restart_play_at(self._seconds)
            _call(self._music, "seek", self._seconds)
            _call(self._frame_host, "reset_background_history")
            self.live.set_seconds(self._seconds)
        self._ui("set_playing", self._desired_playing)
        active = self._music
        if self._desired_playing:
            self._start_task(self._toggle_activate(active, True))
        else:
            self._cancel_input_wake()
            self._seconds = self.live.time.get_snapshot()
            self._clock["playing"] = False
            if self._slider_lights is not None:
                _call(self._slider_lights, "reset")
            _call(active, "seek", self._seconds)
            _call(active, "pause")
            _call(self._audio, "pause_sfx")
            self._request()

    async def _toggle_activate(self, active: Any, desired: bool) -> None:
        try:
            activate = _attr(active, "activate")
            if callable(activate):
                await _maybe_await(activate())
            if not self._valid():
                return
            if desired and self._desired_playing:
                _call(active, "play")
                try:
                    state = active.poll()
                    self._audible_rate = state.position.playback_rate
                    _call(
                        self._audio,
                        "update_sfx",
                        state,
                        self._play_timing,
                        self._play is not None
                        and bool(getattr(self._play, "playing", False)),
                    )
                except BaseException as cause:
                    from ....render.chunithm_chart_video.audio_music import (
                        is_music_output_pending,
                    )

                    if not is_music_output_pending(cause):
                        raise
            self._request()
        except BaseException as cause:
            self._fail(cause)

    def pause(self) -> None:
        if self._scrubbing is not None:
            self._scrubbing["resume"] = False
        if self._desired_playing:
            self.toggle()

    def scrub(self, target: float) -> None:
        if (
            self._music is None
            or not math.isfinite(target)
            or target < 0
            or target > self._duration_seconds
        ):
            return
        if self._scrubbing is None:
            self._cancel_input_wake()
            self._scrubbing = {
                "seconds": float(target),
                "resume": self._desired_playing,
            }
            if self._slider_lights is not None:
                _call(self._slider_lights, "reset")
            if self._desired_playing:
                _call(self._music, "pause")
            self._desired_playing = False
            self._ui("set_playing", False)
            _call(self._audio, "pause_sfx")
        self._scrubbing["seconds"] = float(target)
        _call(self._frame_host, "reset_background_history")
        self.live.set_seconds(float(target))
        self._request()

    def seek(self, target: float) -> None:
        valid_target = (
            math.isfinite(target) and target >= 0 and target <= self._duration_seconds
        )
        if (
            self._music is None or self._changing_difficulty or self._pending_difficulty
        ) and valid_target:
            self._requested_chart_seconds = float(target)
            if self._music is None:
                self._seconds = float(target)
            return
        resume = (
            bool(self._scrubbing.get("resume", False))
            if self._scrubbing is not None
            else False
        )
        self._scrubbing = None
        if self._music is None or not valid_target:
            if resume and self._music is not None:
                self._desired_playing = True
                self._ui("set_playing", True)
                _call(self._music, "play")
            self._request()
            return
        self._seconds = float(target)
        self._restart_play_at(self._seconds)
        _call(self._frame_host, "reset_background_history")
        _call(self._music, "seek", self._seconds)
        if resume and self._seconds < self._duration_seconds:
            self._desired_playing = True
            self._ui("set_playing", True)
            _call(self._music, "play")
        self.live.set_seconds(self._seconds)
        self._request()

    def set_loop(self, value: LoopRange | Mapping[str, float] | None) -> None:
        if value is None:
            self._loop_range = None
        elif isinstance(value, LoopRange):
            self._loop_range = value
        else:
            self._loop_range = LoopRange(
                float(value["start"]),
                float(value["end"]),
            )

    def select_speed(self, value: str) -> None:
        options = (
            _attr(
                self._frame_host,
                "speed_options",
                "speedOptions",
                default=(),
            )
            or ()
        )
        if not any(str(_attr(item, "value")) == str(value) for item in options):
            return
        self._speed_row = int(value)
        self._ui("set_speed_value", value)
        _call(self._hud, "select_speed", self._speed_row)
        self._request()

    def select_mirror(self, value: bool) -> None:
        chart = _attr(self._notes, "chart", default=None)
        if self._slider_lights is not None:
            _call(self._slider_lights, "reset")
        if (
            chart is not None
            and self._chart_input is not None
            and self._play is not None
        ):
            target = (
                _attr(chart, "score")
                if value == bool(_attr(self._chart_input, "mirror", default=False))
                else _attr(
                    _attr(chart, "mirrored", default=None),
                    "score",
                    default=_attr(chart, "score"),
                )
            )
            _call(
                self._play,
                "select_score",
                target,
                self._play_step(self._seconds),
            )
            self._sync_browser_controls()
        _call(self._notes, "select_mirror", value)
        _call(self._hud, "select_mirror", value)
        self._mirror = bool(value)
        self._request()

    def select_judge_position(self, value: str) -> None:
        row = next(
            (
                index
                for index, option in enumerate(JUDGE_POSITION_OPTIONS)
                if option.value == str(value)
            ),
            -1,
        )
        if row < 0 or row == self._judge_position_row:
            return
        self._judge_position_row = row
        self._ui("set_judge_position_value", value)
        self._request()

    def select_critical_display(self, value: str) -> None:
        row = next(
            (
                index
                for index, option in enumerate(JUDGE_DISPLAY_OPTIONS)
                if option.value == str(value)
            ),
            -1,
        )
        if row < 0 or row == self._critical_display_row:
            return
        self._critical_display_row = row
        self._ui("set_critical_display_value", value)
        self._request()

    def select_play_timing(self, value: str) -> None:
        if not any(option.value == str(value) for option in PLAY_TIMING_OPTIONS):
            return
        row = int(value)
        if row == self._play_timing_row:
            return
        self._play_timing_row = row
        self._play_timing = play_timing_seconds(row)
        self._ui("set_play_timing_value", value)
        _call(self._audio, "pause_sfx")
        self._request()

    def select_judge_timing(self, value: str) -> None:
        if not any(option.value == str(value) for option in JUDGE_TIMING_OPTIONS):
            return
        self._judge_timing_row = int(value)
        self._ui("set_judge_timing_value", value)
        self._start_task(self._change_judge_timing())

    def select_playback_speed(self, value: float) -> None:
        _call(self._music, "set_playback_rate", value)
        self._playback_speed = float(value)
        if self._audio is not None and not bool(_attr(self._audio, "running")):
            self._audible_rate = float(value)
        self._request()

    def select_keep_hi_speed(self, value: bool) -> None:
        self._always_keep_hi_speed = bool(value)
        self._request()

    def select_field_wall(self, value: str) -> None:
        if self._field is None:
            return
        raw_id = int(value)
        if raw_id < 0 or raw_id > 16:
            raise PreviewSessionRangeError("FieldWall rawId must be 0..16")
        self._wall_raw_id = raw_id
        self._ui("set_field_wall_value", value)
        self._request()

    def select_divider(self, value: str) -> None:
        dividers = _attr(self._divider_options, "dividers", default=None)
        rows = _attr(dividers, "rows", default=()) or ()
        if not any(str(_attr(row, "value")) == str(value) for row in rows):
            return
        self._divider_row = int(value)
        if self._slider_lights is not None:
            _call(self._slider_lights, "select_divider", self._divider_row)
        self._ui("set_divider_value", value)
        self._request()

    def select_resolution(self, value: Any) -> None:
        _call(self._viewport, "select_resolution", value)

    def set_fps_limit(self, value: float) -> None:
        self._fps_limit = float(value)
        self._reset_fps()
        self._request()

    def set_audio_offsets(
        self,
        next_music_offset: float,
        next_sound_offset: float,
    ) -> None:
        if self._audio is not None:
            _call(
                self._audio,
                "set_offsets",
                next_music_offset,
                next_sound_offset,
                float(self._scrubbing["seconds"])
                if self._scrubbing is not None
                else self._seconds,
            )
        if self._music is not None:
            self._duration_seconds = float(
                _attr(self._music, "duration_seconds", "durationSeconds")
            )
            self._seconds = min(self._seconds, self._duration_seconds)
            if self._scrubbing is not None:
                self._scrubbing["seconds"] = min(
                    float(self._scrubbing["seconds"]),
                    self._duration_seconds,
                )
            self._ui("set_duration_seconds", self._duration_seconds)
        self._request()

    def set_volume(self, music_volume: float, sound_volume: float) -> None:
        _call(self._audio, "set_volume", music_volume, sound_volume)

    def refresh_presentation(self) -> None:
        self._request()

    def set_play_mode(self, value: bool) -> None:
        if value == self._play_mode:
            return
        self._cancel_input_wake()
        self._play_mode = bool(value)
        self._bind_lights()
        if not value and self._light_writer is not None:
            self._light_writer(None)
        _call(self._browser_controls, "release_all")
        _call(
            self._browser_controls,
            "set_device",
            self._play_settings.input_device
            if value and self._play_settings is not None
            else None,
        )
        _call(self._audio, "pause_sfx")
        if value and self._notes is not None and self._effect_host is not None:
            ensure = _attr(self._effect_host, "ensure_effects")
            if callable(ensure):

                async def ensure_loaded() -> None:
                    await _maybe_await(ensure(_attr(self._notes, "effects"), True))
                    self._request()

                self._start_task(ensure_loaded())
        _call(
            self._notes,
            "set_live_slack",
            LIVE_SLACK_STEPS if value else 0,
        )
        if self._play is not None:
            self._play.set_playing(
                value,
                self._play_step(
                    float(self._scrubbing["seconds"])
                    if self._scrubbing is not None
                    else self._seconds
                ),
            )
        _call(
            self._hud,
            "read_values_from",
            self._play.hud_values if value and self._play is not None else None,
        )
        self.live.set_play_stats(
            self._play.stats.get_snapshot()
            if value and self._play is not None
            else None
        )
        self._request()

    def set_play_settings(self, value: Any) -> None:
        previous = self._play_settings
        device = _attr(value, "input_device", "inputDevice", default="touch")
        new_settings = PlaySettings(
            input_device=str(device),
            key_bindings=_attr(value, "key_bindings", "keyBindings"),
            ground_height=int(
                _attr(value, "ground_height", "groundHeight", default=17)
            ),
            flick_needs_motion=bool(
                _attr(
                    value,
                    "flick_needs_motion",
                    "flickNeedsMotion",
                    default=True,
                )
            ),
        )
        device_changed = (
            previous is None or previous.input_device != new_settings.input_device
        )
        if (
            device_changed
            or (
                new_settings.input_device == "keyboard"
                and previous is not None
                and previous.key_bindings != new_settings.key_bindings
            )
            or (
                new_settings.input_device == "touch"
                and previous is not None
                and previous.ground_height != new_settings.ground_height
            )
        ):
            self._send(
                _call(self._browser_controls, "release_all") or [],
                self._now(),
            )
        self._play_settings = new_settings
        _call(
            self._browser_controls,
            "set_device",
            new_settings.input_device if self._play_mode else None,
        )
        if device_changed and self._play_mode:
            if previous is not None and previous.input_device == "controller":
                self._restart_play_at(
                    float(self._scrubbing["seconds"])
                    if self._scrubbing is not None
                    else self._seconds
                )
                self._request()

    def _bind_lights(self) -> None:
        if self._play_mode and self._light_writer is not None:
            from .play_slider_lights import create_slider_lights

            self._slider_lights = create_slider_lights(
                self._light_writer,
                self._divider_row,
            )
        else:
            self._slider_lights = None

    def _send(self, changes: Any, timestamp: float) -> None:
        if (
            not changes
            or self._play is None
            or not self._clock["playing"]
            or not self._desired_playing
        ):
            return
        self._play.control(changes, self._input_seconds(timestamp))
        self._wake_for_input()
        self._request(False)

    def controller_input(self, sample: Any, received_at: float) -> None:
        previous_touch = _attr(self._surface, "touch", default=None)
        self._surface = sample
        if (
            previous_touch == 0
            and sample is not None
            and int(_attr(sample, "touch", default=0))
            and self._calibration_tap is not None
        ):
            self._calibration_tap(received_at)
        if not self._play_mode or sample is None or self._play is None:
            return
        if self._clock["playing"] and self._desired_playing and self._scrubbing is None:
            self._play.surface(sample, self._input_seconds(received_at))
            self._wake_for_input()
        else:
            self._play.seed_surface(sample)
            if (
                self._slider_lights is not None
                and int(_attr(sample, "touch", default=0)) != previous_touch
                and not self._desired_playing
                and self._scrubbing is None
                and not self._capturing
                and not self._changing_difficulty
            ):
                from .play_input import lane_rows

                front, rear = lane_rows(int(_attr(sample, "touch", default=0)))
                _call(self._slider_lights, "reset", front | rear)

    # 兼容上游控件命名。
    selectSpeed = select_speed
    selectMirror = select_mirror
    selectJudgePosition = select_judge_position
    selectCriticalDisplay = select_critical_display
    selectPlayTiming = select_play_timing
    selectJudgeTiming = select_judge_timing
    selectPlaybackSpeed = select_playback_speed
    selectKeepHiSpeed = select_keep_hi_speed
    selectFieldWall = select_field_wall
    selectDivider = select_divider
    selectResolution = select_resolution
    setFpsLimit = set_fps_limit
    setAudioOffsets = set_audio_offsets
    setVolume = set_volume
    refreshPresentation = refresh_presentation
    setPlayMode = set_play_mode
    setPlaySettings = set_play_settings
    controllerInput = controller_input
    setLoop = set_loop


def create_preview_session(
    options: PreviewSessionOptions,
) -> PagePreviewSession:
    session = PagePreviewSession(options)
    try:
        session.start()
    except RuntimeError:
        # 允许先构造，随后在事件循环内调用 start()。
        pass
    return session


__all__ = [
    "HIDDEN_POLL_MILLISECONDS",
    "LIVE_SLACK_STEPS",
    "RESULT_TEXT",
    "LoopRange",
    "NoteHostRequest",
    "PagePreviewSession",
    "PlaySettings",
    "PreviewSessionOptions",
    "PreviewSessionRangeError",
    "PreviewWarmState",
    "create_preview_session",
]
