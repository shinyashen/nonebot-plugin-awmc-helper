"""中二 2862 MASTER 的 8 帧黑盒 parity 回归。

素材与站点 golden 位于不入库的 ``local/scratch``；CI 没有这些大文件时跳过。开发机
执行全量测试时会真实跑一遍软件 GL，并同时约束平均与单帧差异，防止后续调整把
Field/HUD/音符结构整体带偏。
"""

from __future__ import annotations

import os
import json
import shutil
import hashlib
import statistics
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
CACHE = SCRATCH / "service-cache"
PACKS = SCRATCH / "cache_packs"
GOLDEN = SCRATCH / "ref/golden_2862"
TIMES = (2.0, 8.5, 20.0, 35.0, 50.0, 70.0, 95.0, 102.0)
HUD_CROP_HEIGHT = 180
LAYER_FOREGROUND_THRESHOLD = 12
CONTENT_WIDTH = 1900
CONTENT_HEIGHT = 1080
PIXEL_DIFF_THRESHOLD = 48


def _foreground(image: np.ndarray) -> np.ndarray:
    return image.max(axis=2) > LAYER_FOREGROUND_THRESHOLD


def _dilate(mask: np.ndarray, radius: int = 2) -> np.ndarray:
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    result = np.zeros_like(mask)
    height, width = mask.shape
    for y in range(radius * 2 + 1):
        for x in range(radius * 2 + 1):
            result |= padded[y : y + height, x : x + width]
    return result


def _ratio(numerator: np.ndarray | int, denominator: np.ndarray | int) -> float:
    numerator_value = int(np.asarray(numerator).sum())
    denominator_value = int(np.asarray(denominator).sum())
    return numerator_value / max(1, denominator_value)


def _content(image: np.ndarray) -> np.ndarray:
    """裁掉页面截图右侧的浏览器留白，只保留实际 canvas 内容。"""
    return image[:CONTENT_HEIGHT, :CONTENT_WIDTH]


def _masked_mean(values: np.ndarray, mask: np.ndarray) -> float | None:
    selected = values[mask]
    return float(selected.mean()) if selected.size else None


def _diff_image(actual: np.ndarray, expected: np.ndarray) -> np.ndarray:
    delta = np.abs(actual.astype("f4") - expected.astype("f4")).max(axis=2)
    return np.clip(delta * 8.0, 0.0, 255.0).astype("u1")


def _panel(image: np.ndarray, label: str) -> Image.Image:
    source = Image.fromarray(image)
    if source.mode != "RGB":
        source = source.convert("RGB")
    panel = source.resize((950, 540), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(panel)
    draw.text(
        (10, 8),
        label,
        fill=(255, 255, 255),
        stroke_width=2,
        stroke_fill=(0, 0, 0),
    )
    return panel


def _comparison_sheet(
    actual_layer: np.ndarray,
    actual_frame: np.ndarray,
    expected: np.ndarray,
    layer_name: str,
    seconds: float,
) -> Image.Image:
    sheet = Image.new("RGB", (1900, 1080), (0, 0, 0))
    sheet.paste(_panel(actual_layer, f"{layer_name} @ t={seconds:g}"), (0, 0))
    sheet.paste(_panel(actual_frame, "actual composite"), (950, 0))
    sheet.paste(_panel(expected, "upstream golden"), (0, 540))
    sheet.paste(_panel(_diff_image(actual_frame, expected), "abs diff x8"), (950, 540))
    return sheet


def _frame_comparison(
    frames: list[tuple[float, np.ndarray, np.ndarray]],
) -> Image.Image:
    width, height = 380, 214
    sheet = Image.new("RGB", (width * len(frames), height * 2), (0, 0, 0))
    draw = ImageDraw.Draw(sheet)
    for index, (seconds, actual, expected) in enumerate(frames):
        for row, (image, label) in enumerate(
            ((actual, "actual"), (expected, "golden"))
        ):
            panel = Image.fromarray(image).resize(
                (width, height),
                Image.Resampling.LANCZOS,
            )
            x, y = index * width, row * height
            sheet.paste(panel, (x, y))
            draw.text(
                (x + 8, y + 6),
                f"{label} t={seconds:g}",
                fill=(255, 255, 255),
                stroke_width=2,
                stroke_fill=(0, 0, 0),
            )
    return sheet


def _render_gl_layer(
    renderer,
    seconds: float,
    draws,
) -> np.ndarray:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        order_draws,
    )

    renderer._frame_ms = seconds * 1000.0  # pyright: ignore[reportPrivateUsage]
    renderer.fbo.use()
    renderer.ctx.viewport = (0, 0, renderer.width, renderer.height)
    renderer.ctx.clear(0.0, 0.0, 0.0, 1.0, depth=1.0)
    for draw in order_draws(draws()):
        draw.draw()
    renderer.ctx.finish()
    data = renderer.fbo.read(components=3)
    frame = np.frombuffer(data, dtype="u1").reshape(
        renderer.height,
        renderer.width,
        3,
    )
    return np.ascontiguousarray(frame[::-1])


def _layer_metrics(
    actual_layer: np.ndarray,
    actual_frame: np.ndarray,
    expected: np.ndarray,
    *,
    expected_dynamic: np.ndarray,
    expected_static: np.ndarray,
    exclude_hud: bool,
) -> dict[str, float | None]:
    actual_mask = _foreground(actual_layer)
    expected_foreground = _foreground(expected)
    if exclude_hud:
        actual_mask = actual_mask.copy()
        expected_dynamic = expected_dynamic.copy()
        expected_static = expected_static.copy()
        actual_mask[:HUD_CROP_HEIGHT] = False
        expected_dynamic[:HUD_CROP_HEIGHT] = False
        expected_static[:HUD_CROP_HEIGHT] = False
    mask = _dilate(actual_mask)
    padded_mask = mask | (expected_dynamic & _dilate(actual_mask, 4))
    isolated_delta = np.abs(actual_layer.astype("f4") - expected.astype("f4"))
    composite_delta = np.abs(actual_frame.astype("f4") - expected.astype("f4"))
    return {
        "coverage": float(actual_mask.mean()),
        # 独立层天然带黑色透明底，不能直接和已经叠满全部层的 golden 逐像素相比。
        "isolated_mae": _masked_mean(isolated_delta.mean(axis=2), actual_mask),
        # 分层验收使用图层实际覆盖区内的完整合成帧差异，既保留分层定位，又比较最终颜色。
        "composite_mae": _masked_mean(composite_delta.mean(axis=2), actual_mask),
        "dynamic_composite_mae": _masked_mean(
            composite_delta.mean(axis=2),
            actual_mask & expected_dynamic,
        ),
        "static_composite_mae": _masked_mean(
            composite_delta.mean(axis=2),
            actual_mask & expected_static,
        ),
        "foreground_precision": _ratio(
            actual_mask & _dilate(expected_foreground, 2),
            actual_mask,
        ),
        "dynamic_precision": _ratio(
            actual_mask & expected_dynamic,
            actual_mask,
        ),
        "static_precision": _ratio(
            actual_mask & expected_static,
            actual_mask,
        ),
        "dynamic_coverage": _ratio(
            actual_mask & expected_dynamic,
            expected_dynamic,
        ),
        "padded_mask_ratio": float(padded_mask.mean()),
    }


def test_chu_2862_master_eight_frame_parity():
    required = (
        CACHE / "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin",
        CACHE / "e5ad6c9e82f0147254f8e69dbd1561eaf8650e1551f621b85f7edb48a16018eb.bin",
        PACKS / "chunithm-hud.bin",
        PACKS / "chunithm-sfx.bin",
        PACKS / "judge-timing.bin",
        GOLDEN / "manifest.json",
    )
    if any(not path.exists() for path in required):
        pytest.skip("缺少本地中二 golden 或引擎样本")
    if shutil.which("ffmpeg") is None:
        pytest.skip("需要 ffmpeg")

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        JudgeTimingConfig,
        LxchuRenderSettings,
        parse_lxchu,
        step_for_ms,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        HudChartInfo,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        EngineAssets,
        EngineManifest,
        ChartResourceStore,
        load_effect_bundle_set,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        load_effect_texture_pngs,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_scene import (  # noqa: E501
        EffectScene,
        build_effect_scene_plan,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        parse_effect_manifest,
    )

    manifest = json.loads((GOLDEN / "manifest.json").read_text(encoding="utf-8"))
    golden = {
        float(item["time"]): GOLDEN / Path(item["path"]).name for item in manifest
    }
    engine_manifest = EngineManifest(
        "https://assets2.lxns.net/chunithm/engine/releases/20261121-tap-miss/",
        "https://assets2.lxns.net/chunithm/engine/stages/",
    )
    chart_text = (
        CACHE / "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    ).read_text(encoding="utf-8")
    document = parse_lxchu(chart_text, ChuDifficulty.MASTER)
    assert document.header.title == "スパイダーダンス"
    assert document.header.artist == "Toby Fox「UNDERTALE」"
    score = parse_lxchu_score(document)
    judge = JudgeTimingConfig.from_bytes(required[4].read_bytes())
    lifecycle = LxchuLifecycle(
        score,
        LxchuRenderSettings(
            judge_config=judge,
            judge_lead_ms=judge.autoplay_threshold_ms,
        ),
    )
    score = lifecycle.score
    effect_plan = build_effect_scene_plan(score, lifecycle)
    effect_manifest_url = engine_manifest.base_url + "effects/resources.json"
    effect_manifest_raw = json.loads(
        (PACKS / "resources.json").read_text(encoding="utf-8")
    )
    effect_manifest = parse_effect_manifest(effect_manifest_raw)
    effect_manifest_sha = hashlib.sha256(
        json.dumps(
            effect_manifest_raw,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    with ChartResourceStore(CACHE) as resource_store:
        effect_set = load_effect_bundle_set(
            effect_manifest,
            effect_plan.requests.possible_resources,
            manifest_url=effect_manifest_url,
            manifest_sha256=effect_manifest_sha,
            fetch=resource_store.fetch,
        )
        effect_textures = load_effect_texture_pngs(
            effect_set,
            effect_plan.requests.possible_resources,
            fetch=resource_store.fetch,
        )
    assets = EngineAssets(
        manifest=engine_manifest,
        main=read_pack(required[0].read_bytes()),
        textures=read_pack(required[1].read_bytes()),
        hud=read_pack(required[2].read_bytes()),
        sfx=read_pack(required[3].read_bytes(), expected_engine="chunithm-sfx"),
        judge_timing=required[4].read_bytes(),
        effects=effect_set,
    )
    effect_scene = EffectScene(
        effect_plan,
        {
            resource_id: effect_set.effect(resource_id)
            for resource_id in effect_plan.requests.possible_resources
        },
    )
    renderer = ChunithmGlRenderer(
        assets,
        score,
        width=1920,
        height=1080,
        hud_chart=HudChartInfo(
            document.header.title or "",
            document.header.artist or "",
            "MASTER",
            "14",
            28,
            mirror=False,
        ),
        jacket=(
            CACHE
            / "82508c13202717aa17885d2011d4ea6ab5b847ae71e263bfa46fa949b6eb95b6.png"
        ).read_bytes(),
        font_path=ROOT / "static/chu/font/FOT-RodinNTLGPro-B.otf",
        line_color_id=7,
        field_mask_shown=False,
        effect_scene=effect_scene,
        effect_textures=effect_textures,
        lifecycle=lifecycle,
    )
    assert renderer._lifecycle is lifecycle  # pyright: ignore[reportPrivateUsage]
    golden_images = {
        seconds: _content(
            np.asarray(Image.open(path).convert("RGB"), dtype="u1"),
        )
        for seconds, path in golden.items()
    }
    golden_median = np.median(
        np.stack([golden_images[seconds] for seconds in TIMES]),
        axis=0,
    ).astype("u1")
    metrics: list[dict[str, object]] = []
    comparison_frames: list[tuple[float, np.ndarray, np.ndarray]] = []
    dump_dir = os.environ.get("AWMC_CHU_GOLDEN_OUT")
    if dump_dir:
        Path(dump_dir).mkdir(parents=True, exist_ok=True)
    try:
        for seconds in TIMES:
            actual_image = Image.frombytes(
                "RGB",
                (1920, 1080),
                renderer.render(seconds),
            )
            if dump_dir:
                actual_image.save(Path(dump_dir) / f"2862_master_t{seconds:g}.png")
            actual_u8 = _content(np.asarray(actual_image, dtype="u1"))
            actual = actual_u8.astype("f4")
            expected_u8 = golden_images[seconds]
            expected = expected_u8.astype("f4")
            delta = np.abs(actual - expected)
            foreground_expected = expected.max(axis=2) > PIXEL_DIFF_THRESHOLD
            foreground_actual = actual.max(axis=2) > PIXEL_DIFF_THRESHOLD
            intersection = (foreground_expected & foreground_actual).sum()
            union = (foreground_expected | foreground_actual).sum()
            expected_deviation = np.abs(
                expected_u8.astype("i2") - golden_median.astype("i2")
            ).max(axis=2)
            dynamic = expected_deviation > 12
            static = (golden_median.max(axis=2) > 16) & ~dynamic

            field = _render_gl_layer(
                renderer,
                seconds,
                renderer._field_draws,  # pyright: ignore[reportPrivateUsage]
            )[:CONTENT_HEIGHT, :CONTENT_WIDTH]
            notes = _render_gl_layer(
                renderer,
                seconds,
                renderer._note_draws,  # pyright: ignore[reportPrivateUsage]
            )[:CONTENT_HEIGHT, :CONTENT_WIDTH]
            effects = _render_gl_layer(
                renderer,
                seconds,
                renderer._effect_draws,  # pyright: ignore[reportPrivateUsage]
            )[:CONTENT_HEIGHT, :CONTENT_WIDTH]
            step = step_for_ms(seconds * 1000.0)
            snapshot = renderer._lifecycle.snapshot(step)  # pyright: ignore[reportPrivateUsage]
            hud = renderer._hud.render(  # pyright: ignore[reportPrivateUsage]
                score=max(0, snapshot.hud.score),
                combo=max(0, snapshot.hud.combo),
                counts=snapshot.hud.counts,
                gauge=snapshot.hud.gauge,
                text_seconds=max(0.0, seconds),
            )
            hud_background = Image.new("RGBA", (1920, 1080), (0, 0, 0, 255))
            hud_background.alpha_composite(hud)
            hud_layer = _content(
                np.asarray(hud_background.convert("RGB"), dtype="u1"),
            )
            hud_delta = np.abs(
                hud_layer[:HUD_CROP_HEIGHT].astype("f4") - expected[:HUD_CROP_HEIGHT]
            )
            hud_expected_fg = _foreground(expected_u8[:HUD_CROP_HEIGHT])
            hud_actual_fg = _foreground(hud_layer[:HUD_CROP_HEIGHT])
            layer_metrics = {
                "hud": {
                    "masked_mae": float(hud_delta.mean()),
                    "foreground_iou": _ratio(
                        hud_actual_fg & hud_expected_fg,
                        hud_actual_fg | hud_expected_fg,
                    ),
                },
                "field": _layer_metrics(
                    field.astype("f4"),
                    actual,
                    expected,
                    expected_dynamic=dynamic,
                    expected_static=static,
                    exclude_hud=True,
                ),
                "notes": _layer_metrics(
                    notes.astype("f4"),
                    actual,
                    expected,
                    expected_dynamic=dynamic,
                    expected_static=static,
                    exclude_hud=True,
                ),
                "effects": _layer_metrics(
                    effects.astype("f4"),
                    actual,
                    expected,
                    expected_dynamic=dynamic,
                    expected_static=static,
                    exclude_hud=True,
                ),
            }
            if dump_dir:
                layer_dir = Path(dump_dir) / "layers" / f"t{seconds:g}"
                layer_dir.mkdir(parents=True, exist_ok=True)
                Image.fromarray(actual_u8).save(layer_dir / "full.png")
                Image.fromarray(expected_u8).save(layer_dir / "expected.png")
                Image.fromarray(_diff_image(actual_u8, expected_u8)).save(
                    layer_dir / "full_diff_x8.png"
                )
                Image.fromarray(field).save(layer_dir / "field.png")
                Image.fromarray(notes).save(layer_dir / "notes.png")
                Image.fromarray(effects).save(layer_dir / "effects.png")
                Image.fromarray(hud_layer).save(layer_dir / "hud.png")
                layer_images = {
                    "field": field,
                    "notes": notes,
                    "effects": effects,
                    "hud": hud_layer,
                }
                for name, image in layer_images.items():
                    Image.fromarray((_foreground(image) * 255).astype("u1")).save(
                        layer_dir / f"{name}_mask.png"
                    )
                    if name != "hud":
                        _comparison_sheet(
                            image,
                            actual_u8,
                            expected_u8,
                            name,
                            seconds,
                        ).save(layer_dir / f"{name}_compare.png")
                comparison_frames.append((seconds, actual_u8, expected_u8))
            metrics.append(
                {
                    "time": seconds,
                    "full": {
                        "mae": float(delta.mean()),
                        "bad_pixel_ratio": float(
                            (delta.max(axis=2) > PIXEL_DIFF_THRESHOLD).mean()
                        ),
                        "iou": float(intersection / max(1, union)),
                    },
                    "layers": layer_metrics,
                }
            )
        # 八帧采样之外的首个 soft-edge material：必须走 pass 16 深度快照路径，
        # 不能再次因顺序播放才出现的材质状态而中止。
        soft_edge_frame = np.frombuffer(
            renderer.render(2128 / 120),
            dtype="u1",
        )
        assert int(soft_edge_frame.max()) > 16
    finally:
        renderer.close()

    # CP1 closure gate: compare only the actual 1900x1080 canvas content. The
    # captured golden has a 20 px white browser gutter on its right edge.
    full_mae = [float(item["full"]["mae"]) for item in metrics]  # type: ignore[index]
    full_iou = [float(item["full"]["iou"]) for item in metrics]  # type: ignore[index]
    bad_pixel_ratio = [
        float(item["full"]["bad_pixel_ratio"])  # type: ignore[index]
        for item in metrics
    ]
    hud_mae = [
        float(item["layers"]["hud"]["masked_mae"])  # type: ignore[index]
        for item in metrics
    ]
    field_composite = [
        float(item["layers"]["field"]["composite_mae"])  # type: ignore[index]
        for item in metrics
    ]
    field_static_composite = [
        value
        for item in metrics
        if (
            value := item["layers"]["field"]["static_composite_mae"]  # type: ignore[index]
        )
        is not None
    ]
    notes_dynamic_composite = [
        value
        for item in metrics
        if (
            value := item["layers"]["notes"]["dynamic_composite_mae"]  # type: ignore[index]
        )
        is not None
    ]
    effects_dynamic_composite = [
        value
        for item in metrics
        if float(item["layers"]["effects"]["coverage"]) > 0.01  # type: ignore[index]
        and (
            value := item["layers"]["effects"]["dynamic_composite_mae"]  # type: ignore[index]
        )
        is not None
    ]
    assert max(full_mae) < 0.5
    assert min(full_iou) > 0.995
    assert sum(full_mae) / len(metrics) < 0.3
    assert sum(full_iou) / len(metrics) > 0.997
    assert max(bad_pixel_ratio) < 0.0025
    assert max(hud_mae) < 2.1
    assert statistics.mean(hud_mae) < 1.8
    assert (
        min(
            float(item["layers"]["field"]["foreground_precision"])  # type: ignore[index]
            for item in metrics
        )
        > 0.99
    )
    assert max(field_composite) < 3.5
    assert max(field_static_composite) < 4.0
    assert (
        min(
            float(item["layers"]["notes"]["dynamic_precision"])  # type: ignore[index]
            for item in metrics
        )
        > 0.98
    )
    assert max(notes_dynamic_composite) < 4.0
    assert (
        min(
            float(item["layers"]["effects"]["dynamic_precision"])  # type: ignore[index]
            for item in metrics
            if float(item["layers"]["effects"]["coverage"]) > 0.01  # type: ignore[index]
        )
        > 0.75
    )
    assert max(effects_dynamic_composite) < 1.0

    metrics_path = os.environ.get("AWMC_CHU_GOLDEN_METRICS")
    if metrics_path:
        Path(metrics_path).write_text(
            json.dumps(
                {
                    "method": (
                        "canvas-content 1900x1080; HUD=top-region; "
                        "Field/Notes/Effects=full-composite MAE inside isolated "
                        "layer footprints"
                    ),
                    "summary": {
                        "full": {
                            "mae_max": max(full_mae),
                            "mae_mean": statistics.mean(full_mae),
                            "iou_min": min(full_iou),
                            "iou_mean": statistics.mean(full_iou),
                            "bad_pixel_ratio_max": max(bad_pixel_ratio),
                        },
                        "hud": {
                            "masked_mae_mean": statistics.mean(hud_mae),
                            "masked_mae_max": max(hud_mae),
                        },
                        "field": {
                            "composite_mae_max": max(field_composite),
                            "static_composite_mae_max": max(field_static_composite),
                        },
                        "notes": {
                            "dynamic_composite_mae_max": max(notes_dynamic_composite),
                        },
                        "effects": {
                            "dynamic_composite_mae_max": max(effects_dynamic_composite),
                        },
                    },
                    "frames": metrics,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    if dump_dir and comparison_frames:
        _frame_comparison(comparison_frames).save(
            Path(dump_dir) / "frames_actual_vs_golden.png"
        )
