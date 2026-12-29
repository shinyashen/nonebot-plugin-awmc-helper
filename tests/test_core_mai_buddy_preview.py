"""落雪 tests/maimai-buddy-preview.test.ts，031dc81，MIT 见 LICENSE.lxns。"""


def test_buddy_link_tracks():
    from nonebot_plugin_awmc_helper.core.render.chart_notes import (
        parse_site_chart,
        preview_difficulty_index,
        select_preview_difficulty,
    )

    text = (
        "&bpm=120\n&lv_2=12?\n&inote_2=1,2,\n&lv_102=13?\n&des_102=right\n&inote_102=8,"
    )
    charts = parse_site_chart(text)
    available = charts[2].available_difficulties
    assert available == {2, 102}
    assert select_preview_difficulty(available) == 2
    left = charts[select_preview_difficulty(available, "0")]
    right = charts[select_preview_difficulty(available, "1")]
    assert [n.position for n in left.notes] == [1, 2]
    assert [n.position for n in right.notes] == [8]
    assert right.level["lv_102"] == "13?"
    assert right.designer == "right"
    assert preview_difficulty_index(right.difficulty) == 1


def test_ordinary_index_and_default():
    from nonebot_plugin_awmc_helper.core.render.chart_notes import (
        select_preview_difficulty,
    )

    assert select_preview_difficulty({2, 3, 5}, "1") == 3
    assert select_preview_difficulty({2, 3, 5}) == 5
    assert select_preview_difficulty(set()) is None
