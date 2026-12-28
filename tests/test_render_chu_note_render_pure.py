"""Notes drawGroups/renderBuffers/instanceLayout/instanceUv/notePrograms 迁移。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest


def _at(layer, priority, depth):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_groups import (  # noqa: E501
        sort_key,
    )

    return SimpleNamespace(
        key=sort_key(0x8580, layer, priority),
        depth=depth,
    )


def test_draw_groups_sort_key_ranges_and_bit_fields():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_groups import (  # noqa: E501
        layer_of,
        sort_key,
        priority_of,
    )

    assert sort_key(0x8580, 15, 14) == 0x8F0E
    assert sort_key(0x8580, 16, 14) == 0x900E
    assert sort_key(0, 0x12, 0x34) == 0x1234
    key = sort_key(0x8580, 0x12, 0x34)
    assert layer_of(key) == 0x12
    assert priority_of(key) == 0x34
    for bad in (-1, 256, 1.5):
        with pytest.raises(ValueError, match="draw layer"):
            sort_key(0x8580, bad, 0)
        with pytest.raises(ValueError, match="width priority"):
            sort_key(0x8580, 0, bad)
    for bad in (-1, 0x10000, 1.5, np.nan):
        with pytest.raises(ValueError, match="initial sort key"):
            sort_key(bad, 0, 0)


def test_draw_groups_modes_group_runs_and_reusable_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_groups import (  # noqa: E501
        layer_of,
        sort_key,
        priority_of,
        build_groups,
    )

    instances = [
        _at(2, 4, 0),
        _at(1, 8, 0),
        _at(1, 12, 0),
        _at(1, 4, 0),
    ]
    order = np.empty(len(instances), dtype="i4")
    groups = build_groups(instances, order, "keyAscending")
    assert [(layer_of(group.key), priority_of(group.key)) for group in groups] == [
        (1, 4),
        (1, 8),
        (1, 12),
        (2, 4),
    ]
    assert sorted(order.tolist()) == [0, 1, 2, 3]
    cursor = 0
    for group in groups:
        assert group.first == cursor
        cursor += group.count
    assert cursor == len(instances)

    descending = build_groups(
        [_at(1, 4, 0), _at(1, 12, 0), _at(1, 8, 0)],
        np.empty(3, dtype="i4"),
        "keyDescending",
    )
    assert [(layer_of(group.key), priority_of(group.key)) for group in descending] == [
        (1, 12),
        (1, 8),
        (1, 4),
    ]
    order = np.empty(3, dtype="i4")
    build_groups(
        [_at(1, 8, -5), _at(1, 8, 12), _at(1, 8, 0)],
        order,
        "keyAscending",
    )
    assert order.tolist() == [1, 2, 0]
    order = np.empty(3, dtype="i4")
    build_groups(
        [_at(1, 8, 12), _at(2, 4, -5), _at(1, 8, 0)],
        order,
        "depthAscending",
    )
    assert order.tolist() == [1, 2, 0]
    order = np.empty(3, dtype="i4")
    build_groups([_at(1, 8, 3)] * 3, order, "keyAscending")
    assert order.tolist() == [0, 1, 2]
    order = np.empty(3, dtype="i4")
    groups = build_groups(
        [_at(3, 5, 1), _at(3, 5, 2), _at(3, 4, 3)],
        order,
        "keyAscending",
    )
    assert [(group.key, group.first, group.count) for group in groups] == [
        (sort_key(0x8580, 3, 4), 0, 1),
        (sort_key(0x8580, 3, 5), 1, 2),
    ]
    assert build_groups([], np.empty(0, dtype="i4"), "keyAscending") == ()
    with pytest.raises(ValueError, match="order buffer"):
        build_groups([_at(1, 1, 0)], np.empty(0, dtype="i4"), "keyAscending")
    reusable = np.empty(2, dtype="i4")
    build_groups([_at(1, 8, 1), _at(1, 4, 2)], reusable, "keyAscending")
    first = reusable.copy()
    build_groups(
        [_at(1, 8, 1), _at(1, 4, 2)],
        reusable,
        "keyDescending",
    )
    assert not np.array_equal(reusable, first)
    build_groups([_at(1, 8, 1), _at(1, 4, 2)], reusable, "keyAscending")
    assert np.array_equal(reusable, first)


def test_draw_groups_order_instances_matches_materialised_groups():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_groups import (  # noqa: E501
        build_groups,
        order_instances,
        create_group_order,
    )

    keys = np.asarray(
        [0x1400, 0x0F02, 0x1401, 0x0F01, 0x1400],
        dtype="i4",
    )
    depths = np.asarray([1, 5, 2, 4, 3], dtype="f8")
    instances = [
        SimpleNamespace(key=int(key), depth=float(depth))
        for key, depth in zip(keys, depths, strict=True)
    ]
    for mode in (
        "keyAscending",
        "keyDescending",
        "depthAscending",
        "depthDescending",
    ):
        materialised = build_groups(
            instances,
            np.empty(len(keys), dtype="i4"),
            mode,
        )
        state = create_group_order(len(keys))
        groups = order_instances(keys, depths, len(keys), mode, state)
        assert groups == len(materialised)
        flat = []
        for group in range(groups):
            first = int(state.group_starts[group])
            end = (
                int(state.group_starts[group + 1]) if group + 1 < groups else len(keys)
            )
            assert int(state.group_keys[group]) == materialised[group].key
            flat.extend(int(state.order[pos]) for pos in range(first, end))
        grouped_order = np.empty(len(keys), dtype="i4")
        build_groups(instances, grouped_order, mode)
        assert [flat[position] for position in range(len(keys))] == (
            grouped_order.tolist()
        )

    same = np.asarray([7, 7, 7, 7], dtype="i4")
    flat = np.ones(4, dtype="f8")
    state = create_group_order(4)
    order_instances(same, flat, 4, "keyAscending", state)
    assert state.order[:4].tolist() == [0, 1, 2, 3]
    assert (
        order_instances(
            same,
            flat,
            4,
            "depthAscending",
            create_group_order(4),
        )
        == 1
    )
    with pytest.raises(ValueError, match="2 slots"):
        order_instances(
            np.zeros(4, dtype="i4"),
            np.zeros(4),
            4,
            "keyAscending",
            create_group_order(2),
        )
    count = 4096
    long_keys = np.asarray(
        [(index * 7919) % 4096 for index in range(count)],
        dtype="i4",
    )
    long_depths = np.asarray(
        [(index * 104729) % 1000 for index in range(count)],
        dtype="f8",
    )
    long_state = create_group_order(count)
    assert (
        order_instances(
            long_keys,
            long_depths,
            count,
            "keyAscending",
            long_state,
        )
        > 0
    )
    ordered_keys = long_keys[long_state.order[:count]]
    assert np.all(ordered_keys[:-1] <= ordered_keys[1:])


def test_instance_and_band_buffers_capacity_transpose_and_reset():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.render_buffers import (  # noqa: E501
        INSTANCE_BYTES,
        INSTANCE_FLOATS,
        HOLD_VERTEX_BYTES,
        create_band_buffer,
        create_instance_buffer,
    )

    buffer = create_instance_buffer(2)
    world = tuple(float(index) for index in range(1, 13))
    buffer.write(world)
    assert buffer.count() == 1
    assert buffer.floats()[:12].tolist() == [
        1,
        5,
        9,
        2,
        6,
        10,
        3,
        7,
        11,
        4,
        8,
        12,
    ]
    assert INSTANCE_FLOATS * 4 == INSTANCE_BYTES
    buffer.write(world)
    assert buffer.floats()[12:24].tolist() == buffer.floats()[:12].tolist()
    one = create_instance_buffer(1)
    one.write(world)
    with pytest.raises(ValueError, match="capacity 1"):
        one.write(world)
    storage = create_instance_buffer(2)
    original = storage.floats()
    storage.write((0.0,) * 12)
    storage.reset()
    assert storage.count() == 0
    assert storage.floats() is original
    with pytest.raises(ValueError, match="twelve"):
        create_instance_buffer(1).write((0.0,) * 16)
    for invalid in (0, -1, 1.5):
        with pytest.raises(ValueError, match="positive integer"):
            create_instance_buffer(invalid)

    band = create_band_buffer(8)
    assert band.commit(6) == 0
    assert band.offset() == 6
    assert band.commit(2) == 6
    assert band.count() == 8
    assert len(band.bytes()) == 8 * HOLD_VERTEX_BYTES
    limited = create_band_buffer(6)
    limited.commit(6)
    with pytest.raises(ValueError, match="capacity 6"):
        limited.commit(1)
    reset = create_band_buffer(4)
    raw = reset.bytes()
    reset.commit(4)
    reset.reset()
    assert reset.count() == 0
    assert reset.bytes() is raw
    with pytest.raises(ValueError, match="non-negative"):
        create_band_buffer(4).commit(-1)


def test_instance_layout_stride_order_and_gl_application():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_programs import (  # noqa: E501
        INSTANCED_FLOATS,
        INSTANCED_ATTRIBUTES,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.render_buffers import (  # noqa: E501
        INSTANCE_FLOATS,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.instance_layout import (  # noqa: E501
        apply_instance_layout,
        instance_stride_bytes,
        instance_attribute_layout,
    )

    layout = instance_attribute_layout()
    expected = 0
    for attribute in layout:
        assert attribute.offset == expected
        expected += attribute.size * 4
    assert expected == instance_stride_bytes()
    assert instance_stride_bytes() == INSTANCE_FLOATS * 4
    assert INSTANCED_FLOATS == INSTANCE_FLOATS
    assert [attribute.name for attribute in layout] == list(INSTANCED_ATTRIBUTES)

    class GL:
        def __init__(self):
            self.calls = []
            self.enabled = []

        def vertex_attrib_pointer(
            self,
            index,
            size,
            _type,
            _normalized,
            stride,
            offset,
        ):
            self.calls.append(
                {
                    "index": index,
                    "size": size,
                    "stride": stride,
                    "offset": offset,
                    "divisor": -1,
                }
            )

        def enable_vertex_attrib_array(self, index):
            self.enabled.append(index)

        def vertex_attrib_divisor(self, index, divisor):
            next(
                call
                for call in self.calls
                if call["index"] == index and call["divisor"] == -1
            )["divisor"] = divisor

    gl = GL()
    locations = [3, 7, 11, 15]
    apply_instance_layout(gl, locations, 0x1406)
    assert [call["index"] for call in gl.calls] == locations
    assert [call["size"] for call in gl.calls] == [3, 3, 3, 3]
    assert all(call["stride"] == instance_stride_bytes() for call in gl.calls)
    assert [call["offset"] for call in gl.calls] == [
        attribute.offset for attribute in layout
    ]
    assert all(call["divisor"] == 1 for call in gl.calls)
    assert sorted(gl.enabled) == sorted(locations)
    with pytest.raises(ValueError, match="not active"):
        apply_instance_layout(GL(), [0, 1, 2, -1], 0x1406)
    with pytest.raises(ValueError, match="4 attributes"):
        apply_instance_layout(GL(), [0, 1, 2], 0x1406)


def test_instance_uv_quantization_identity_and_clamping():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.instance_uv import (  # noqa: E501
        instance_uv_bytes,
    )

    values = np.asarray([0, 1, 1, 1], dtype="f4")
    instance_uv_bytes(values)
    np.testing.assert_array_equal(
        values,
        np.asarray([0, 254 / 255, 254 / 255, 254 / 255], dtype="f4"),
    )
    negative = np.asarray([-1, -1, -1, -1], dtype="f4")
    instance_uv_bytes(negative)
    np.testing.assert_array_equal(
        negative,
        np.asarray([1 / 255, 1 / 255, 0, 0], dtype="f4"),
    )


def test_note_programs_split_comments_and_instanced_rewrite():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_programs import (  # noqa: E501
        INSTANCED_FLOATS,
        INSTANCED_ATTRIBUTES,
        split_shader,
        instanced_shader,
        declares_uv_transform,
    )

    split = split_shader(b"#version 300 es\nvertex\0#version 300 es\nfragment")
    assert split.vertex == "#version 300 es\nvertex"
    assert split.fragment == "#version 300 es\nfragment"
    with pytest.raises(ValueError, match="vertex and a fragment"):
        split_shader(b"only vertex")
    assert declares_uv_transform(
        "#version 300 es\nuniform vec4 uUvOffsetScale; "
        "// offset.xy, scale.zw\nvoid main(){}"
    )
    assert not declares_uv_transform(
        "#version 300 es\n// uniform vec4 uUvOffsetScale;\nvoid main(){}"
    )
    assert not declares_uv_transform(
        "#version 300 es\n/* uniform vec4 uUvOffsetScale; */\nvoid main(){}"
    )
    assert not declares_uv_transform(
        "#version 300 es\nuniform vec4 uUvOffsetScale1;\nvoid main(){}"
    )
    assert (
        instanced_shader(
            "#version 300 es\nuniform mat4 uWorld;\nvoid main(){}",
            "#version 300 es\nuniform mat4 uWorld;\nvoid main(){}",
        )
        is None
    )
    assert (
        instanced_shader(
            "#version 300 es\nuniform mat4 uWorld;\n"
            "void main(){ gl_Position = vec4(gl_InstanceID); }",
            "#version 300 es\nvoid main(){}",
        )
        is None
    )
    assert (
        instanced_shader(
            "#version 300 es\nuniform mat4 uWorld;\nvoid main(){}",
            "#version 300 es\nvoid main(){ if (gl_InstanceID > 0) discard; }",
        )
        is None
    )
    no_world = "#version 300 es\nvoid main(){}"
    assert instanced_shader(no_world, no_world) is None
    twice = "#version 300 es\nuniform mat4 uWorld;\nuniform mat4 uWorld;\nvoid main(){}"
    assert instanced_shader(twice, no_world) is None
    fragment = "#version 300 es\nuniform vec4 uDiffuse;\nvoid main(){}\n"
    rewritten = instanced_shader(
        "#version 300 es\nuniform mat4 uWorld;\nvoid main(){}",
        fragment,
    )
    assert rewritten is not None
    assert rewritten.fragment == fragment
    assert "aInstanceDiffuse" not in rewritten.vertex
    assert INSTANCED_ATTRIBUTES == (
        "aInstanceWorld0",
        "aInstanceWorld1",
        "aInstanceWorld2",
        "aInstanceWorld3",
    )
    assert INSTANCED_FLOATS == 12
