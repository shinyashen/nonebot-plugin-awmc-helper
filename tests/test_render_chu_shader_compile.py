"""落雪 ``assets/shaderCompile.test.ts`` 的迁移。"""

from __future__ import annotations

import asyncio

import pytest


class _Gl:
    VERTEX_SHADER = 1
    FRAGMENT_SHADER = 2
    LINK_STATUS = 3
    COMPILE_STATUS = 4

    def __init__(
        self,
        *,
        parallel: bool,
        ready_after: int,
        link_ok: bool = True,
    ) -> None:
        self.parallel = parallel
        self.ready_after = ready_after
        self.link_ok = link_ok
        self.polls = 0
        self.status_reads: list[str] = []
        self.deleted_shaders = 0
        self.deleted_programs = 0
        self.next_id = 1

    def create_shader(self, _shader_type: int):
        value = self.next_id
        self.next_id += 1
        return value

    def shader_source(self, _shader, _text: str) -> None:
        pass

    def compile_shader(self, _shader) -> None:
        pass

    def create_program(self):
        value = self.next_id
        self.next_id += 1
        return value

    def attach_shader(self, _program, _shader) -> None:
        pass

    def link_program(self, _program) -> None:
        pass

    def delete_shader(self, _shader) -> None:
        self.deleted_shaders += 1

    def delete_program(self, _program) -> None:
        self.deleted_programs += 1

    def is_context_lost(self) -> bool:
        return False

    def get_extension(self, name: str):
        if self.parallel and name == "KHR_parallel_shader_compile":
            return {"COMPLETION_STATUS_KHR": 99}
        return None

    def get_program_parameter(self, _program, parameter: int):
        if parameter == 99:
            self.polls += 1
            return self.polls > self.ready_after
        self.status_reads.append(f"link@{self.polls}")
        return self.link_ok

    def get_shader_parameter(self, _shader, _parameter: int) -> bool:
        return True

    def get_program_info_log(self, _program) -> str:
        return "bad link"

    def get_shader_info_log(self, _shader) -> str:
        return ""


def _sources():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.shader_compile import (  # noqa: E501
        ProgramSource,
    )

    return (
        ProgramSource("a", "v", "f"),
        ProgramSource("b", "v", "f"),
    )


@pytest.mark.asyncio
async def test_shader_parallel_compile_waits_for_completion_before_status():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.shader_compile import (  # noqa: E501
        compile_programs,
    )

    gl = _Gl(parallel=True, ready_after=3)
    programs = await compile_programs(
        gl,
        _sources(),
        lambda callback: asyncio.get_running_loop().call_soon(callback),
    )
    assert list(programs) == ["a", "b"]
    assert all(int(status.split("@")[1]) > 3 for status in gl.status_reads)


@pytest.mark.asyncio
async def test_shader_compile_without_parallel_extension():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.shader_compile import (  # noqa: E501
        compile_programs,
    )

    gl = _Gl(parallel=False, ready_after=0)
    programs = await compile_programs(gl, _sources()[:1])
    assert len(programs) == 1


@pytest.mark.asyncio
async def test_shader_link_failure_reports_log_and_releases_every_object():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.shader_compile import (  # noqa: E501
        compile_programs,
    )

    gl = _Gl(parallel=False, ready_after=0, link_ok=False)
    with pytest.raises(RuntimeError, match=r"a.*bad link"):
        await compile_programs(gl, _sources()[:1])
    assert gl.deleted_shaders == 2
    assert gl.deleted_programs == 1
