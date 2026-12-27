"""独立 Pebble spawn worker 的 Stage 默认上传链路验收。"""

from __future__ import annotations

import os
import json
import time
import asyncio
from pathlib import Path

import pytest


def _process_alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].strip().split()[0] != "Z"


async def _wait_marker(path: Path) -> dict[str, object]:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            raw = await asyncio.to_thread(path.read_text, encoding="utf-8")
        except FileNotFoundError:
            raw = None
        if raw is not None:
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                pass
        await asyncio.sleep(0.02)
    raise TimeoutError("Stage worker marker was not written")


def _fixtures():
    from test_render_chu_stage_gpu_service import (
        _stage_index,
        _stage_core_pack,
        _stage_texture_pack,
    )

    return _stage_core_pack(), _stage_texture_pack(), _stage_index()


@pytest.mark.asyncio
async def test_spawn_worker_runs_stage_default_chain_and_disposes(tmp_path):
    import stage_worker_spawn_helper

    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    core_pack, texture_pack, index_pack = _fixtures()
    output = tmp_path / "spawn-stage.mp4"
    facts = await chu_video._run_pebble_job(
        stage_worker_spawn_helper.stage_worker_default_chain,
        (
            str(output),
            core_pack,
            texture_pack,
            index_pack,
        ),
        timeout=30.0,
        operation="Stage spawn worker 合同",
    )

    assert facts["pid"] != os.getpid()
    assert facts["default_factory"] is True
    assert facts["executor_constructed"] is True
    assert facts["executor_bound"] is True
    assert (facts["bind_width"], facts["bind_height"]) == (16, 9)
    assert facts["executor_type"] == "Executor"
    assert facts["compiler_type"] == "StageFrameCompiler"
    assert facts["executed"] is True
    assert facts["base_role"] == "base"
    assert facts["field_role"] == "field"
    assert facts["draw_count"] == 0
    assert facts["provider_ready"] is True
    assert facts["frame_returned"] is True
    assert facts["stage_id"] == 11
    assert facts["diagnostic_messages"] == ()
    assert facts["video_bytes"] == b"spawn-video"
    assert facts["frames"] == 1
    assert facts["renderer_closed"] is True
    assert facts["executor_disposed"] == 1
    assert facts["textures_disposed"] == 1
    fetched = facts["fetched"]
    assert len(fetched) == 3
    assert fetched[0] == "https://assets.test/stage-indexes/stages.json"
    assert set(fetched[1:]) == {
        "https://assets.test/stage-objects/11.bin",
        "https://assets.test/stage-indexes/11-textures.bin",
    }
    await asyncio.sleep(0.05)
    assert not _process_alive(int(facts["pid"]))


@pytest.mark.asyncio
async def test_spawn_worker_cancel_default_stage_upload_leaves_no_process(tmp_path):
    import stage_worker_spawn_helper

    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    core_pack, texture_pack, index_pack = _fixtures()
    marker = tmp_path / "cancel-stage.json"
    task = asyncio.create_task(
        chu_video._run_pebble_job(
            stage_worker_spawn_helper.stage_worker_cancel_default_upload,
            (
                str(marker),
                core_pack,
                texture_pack,
                index_pack,
            ),
            timeout=None,
            operation="Stage spawn worker 取消",
        )
    )
    facts = await _wait_marker(marker)
    assert facts["executor_constructed"] is True
    assert facts["compiler_type"] == "StageFrameCompiler"
    assert facts["executor_type"] == "Executor"
    pid = int(facts["pid"])
    assert pid != os.getpid()
    assert _process_alive(pid)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.05)
    assert not _process_alive(pid)
