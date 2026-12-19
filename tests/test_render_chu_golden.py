"""中二 2862 MASTER 的 8 帧黑盒 parity 回归。

素材与站点 golden 位于不入库的 ``local/scratch``；CI 没有这些大文件时跳过。开发机
执行全量测试时会真实跑一遍软件 GL，并同时约束平均与单帧差异，防止后续调整把
Field/HUD/音符结构整体带偏。
"""

from __future__ import annotations

import json
import shutil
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


@pytest.mark.xfail(
    strict=True,
    reason="CP1 P0：真实 AFB 特效、完整 Note render-state 与 AIR band 尚未接入",
)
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
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
    )

    manifest = json.loads((GOLDEN / "manifest.json").read_text(encoding="utf-8"))
    golden = {
        float(item["time"]): GOLDEN / Path(item["path"]).name for item in manifest
    }
    assets = EngineAssets(
        EngineManifest(
            "https://assets2.lxns.net/chunithm/engine/releases/20261121-tap-miss/",
            "https://assets2.lxns.net/chunithm/engine/stages/",
        ),
        read_pack(required[0].read_bytes()),
        read_pack(required[1].read_bytes()),
        read_pack(required[2].read_bytes()),
        read_pack(required[3].read_bytes(), expected_engine="chunithm-sfx"),
        required[4].read_bytes(),
    )
    chart_text = (
        CACHE / "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    ).read_text(encoding="utf-8")
    score = parse_lxchu_score(parse_lxchu(chart_text, ChuDifficulty.MASTER))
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
    )
    metrics: list[tuple[float, float, float]] = []
    try:
        for seconds in TIMES:
            actual = np.asarray(
                Image.frombytes(
                    "RGB",
                    (1920, 1080),
                    renderer.render(seconds),
                ),
                dtype="f4",
            )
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

    assert max(item[1] for item in metrics) < 35.0
    assert min(item[2] for item in metrics) > 0.43
    assert sum(item[1] for item in metrics) / len(metrics) < 22.0
    assert sum(item[2] for item in metrics) / len(metrics) > 0.60
