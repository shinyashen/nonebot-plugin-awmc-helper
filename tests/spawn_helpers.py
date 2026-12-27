"""进程治理测试的 import-safe worker 任务。"""

from __future__ import annotations

import os
import sys
import json
import time
import subprocess
from pathlib import Path


def _write(path: str, **values: object) -> None:
    Path(path).write_text(
        json.dumps(values, ensure_ascii=False),
        encoding="utf-8",
    )


def current_pid(marker: str) -> int:
    _write(marker, worker_pid=os.getpid())
    return os.getpid()


def hang_with_child(marker: str, seconds: float) -> dict[str, int]:
    child = subprocess.Popen(
        [sys.executable, "-c", f"import time; time.sleep({seconds + 10})"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    values = {"worker_pid": os.getpid(), "child_pid": child.pid}
    _write(marker, **values)
    try:
        time.sleep(seconds)
    finally:
        child.kill()
        child.wait()
    return values


def crash_worker() -> None:
    os._exit(23)


def raise_resource_error() -> None:
    """在真正 spawn 的 Pebble worker 内验证资源异常 pickle 往返。"""
    from awmc_chu_worker import _install_core_package_stubs

    _install_core_package_stubs()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        ChartVideoResourceError,
    )

    raise ChartVideoResourceError("资源已删除", status_code=410)
