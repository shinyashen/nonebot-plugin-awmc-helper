"""中二谱面视频的子进程入口。

父进程用独立进程隔离整次渲染，超时或取消时才能可靠终止阻塞 HTTP、GL 与
ffmpeg。此脚本不执行包根 ``__init__``，避免在子进程重复初始化 NoneBot；
它只公开 ``core.render.chunithm_chart_video`` 所需的最小包路径。
"""

from __future__ import annotations

import io
import sys
import json
import types
from pathlib import Path


def _bootstrap_render_imports() -> None:
    root = Path(__file__).resolve().parent
    source_root = root.parent
    if str(source_root) not in sys.path:
        sys.path.insert(0, str(source_root))
    packages = {
        "nonebot_plugin_awmc_helper": root,
        "nonebot_plugin_awmc_helper.core": root / "core",
        "nonebot_plugin_awmc_helper.core.render": root / "core" / "render",
    }
    for name, path in packages.items():
        module = types.ModuleType(name)
        module.__path__ = [str(path)]
        module.__package__ = name
        sys.modules[name] = module


def _run_job(job: dict[str, object]) -> dict[str, object]:
    if job.get("action") == "revision":
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (  # noqa: E501
            ChartResourceStore,
        )

        with ChartResourceStore(Path(str(job["cache_dir"]))) as store:
            revision = store.source_revision(
                int(job["music_id"]),
                int(job["difficulty"]),
            )
        return {"source_revision": revision}

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.service import (
        ChartVideoOptions,
        render_chunithm_chart_video,
    )

    raw_options = job.get("options")
    if not isinstance(raw_options, dict):
        raise ValueError("worker options 必须是对象")
    options = ChartVideoOptions(**raw_options)
    font = job.get("font_path")
    result = render_chunithm_chart_video(
        music_id=int(job["music_id"]),
        difficulty=int(job["difficulty"]),
        cache_dir=Path(str(job["cache_dir"])),
        out_path=Path(str(job["out_path"])),
        options=options,
        font_path=Path(str(font)) if font is not None else None,
        ffmpeg=(str(job["ffmpeg"]) if job.get("ffmpeg") is not None else None),
    )
    return {
        "path": str(result.path),
        "duration_seconds": result.duration_seconds,
        "frames": result.frames,
        "fingerprint": result.fingerprint,
        "object_count": result.object_count,
        "judgment_count": result.judgment_count,
        "source_revision": result.source_revision,
    }


def main() -> int:
    _bootstrap_render_imports()
    stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
    stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    try:
        job = json.load(stdin)
        if not isinstance(job, dict):
            raise ValueError("worker 输入必须是 JSON 对象")
        payload: dict[str, object] = {"ok": True, "result": _run_job(job)}
    except BaseException as exc:
        payload = {
            "ok": False,
            "error_type": type(exc).__name__,
            "message": str(exc),
            "status_code": getattr(exc, "status_code", None),
        }
    json.dump(payload, stdout, ensure_ascii=False, separators=(",", ":"))
    stdout.write("\n")
    stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
