"""落雪页面层 ``input/keyboard.ts`` 的键位绑定。"""

from __future__ import annotations

from typing import Any
from collections.abc import Mapping, Sequence

from .play_input import ButtonHold


def _pairs(keys: Sequence[str]) -> list[list[str]]:
    output: list[list[str]] = []
    for key in keys:
        output.append([key])
        output.append([key])
    return output


BINDING_PRESETS = (
    {
        "value": "8k",
        "label": "8 键",
        "bindings": {
            "lanes": _pairs(
                [
                    "KeyA",
                    "KeyS",
                    "KeyD",
                    "KeyF",
                    "KeyJ",
                    "KeyK",
                    "KeyL",
                    "Semicolon",
                ]
            ),
            "air": ["Space"],
        },
    },
    {
        "value": "16k",
        "label": "16 键",
        "bindings": {
            "lanes": [
                [key]
                for key in (
                    "KeyA",
                    "KeyW",
                    "KeyS",
                    "KeyE",
                    "KeyD",
                    "KeyR",
                    "KeyF",
                    "KeyT",
                    "KeyJ",
                    "KeyI",
                    "KeyK",
                    "KeyO",
                    "KeyL",
                    "KeyP",
                    "Semicolon",
                    "BracketLeft",
                )
            ],
            "air": ["Space"],
        },
    },
)

DEFAULT_KEY_BINDINGS = BINDING_PRESETS[0]["bindings"]

_KEY_LABELS = {
    "Space": "Space",
    "Semicolon": ";",
    "Quote": "'",
    "Comma": ",",
    "Period": ".",
    "Slash": "/",
    "BracketLeft": "[",
    "BracketRight": "]",
    "Backslash": "\\",
    "Minus": "-",
    "Equal": "=",
    "Backquote": "`",
    "ShiftLeft": "LShift",
    "ShiftRight": "RShift",
    "ControlLeft": "LCtrl",
    "ControlRight": "RCtrl",
    "AltLeft": "LAlt",
    "AltRight": "RAlt",
    "Enter": "Enter",
    "Tab": "Tab",
}


def key_label(code: str) -> str:
    if code in _KEY_LABELS:
        return _KEY_LABELS[code]
    if code.startswith("Key"):
        return code[3:]
    if code.startswith("Digit"):
        return code[5:]
    if code.startswith("Numpad"):
        return f"Num{code[6:]}"
    if code.startswith("Arrow"):
        return code[5:]
    return code


def _lanes(bindings: Mapping[str, Any] | Any) -> Sequence[Sequence[str]]:
    return bindings["lanes"] if isinstance(bindings, Mapping) else bindings.lanes


def _air(bindings: Mapping[str, Any] | Any) -> Sequence[str]:
    return bindings["air"] if isinstance(bindings, Mapping) else bindings.air


def key_hold(bindings: Any, code: str) -> ButtonHold:
    lanes = 0
    for lane, keys in enumerate(_lanes(bindings)):
        if code in keys:
            lanes |= 1 << lane
    return ButtonHold(lanes, code in _air(bindings))


def bind_key(
    bindings: Any, code: str, lane: int
) -> dict[str, list[list[str]] | list[str]]:
    lanes = [
        [code] if at == lane else [key for key in keys if key != code]
        for at, keys in enumerate(_lanes(bindings))
    ]
    air_keys = [key for key in _air(bindings) if key != code]
    if lane < 0:
        air_keys.append(code)
    return {"lanes": lanes, "air": air_keys}


__all__ = [
    "BINDING_PRESETS",
    "DEFAULT_KEY_BINDINGS",
    "bind_key",
    "key_hold",
    "key_label",
]
