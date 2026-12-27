"""落雪引擎 runtime import 边界的 Python 结构等价检查。"""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

PROJECT = "nonebot_plugin_awmc_helper"
ENGINE_PREFIXES = (
    f"{PROJECT}.core.games.chunithm.chart_preview",
    f"{PROJECT}.core.games.chunithm.enums",
    f"{PROJECT}.core.games.chunithm.fusion",
    f"{PROJECT}.core.render.chunithm_chart_video",
)


def _package_of(path: Path, source_root: Path) -> str:
    relative = path.relative_to(source_root)
    parts = list(relative.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    elif parts:
        parts.pop()
    return ".".join(parts)


def _inside_engine(module: str) -> bool:
    return any(
        module == prefix or module.startswith(prefix + ".")
        for prefix in ENGINE_PREFIXES
    )


def test_python_engine_imports_stay_inside_engine_boundary():
    source_root = Path(__file__).parents[1] / "src"
    engine_roots = (
        source_root / PROJECT / "core/games/chunithm/chart_preview",
        source_root / PROJECT / "core/render/chunithm_chart_video",
    )
    violations: list[str] = []
    for engine_root in engine_roots:
        for path in sorted(engine_root.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            package = _package_of(path, source_root)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    if node.level:
                        relative = "." * node.level + (node.module or "")
                        try:
                            target = importlib.util.resolve_name(relative, package)
                        except (ImportError, ValueError) as error:
                            violations.append(
                                f"{path.relative_to(source_root)}:{node.lineno}: "
                                f"{relative} ({error})"
                            )
                            continue
                    else:
                        target = node.module or ""
                    if target == PROJECT or target.startswith(PROJECT + "."):
                        if not _inside_engine(target):
                            violations.append(
                                f"{path.relative_to(source_root)}:{node.lineno}: "
                                f"{target}"
                            )
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        target = alias.name
                        if target.startswith(PROJECT) and not _inside_engine(target):
                            violations.append(
                                f"{path.relative_to(source_root)}:{node.lineno}: "
                                f"{target}"
                            )
    assert violations == []


def test_engine_json_data_stays_with_its_pack_parser_or_generated_bind_table():
    """Python 以 JSON 承载 C2S 表和由 JudgeTiming.ts 机械生成的绑定表。"""
    source_root = Path(__file__).parents[1] / "src"
    engine_roots = (
        source_root / PROJECT / "core/games/chunithm/chart_preview",
        source_root / PROJECT / "core/render/chunithm_chart_video",
    )
    allowed = {
        PROJECT + "/core/games/chunithm/chart_preview/judge_timing_tables.json",
    }
    unexpected: list[str] = []
    for engine_root in engine_roots:
        for path in sorted(engine_root.rglob("*.json")):
            relative = path.relative_to(source_root).as_posix()
            if relative in allowed:
                continue
            if "/chart_preview/c2s/tables/" in relative:
                continue
            unexpected.append(relative)
    assert unexpected == []
