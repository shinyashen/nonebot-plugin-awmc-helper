"""落雪 ``gpu/meshBinding.test.ts`` 的语义移植。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


class MeshFake:
    FLOAT = 0x1406
    UNSIGNED_BYTE = 0x1401
    UNSIGNED_SHORT = 0x1403
    UNSIGNED_INT = 0x1405
    ARRAY_BUFFER = 0x8892
    ELEMENT_ARRAY_BUFFER = 0x8893
    STATIC_DRAW = 0x88E4

    def __init__(self, *, track_elements: bool = False) -> None:
        self.track_elements = track_elements
        self.attributes: list[tuple[int, int, int, bool, int, int]] = []
        self.uploads: list[tuple[int, int]] = []
        self.current_array = None
        self.current_element = None
        self.arrays: dict[object, object | None] = {}
        self.buffers: list[object] = []

    def create_buffer(self):
        buffer = SimpleNamespace(byte_length=0)
        self.buffers.append(buffer)
        return buffer

    def create_vertex_array(self):
        return object()

    def bind_buffer(self, target, buffer):
        if not self.track_elements or target != self.ELEMENT_ARRAY_BUFFER:
            return
        self.current_element = buffer
        if self.current_array is not None:
            self.arrays[self.current_array] = buffer

    def buffer_data(self, target, data, usage):
        self.uploads.append((target, len(data)))
        if (
            self.track_elements
            and target == self.ELEMENT_ARRAY_BUFFER
            and self.current_element is not None
        ):
            self.current_element.byte_length = len(data)

    def bind_vertex_array(self, vao):
        self.current_array = vao
        if vao is not None and vao not in self.arrays:
            self.arrays[vao] = None
        if vao is not None:
            self.current_element = self.arrays[vao]

    def vertex_attrib_pointer(
        self,
        index,
        size,
        type,
        normalized,
        stride,
        offset,
    ):
        self.attributes.append((index, size, type, normalized, stride, offset))

    def enable_vertex_attrib_array(self, index):
        pass


def _entry(name: str, index_count: int = 3, layout: str = "pos_uv0"):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_mesh_binding import (  # noqa: E501
        MESH_LAYOUTS,
    )

    stride = MESH_LAYOUTS[layout].stride if layout in MESH_LAYOUTS else 24
    return {
        "name": name,
        "layout": layout,
        "stride": stride,
        "vertexCount": 1,
        "indexCount": index_count,
        "indexType": "u16",
    }


def _index_bytes(fake: MeshFake, vao) -> int | None:
    item = fake.arrays.get(vao)
    return getattr(item, "byte_length", None) if item is not None else None


def test_mesh_layouts_are_contiguous_and_color_is_normalized_bytes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_mesh_binding import (  # noqa: E501
        MESH_LAYOUTS,
    )

    for layout in MESH_LAYOUTS.values():
        spans = sorted(
            (
                attribute.offset,
                attribute.offset + attribute.size * (1 if attribute.normalized else 4),
            )
            for attribute in layout.attributes.values()
        )
        expected = 0
        for start, end in spans:
            assert start == expected
            expected = end
        assert expected == layout.stride
    assert MESH_LAYOUTS["pos_uv0_color"].attributes["aColor"].offset == 20
    assert MESH_LAYOUTS["pos_uv0_color"].attributes["aColor"].normalized is True
    assert MESH_LAYOUTS["pos_uv0_uv1_color"].attributes["aColor"].offset == 28


def test_mesh_runs_splits_tail_and_rejects_short_entries():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_mesh_binding import (  # noqa: E501
        mesh_runs,
    )

    vertices, indices = mesh_runs(bytes(60 + 6), 3, "u16")
    assert len(vertices) == 60
    assert len(indices) == 6
    with pytest.raises(ValueError, match="cannot hold"):
        mesh_runs(bytes(4), 100, "u16")
    with pytest.raises(ValueError, match="indexType"):
        mesh_runs(bytes(4), 1, "i16")


def test_bind_mesh_attributes_skips_absent_and_rejects_bad_layouts():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_mesh_binding import (  # noqa: E501
        MeshCreation,
        bind_mesh,
    )

    target = MeshFake()
    created = MeshCreation([], [])
    bind_mesh(
        target,
        _entry("mesh/test", layout="pos_uv0_color"),
        bytes(24 + 6),
        {"aPosition": 0, "aUv0": 1, "aColor": 2},
        created,
    )
    assert target.attributes == [
        (0, 3, target.FLOAT, False, 24, 0),
        (1, 2, target.FLOAT, False, 24, 12),
        (2, 4, target.UNSIGNED_BYTE, True, 24, 20),
    ]

    target = MeshFake()
    created = MeshCreation([], [])
    bind_mesh(
        target,
        _entry("mesh/test", layout="pos_uv0_uv1_color"),
        bytes(32 + 6),
        {"aPosition": 0, "aUv0": 1, "aUv1": -1, "aColor": 2},
        created,
    )
    assert [attribute[0] for attribute in target.attributes] == [0, 1, 2]

    with pytest.raises(ValueError, match="layout pos_uv0 is 20"):
        bind_mesh(
            MeshFake(),
            {**_entry("mesh/bad", layout="pos_uv0"), "stride": 24},
            bytes(24 + 6),
            {},
            MeshCreation([], []),
        )
    with pytest.raises(ValueError, match="Unknown packed mesh layout"):
        bind_mesh(
            MeshFake(),
            _entry("mesh/bad", layout="pos_uv0_tangent"),
            bytes(24 + 6),
            {},
            MeshCreation([], []),
        )
    with pytest.raises(ValueError, match="vertex run is"):
        bind_mesh(
            MeshFake(),
            {**_entry("mesh/bad", layout="pos_uv0"), "vertexCount": 4},
            bytes(20 + 6),
            {},
            MeshCreation([], []),
        )


def test_element_buffer_ownership_is_recorded_by_each_program_vao():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_mesh_binding import (  # noqa: E501
        MeshCreation,
        bind_mesh,
    )

    target = MeshFake(track_elements=True)
    created = MeshCreation([], [])
    first = bind_mesh(
        target,
        _entry("mesh/3", index_count=3),
        bytes(20 + 6),
        {"aPosition": 0, "aUv0": 1},
        created,
    )
    second = bind_mesh(
        target,
        _entry("mesh/9", index_count=9),
        bytes(20 + 18),
        {"aPosition": 0, "aUv0": 1},
        created,
    )
    assert _index_bytes(target, first.vertex_array) == 6
    assert _index_bytes(target, second.vertex_array) == 18

    target = MeshFake(track_elements=True)
    created = MeshCreation([], [])
    entry = _entry("mesh/shared", index_count=9)
    donor = bind_mesh(
        target,
        entry,
        bytes(20 + 18),
        {"aPosition": 0},
        created,
    )
    shared = bind_mesh(
        target,
        entry,
        bytes(20 + 18),
        {"aPosition": 2},
        created,
        donor.geometry,
    )
    assert shared.vertex_array is not donor.vertex_array
    assert _index_bytes(target, shared.vertex_array) == 18


def test_shared_mesh_geometry_reuses_buffers_but_builds_fresh_vao_per_program():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_mesh_binding import (  # noqa: E501
        MeshCreation,
        bind_mesh,
    )

    target = MeshFake()
    created = MeshCreation([], [])
    entry = _entry("mesh/test")
    data = bytes(20 + 6)
    first = bind_mesh(
        target,
        entry,
        data,
        {"aPosition": 0, "aUv0": 1},
        created,
    )
    second = bind_mesh(
        target,
        entry,
        data,
        {"aPosition": 2, "aUv0": 3},
        created,
        first.geometry,
    )
    assert second.geometry is first.geometry
    assert second.vertex_array is not first.vertex_array
    assert len(created.buffers) == 2
    assert len(created.vertex_arrays) == 2


def test_mesh_binding_of_reads_pack_fields_and_rejects_missing_metadata():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_mesh_binding import (  # noqa: E501
        mesh_binding_of,
    )

    raw = bytes(range(30))
    entry = SimpleNamespace(
        name="mesh/quad",
        offset=0,
        length=30,
        meta={
            "layout": "pos_uv0_color",
            "stride": 24,
            "vertexCount": 1,
            "indexCount": 3,
            "indexType": "u16",
        },
    )
    pack = {"entries": {"mesh/quad": entry}, "data": raw}
    fields = mesh_binding_of(pack, "mesh/quad")
    assert fields.layout == "pos_uv0_color"
    assert fields.stride == 24
    assert fields.vertex_count == 1
    assert fields.index_count == 3
    assert fields.index_type == "u16"
    assert fields.bytes == raw

    with pytest.raises(ValueError, match="No packed mesh"):
        mesh_binding_of(pack, "mesh/missing")
    entry.meta.pop("stride")
    with pytest.raises(ValueError, match="missing its binding fields"):
        mesh_binding_of(pack, "mesh/quad")
