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
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
CACHE = SCRATCH / "service-cache"
PACKS = SCRATCH / "cache_packs"
GOLDEN = SCRATCH / "ref/golden_2862"
TIMES = (2.0, 8.5, 20.0, 35.0, 50.0, 70.0, 95.0, 102.0)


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
        parse_lxchu,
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
    score = parse_lxchu_score(parse_lxchu(chart_text, ChuDifficulty.MASTER))
    lifecycle = LxchuLifecycle(score)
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
            "スパイダーダンス",
            "Toby Fox [UNDERTALE]",
            "MASTER",
            "14",
            28,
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
    )
    metrics: list[tuple[float, float, float]] = []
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
            actual = np.asarray(actual_image, dtype="f4")
            expected = np.asarray(
                Image.open(golden[seconds]).convert("RGB").crop((0, 0, 1920, 1080)),
                dtype="f4",
            )
            delta = np.abs(actual - expected)
            foreground_expected = expected.max(axis=2) > 48
            foreground_actual = actual.max(axis=2) > 48
            intersection = (foreground_expected & foreground_actual).sum()
            union = (foreground_expected | foreground_actual).sum()
            metrics.append(
                (
                    seconds,
                    float(delta.mean()),
                    float(intersection / max(1, union)),
                )
            )
    finally:
        renderer.close()

    metrics_path = os.environ.get("AWMC_CHU_GOLDEN_METRICS")
    if metrics_path:
        Path(metrics_path).write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    # CP1 closure gate: the old xfail-era bounds stay as regression rails, while
    # these tighter bounds require semantic HUD/lifecycle/effect integration.
    assert max(item[1] for item in metrics) < 11.0
    assert min(item[2] for item in metrics) > 0.74
    assert sum(item[1] for item in metrics) / len(metrics) < 7.0
    assert sum(item[2] for item in metrics) / len(metrics) > 0.85
