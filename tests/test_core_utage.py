def test_utage_suffixes_normal_and_buddy():
    """宴谱后缀：普通按物量对拍；buddy 按落雪约定 2=1P、102=2P。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.utage import (
        pick_utage_suffixes,
    )

    text = "&bpm=120\n&inote_2=\n(120){1},1,2,3,4,\n&inote_102=\n(120){1},5,6,\n"
    normal = pick_utage_suffixes(
        text,
        SimpleNamespace(
            tap_num=4,
            hold_num=0,
            slide_num=0,
            touch_num=0,
            break_num=0,
            is_buddy=False,
            buddy_notes=None,
        ),
    )
    assert normal == (2, None)
    buddy = pick_utage_suffixes(
        text,
        SimpleNamespace(
            tap_num=6,
            hold_num=0,
            slide_num=0,
            touch_num=0,
            break_num=0,
            is_buddy=True,
            buddy_notes=SimpleNamespace(
                left_tap_num=4,
                left_hold_num=0,
                left_slide_num=0,
                left_touch_num=0,
                left_break_num=0,
                right_tap_num=2,
                right_hold_num=0,
                right_slide_num=0,
                right_touch_num=0,
                right_break_num=0,
            ),
        ),
    )
    assert buddy == (2, 102)
