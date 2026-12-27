"""落雪 ``notes/render/notePrograms.ts`` 的实例化 shader 契约。"""

from __future__ import annotations

import re
from dataclasses import dataclass

INSTANCED_ATTRIBUTES = (
    "aInstanceWorld0",
    "aInstanceWorld1",
    "aInstanceWorld2",
    "aInstanceWorld3",
)
INSTANCED_FLOATS = 12


@dataclass(frozen=True, slots=True)
class SplitShader:
    vertex: str
    fragment: str


def split_shader(
    packed: bytes | bytearray | memoryview,
) -> SplitShader:
    """按 NUL 分隔符拆出 packed vertex/fragment 两阶段源码。"""
    raw = bytes(packed)
    at = raw.find(b"\0")
    if at < 0:
        raise ValueError("A packed shader must hold a vertex and a fragment stage")
    return SplitShader(
        raw[:at].decode("utf-8"),
        raw[at + 1 :].decode("utf-8"),
    )


def _without_comments(text: str) -> str:
    def blank(match: re.Match[str]) -> str:
        return re.sub(r"[^\r\n]", " ", match.group(0))

    return re.sub(r"/\*[\s\S]*?\*/|//[^\r\n]*", blank, text)


def declares_uv_transform(fragment: str) -> bool:
    return bool(
        re.search(
            r"\buniform\s+vec4\s+uUvOffsetScale\b",
            _without_comments(fragment),
        )
    )


def instanced_shader(
    vertex: str,
    fragment: str,
) -> SplitShader | None:
    """把唯一 ``uWorld`` uniform 原子替换为四个 vec3 实例属性。"""
    visible_vertex = _without_comments(vertex)
    visible_fragment = _without_comments(fragment)
    if not re.match(r"^\s*#version\s+300\s+es\b", visible_vertex):
        return None
    if re.search(r"\b(?:gl_InstanceID|gl_DrawID)\b", visible_fragment):
        return None
    if re.search(r"\b(?:gl_InstanceID|gl_DrawID)\b", visible_vertex):
        return None
    if re.search(r"^\s*#\s*define\b.*\buWorld\b", visible_vertex, re.M):
        return None
    if re.search(r"\buWorld\b", visible_fragment):
        return None
    declarations = list(
        re.finditer(
            r"\buniform\s+(?:(?:highp|mediump|lowp)\s+)?mat4\s+uWorld\s*;",
            visible_vertex,
        )
    )
    if len(declarations) != 1:
        return None
    declaration = declarations[0]
    replacement = (
        "in vec3 aInstanceWorld0;\n"
        "in vec3 aInstanceWorld1;\n"
        "in vec3 aInstanceWorld2;\n"
        "in vec3 aInstanceWorld3;\n"
        "#define uWorld mat4(vec4(aInstanceWorld0, 0.0), "
        "vec4(aInstanceWorld1, 0.0), vec4(aInstanceWorld2, 0.0), "
        "vec4(aInstanceWorld3, 1.0))\n"
    )
    return SplitShader(
        vertex[: declaration.start()] + replacement + vertex[declaration.end() :],
        fragment,
    )


def vector_uniform_names(vertex: str) -> tuple[str, ...]:
    return tuple(
        match.group(1)
        for match in re.finditer(
            r"\buniform\s+(?:(?:highp|mediump|lowp)\s+)?vec4\s+"
            r"(u[A-Za-z0-9_]+)\s*;",
            _without_comments(vertex),
        )
    )


__all__ = [
    "INSTANCED_ATTRIBUTES",
    "INSTANCED_FLOATS",
    "SplitShader",
    "declares_uv_transform",
    "instanced_shader",
    "split_shader",
    "vector_uniform_names",
]
