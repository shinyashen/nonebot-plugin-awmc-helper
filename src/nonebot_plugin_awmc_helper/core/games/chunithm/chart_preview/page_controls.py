"""落雪页面层 ``input/controls.ts`` 的多输入持有合并。"""

from __future__ import annotations

from typing import Any
from collections.abc import Mapping

from .play_input import ButtonHold, ButtonChange, ControlChange

NO_HOLD = ButtonHold(0, False)


def _hold(value: Any) -> ButtonHold:
    if isinstance(value, ButtonHold):
        return value
    return ButtonHold(
        lanes=int(value["lanes"] if isinstance(value, Mapping) else value.lanes),
        air=bool(value["air"] if isinstance(value, Mapping) else value.air),
    )


class Controls:
    def __init__(self) -> None:
        self._holds: dict[str | int, ButtonHold] = {}
        self._lanes = 0
        self._air = False

    def _update(
        self,
        air_action: bool,
        finger_press: int = 0,
        stroke: int | None = None,
    ) -> list[ControlChange]:
        next_lanes = 0
        next_air = False
        for hold in self._holds.values():
            next_lanes |= hold.lanes
            next_air = next_air or hold.air
        changes: list[ControlChange] = []
        pressed = (next_lanes & ~self._lanes) | finger_press
        released = self._lanes & ~next_lanes
        if pressed:
            changes.append(ButtonChange(pressed, False, True, stroke))
        if air_action:
            changes.append(ButtonChange(0, True, True))
        if self._air and not next_air:
            changes.append(ButtonChange(0, True, False))
        if released:
            changes.append(ButtonChange(released, False, False))
        self._lanes = next_lanes
        self._air = next_air
        return changes

    def hold(
        self,
        holder: str | int,
        next: Any,
        stroke: int | None = None,
        air_action: bool = False,
    ) -> list[ControlChange]:
        next_hold = _hold(next)
        previous = self._holds.get(holder, NO_HOLD)
        if (
            previous.lanes == next_hold.lanes
            and previous.air == next_hold.air
            and not air_action
        ):
            return []
        if next_hold.lanes or next_hold.air:
            self._holds[holder] = next_hold
        else:
            self._holds.pop(holder, None)
        return self._update(
            air_action or (next_hold.air and not previous.air),
            0 if stroke is None else next_hold.lanes & ~previous.lanes,
            stroke,
        )

    def snapshot(self) -> ButtonHold:
        return ButtonHold(self._lanes, self._air)

    def release_all(self) -> list[ControlChange]:
        self._holds.clear()
        return self._update(False)

    releaseAll = release_all


def create_controls() -> Controls:
    return Controls()


__all__ = ["NO_HOLD", "Controls", "create_controls"]
