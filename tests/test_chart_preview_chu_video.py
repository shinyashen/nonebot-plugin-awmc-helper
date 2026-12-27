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


def _result(path, *, source_revision: str = ""):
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
        source_revision=source_revision,
    )


def _cache_files(tmp_path, name="cached.mp4"):
    """构造测试缓存视频和 sidecar；需要真实键的用例可单独定位。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import (
        ChuSongData,
        ChuChartData,
    )

    row = ChuSongData(id=3, title="Test", artist="Artist")
    chart = ChuChartData(song_id=3, difficulty=ChuDifficulty.MASTER)
    path = tmp_path / name
    path.write_bytes(b"cached-video")
    result = _result(path, source_revision="old")
    chu_video._write_sidecar(result, chart)
    return row, chart, path, result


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
    # 0.20s 超时后还要回收 Pebble 与进程组；并行 CI runner 会放大调度抖动，
    # 但仍必须远早于 30s 的挂起结束。
    assert time.monotonic() - started < 2.5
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
    assert time.monotonic() - started < 2.5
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
async def test_pebble_worker_preserves_resource_status_code():
    """ChartVideoResourceError 经 spawn worker pickle 后仍保留 410。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        ChartVideoResourceError,
    )

    with pytest.raises(ChartVideoResourceError, match="资源已删除") as caught:
        await chu_video._run_pebble_job(
            spawn_helpers.raise_resource_error,
            (),
            timeout=5.0,
            operation="资源错误测试",
        )
    assert caught.value.status_code == 410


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
async def test_cache_revision_cancel_releases_lease(tmp_path, monkeypatch):
    """命中缓存后等待 revision 时取消，也不能遗留阻塞后续发布的租约。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video

    row, chart, path, _ = _cache_files(tmp_path)
    monkeypatch.setattr(chu_video, "cache_dir", lambda: tmp_path)

    async def _select(_name, _difficulty, *, require_static):
        assert require_static is False
        return row, chart

    async def _avatar(_self_id):
        return None

    started = asyncio.Event()

    async def _blocked_revision(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(chu_video, "_select_normal_chart", _select)
    monkeypatch.setattr(chu_video, "_bot_avatar_png", _avatar)
    monkeypatch.setattr(chu_video, "_render_timeout_seconds", lambda: None)
    monkeypatch.setattr(chu_video, "_run_revision_worker", _blocked_revision)

    # 让测试路径与 _video_path 的真实缓存键一致；否则 resolve 不会命中缓存。
    real_path = chu_video._video_path(
        row,
        chart,
        chart.difficulty,
        fps=chu_video._configured_video_params()[0],
        limit_seconds=chu_video._configured_video_params()[1],
        hud_identity_revision=chu_video._hud_identity_revision(
            chu_video._configured_hud_player_name(),
            None,
        ),
    )
    path.unlink()
    path.with_suffix(".json").unlink()
    real_path.write_bytes(b"cached-video")
    real_result = _result(real_path)
    chu_video._write_sidecar(real_result, chart)
    path = real_path

    try:
        task = asyncio.create_task(
            chu_video.resolve_chu_video_target("紫+3", bot_self_id=None)
        )
        await asyncio.wait_for(started.wait(), 2.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert chu_video.cache_lease_count(path) == 0
    finally:
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_resolve_deadline_covers_avatar_fetch(tmp_path, monkeypatch):
    """总超时从 resolve 入口开始，不能被额外 10 秒头像请求突破。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import (
        ChuSongData,
        ChuChartData,
    )

    row = ChuSongData(id=3, title="Test", artist="Artist")
    chart = ChuChartData(song_id=3, difficulty=ChuDifficulty.MASTER)

    async def _select(_name, _difficulty, *, require_static):
        assert require_static is False
        return row, chart

    async def _slow_avatar(_self_id):
        await asyncio.sleep(1.0)
        return None

    monkeypatch.setattr(chu_video, "_select_normal_chart", _select)
    monkeypatch.setattr(chu_video, "_bot_avatar_png", _slow_avatar)
    monkeypatch.setattr(chu_video, "_render_timeout_seconds", lambda: 0.05)
    monkeypatch.setattr(chu_video, "cache_dir", lambda: tmp_path)
    loop = asyncio.get_running_loop()
    started = loop.time()
    with pytest.raises(chu_video.ChuVideoRenderTimeout, match="头像抓取超时"):
        await chu_video.resolve_chu_video_target("紫+3")
    assert loop.time() - started < 0.5


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "kept"),
    [(404, False), (410, False), (503, True)],
)
async def test_revision_missing_invalidates_but_transient_keeps_offline_cache(
    tmp_path,
    monkeypatch,
    status_code,
    kept,
):
    """明确消失必须淘汰旧视频；5xx 等瞬态故障可复用完整校验的离线缓存。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        ChartVideoResourceError,
    )

    row, chart, path, _ = _cache_files(tmp_path)
    # resolve 根据真实缓存键定位，临时替换 _video_path 让它命中本测试文件。
    monkeypatch.setattr(chu_video, "_video_path", lambda *args, **kwargs: path)

    async def _select(_name, _difficulty, *, require_static):
        assert require_static is False
        return row, chart

    async def _avatar(_self_id):
        return None

    async def _failed_revision(*args, **kwargs):
        raise ChartVideoResourceError("resource failed", status_code=status_code)

    monkeypatch.setattr(chu_video, "_select_normal_chart", _select)
    monkeypatch.setattr(chu_video, "_bot_avatar_png", _avatar)
    monkeypatch.setattr(chu_video, "_render_timeout_seconds", lambda: None)
    monkeypatch.setattr(chu_video, "_run_revision_worker", _failed_revision)

    target = await chu_video.resolve_chu_video_target("紫+3")
    try:
        assert (target.cached is not None) is kept
        assert path.exists() is kept
        assert path.with_suffix(".json").exists() is kept
    finally:
        if target.lease is not None:
            target.lease.release()


@pytest.mark.asyncio
async def test_revision_missing_does_not_reuse_cache_held_by_old_reader(
    tmp_path,
    monkeypatch,
):
    """404/410 淘汰旧缓存时，即使旧读者暂时阻止删除也不能在 render 阶段复用。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import (
        preview,
        chu_video,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        ChartVideoResourceError,
    )

    row, chart, path, _ = _cache_files(tmp_path)
    monkeypatch.setattr(chu_video, "_video_path", lambda *args, **kwargs: path)

    async def _select(_name, _difficulty, *, require_static):
        assert require_static is False
        return row, chart

    async def _avatar(_self_id):
        return None

    async def _missing_revision(*args, **kwargs):
        raise ChartVideoResourceError("resource gone", status_code=404)

    async def _new_worker(job, *, timeout):
        out = Path(job.out_path)
        await asyncio.to_thread(out.write_bytes, b"new-video")
        return _result(out)

    monkeypatch.setattr(chu_video, "_select_normal_chart", _select)
    monkeypatch.setattr(chu_video, "_bot_avatar_png", _avatar)
    monkeypatch.setattr(chu_video, "_render_timeout_seconds", lambda: None)
    monkeypatch.setattr(chu_video, "_run_revision_worker", _missing_revision)
    monkeypatch.setattr(chu_video, "_run_render_worker", _new_worker)

    old_reader = preview.acquire_cache_lease(path)
    old_reader_held = True
    try:
        target = await chu_video.resolve_chu_video_target("紫+3")
        assert target.cached is None
        assert target.cache_invalidated is True
        assert path.exists()

        render = asyncio.create_task(chu_video.render_chu_video_target(target))
        await asyncio.sleep(0.08)
        assert not render.done()
        assert path.read_bytes() == b"cached-video"

        old_reader.release()
        old_reader_held = False
        item = await asyncio.wait_for(render, 2.0)
        assert path.read_bytes() == b"new-video"
        if item.lease is not None:
            item.lease.release()
    finally:
        if old_reader_held:
            old_reader.release()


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
