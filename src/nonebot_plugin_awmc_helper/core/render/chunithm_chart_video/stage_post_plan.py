"""落雪 ``stage/render/post`` 的纯计划、尺寸、参数与 MLAA 查表语义。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

import numpy as np


def _f32(value: Any) -> float:
    return float(np.float32(value))


def _value(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _array(*values: float) -> np.ndarray:
    return np.asarray(values, dtype=np.float32)


# ---------------------------------------------------------------------------
# Legacy bloom plan


@dataclass(frozen=True, slots=True)
class BloomDraw:
    kind: str
    shader: str
    target: int | str
    inputs: tuple[int | str, ...]
    blend: str
    params: np.ndarray
    argument: np.ndarray


@dataclass(frozen=True, slots=True)
class BloomClear:
    kind: str
    target: int


_BLOOM_TARGET_SHIFTS = (2, 2, 2, 2, 4, 4)
_BLUR_TAPS = 5
_STAR_TAPS = 7
_MIN_SIGMA = _f32(0.0099999998)
_TWO_PI = _f32(6.2831855)
_DEGREES = _f32(0.017453292)
_CHANNEL_LIMIT = 65535
_BLOOM_SINE = (
    0.000002755731922398589,
    0.0001984126984126984,
    0.008333333333333333,
    0.1666666666666667,
)
_BLOOM_COSINE = (
    0.0000248015873015873,
    0.001388888888888889,
    0.04166666666666666,
    0.5,
)
_TAU = 6.283185307179586


def bloom_target_sizes(width: int, height: int) -> tuple[dict[str, int], ...]:
    return tuple(
        {"width": width >> shift, "height": height >> shift}
        for shift in _BLOOM_TARGET_SHIFTS
    )


def _sine_polynomial(x: float) -> float:
    s = x * x
    return (
        (
            (
                ((s * _BLOOM_SINE[0] - _BLOOM_SINE[1]) * s + _BLOOM_SINE[2]) * s
                - _BLOOM_SINE[3]
            )
            * s
        )
        + 1.0
    ) * x


def _cosine_polynomial(x: float) -> float:
    s = x * x
    return (
        (((s * _BLOOM_COSINE[0] - _BLOOM_COSINE[1]) * s + _BLOOM_COSINE[2]) * s)
        - _BLOOM_COSINE[3]
    ) * s + 1.0


def _quadrant(value: float) -> float:
    turns = value * 0.1591549430918953 + 0.125
    return turns - math.trunc(turns) - 0.125


def bloom_sine(angle: float) -> float:
    value = math.pi - angle if angle < 0 else angle
    quadrant = _quadrant(value)
    if quadrant >= 0.375:
        if quadrant >= 0.625:
            return _f32(-_cosine_polynomial((quadrant - 0.75) * _TAU))
        return _f32(-_sine_polynomial((quadrant - 0.5) * _TAU))
    if quadrant >= 0.125:
        return _f32(_cosine_polynomial((quadrant - 0.25) * _TAU))
    return _f32(_sine_polynomial(quadrant * _TAU))


def bloom_cosine(angle: float) -> float:
    value = -angle if angle < 0 else angle
    quadrant = _quadrant(value)
    if quadrant >= 0.375:
        if quadrant >= 0.625:
            return _f32(_sine_polynomial((quadrant - 0.75) * _TAU))
        return _f32(-_cosine_polynomial((quadrant - 0.5) * _TAU))
    if quadrant >= 0.125:
        return _f32(-_sine_polynomial((quadrant - 0.25) * _TAU))
    return _f32(_cosine_polynomial(quadrant * _TAU))


def bloom_weights(attenuation: float, count: int) -> np.ndarray:
    sigma = _MIN_SIGMA if attenuation <= _MIN_SIGMA else _f32(attenuation)
    scale = _f32(1.0 / _f32(_f32(sigma * -2.0) * sigma))
    root = _f32(math.sqrt(_TWO_PI))
    output = np.empty(count, dtype=np.float32)
    for index in range(count):
        exponent = _f32(_f32(index * index) * scale)
        output[index] = _f32(_f32(math.exp(exponent)) / _f32(root * sigma))
    return output


def _parameters() -> np.ndarray:
    return np.zeros(36, dtype=np.float32)


def _splat(params: np.ndarray, row: int, value: float) -> None:
    params[row * 4 : row * 4 + 4] = _f32(value)


def _weight_rows(params: np.ndarray, weights: np.ndarray) -> None:
    for index, value in enumerate(weights):
        _splat(params, index + 1, float(value))


def _shift_params(range_value: float, shift: Sequence[float]) -> np.ndarray:
    params = _parameters()
    _splat(params, 0, 1.0)
    _splat(params, 1, _f32(-range_value))
    _splat(params, 3, _CHANNEL_LIMIT)
    for index, value in enumerate(shift):
        params[16 + index] = _f32(value)
    params[19] = 1.0
    return params


def _draw(
    shader: str,
    target: int | str,
    inputs: Sequence[int | str],
    params: np.ndarray | None = None,
    blend: str = "replace",
    argument: np.ndarray | None = None,
) -> BloomDraw:
    return BloomDraw(
        kind="draw",
        shader=shader,
        target=target,
        inputs=tuple(inputs),
        blend=blend,
        params=_parameters() if params is None else params,
        argument=(np.zeros(4, dtype=np.float32) if argument is None else argument),
    )


def _rotation_stars(bloom: Any) -> list[dict[str, Any]]:
    count = int(_value(bloom, "starCount", "star_count", default=0))
    if count < 0:
        return list(_value(bloom, "stars", default=()) or ())
    if count == 0:
        return []
    step = math.trunc(360 / count)
    return [
        {"rotation": _f32(index * step), "length": 1.0, "twoPass": True}
        for index in range(count)
    ]


def _star_directions(
    bloom: Any,
    *,
    degrees: float,
    include_f32_rotation: bool = False,
) -> list[tuple[np.ndarray, bool]]:
    rotation = float(_value(bloom, "starRotation", "star_rotation", default=0.0))
    star_length = float(_value(bloom, "starLength", "star_length", default=0.0))
    output: list[tuple[np.ndarray, bool]] = []
    for star in _rotation_stars(bloom):
        star_rotation = float(_value(star, "rotation", default=0.0))
        if include_f32_rotation:
            radians = _f32(_f32(star_rotation + rotation) * _f32(degrees))
        else:
            radians = _f32(_f32(star_rotation + rotation) * _f32(degrees))
        length = _f32(float(_value(star, "length", default=1.0)) * star_length)
        x = bloom_sine(radians)
        y = _f32(-bloom_cosine(radians))
        output.append(
            (
                _array(_f32(x * length), _f32(y * length), 0.0, 0.0),
                bool(_value(star, "twoPass", "two_pass", default=False)),
            )
        )
    return output


def build_bloom_plan(
    bloom: Any,
    width: int,
    height: int,
) -> tuple[BloomDraw | BloomClear, ...]:
    sizes = bloom_target_sizes(width, height)
    plan: list[BloomDraw | BloomClear] = [
        _draw("reduceDeComp", 0, ("scene",)),
        _draw("reduce", 5, (0,)),
    ]
    attenuation = float(_value(bloom, "attenuation", default=0.0))
    blur_weights = bloom_weights(attenuation, _BLUR_TAPS)

    def blur(target: int, source: int, vertical: bool) -> BloomDraw:
        params = _parameters()
        params[1 if vertical else 0] = 1.0
        _weight_rows(params, blur_weights)
        return _draw("blur", target, (source,), params)

    glow = bool(_value(bloom, "glow", default=False))
    range_value = float(_value(bloom, "range", default=0.0))
    shift = _value(bloom, "shift", default=(0.0, 0.0, 0.0))
    if glow:
        plan.append(
            _draw(
                "shiftRgb",
                4,
                (5,),
                _shift_params(_f32(range_value * 2.0), shift),
            )
        )
        plan.extend((blur(5, 4, False), blur(4, 5, True)))
        plan.append(
            _draw(
                "shiftMax",
                3,
                (0, 4),
                _shift_params(range_value, shift),
            )
        )
        plan.extend((blur(2, 3, False), blur(3, 2, True)))
    else:
        plan.extend((BloomClear("clear", 4), BloomClear("clear", 3)))
    plan.append(BloomClear("clear", 1))

    stars = _star_directions(bloom, degrees=_DEGREES)
    if stars:
        star_range = float(_value(bloom, "starRange", "star_range", default=0.0))
        star_shift = _value(
            bloom,
            "starShift",
            "star_shift",
            default=(0.0, 0.0, 0.0),
        )
        plan.append(
            _draw(
                "shiftRgb",
                2,
                (0,),
                _shift_params(star_range, star_shift),
            )
        )
        star_attenuation = float(
            _value(bloom, "starAttenuation", "star_attenuation", default=0.0)
        )
        star_weights = bloom_weights(star_attenuation, _STAR_TAPS)
        for argument, two_pass in stars:
            params = _parameters()
            params[0] = _f32(1.0 / sizes[0]["width"])
            params[1] = _f32(1.0 / sizes[0]["height"])
            _weight_rows(params, star_weights)
            if two_pass:
                plan.append(
                    _draw(
                        "starLong",
                        0,
                        (2,),
                        params,
                        "replace",
                        argument,
                    )
                )
                plan.append(
                    _draw(
                        "starShort",
                        1,
                        (0,),
                        params,
                        "max",
                        argument,
                    )
                )
            else:
                plan.append(
                    _draw(
                        "starSingle",
                        1,
                        (2,),
                        params,
                        "max",
                        argument,
                    )
                )
    combine = _parameters()
    combine[0] = _f32(_value(bloom, "intensity", default=0.0))
    combine[1] = _f32(_value(bloom, "starIntensity", "star_intensity", default=0.0))
    plan.append(
        _draw(
            "combine",
            "scene",
            (1, 3),
            combine,
            "add",
        )
    )
    return tuple(plan)


# ---------------------------------------------------------------------------
# Tone-mapping bloom plan


@dataclass(frozen=True, slots=True)
class Bloom2Image:
    kind: str
    index: int | None = None


@dataclass(frozen=True, slots=True)
class Bloom2Target:
    kind: str
    index: int | None = None


@dataclass(frozen=True, slots=True)
class Bloom2Draw:
    shader: str
    target: str | Bloom2Target
    inputs: tuple[Bloom2Image, ...]
    blend: str
    params: np.ndarray
    argument: np.ndarray


@dataclass(frozen=True, slots=True)
class Bloom2Plan:
    reduction: tuple[Bloom2Draw, ...]
    stars: tuple[Bloom2Draw, ...]
    bloom: tuple[Bloom2Draw, ...]
    final: Bloom2Draw


_MIN_BLOOM2_SIZE = 4


def _b2_image(kind: str, index: int | None = None) -> Bloom2Image:
    return Bloom2Image(kind, index)


def _b2_target(kind: str, index: int | None = None) -> Bloom2Target:
    return Bloom2Target(kind, index)


def bloom2_level_sizes(width: int, height: int) -> tuple[dict[str, int], ...]:
    output: list[dict[str, int]] = []
    current_width = width
    current_height = height
    while True:
        current_width = (1 if current_width % 4 != 0 else 0) + math.trunc(
            current_width / 4
        )
        current_height = (1 if current_height % 4 != 0 else 0) + math.trunc(
            current_height / 4
        )
        if current_width <= _MIN_BLOOM2_SIZE:
            current_width = _MIN_BLOOM2_SIZE
        if current_height <= _MIN_BLOOM2_SIZE:
            current_height = _MIN_BLOOM2_SIZE
        if current_width <= _MIN_BLOOM2_SIZE and current_height <= _MIN_BLOOM2_SIZE:
            break
        output.append({"width": current_width, "height": current_height})
    return tuple(output)


def lum_ext_params(bloom: Any, width: int) -> np.ndarray:
    params = np.zeros(8, dtype=np.float32)
    params[0] = _f32(_value(bloom, "bloomRange", "bloom_range", default=0.0))
    params[1] = _f32(_value(bloom, "bloomOffset", "bloom_offset", default=0.0))
    params[2] = _f32(_value(bloom, "bloomIntensity", "bloom_intensity", default=0.0))
    params[3] = _f32(
        _value(bloom, "bloomRetinaRatio", "bloom_retina_ratio", default=0.0)
    )
    scale = _f32(1.0 / width)
    shift = _value(bloom, "bloomShift", "bloom_shift", default=(0.0, 0.0, 0.0))
    for index in range(3):
        params[4 + index] = _f32(float(shift[index]) * scale)
    params[7] = _f32(_value(bloom, "toneMiddleGray", "tone_middle_gray", default=0.0))
    return params


def tone_bright_params(bloom: Any) -> np.ndarray:
    return _array(
        _value(bloom, "bloomIntensity", "bloom_intensity", default=0.0),
        _value(bloom, "starIntensity", "star_intensity", default=0.0),
        _value(bloom, "toneRetinaRatio", "tone_retina_ratio", default=0.0),
        _value(bloom, "toneMiddleGray", "tone_middle_gray", default=0.0),
        _value(bloom, "shoulderStrength", "shoulder_strength", default=0.0),
        _value(bloom, "linearStrength", "linear_strength", default=0.0),
        _value(bloom, "linearAngle", "linear_angle", default=0.0),
        _value(bloom, "toeStrength", "toe_strength", default=0.0),
        _value(bloom, "toeNumerator", "toe_numerator", default=0.0),
        _value(bloom, "toeDenominator", "toe_denominator", default=0.0),
        _value(bloom, "whitePoint", "white_point", default=0.0),
        0.0,
    )


def _b2_draw(
    shader: str,
    target: str | Bloom2Target,
    inputs: Sequence[Bloom2Image],
    params: np.ndarray | None = None,
    argument: np.ndarray | None = None,
    blend: str = "replace",
) -> Bloom2Draw:
    return Bloom2Draw(
        shader=shader,
        target=target,
        inputs=tuple(inputs),
        blend=blend,
        params=np.zeros(12, dtype=np.float32) if params is None else params,
        argument=np.zeros(4, dtype=np.float32) if argument is None else argument,
    )


def bloom2_star_directions(bloom: Any) -> tuple[tuple[np.ndarray, bool], ...]:
    count = int(_value(bloom, "starCount", "star_count", default=0))
    step = math.trunc(360 / count) if count > 0 else 0
    stars = (
        list(_value(bloom, "stars", default=()) or ())
        if count < 0
        else [
            {"rotation": index * step, "length": 1.0, "twoPass": True}
            for index in range(count)
        ]
    )
    rotation = float(_value(bloom, "starRotation", "star_rotation", default=0.0))
    star_length = float(_value(bloom, "starLength", "star_length", default=0.0))
    degrees = _f32(0.017453292)
    output: list[tuple[np.ndarray, bool]] = []
    for star in stars:
        radians = _f32(
            _f32(float(_value(star, "rotation", default=0.0)) + rotation) * degrees
        )
        length = _f32(float(_value(star, "length", default=1.0)) * star_length)
        output.append(
            (
                _array(
                    _f32(bloom_sine(radians) * length),
                    _f32(-bloom_cosine(radians) * length),
                    0.0,
                    0.0,
                ),
                bool(_value(star, "twoPass", "two_pass", default=False)),
            )
        )
    return tuple(output)


def bloom2_star_params(
    shift: Sequence[float],
    width: int,
    height: int,
    shader: str,
) -> np.ndarray:
    params = np.zeros(36, dtype=np.float32)
    params[0] = _f32(1.0 / width)
    params[1] = _f32(1.0 / height)
    weights = np.zeros(8, dtype=np.float32)
    total = 0.0
    sqrt_two_pi = _f32(math.sqrt(_TWO_PI))
    for index in range(8):
        weights[index] = _f32(
            _f32(math.exp(_f32(_f32(index * index) * _f32(-0.08))))
            / _f32(sqrt_two_pi * 2.5)
        )
        total = _f32(total + weights[index])
    correction = _f32(_f32(1.0 - total) * 0.125)
    root = _f32(math.sqrt(_f32(_f32(3.0 * 3.0) * _TWO_PI)))
    for index in range(8):
        weight = _f32(weights[index] + correction)
        if shader == "starShort":
            params[(index + 1) * 4 : (index + 2) * 4] = weight
            continue
        for channel in range(3):
            delta = _f32(index - float(shift[channel]))
            gaussian = _f32(
                _f32(math.exp(_f32(_f32(delta * delta) * _f32(-0.055555556))))
                * _f32(1.0 / root)
            )
            params[(index + 1) * 4 + channel] = _f32(
                _f32(gaussian * (6.0 if shader == "starLong" else 3.0)) * weight
            )
        params[(index + 1) * 4 + 3] = weight
    return params


def build_bloom2_plan(
    bloom: Any,
    width: int,
    height: int,
) -> Bloom2Plan:
    sizes = bloom2_level_sizes(width, height)
    reduction: list[Bloom2Draw] = []
    for index, size in enumerate(sizes):
        if index == 0:
            reduction.append(
                _b2_draw(
                    "reduce",
                    _b2_target("level", index),
                    (_b2_image("scene"),),
                )
            )
            continue
        previous = sizes[index - 1]
        exact = (
            size["width"] * 4 == previous["width"]
            and size["height"] * 4 == previous["height"]
        )
        reduction.append(
            _b2_draw(
                "reduce" if exact else "reduce16",
                _b2_target("level", index),
                (_b2_image("level", index - 1),),
            )
        )

    level_params = np.zeros(12, dtype=np.float32)
    level_params[:8] = lum_ext_params(bloom, width)
    star_draws: list[Bloom2Draw] = []
    directions = bloom2_star_directions(bloom)
    if directions and sizes:
        params = np.zeros(12, dtype=np.float32)
        params[:4] = _array(
            _value(bloom, "starRange", "star_range", default=0.0),
            _value(bloom, "starOffset", "star_offset", default=0.0),
            _value(bloom, "starIntensity", "star_intensity", default=0.0),
            _value(bloom, "starRetinaRatio", "star_retina_ratio", default=0.0),
        )
        params[7] = _f32(
            _value(bloom, "toneMiddleGray", "tone_middle_gray", default=0.0)
        )
        star_draws.append(
            _b2_draw(
                "lumExt",
                _b2_target("star", 0),
                (
                    _b2_image("level", 0),
                    _b2_image("tone"),
                    _b2_image("none"),
                ),
                params,
            )
        )
        star_shift = _value(
            bloom,
            "starShift",
            "star_shift",
            default=(0.0, 0.0, 0.0),
        )
        long_params = bloom2_star_params(
            star_shift,
            sizes[0]["width"],
            sizes[0]["height"],
            "starLong",
        )
        short_params = bloom2_star_params(
            star_shift,
            sizes[0]["width"],
            sizes[0]["height"],
            "starShort",
        )
        single_params = bloom2_star_params(
            star_shift,
            sizes[0]["width"],
            sizes[0]["height"],
            "starSingle",
        )
        for argument, two_pass in directions:
            if two_pass:
                star_draws.append(
                    _b2_draw(
                        "starLong",
                        _b2_target("star", 1),
                        (_b2_image("star", 0),),
                        long_params,
                        argument,
                    )
                )
                star_draws.append(
                    _b2_draw(
                        "starShort",
                        _b2_target("star", 2),
                        (_b2_image("star", 1),),
                        short_params,
                        argument,
                        "max",
                    )
                )
            else:
                star_draws.append(
                    _b2_draw(
                        "starSingle",
                        _b2_target("star", 2),
                        (_b2_image("star", 0),),
                        single_params,
                        argument,
                        "max",
                    )
                )

    glow: list[Bloom2Draw] = []
    bloom_level_range = float(
        _value(bloom, "bloomLevelRange", "bloom_level_range", default=0.0)
    )
    for index in range(len(sizes) - 1, -1, -1):
        glow.extend(
            (
                _b2_draw(
                    "lumExt",
                    _b2_target("result", index),
                    (
                        _b2_image("level", index),
                        _b2_image("tone"),
                        (
                            _b2_image("none")
                            if index == len(sizes) - 1
                            else _b2_image("result", index + 1)
                        ),
                    ),
                    level_params,
                    _array(_f32(index * bloom_level_range), 0.0, 0.0, 0.0),
                ),
                _b2_draw(
                    "gaussW",
                    _b2_target("level", index),
                    (_b2_image("result", index),),
                ),
                _b2_draw(
                    "gaussH",
                    _b2_target("result", index),
                    (_b2_image("level", index),),
                ),
            )
        )
    if star_draws:
        glow.append(
            _b2_draw(
                "copy",
                _b2_target("result", 0),
                (_b2_image("star", 2),),
                blend="add",
            )
        )
    final = _b2_draw(
        "toneBright",
        "output",
        (
            _b2_image("scene"),
            _b2_image("result", 0),
            (_b2_image("star", 2) if star_draws else _b2_image("none")),
            _b2_image("tone"),
        ),
        tone_bright_params(bloom),
    )
    return Bloom2Plan(
        reduction=tuple(reduction),
        stars=tuple(star_draws),
        bloom=tuple(glow),
        final=final,
    )


# ---------------------------------------------------------------------------
# MLAA area lookup


_MLAA_DIRECT = (
    0,
    0,
    0,
    0,
    0,
    2,
    2,
    0,
    2,
    2,
    0,
    0,
    0,
    0,
    0,
    1,
    1,
    0,
    1,
    1,
    0,
    1,
    0,
    2,
    0,
)
_MLAA_MIRROR = (
    0,
    2,
    0,
    1,
    0,
    0,
    2,
    0,
    1,
    1,
    0,
    0,
    0,
    0,
    0,
    0,
    2,
    0,
    1,
    2,
    0,
    2,
    0,
    1,
    0,
)
MLAA_DISTANCES = (9, 17, 33, 65, 129)


@dataclass(frozen=True, slots=True)
class MlaaArea:
    size: int
    texels: bytes


def build_mlaa_area(distance: int) -> MlaaArea:
    tile = distance + 1
    base = np.zeros(tile * tile, dtype=np.float32)
    for i in range(tile):
        base[i * tile + i] = _f32(0.125 / (2 * i + 1))
        for j in range(i + 1, tile):
            if i == 0:
                base[i * tile + j] = _f32(
                    _f32(_f32(_f32(j - 1) * 0.25) / (j + 1)) + 0.25
                )
            else:
                base[i * tile + j] = _f32(
                    _f32(_f32(2 * (j - i)) * 0.25) * _f32(1.0 / (j + i + 1))
                )
    size = tile * 5
    texels = bytearray(size * size * 2)
    for k in range(25):
        row = math.floor(k / 5) * tile
        column = (k % 5) * tile
        for y in range(tile):
            for x in range(tile):
                first = 0.0
                second = 0.0
                direct = float(base[y * tile + x])
                mirror = float(base[x * tile + y])
                if _MLAA_DIRECT[k] == 1:
                    first = direct
                elif _MLAA_DIRECT[k] == 2:
                    second = direct
                if _MLAA_MIRROR[k] == 1:
                    first = _f32(first + mirror)
                elif _MLAA_MIRROR[k] == 2:
                    second = _f32(second + mirror)
                at = ((row + y) * size + column + x) * 2
                texels[at] = math.trunc(_f32(_f32(first * 255.0) + 0.5))
                texels[at + 1] = math.trunc(_f32(_f32(second * 255.0) + 0.5))
    return MlaaArea(size, bytes(texels))


# ---------------------------------------------------------------------------
# DOF plan


@dataclass(frozen=True, slots=True)
class DofStep:
    shader: str
    target: str
    inputs: tuple[str, ...]


DOF_STEPS = (
    DofStep("down", "target0", ("scene", "depth")),
    DofStep("horizontal", "target1", ("target0",)),
    DofStep("vertical", "target2", ("target1",)),
    DofStep("near", "target1", ("target0", "target2")),
    DofStep("small", "target0", ("target1",)),
    DofStep("copy", "sceneSnapshot", ("scene", "depth")),
    DofStep(
        "combine",
        "output",
        ("sceneSnapshot", "target0", "target2", "depth"),
    ),
)


@dataclass(frozen=True, slots=True)
class DofUniforms:
    near_and_far: np.ndarray
    far_and_sky: np.ndarray


def dof_depth_coefficients(projection: Sequence[float]) -> tuple[float, float]:
    return float(projection[10]), float(projection[11])


def dof_uniforms(
    dof: Any,
    eye: Sequence[float],
    target: Sequence[float],
) -> DofUniforms:
    values = tuple(float(item) for item in _value(dof, "values", default=()))
    distance, near_rate, near_offset, far_rate, far_offset, sky = values
    dx = _f32(float(eye[0]) - float(target[0]))
    dy = _f32(float(eye[1]) - float(target[1]))
    dz = _f32(float(eye[2]) - float(target[2]))
    autofocus = bool(_value(dof, "autofocus", default=False))
    focus = (
        _f32(math.sqrt(_f32(_f32(_f32(dx * dx) + _f32(dy * dy)) + _f32(dz * dz))))
        if autofocus
        else distance
    )
    near_position = _f32(focus - near_offset)
    far_position = _f32(focus + far_offset)
    near_scale = _f32(-1.0 / near_rate)
    far_scale = _f32(1.0 / far_rate)
    near_bias = -_f32(near_position * near_scale)
    far_bias = -_f32(far_position * far_scale)
    return DofUniforms(
        near_and_far=_array(
            near_scale,
            near_bias,
            far_scale,
            far_bias,
        ),
        far_and_sky=_array(far_scale, far_bias, 0.0, sky),
    )


def dof_target_size(width: int, height: int, divisor: int) -> dict[str, int]:
    target_width = math.trunc(width / divisor)
    target_height = math.trunc(height / divisor)
    if target_width < 1 or target_height < 1:
        raise ValueError("Stage depth-of-field target is empty")
    return {"width": target_width, "height": target_height}


__all__ = [
    "DOF_STEPS",
    "MLAA_DISTANCES",
    "Bloom2Draw",
    "Bloom2Image",
    "Bloom2Plan",
    "Bloom2Target",
    "BloomClear",
    "BloomDraw",
    "DofStep",
    "DofUniforms",
    "MlaaArea",
    "bloom2_level_sizes",
    "bloom2_star_directions",
    "bloom2_star_params",
    "bloom_cosine",
    "bloom_sine",
    "bloom_target_sizes",
    "bloom_weights",
    "build_bloom2_plan",
    "build_bloom_plan",
    "build_mlaa_area",
    "dof_depth_coefficients",
    "dof_target_size",
    "dof_uniforms",
    "lum_ext_params",
    "tone_bright_params",
]
