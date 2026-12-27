# ruff: noqa: E501
"""落雪 Stage post 像素与着色语义的合成合同。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``stage/render/post/{stageDof,stageFxaa3,stageMlaa}.test.ts``。
"""

from __future__ import annotations

import math
from collections.abc import Callable

import numpy as np
import pytest

_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"
_POST = "packages/chunithm-chart-engine/src/stage/render/post"


def _image(
    width: int,
    height: int,
    pixel: Callable[[int, int], list[float]],
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        PostImage,
    )

    data = np.zeros((height, width, 4), dtype=np.float32)
    for y in range(height):
        for x in range(width):
            data[y, x] = pixel(x, y)
    return PostImage(width, height, data)


def _pixel(image, x: int, y: int) -> list[float]:
    return list(image.pixel(x, y))


def _plane(width: int, height: int, channels: int = 4):
    return {
        "w": width,
        "h": height,
        "c": channels,
        "d": np.zeros((height, width, channels), dtype=np.float64),
    }


def _plane_read(plane, x: int, y: int) -> list[float]:
    cx = min(max(x, 0), plane["w"] - 1)
    cy = min(max(y, 0), plane["h"] - 1)
    return [float(value) for value in plane["d"][cy, cx]]


def _plane_tex(plane, u: float, v: float, linear: bool) -> list[float]:
    px = u * plane["w"]
    py = v * plane["h"]
    if not linear:
        return _plane_read(plane, math.floor(px), math.floor(py))
    fx = px - 0.5
    fy = py - 0.5
    x0 = math.floor(fx)
    y0 = math.floor(fy)
    tx = fx - x0
    ty = fy - y0
    a = _plane_read(plane, x0, y0)
    b = _plane_read(plane, x0 + 1, y0)
    c = _plane_read(plane, x0, y0 + 1)
    d = _plane_read(plane, x0 + 1, y0 + 1)
    return [
        (a[i] * (1 - tx) + b[i] * tx) * (1 - ty) + (c[i] * (1 - tx) + d[i] * tx) * ty
        for i in range(plane["c"])
    ]


def _post_image_from_plane(plane):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        PostImage,
    )

    data = np.ones((plane["h"], plane["w"], 4), dtype=np.float32)
    data[:, :, : plane["c"]] = plane["d"]
    return PostImage(plane["w"], plane["h"], data)


_DOF_W = 9
_DOF_H = 7
_DOF_UNIFORMS = {
    "textureSize0": (_DOF_W, _DOF_H, 1 / _DOF_W, 1 / _DOF_H),
    "targetSize": (_DOF_W, _DOF_H, 1 / _DOF_W, 1 / _DOF_H),
    "shaderParam0": (-0.002, 0.4, 0.001, -0.2),
    "systemParam": (-1.001, -1.001),
    "farAndSky": (0.001, -0.2, 0, 500),
    "noBlurCoc": 0.5,
    "direction": (1, 0),
    "depthTexelSize": (1 / _DOF_W, 1 / _DOF_H),
}


def _dof_fixtures():
    color = _image(
        _DOF_W,
        _DOF_H,
        lambda x, y: [
            x / _DOF_W,
            y / _DOF_H,
            (x + y) / (_DOF_W + _DOF_H),
            1.0,
        ],
    )
    depth = _image(
        _DOF_W,
        _DOF_H,
        lambda x, _y: [
            0.0 if x < 3 else 0.9 if x < 6 else 0.99 if x < 8 else 1.0,
            0.0,
            0.0,
            1.0,
        ],
    )
    medium = _image(
        _DOF_W,
        _DOF_H,
        lambda x, y: [
            x / _DOF_W,
            y / _DOF_H,
            0.4,
            0.3 if x < 4 else 0.6,
        ],
    )
    large = _image(
        _DOF_W,
        _DOF_H,
        lambda _x, _y: [0.7, 0.2, 0.3, 0.4],
    )
    return color, depth, medium, large


def test_dof_copy_sharp_primary_ignores_gaussian_slot():
    """来源：stageDof.test.ts，copies sharp primary image."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        dof_copy_pixel,
        dof_gaussian_pixel,
    )

    sharp = _image(
        _DOF_W,
        _DOF_H,
        lambda x, y: [x % 2, y % 2, (x + y) % 2, 1],
    )
    for x in (0, 1, 4, 7, 8):
        assert dof_copy_pixel(sharp, x, 3) == pytest.approx(
            _pixel(sharp, x, 3),
            abs=1e-6,
        )
    for focus_no_blur in (False, True):
        blurred = dof_gaussian_pixel(
            sharp,
            4,
            3,
            _DOF_UNIFORMS["direction"],
            focus_no_blur=focus_no_blur,
            no_blur_coc=_DOF_UNIFORMS["noBlurCoc"],
        )
        assert blurred[0] > 0.4
        assert dof_copy_pixel(sharp, 4, 3)[0] == 0


def test_dof_depth_interpolates_without_linear_depth_filter():
    """来源：stageDof.test.ts，interpolates magnified depth."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        sample_image,
        dof_linear_depth,
    )

    depth = _image(
        _DOF_W,
        _DOF_H,
        lambda x, y: [(x + y * 2) / (_DOF_W + _DOF_H * 2), 0, 0, 1],
    )
    for width, height in ((18, 14), (13, 11)):
        for y in range(height):
            for x in range(width):
                actual = dof_linear_depth(depth, x, y, width, height)
                expected = sample_image(
                    depth,
                    (x + 0.5) / width,
                    (y + 0.5) / height,
                    linear=True,
                )[0]
                assert (actual, actual, actual, 1.0) == pytest.approx(
                    (expected, expected, expected, 1.0),
                    abs=1e-6,
                )


def test_dof_down_derives_near_and_far_circle_of_confusion():
    """来源：stageDof.test.ts，derives near/far CoC."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        dof_down_pixel,
    )

    color, depth, _, _ = _dof_fixtures()
    for x in (1, 4, 7, 8):
        y = 3
        d = _pixel(depth, x, y)[0]
        distance = _DOF_UNIFORMS["systemParam"][1] / (
            d + _DOF_UNIFORMS["systemParam"][0]
        )
        near = max(
            min(
                1,
                max(
                    0,
                    _DOF_UNIFORMS["shaderParam0"][0] * distance
                    + _DOF_UNIFORMS["shaderParam0"][1],
                ),
            ),
            0,
        )
        far = max(
            min(
                1,
                max(
                    0,
                    _DOF_UNIFORMS["shaderParam0"][2] * distance
                    + _DOF_UNIFORMS["shaderParam0"][3],
                ),
            ),
            0,
        )
        assert dof_down_pixel(
            color,
            depth,
            x,
            y,
            _DOF_UNIFORMS["shaderParam0"],
            _DOF_UNIFORMS["systemParam"],
        ) == pytest.approx(
            [*_pixel(color, x, y)[:3], max(near, far)],
            abs=1e-6,
        )


def test_dof_near_expands_foreground_and_small_has_native_offsets():
    """来源：stageDof.test.ts，expands foreground and copies small."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        dof_near_pixel,
        dof_small_pixel,
    )

    _, _, medium, large = _dof_fixtures()
    for x in (2, 5):
        a = _pixel(medium, x, 3)
        b = _pixel(large, x, 3)
        assert dof_near_pixel(medium, large, x, 3) == pytest.approx(
            [*a[:3], 2 * max(a[3], b[3]) - a[3]],
            abs=1e-6,
        )
    for x in (2, 3, 4, 5, 7):
        assert dof_small_pixel(medium, x, 3) == pytest.approx(
            _pixel(medium, x, 3),
            abs=1e-6,
        )


def test_dof_combine_blends_by_depth_and_excludes_sky():
    """来源：stageDof.test.ts，blends by depth excludes sky."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        dof_combine_pixel,
    )

    color, depth, medium, large = _dof_fixtures()
    for x in (1, 4, 7, 8):
        y = 3
        original = _pixel(color, x, y)
        med = _pixel(medium, x, y)
        big = _pixel(large, x, y)
        d = _pixel(depth, x, y)[0]
        distance = _DOF_UNIFORMS["systemParam"][1] / (
            d + _DOF_UNIFORMS["systemParam"][0]
        )
        coc = (
            0.0
            if distance > _DOF_UNIFORMS["farAndSky"][3]
            else max(
                med[3],
                min(
                    1.0,
                    max(
                        0.0,
                        _DOF_UNIFORMS["farAndSky"][0] * distance
                        + _DOF_UNIFORMS["farAndSky"][1],
                    ),
                ),
            )
        )
        a = min(1.0, max(0.0, -1.25 * coc + 1.25))
        b = min(1.0, max(0.0, 1.25 * coc - 0.24999998))
        expected = [
            original[index] * (1 - coc) + (a * med[index] + b * big[index]) * coc
            for index in range(3)
        ]
        assert dof_combine_pixel(
            color,
            medium,
            large,
            depth,
            x,
            y,
            _DOF_UNIFORMS["systemParam"],
            _DOF_UNIFORMS["farAndSky"],
        ) == pytest.approx([*expected, 1.0], abs=1e-6)


def test_dof_gaussian_two_directions_and_focus_no_blur_rule():
    """来源：stageDof.test.ts，both Gaussian directions/focus rule."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        dof_gaussian_pixel,
    )

    _, _, medium, _ = _dof_fixtures()
    weights = [
        0.199471,
        0.176033,
        0.120985,
        0.064759,
        0.026995,
        0.008764,
    ]
    for focus_no_blur in (False, True):
        for x in (2, 4, 7):
            center = _pixel(medium, x, 3)
            total_values = [center[index] * weights[0] for index in range(4)]
            total = weights[0]
            for index in range(1, 6):
                for offset in (-index, index):
                    tap = _pixel(
                        medium,
                        min(_DOF_W - 1, max(0, x + offset)),
                        3,
                    )
                    if focus_no_blur and tap[3] < _DOF_UNIFORMS["noBlurCoc"]:
                        continue
                    for channel in range(3 if focus_no_blur else 4):
                        total_values[channel] += tap[channel] * weights[index]
                    total += weights[index]
            expected = [
                (
                    total_values[channel]
                    if focus_no_blur and channel == 3
                    else total_values[channel] / total
                )
                for channel in range(4)
            ]
            assert dof_gaussian_pixel(
                medium,
                x,
                3,
                _DOF_UNIFORMS["direction"],
                focus_no_blur=focus_no_blur,
                no_blur_coc=_DOF_UNIFORMS["noBlurCoc"],
            ) == pytest.approx(expected, abs=1e-6)


_FXAA_W = 24
_FXAA_H = 20


def _fxaa_scene() -> np.ndarray:
    data = np.zeros((_FXAA_H, _FXAA_W, 4), dtype=np.float64)
    for y in range(_FXAA_H):
        for x in range(_FXAA_W):
            diagonal = 1.0 if x * 1.3 + y > 18 else 0.15
            stripe = 0.35 if (x + 2 * y) % 7 == 0 else 0.0
            data[y, x] = [
                diagonal * 0.9 + stripe * 0.2,
                diagonal * 0.6 + stripe,
                diagonal * 0.3,
                0.25 + x / 40,
            ]
    return data


def _fxaa_reference(data: np.ndarray, x: int, y: int) -> list[float]:
    height, width = data.shape[:2]

    def sample(u: float, v: float) -> list[float]:
        fx = u * width - 0.5
        fy = v * height - 0.5
        x0 = math.floor(fx)
        y0 = math.floor(fy)
        tx = fx - x0
        ty = fy - y0

        def read(rx: int, ry: int) -> list[float]:
            cx = min(max(rx, 0), width - 1)
            cy = min(max(ry, 0), height - 1)
            return [float(v) for v in data[cy, cx]]

        a = read(x0, y0)
        b = read(x0 + 1, y0)
        c = read(x0, y0 + 1)
        d = read(x0 + 1, y0 + 1)
        return [
            (a[i] * (1 - tx) + b[i] * tx) * (1 - ty)
            + (c[i] * (1 - tx) + d[i] * tx) * ty
            for i in range(4)
        ]

    def luma(color: list[float]) -> float:
        return 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]

    u = (x + 0.5) / width
    v = (y + 0.5) / height
    rx = 1.0 / width
    ry = 1.0 / height
    zu = u - rx * 0.25
    zv = v - ry * 0.25
    nw = sample(zu, zv)
    ne = sample(zu + rx, zv)
    sw = sample(zu, zv + ry)
    se = sample(zu + rx, zv + ry)
    base = sample(u, v)
    lnw, lne, lsw, lse, lm = (
        luma(nw),
        luma(ne),
        luma(sw),
        luma(se),
        luma(base),
    )
    luma_min = min(lm, lnw, lne, lsw, lse)
    luma_max = max(lm, lnw, lne, lsw, lse)
    dx = -(lnw + lne - (lsw + lse))
    dy = lnw + lsw - (lne + lse)
    reduce = max((lnw + lne + lsw + lse) * (0.25 / 8.0), 1.0 / 128.0)
    reciprocal = 1.0 / (min(abs(dx), abs(dy)) + reduce)
    dx = min(8.0, max(-8.0, dx * reciprocal)) * rx
    dy = min(8.0, max(-8.0, dy * reciprocal)) * ry

    def tap(offset: float) -> list[float]:
        return sample(u + dx * (offset - 0.5), v + dy * (offset - 0.5))

    a1 = tap(1 / 3)
    a2 = tap(2 / 3)
    rgb_a = [0.5 * (a1[i] + a2[i]) for i in range(3)]
    b1 = tap(0)
    b2 = tap(1)
    rgb_b = [rgb_a[i] * 0.5 + 0.25 * (b1[i] + b2[i]) for i in range(3)]
    luma_b = luma(rgb_b)
    rgb = rgb_a if luma_b < luma_min or luma_b > luma_max else rgb_b
    return [*rgb, base[3]]


def test_fxaa3_matches_reference_every_pixel_and_changes_edges():
    """来源：stageFxaa3.test.ts，每像素参考一致。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        PostImage,
        fxaa3_pixel,
    )

    data = _fxaa_scene()
    scene = PostImage(
        _FXAA_W,
        _FXAA_H,
        data.astype(np.float32),
    )
    worst = 0.0
    changed = 0
    for y in range(_FXAA_H):
        for x in range(_FXAA_W):
            got = fxaa3_pixel(scene, x, y)
            want = _fxaa_reference(data, x, y)
            for actual, expected in zip(got, want, strict=True):
                worst = max(worst, abs(actual - expected))
            if abs(got[0] - data[y, x, 0]) > 1e-4:
                changed += 1
            assert got[3] == pytest.approx(data[y, x, 3], abs=1e-6)
    assert worst < 1e-6
    assert changed > 20


def test_fxaa3_leaves_flat_image_unchanged():
    """来源：stageFxaa3.test.ts，flat image unchanged。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        PostImage,
        fxaa3_pixel,
    )

    flat = PostImage.create(
        _FXAA_W,
        _FXAA_H,
        fill=0.4,
    )
    for x, y in ((0, 0), (5, 7), (_FXAA_W - 1, _FXAA_H - 1)):
        assert fxaa3_pixel(flat, x, y) == pytest.approx(
            (0.4, 0.4, 0.4, 0.4),
            abs=1e-6,
        )


def _staircase(width: int, height: int):
    scene = _plane(width, height)
    for y in range(height):
        for x in range(width):
            on = x > 6 + math.floor(y / 2) or (y == 3 and x < 5)
            value = 0.9 if on else 0.1
            scene["d"][y, x] = [value, value * 0.8, value * 0.5, 1]
    return scene


def _reference_edges(scene, threshold: float):
    out = _plane(scene["w"], scene["h"])

    def luma(x, y):
        rgb = _plane_read(scene, x, y)
        return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]

    for y in range(scene["h"]):
        for x in range(scene["w"]):
            current = luma(x, y)
            around = (
                luma(x - 1, y),
                luma(x, y - 1),
                luma(x + 1, y),
                luma(x, y + 1),
            )
            out["d"][y, x] = [
                1.0 if abs(current - value) >= threshold else 0.0 for value in around
            ]
    return out


def _reference_weights(edges, area, distance: int):
    out = _plane(edges["w"], edges["h"])
    max_steps = 8

    def edge(u, v):
        return _plane_tex(edges, u, v, True)

    def search(u0, v0, start, step, horizontal):
        index = start
        value = 0.0
        channel = 1 if horizontal else 0
        while index > -2 * max_steps if step < 0 else index < 2 * max_steps:
            tap = (
                edge(
                    u0 + index / edges["w"],
                    v0,
                )
                if horizontal
                else edge(
                    u0,
                    v0 + index / edges["h"],
                )
            )
            value = tap[channel]
            if value < 0.9:
                return (
                    max(index + 1.5 - 2 * value, -2 * max_steps)
                    if step < 0
                    else min(index - 1.5 + 2 * value, 2 * max_steps)
                )
            index += step
        return (
            max(index + 1.5 - 2 * value, -2 * max_steps)
            if step < 0
            else min(index - 1.5 + 2 * value, 2 * max_steps)
        )

    def area_at(dx, dy, e1, e2):
        size = distance * 5
        px = distance * math.floor(4 * e1 + 0.5) + dx
        py = distance * math.floor(4 * e2 + 0.5) + dy
        value = _plane_tex(
            area,
            px / (size - 1),
            py / (size - 1),
            False,
        )
        return value[0], value[1]

    for y in range(edges["h"]):
        for x in range(edges["w"]):
            u = (x + 0.5) / edges["w"]
            v = (y + 0.5) / edges["h"]
            er, eg = _plane_read(edges, x, y)[:2]
            result = [0.0, 0.0, 0.0, 0.0]
            if eg:
                left = search(u, v, -1.5, -2, True)
                right = search(u, v, 1.5, 2, True)
                e1 = edge(u + left / edges["w"], v - 0.25 / edges["h"])[0]
                e2 = edge(
                    u + (right + 1) / edges["w"],
                    v - 0.25 / edges["h"],
                )[0]
                result[0], result[1] = area_at(
                    abs(left),
                    abs(right),
                    e1,
                    e2,
                )
            if er:
                up = search(u, v, -1.5, -2, False)
                down = search(u, v, 1.5, 2, False)
                e1 = edge(u - 0.25 / edges["w"], v + up / edges["h"])[1]
                e2 = edge(
                    u - 0.25 / edges["w"],
                    v + (down + 1) / edges["h"],
                )[1]
                result[2], result[3] = area_at(
                    abs(up),
                    abs(down),
                    e1,
                    e2,
                )
            out["d"][y, x] = result
    return out


def _reference_blend(scene, weights):
    out = _plane(scene["w"], scene["h"])
    for y in range(scene["h"]):
        for x in range(scene["w"]):
            u = (x + 0.5) / scene["w"]
            v = (y + 0.5) / scene["h"]
            top_left = _plane_read(weights, x, y)
            bottom = _plane_read(weights, x, y + 1)[1]
            right = _plane_read(weights, x + 1, y)[3]
            values = [top_left[0], bottom, top_left[2], right]
            cubed = [value**3 for value in values]
            total = sum(cubed)
            color = _plane_read(scene, x, y)
            if total >= 1e-5:
                taps = (
                    _plane_tex(
                        scene,
                        u,
                        v - values[0] / scene["h"],
                        True,
                    ),
                    _plane_tex(
                        scene,
                        u,
                        v + values[1] / scene["h"],
                        True,
                    ),
                    _plane_tex(
                        scene,
                        u - values[2] / scene["w"],
                        v,
                        True,
                    ),
                    _plane_tex(
                        scene,
                        u + values[3] / scene["w"],
                        v,
                        True,
                    ),
                )
                color = [
                    sum(taps[index][channel] * cubed[index] for index in range(4))
                    / total
                    for channel in range(4)
                ]
            out["d"][y, x] = color
    return out


def _max_difference(left, right) -> float:
    return float(np.max(np.abs(left["d"] - right["d"])))


def test_mlaa_edge_pass_matches_reference():
    """来源：stageMlaa.test.ts，edge pass。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        mlaa_edges,
    )

    scene = _staircase(22, 18)
    got = mlaa_edges(_post_image_from_plane(scene), 0.1)
    got_plane = {"w": 22, "h": 18, "c": 4, "d": got.data.astype(np.float64)}
    want = _reference_edges(scene, 0.1)
    assert _max_difference(got_plane, want) == 0
    assert np.any(want["d"] == 1)


@pytest.mark.parametrize("distance", [9, 33])
def test_mlaa_weight_and_blend_match_reference(distance):
    """来源：stageMlaa.test.ts，weight/blend 9 与 33。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (
        build_mlaa_area,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        mlaa_blend,
        mlaa_edges,
        mlaa_weights,
        mlaa_area_image,
    )

    width, height = 22, 18
    scene = _staircase(width, height)
    edges_plane = _reference_edges(scene, 0.1)
    area_image = mlaa_area_image(build_mlaa_area(distance))
    area = {
        "w": area_image.width,
        "h": area_image.height,
        "c": 4,
        "d": area_image.data.astype(np.float64),
    }
    got_edges = mlaa_edges(
        _post_image_from_plane(scene),
        0.1,
    )
    got_weights = mlaa_weights(got_edges, area_image, distance)
    got_weights_plane = {
        "w": width,
        "h": height,
        "c": 4,
        "d": got_weights.data.astype(np.float64),
    }
    want_weights = _reference_weights(edges_plane, area, distance)
    assert _max_difference(got_weights_plane, want_weights) < 1e-6
    assert np.any(want_weights["d"] > 0)
    stored = np.round(got_weights_plane["d"] * 255) / 255
    stored_plane = {
        "w": width,
        "h": height,
        "c": 4,
        "d": stored,
    }
    got = mlaa_blend(
        _post_image_from_plane(scene),
        _post_image_from_plane(stored_plane),
    )
    got_plane = {
        "w": width,
        "h": height,
        "c": 4,
        "d": got.data.astype(np.float64),
    }
    want = _reference_blend(scene, stored_plane)
    assert _max_difference(got_plane, want) < 1e-6
    assert np.count_nonzero(np.abs(got_plane["d"] - scene["d"]) > 1e-6) > 8
    assert np.min(got_plane["d"]) >= 0.1 * 0.5 - 1e-9
    assert np.max(got_plane["d"]) <= 1 + 1e-9


def test_mlaa_flat_image_has_no_edges_or_weights():
    """来源：stageMlaa.test.ts，flat image unchanged。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        PostImage,
        mlaa_edges,
    )

    flat = PostImage.create(22, 18)
    flat.data[:, :] = (0.4, 0.5, 0.6, 1.0)
    edges = mlaa_edges(flat, 0.1)
    assert np.all(edges.data == 0)


def test_stage_color2_pixel_matches_shader_formula():
    """补充 Stage post Color2 shader 的纯像素合同。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        color2_pixel,
    )

    color = (0.2, 0.4, 0.8, 0.75)
    saturation = (1.1, 0.9, 0.7, 0.6)
    curve = (0.05, 1.2, 1.1, 1.4)
    result = color2_pixel(color, saturation, curve)
    base = [max(value, 0.0) for value in color]
    rgb = [(value + 1.0) ** curve[3] - 1.0 for value in base[:3]]
    rgb = [value ** curve[2] + curve[0] for value in rgb]
    rgb = [max(0.0, value * curve[1] + 0.5) for value in rgb]
    mono = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    expected = [
        mono * saturation[index] * (1 - saturation[3]) + rgb[index] * saturation[3]
        for index in range(3)
    ]
    assert result == pytest.approx((*expected, color[3]), abs=1e-6)
