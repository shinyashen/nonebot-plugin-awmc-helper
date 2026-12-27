"""落雪 ``notes/airBand.ts`` 的 AIR band 写入适配。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from dataclasses import dataclass

from .pack import Pack, PackEntry
from .hold_band import HOLD_VERTEX_BYTES
from .air_runtime import (
    AirBandStatics,
    air_band_layers,
)
from ...games.chunithm.chart_preview.lxchu_events import LxchuTimeline


@dataclass(frozen=True, slots=True)
class AirBandJointResult:
    untouched: bool
    count: int = 0
    scalar: float = 1.0


@dataclass(frozen=True, slots=True)
class AirBandWriteResult:
    early: bool
    statics: AirBandStatics
    joints: tuple[AirBandJointResult, AirBandJointResult, AirBandJointResult]


class _ZeroCamera:
    def model(self, joint, offset):
        return 0.0

    def primitive(self, position, offset):
        return 0.0


class AirBand:
    def write_air_band(
        self,
        output: bytearray | memoryview,
        vertex_offset: int,
        input: Any,
    ) -> AirBandWriteResult:
        if type(vertex_offset) is not int or vertex_offset < 0:
            raise ValueError("A whole vertex offset is required")
        if (len(output) - vertex_offset) % HOLD_VERTEX_BYTES != 0:
            raise ValueError("Vertex buffer must hold whole 24-byte records")
        generator = _field(input, "generator")
        enabled = tuple(
            _field(joint, "enabled")
            if not isinstance(joint, dict)
            else bool(joint.get("enabled"))
            for joint in _field(input, "joints")
        )
        if len(enabled) != 3:
            raise ValueError("AIR band needs three layer joints")
        profiles = tuple(
            (f"note/band/air/{layer}/{generator}" if enabled[layer] else None)
            for layer, generator in enumerate(
                (
                    generator["i10"] if isinstance(generator, dict) else generator.i10,
                    generator["i1c"] if isinstance(generator, dict) else generator.i1c,
                    generator["i28"] if isinstance(generator, dict) else generator.i28,
                )
            )
        )
        entries = {
            profile: PackEntry(
                profile,
                "table",
                0,
                0,
                {
                    "pass": 2,
                    "layer": layer,
                    "initialKey": 0,
                    "sortPosition": [0, 0, 0],
                    "sortDistanceOffset": 0,
                },
            )
            for layer, profile in enumerate(profiles)
            if profile is not None
        }
        pack = Pack(1, "chunithm", entries, b"")
        manager = _field(input, "manager")
        score = _field(input, "score")
        times = _field(input, "times")
        depth_args = _field(input, "depth_args")
        now_frames = float(manager.now_frames)
        now_ms = now_frames * 16.66666603088379
        points = []
        from .note_space import depth_at

        for index, element in enumerate(_field(input, "elements")):
            points.append(
                SimpleNamespace(
                    lane=float(_field(element, "lane")),
                    width=float(_field(element, "width")),
                    height=float(_field(element, "height")),
                    z=depth_at(
                        manager,
                        float(depth_args[index]),
                        1,
                        1,
                        score.scroll,
                    ),
                    time_ms=(now_frames + float(times[index])) * 16.66666603088379,
                    flag=int(_field(element, "flag")),
                )
            )
        carried = _field(input, "statics")
        zero = carried.zero_depth if carried is not None else None
        statics = AirBandStatics(zero_depth=zero)
        draws = air_band_layers(
            pack=pack,
            timeline=LxchuTimeline((), (), (), ()),
            points=tuple(points),
            mode=int(_field(input, "mode")),
            narrow=int(_field(input, "narrow")),
            profiles=profiles,  # type: ignore[arg-type]
            priority=0,
            now_ms=now_ms,
            sort_depth_camera=_ZeroCamera(),  # type: ignore[arg-type]
            statics=statics,
            generator_head=bool(
                generator["head"] if isinstance(generator, dict) else generator.head
            ),
            v_min=float(
                generator["vMin"]
                if isinstance(generator, dict)
                else _field(generator, "v_min")
            ),
            v_max=float(
                generator["vMax"]
                if isinstance(generator, dict)
                else _field(generator, "v_max")
            ),
        )
        if not draws:
            return AirBandWriteResult(
                True,
                statics,
                (
                    AirBandJointResult(True),
                    AirBandJointResult(True),
                    AirBandJointResult(True),
                ),
            )
        by_layer = {draw.layer: draw for draw in draws}
        layer_names = ("body", "centre", "pulse")
        needed = sum(len(draw.vertices) for draw in draws)
        if needed * HOLD_VERTEX_BYTES > len(output) - vertex_offset:
            raise ValueError("AIR band vertex buffer is too small for the frame")
        joint_values = tuple(
            AirBandJointResult(
                False,
                len(by_layer[layer].vertices),
                1.0,
            )
            if layer in by_layer
            else AirBandJointResult(True)
            for layer in layer_names
        )
        joints: tuple[
            AirBandJointResult,
            AirBandJointResult,
            AirBandJointResult,
        ] = (
            joint_values[0],
            joint_values[1],
            joint_values[2],
        )
        offset = vertex_offset
        for layer in layer_names:
            draw = by_layer.get(layer)
            if draw is None:
                continue
            for vertex in draw.vertices:
                from .hold_band import _write_vertex

                offset = _write_vertex(output, offset, vertex)
        return AirBandWriteResult(False, statics, joints)


def _field(value: Any, name: str) -> Any:
    if isinstance(value, dict):
        if name in value:
            return value[name]
        camel = "".join(
            (word if index == 0 else word.capitalize())
            for index, word in enumerate(name.split("_"))
        )
        return value[camel]
    if hasattr(value, name):
        return getattr(value, name)
    camel = "".join(
        (word if index == 0 else word.capitalize())
        for index, word in enumerate(name.split("_"))
    )
    return getattr(value, camel)


def create_air_band() -> AirBand:
    return AirBand()


__all__ = [
    "AirBand",
    "AirBandJointResult",
    "AirBandWriteResult",
    "create_air_band",
]
