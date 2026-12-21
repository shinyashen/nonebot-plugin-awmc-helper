"""中二动态视频任务治理：单机互斥、取消传播与超时回收。"""

from __future__ import annotations

import sys
import time
import asyncio
import threading
from pathlib import Path

import pytest


def _target(tmp_path, name="video.mp4"):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import (
        ChuSongData,
        ChuChartData,
    )
    from nonebot_plugin_awmc_helper.plugins.chart_preview.chu_video import (
        ChuVideoTarget,
    )

    row = ChuSongData(id=3, title="Test", artist="Artist")
    chart = ChuChartData(song_id=3, difficulty=ChuDifficulty.MASTER)
    return ChuVideoTarget(
        row=row,
        chart=chart,
        difficulty=ChuDifficulty.MASTER,
        path=tmp_path / name,
        cached=None,
    )


def _result(path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        ChartVideoResult,
    )

    return ChartVideoResult(
        path=path,
        duration_seconds=1.0,
        frames=30,
        fingerprint="test",
        object_count=1,
        judgment_count=1,
    )


@pytest.mark.asyncio
async def test_chu_video_renders_are_globally_serialized(tmp_path, monkeypatch):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    state = {"active": 0, "max": 0, "calls": 0}

    async def _fake_worker(job, *, timeout):
        state["active"] += 1
        state["max"] = max(state["max"], state["active"])
        state["calls"] += 1
        await asyncio.sleep(0.04)
        state["active"] -= 1
        out = Path(str(job["out_path"]))
        await asyncio.to_thread(out.write_bytes, b"video")
        return _result(out)

    monkeypatch.setattr(chu_video, "_run_render_worker", _fake_worker)
    monkeypatch.setattr(chu_video, "_render_timeout_seconds", lambda: None)

    items = await asyncio.gather(
        chu_video.render_chu_video_target(_target(tmp_path, "one.mp4")),
        chu_video.render_chu_video_target(_target(tmp_path, "two.mp4")),
    )
    for item in items:
        if item.lease is not None:
            item.lease.release()

    assert state["calls"] == 2
    assert state["max"] == 1


@pytest.mark.asyncio
async def test_chu_video_cancel_waits_for_worker_cleanup_and_releases_lock(
    tmp_path,
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    started = threading.Event()
    finished = threading.Event()

    async def _slow_worker(job, *, timeout):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            finished.set()

    monkeypatch.setattr(chu_video, "_run_render_worker", _slow_worker)
    monkeypatch.setattr(chu_video, "_render_timeout_seconds", lambda: None)

    task = asyncio.create_task(
        chu_video.render_chu_video_target(_target(tmp_path, "cancelled.mp4"))
    )
    await asyncio.wait_for(asyncio.to_thread(started.wait, 1.0), 2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert finished.is_set()

    async def _quick_worker(job, *, timeout):
        out = Path(str(job["out_path"]))
        await asyncio.to_thread(out.write_bytes, b"video")
        return _result(out)

    monkeypatch.setattr(chu_video, "_run_render_worker", _quick_worker)
    result = await chu_video.render_chu_video_target(
        _target(tmp_path, "after-cancel.mp4")
    )
    assert result.result.path.name == "after-cancel.mp4"
    assert result.lease is not None
    result.lease.release()


@pytest.mark.asyncio
async def test_render_worker_hard_timeout_kills_blocked_process(monkeypatch):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    monkeypatch.setattr(
        chu_video,
        "_render_worker_command",
        lambda: [sys.executable, "-B", "-c", "import time; time.sleep(30)"],
    )

    started = time.monotonic()
    with pytest.raises(chu_video.ChuVideoRenderTimeout, match="渲染超时"):
        await chu_video._run_render_worker({}, timeout=0.10)
    assert time.monotonic() - started < 1.0


@pytest.mark.asyncio
async def test_render_worker_cancel_kills_blocked_process(monkeypatch):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    monkeypatch.setattr(
        chu_video,
        "_render_worker_command",
        lambda: [sys.executable, "-B", "-c", "import time; time.sleep(30)"],
    )
    task = asyncio.create_task(chu_video._run_render_worker({}, timeout=None))
    await asyncio.sleep(0.10)
    started = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - started < 1.0


@pytest.mark.asyncio
async def test_render_worker_command_executes_isolated_entry(tmp_path):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    with pytest.raises(RuntimeError, match="找不到 ffmpeg"):
        await chu_video._run_render_worker(
            {
                "music_id": 3,
                "difficulty": 3,
                "cache_dir": str(tmp_path / "cache"),
                "out_path": str(tmp_path / "out.mp4"),
                "options": {"limit_seconds": None},
                "font_path": None,
                "ffmpeg": str(tmp_path / "missing-ffmpeg"),
            },
            timeout=10.0,
        )


@pytest.mark.asyncio
async def test_revision_workers_are_bounded(tmp_path, monkeypatch):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    active = 0
    maximum = 0

    async def _fake_message(job, *, timeout, operation):
        nonlocal active, maximum
        assert job["action"] == "revision"
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0.03)
        active -= 1
        return {"source_revision": "revision"}

    monkeypatch.setattr(chu_video, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(chu_video, "_run_worker_message", _fake_message)
    values = await asyncio.gather(
        *(chu_video._run_revision_worker(3, 3, timeout=None) for _ in range(5))
    )
    assert values == ["revision"] * 5
    assert maximum == 2


@pytest.mark.asyncio
async def test_chu_video_timeout_releases_lock_and_lease(tmp_path, monkeypatch):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    async def _timeout(job, *, timeout):
        raise chu_video.ChuVideoRenderTimeout("timeout")

    monkeypatch.setattr(chu_video, "_run_render_worker", _timeout)
    monkeypatch.setattr(chu_video, "_render_timeout_seconds", lambda: 1.0)
    with pytest.raises(chu_video.ChuVideoRenderTimeout):
        await chu_video.render_chu_video_target(_target(tmp_path, "timeout.mp4"))
    assert not chu_video._render_lock().locked()
    # 租约在失败路径已释放，因此清理函数可删除该路径。
    path = tmp_path / "timeout.mp4"
    path.write_bytes(b"x")
    assert chu_video.discard_cache_files(path)


@pytest.mark.asyncio
async def test_new_revision_waits_for_old_cache_readers_before_publish(
    tmp_path,
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import (
        preview,
        chu_video,
    )

    async def _fake_worker(job, *, timeout):
        out = Path(str(job["out_path"]))
        await asyncio.to_thread(out.write_bytes, b"new-video")
        return _result(out)

    monkeypatch.setattr(chu_video, "_run_render_worker", _fake_worker)
    monkeypatch.setattr(chu_video, "_render_timeout_seconds", lambda: None)
    target = _target(tmp_path, "shared.mp4")
    target.path.write_bytes(b"old-video")
    old_lease = preview.acquire_cache_lease(target.path)
    task = asyncio.create_task(chu_video.render_chu_video_target(target))
    await asyncio.sleep(0.08)
    assert not task.done()
    assert target.path.read_bytes() == b"old-video"

    old_lease.release()
    item = await asyncio.wait_for(task, 2.0)
    assert target.path.read_bytes() == b"new-video"
    assert target.path.with_suffix(".json").is_file()
    if item.lease is not None:
        item.lease.release()
