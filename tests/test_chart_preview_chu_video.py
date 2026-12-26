"""中二动态视频任务治理：单机互斥、取消传播与超时回收。"""

from __future__ import annotations

import json
import time
import asyncio
import threading
from io import BytesIO
from pathlib import Path

import pytest
import spawn_helpers
from PIL import Image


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
async def test_bot_avatar_png_preserves_fallback_on_failure(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chu import assets
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    async def _none(_qqid):
        return None

    monkeypatch.setattr(assets, "fetch_qq_avatar", _none)
    assert await chu_video._bot_avatar_png(None) is None
    assert await chu_video._bot_avatar_png("not-a-qq") is None
    assert await chu_video._bot_avatar_png(123456) is None

    async def _image(_qqid):
        return Image.new("RGB", (16, 16), "red")

    monkeypatch.setattr(assets, "fetch_qq_avatar", _image)
    encoded = await chu_video._bot_avatar_png(123456)
    assert encoded is not None
    assert Image.open(BytesIO(encoded)).format == "PNG"


@pytest.mark.asyncio
async def test_render_job_carries_hud_identity(tmp_path, monkeypatch):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import (
        ChuSongData,
        ChuChartData,
    )

    row = ChuSongData(id=3, title="Test", artist="Artist")
    chart = ChuChartData(song_id=3, difficulty=ChuDifficulty.MASTER)
    target = chu_video.ChuVideoTarget(
        row=row,
        chart=chart,
        difficulty=ChuDifficulty.MASTER,
        path=tmp_path / "identity.mp4",
        cached=None,
        hud_player_name="AUTOPLAY",
        hud_avatar_png=b"png-bytes",
        hud_identity_revision="revision",
    )
    captured = {}

    async def _worker(job, *, timeout):
        captured["job"] = job
        out = Path(job.out_path)
        await asyncio.to_thread(out.write_bytes, b"video")
        return _result(out)

    monkeypatch.setattr(chu_video, "_run_render_worker", _worker)
    monkeypatch.setattr(chu_video, "_render_timeout_seconds", lambda: None)
    result = await chu_video.render_chu_video_target(target)
    try:
        assert captured["job"].hud_player_name == "AUTOPLAY"
        assert captured["job"].hud_avatar_png == b"png-bytes"
        assert captured["job"].hud_font_path is not None
    finally:
        if result.lease is not None:
            result.lease.release()


def test_video_cache_key_tracks_hud_identity():
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import (
        ChuSongData,
        ChuChartData,
    )

    row = ChuSongData(id=3, title="Test", artist="Artist")
    chart = ChuChartData(song_id=3, difficulty=ChuDifficulty.MASTER)
    one = chu_video._video_path(
        row,
        chart,
        ChuDifficulty.MASTER,
        fps=60,
        limit_seconds=None,
        hud_identity_revision="one",
    )
    same = chu_video._video_path(
        row,
        chart,
        ChuDifficulty.MASTER,
        fps=60,
        limit_seconds=None,
        hud_identity_revision="one",
    )
    two = chu_video._video_path(
        row,
        chart,
        ChuDifficulty.MASTER,
        fps=60,
        limit_seconds=None,
        hud_identity_revision="two",
    )
    assert one == same
    assert one != two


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
        out = Path(job.out_path)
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
        out = Path(job.out_path)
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
def _process_alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].strip().split()[0] != "Z"


async def _wait_pid_file(path: Path) -> dict[str, int]:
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
    raise TimeoutError("worker PID marker was not written")


@pytest.mark.asyncio
async def test_render_worker_hard_timeout_kills_process_group(tmp_path):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    marker = tmp_path / "pids.json"
    started = time.monotonic()
    with pytest.raises(chu_video.ChuVideoRenderTimeout, match="测试超时"):
        await chu_video._run_pebble_job(
            spawn_helpers.hang_with_child,
            (str(marker), 30.0),
            timeout=0.20,
            operation="测试超时",
        )
    assert time.monotonic() - started < 1.0
    values = await _wait_pid_file(marker)
    await asyncio.sleep(0.05)
    assert not _process_alive(values["worker_pid"])
    assert not _process_alive(values["child_pid"])


@pytest.mark.asyncio
async def test_render_worker_cancel_kills_process_group(tmp_path):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    marker = tmp_path / "pids.json"
    task = asyncio.create_task(
        chu_video._run_pebble_job(
            spawn_helpers.hang_with_child,
            (str(marker), 30.0),
            timeout=None,
            operation="测试取消",
        )
    )
    values = await _wait_pid_file(marker)
    started = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - started < 1.0
    await asyncio.sleep(0.05)
    assert not _process_alive(values["worker_pid"])
    assert not _process_alive(values["child_pid"])


@pytest.mark.asyncio
async def test_pebble_job_returns_pickled_result_and_exits_worker(tmp_path):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    marker = tmp_path / "pid.json"
    worker_pid = await chu_video._run_pebble_job(
        spawn_helpers.current_pid,
        (str(marker),),
        timeout=5.0,
        operation="测试结果",
    )
    assert isinstance(worker_pid, int)
    await asyncio.sleep(0.05)
    assert not _process_alive(worker_pid)


@pytest.mark.asyncio
async def test_pebble_worker_crash_maps_to_environment_error():
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        ChartVideoEnvironmentError,
    )

    with pytest.raises(ChartVideoEnvironmentError, match="worker 异常退出"):
        await chu_video._run_pebble_job(
            spawn_helpers.crash_worker,
            (),
            timeout=5.0,
            operation="崩溃测试",
        )


@pytest.mark.asyncio
async def test_render_worker_imports_core_without_nonebot(tmp_path):
    from awmc_chu_worker import RenderJob
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        ChartVideoEnvironmentError,
    )

    with pytest.raises(ChartVideoEnvironmentError, match="找不到 ffmpeg"):
        await chu_video._run_render_worker(
            RenderJob(
                music_id=3,
                difficulty=3,
                cache_dir=str(tmp_path / "cache"),
                out_path=str(tmp_path / "out.mp4"),
                width=1280,
                height=720,
                fps=60,
                music_gain=0.8,
                sfx_gain=0.6,
                crf=20,
                preset="ultrafast",
                limit_seconds=None,
                font_path=None,
                ffmpeg=str(tmp_path / "missing-ffmpeg"),
            ),
            timeout=10.0,
        )


@pytest.mark.asyncio
async def test_revision_workers_are_bounded(tmp_path, monkeypatch):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    active = 0
    maximum = 0

    async def _fake_pebble(function, args, *, timeout, operation):
        nonlocal active, maximum
        assert function.__name__ == "revision_job"
        assert args[0].music_id == 3
        active += 1
        maximum = max(maximum, active)
        await asyncio.sleep(0.03)
        active -= 1
        return "revision"

    monkeypatch.setattr(chu_video, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(chu_video, "_run_pebble_job", _fake_pebble)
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
        out = Path(job.out_path)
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
