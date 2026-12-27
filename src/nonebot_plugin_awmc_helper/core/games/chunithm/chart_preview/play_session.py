"""落雪 ``chart/play/session.ts`` 的交互播放会话。"""

from __future__ import annotations

from typing import Any, Protocol, cast
from dataclasses import replace, dataclass
from collections.abc import Mapping, Callable

from .play_cues import (
    CueRow,
    cue_simulation,
)
from .play_chart import (
    PlayScore,
    adapt_play_score,
    create_play_context,
)
from .play_input import ButtonHold, SurfaceSample
from .play_player import (
    Player,
    Judgment,
    PlayerOptions,
    PlayFlickInput,
    PlayControlInput,
    PlaySurfaceInput,
    create_player,
)
from .play_effects import create_play_effects
from .chart_timeline import Timeline
from .lxchu_note_states import (
    BandKind,
    LxchuPlayStates,
    LxchuPlayTimeline,
    LxchuJudgeVisibilityColumns,
    create_play_states,
)
from .play_score_keeper import ScoreKeeper, create_score_keeper
from .lxchu_note_visibility import step_for_seconds


@dataclass(frozen=True, slots=True)
class PlayStats:
    score: int = 0
    combo: int = 0
    max_combo: int = 0
    counts: tuple[int, int, int, int] = (0, 0, 0, 0)
    fast: int = 0
    late: int = 0
    finished: bool = False
    partial: bool = False

    @property
    def maxCombo(self) -> int:
        return self.max_combo


EMPTY_STATS = PlayStats()


class PlaySounds(Protocol):
    def start(
        self,
        row: int,
        cue: int,
        gain: float,
        seconds: float,
    ) -> None: ...

    def stop(self, row: int, seconds: float) -> None: ...

    def silence(self) -> None: ...


class StatsStore:
    def __init__(self) -> None:
        self._snapshot = EMPTY_STATS
        self._listeners: set[Callable[[], None]] = set()

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(listener)

        def unsubscribe() -> None:
            self._listeners.discard(listener)

        return unsubscribe

    def get_snapshot(self) -> PlayStats:
        return self._snapshot

    def publish(self, next_stats: PlayStats) -> None:
        self._snapshot = next_stats
        for listener in tuple(self._listeners):
            listener()


def _attr(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _timeline_states(
    score: PlayScore,
    timeline: Any,
) -> LxchuPlayStates:
    if isinstance(timeline, (bytes, bytearray, memoryview)):
        timeline = Timeline.from_bytes(timeline)
    if isinstance(timeline, LxchuPlayStates):
        return timeline
    if isinstance(timeline, LxchuPlayTimeline):
        return create_play_states(timeline)
    if isinstance(timeline, Timeline):
        return create_play_states(
            LxchuPlayTimeline(
                score=score.source,
                judge=LxchuJudgeVisibilityColumns(
                    time=timeline.column("judge", "time"),
                    note=timeline.column("judge", "note"),
                    phase=timeline.column("judge", "kind"),
                    part=timeline.column("judge", "part"),
                ),
            )
        )
    events = _attr(timeline, "events")
    if isinstance(events, Mapping):
        judge_events = events.get("judge", ())
        columns = LxchuJudgeVisibilityColumns(
            time=tuple(float(event["time"]) for event in judge_events),
            note=tuple(int(event["note"]) for event in judge_events),
            phase=tuple(int(event["phase"]) for event in judge_events),
            part=tuple(int(event.get("part", 1)) for event in judge_events),
        )
        return create_play_states(LxchuPlayTimeline(score=score.source, judge=columns))
    raise TypeError(
        "livePlayback.timeline must be LxchuPlayTimeline, "
        "LxchuPlayStates, BakedTimeline or binary Timeline"
    )


def _runs_objects(live_playback: Any) -> tuple[Any, ...]:
    runs = _attr(live_playback, "runs", default=())
    return tuple(
        _attr(run, "object", default=None)
        for run in runs
        if _attr(run, "object", default=None) is not None
    )


@dataclass(frozen=True, slots=True)
class PlaySessionChart:
    score: Any
    livePlayback: Any

    @property
    def live_playback(self) -> Any:
        return self.livePlayback


@dataclass(frozen=True, slots=True)
class PlaySessionOptions:
    chart: Any
    config: bytes | Any
    difficulty: int
    judge_timing_row: int
    sounds: Callable[[], PlaySounds | None]
    text: Callable[[Judgment], int | None]
    options: Callable[[], PlayerOptions]
    slider_lights: Any = None
    sliderLights: Any = None
    judgeTimingRow: int | None = None
    music_id: int | None = None


class PlaySession:
    def __init__(self, input: Any) -> None:
        chart = _attr(input, "chart")
        chart_score = _attr(chart, "score")
        live_playback = _attr(chart, "livePlayback", "live_playback")
        self._config = _attr(input, "config")
        self._difficulty = int(_attr(input, "difficulty", default=3))
        judge_row = _attr(
            input,
            "judge_timing_row",
            "judgeTimingRow",
            default=20,
        )
        if judge_row is None:
            judge_row = 20
        self._judge_timing_row = int(judge_row)
        self._context = create_play_context(
            self._config,
            self._difficulty,
            self._judge_timing_row,
        )
        self._score = (
            chart_score
            if isinstance(chart_score, PlayScore)
            else adapt_play_score(
                chart_score,
                self._config,
                difficulty=self._difficulty,
                judge_timing_row=self._judge_timing_row,
                mirror=bool(_attr(chart_score, "mirror", default=False)),
            )
        )
        self._states = _timeline_states(
            self._score,
            _attr(live_playback, "timeline"),
        )
        self._objects = _runs_objects(live_playback)
        self._slide_objects = {
            int(_attr(object_, "record")): object_
            for object_ in self._objects
            if _attr(object_, "class_name", "className") == "SlideNote"
        }
        self._sounds_fn = _attr(input, "sounds", default=lambda: None)
        self._text = _attr(input, "text", default=lambda _judgment: 0)
        self._options = _attr(input, "options", default=lambda: PlayerOptions())
        self._slider_lights = _attr(
            input,
            "slider_lights",
            "sliderLights",
            default=None,
        )
        self.effects = create_play_effects(self._score, self._text)
        self._keeper: ScoreKeeper = create_score_keeper(self._score)
        self._player: Player | None = None
        self._stats = EMPTY_STATS
        self._gauge = 0.0
        self._skipped_judgment = False
        self._rows: list[CueRow] = []
        self._simulation = cue_simulation(self._rows)
        self._cues = 0
        self._sounds: list[tuple[int, Any]] = []
        self._live = self._states.live
        self.stats = StatsStore()

    @property
    def live(self) -> Any:
        return self._live

    @property
    def playing(self) -> bool:
        return self._states.playing

    def _publish(self, next_stats: PlayStats) -> None:
        self._stats = next_stats
        self.stats.publish(next_stats)

    def _judge(self, judgment: Judgment) -> None:
        object_ = judgment.object
        if judgment.judge_phase == 0:
            self._states.judged(
                int(_attr(object_, "record")),
                judgment.part == 2,
                judgment.step,
            )
        self.effects.add(judgment)
        if judgment.skipped:
            self._skipped_judgment = True
            return
        values = self._keeper.judge(
            int(_attr(object_, "record")),
            judgment.part,
            judgment.judge_phase,
            judgment.grade,
        )
        self._gauge = values.gauge
        class_name = _attr(object_, "class_name", "className")
        timed_head = judgment.judge_phase == 0 and class_name in {
            "TapNote",
            "CharaTapNote",
            "HoldNote",
            "SlideNote",
        }
        timing_state = (
            judgment.timing
            if timed_head and judgment.grade > 0 and judgment.grade < 4
            else None
        )
        self._publish(
            PlayStats(
                score=values.score,
                combo=values.combo,
                max_combo=max(self._stats.max_combo, values.combo),
                counts=values.counts,
                fast=self._stats.fast
                + int(timing_state is not None and timing_state < 0),
                late=self._stats.late
                + int(timing_state is not None and timing_state > 0),
                finished=self._stats.finished,
                partial=self._stats.partial,
            )
        )

    def _end_step(self, step: int) -> None:
        self._simulation.begin(step)
        for order, sound in self._sounds:
            self._simulation.apply(sound, order)
        self._sounds.clear()
        self._simulation.service()
        target = self._sounds_fn()
        for row in self._rows:
            if row.kind == "cue":
                if target is not None:
                    target.start(
                        self._cues,
                        row.cue,
                        row.gain,
                        row.time,
                    )
                self._cues += 1
            else:
                if target is not None:
                    target.stop(row.row, row.time)
        self._rows.clear()

    def _restart(self, step: int) -> None:
        self._states.set_playing(True)
        self.effects = create_play_effects(self._score, self._text)
        self._keeper = create_score_keeper(self._score)
        self._gauge = 0.0
        self._rows.clear()
        self._simulation = cue_simulation(self._rows)
        self._cues = 0
        self._sounds.clear()
        target = self._sounds_fn()
        if target is not None:
            target.silence()
        player = self
        options = self._options()

        class Output:
            spawn = self.effects.spawn
            slider_lights = self._slider_lights
            key_beam = self.effects.key_beam

            @staticmethod
            def model(record: int, part: int, step: int, shown: int) -> None:
                player._states.model(record, part, step, shown)

            def band(
                self,
                kind: str,
                record: int,
                step: int,
                state: int,
            ) -> None:
                band_kind = cast(BandKind, kind)
                player._states.band(band_kind, record, step, state)
                if kind == "slide":
                    object_ = player._slide_objects.get(record)
                    if object_ is not None:
                        player.effects.slide(object_, step, state)

            def judge(self, judgment: Judgment) -> None:
                player._judge(judgment)

            def sound(
                self,
                object_: Any,
                sound: Any,
                skipped: bool,
            ) -> None:
                if not skipped:
                    player._sounds.append(
                        (int(_attr(object_, "order", default=0)), sound)
                    )

            @staticmethod
            def end_step(step: int) -> None:
                player._end_step(step)

        self._player = create_player(
            score=self._score,
            objects=self._objects,
            context=self._context,
            output=Output(),
            options=options,
        )
        self._skipped_judgment = False
        self._player.advance(step - 1, step)
        self._publish(replace(EMPTY_STATS, partial=self._skipped_judgment))

    def set_playing(self, value: bool, step: int) -> None:
        if value:
            self._restart(step)
        else:
            self._states.set_playing(False)
            self._player = None
            target = self._sounds_fn()
            if target is not None:
                target.silence()
            self._publish(EMPTY_STATS)

    # JS 名称直接保留给调用方迁移。
    setPlaying = set_playing

    def select_score(self, next_score: Any, step: int) -> None:
        if not isinstance(next_score, PlayScore):
            next_score = adapt_play_score(
                next_score,
                self._config,
                difficulty=self._difficulty,
                judge_timing_row=self._judge_timing_row,
                mirror=bool(_attr(next_score, "mirror", default=False)),
            )
        self._score = next_score
        if self._player is not None:
            self._restart(step)

    selectScore = select_score

    def restart(self, step: int) -> None:
        if self._player is not None:
            self._restart(step)

    def advance(self, step: int, music_ended: bool = False) -> None:
        if self._player is None:
            return
        if step > self._player.step:
            self._player.advance(step)
        if music_ended:
            self._player.finish_key_beams()
        if self._player.finished and not self._stats.finished:
            self._publish(replace(self._stats, finished=True))

    def control(self, changes: Any, seconds: float) -> None:
        if self._player is None:
            return
        values = list(changes) if isinstance(changes, (list, tuple)) else [changes]
        frames = seconds * 60.0
        for change in values:
            if isinstance(change, Mapping):
                if "flick" in change:
                    self._player.push(
                        PlayFlickInput(
                            frames=frames,
                            flick=int(change["flick"]),
                            stroke=int(change["stroke"]),
                        )
                    )
                else:
                    self._player.push(
                        PlayControlInput(
                            frames=frames,
                            lanes=int(change.get("lanes", 0)),
                            air=bool(change.get("air", False)),
                            down=bool(change.get("down", False)),
                            stroke=(
                                int(change["stroke"])
                                if change.get("stroke") is not None
                                else None
                            ),
                        )
                    )
            elif hasattr(change, "flick"):
                self._player.push(
                    PlayFlickInput(
                        frames=frames,
                        flick=int(change.flick),
                        stroke=int(change.stroke),
                    )
                )
            else:
                stroke = getattr(change, "stroke", None)
                self._player.push(
                    PlayControlInput(
                        frames=frames,
                        lanes=int(getattr(change, "lanes", 0)),
                        air=bool(getattr(change, "air", False)),
                        down=bool(getattr(change, "down", False)),
                        stroke=int(stroke) if stroke is not None else None,
                    )
                )
        self.advance(step_for_seconds(seconds))

    def surface(self, sample: Any, seconds: float) -> None:
        if self._player is None:
            return
        self._player.push(
            PlaySurfaceInput(
                frames=seconds * 60.0,
                touch=int(_attr(sample, "touch")),
                beams=int(_attr(sample, "beams")),
                blocked_beams=int(
                    _attr(sample, "blocked_beams", "blockedBeams", default=0)
                ),
            )
        )
        self.advance(step_for_seconds(seconds))

    def seed_surface(self, sample: Any) -> None:
        if self._player is not None:
            self._player.seed_surface(
                SurfaceSample(
                    touch=int(_attr(sample, "touch")),
                    beams=int(_attr(sample, "beams")),
                    blocked_beams=int(
                        _attr(
                            sample,
                            "blocked_beams",
                            "blockedBeams",
                            default=0,
                        )
                    ),
                )
            )

    seedSurface = seed_surface

    def seed_controls(self, state: Any) -> None:
        if self._player is not None:
            self._player.seed_controls(
                ButtonHold(
                    lanes=int(_attr(state, "lanes")),
                    air=bool(_attr(state, "air")),
                )
            )

    seedControls = seed_controls

    @property
    def step(self) -> int:
        return self._player.step if self._player is not None else -1

    @property
    def pending_input_step(self) -> int | None:
        if self._player is not None and self._player.has_pending_input:
            return self._player.step + 1
        return None

    pendingInputStep = pending_input_step

    @property
    def finished(self) -> bool:
        return self._stats.finished

    def hud_values(self, _step: int, out: Any) -> Any:
        values = {
            "score": self._stats.score,
            "combo": self._stats.max_combo,
            "gauge": self._gauge,
            "counts": list(self._stats.counts),
        }
        if isinstance(out, dict):
            out.update(values)
        else:
            for key, value in values.items():
                setattr(out, key, value)
        return out

    hudValues = hud_values


def create_play_session(input: Any) -> PlaySession:
    return PlaySession(input)


__all__ = [
    "EMPTY_STATS",
    "PlaySession",
    "PlaySessionChart",
    "PlaySessionOptions",
    "PlaySounds",
    "PlayStats",
    "StatsStore",
    "create_play_session",
]
