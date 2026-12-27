"""落雪 ``assets/shaderCompile.ts`` 的同步/并行 shader 编译语义。"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Sequence

VERTEX_SHADER = 1
FRAGMENT_SHADER = 2
LINK_STATUS = 3
COMPILE_STATUS = 4


class ShaderGl(Protocol):
    def create_program(self) -> Any: ...

    def create_shader(self, shader_type: int) -> Any: ...

    def shader_source(self, shader: Any, text: str) -> None: ...

    def compile_shader(self, shader: Any) -> None: ...

    def get_shader_parameter(self, shader: Any, parameter: int) -> bool: ...

    def get_shader_info_log(self, shader: Any) -> str: ...

    def attach_shader(self, program: Any, shader: Any) -> None: ...

    def link_program(self, program: Any) -> None: ...

    def get_program_parameter(self, program: Any, parameter: int) -> Any: ...

    def get_program_info_log(self, program: Any) -> str: ...

    def delete_program(self, program: Any) -> None: ...

    def delete_shader(self, shader: Any) -> None: ...

    def get_extension(self, name: str) -> Any: ...

    def is_context_lost(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class ProgramSource:
    name: str
    vertex: str
    fragment: str


def compile_program(
    gl: ShaderGl,
    source: ProgramSource,
) -> Any:
    """编译单个程序；调用方拥有成功程序，失败时释放全部对象。"""
    shaders: list[Any] = []
    program: Any = None
    try:
        program = gl.create_program()
        if program is None:
            raise RuntimeError(f"Unable to create program: {source.name}")
        for shader_type, text in (
            (VERTEX_SHADER, source.vertex),
            (FRAGMENT_SHADER, source.fragment),
        ):
            shader = gl.create_shader(shader_type)
            if shader is None:
                raise RuntimeError(f"Unable to create shader: {source.name}")
            shaders.append(shader)
            gl.shader_source(shader, text)
            gl.compile_shader(shader)
            if not gl.get_shader_parameter(shader, COMPILE_STATUS):
                raise RuntimeError(
                    f"{source.name}: "
                    f"{gl.get_shader_info_log(shader) or 'shader compilation failed'}"
                )
            gl.attach_shader(program, shader)
        gl.link_program(program)
        if not gl.get_program_parameter(program, LINK_STATUS):
            raise RuntimeError(
                f"{source.name}: "
                f"{gl.get_program_info_log(program) or 'program link failed'}"
            )
        return program
    except BaseException:
        if program is not None:
            gl.delete_program(program)
        raise
    finally:
        for shader in shaders:
            gl.delete_shader(shader)


def _extension_constant(extension: Any, name: str) -> int:
    if isinstance(extension, Mapping):
        value = extension[name]
    else:
        value = getattr(extension, name)
    if type(value) is not int:
        raise ValueError(f"shader extension constant {name} 不是整数")
    return value


async def compile_programs(
    gl: ShaderGl,
    sources: Sequence[ProgramSource],
    schedule: Callable[[Callable[[], None]], None] | None = None,
) -> dict[str, Any]:
    """提交全部程序；有并行扩展时等待完成状态后才读取 LINK_STATUS。"""
    extension = gl.get_extension("KHR_parallel_shader_compile")
    completion_parameter = (
        _extension_constant(extension, "COMPLETION_STATUS_KHR")
        if extension is not None
        else None
    )
    shaders: list[Any] = []
    programs: dict[str, Any] = {}
    try:
        pending: list[tuple[str, Any, Any, Any]] = []
        for source in sources:
            pair: list[Any] = []
            for shader_type, text in (
                (VERTEX_SHADER, source.vertex),
                (FRAGMENT_SHADER, source.fragment),
            ):
                shader = gl.create_shader(shader_type)
                if shader is None:
                    raise RuntimeError(f"Unable to create shader: {source.name}")
                shaders.append(shader)
                gl.shader_source(shader, text)
                gl.compile_shader(shader)
                pair.append(shader)
            program = gl.create_program()
            if program is None:
                raise RuntimeError(f"Unable to create program: {source.name}")
            programs[source.name] = program
            gl.attach_shader(program, pair[0])
            gl.attach_shader(program, pair[1])
            gl.link_program(program)
            pending.append((source.name, program, pair[0], pair[1]))

        if completion_parameter is not None:
            while True:
                if gl.is_context_lost():
                    raise RuntimeError("WebGL context lost during shader compilation")
                if all(
                    gl.get_program_parameter(
                        program,
                        completion_parameter,
                    )
                    for _name, program, _vs, _fs in pending
                ):
                    break
                if schedule is None:
                    await asyncio.sleep(0)
                else:
                    ready = asyncio.get_running_loop().create_future()

                    def poll() -> None:
                        if not ready.done():
                            ready.set_result(None)

                    schedule(poll)
                    await ready
        for name, program, vertex_shader, fragment_shader in pending:
            if not gl.get_program_parameter(program, LINK_STATUS):
                lines = (
                    gl.get_program_info_log(program),
                    gl.get_shader_info_log(vertex_shader),
                    gl.get_shader_info_log(fragment_shader),
                )
                log = "\n".join(line for line in lines if line)
                raise RuntimeError(f"Program {name} failed to link: {log}")
        return programs
    except BaseException:
        for program in programs.values():
            gl.delete_program(program)
        raise
    finally:
        for shader in shaders:
            gl.delete_shader(shader)


__all__ = [
    "COMPILE_STATUS",
    "FRAGMENT_SHADER",
    "LINK_STATUS",
    "VERTEX_SHADER",
    "ProgramSource",
    "ShaderGl",
    "compile_program",
    "compile_programs",
]
