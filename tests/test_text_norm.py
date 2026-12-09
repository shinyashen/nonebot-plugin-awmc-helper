"""OpenCC 运行时字符变体类与汉字骨架测试。"""


def test_variant_classes_cover_simplified_query_path():
    """同一变体类不要求唯一简体终点，任一路径字形均可互查。"""
    from nonebot_plugin_awmc_helper.constants import normalize_text

    assert normalize_text("郷") == normalize_text("鄕")
    assert normalize_text("郷") == normalize_text("鄉")
    assert normalize_text("郷") == normalize_text("乡")
    assert normalize_text("氷") == normalize_text("冰")
    assert normalize_text("闘") == normalize_text("鬭")
    assert normalize_text("闘") == normalize_text("斗")
    # 当前项目兼容补位：已有曲名/别名原型
    assert normalize_text("廻廻奇譚") == normalize_text("回回奇谭")
    assert normalize_text("勦滅") == normalize_text("剿灭")
    assert normalize_text("無間嫉妬劇場") == normalize_text("无间嫉妒剧场")
    assert normalize_text("〇") == normalize_text("零")
    # 不相关的单字不能被图误合并
    assert normalize_text("蔵") != normalize_text("表")


def test_han_skeleton_drops_non_han_without_expanding_iteration_mark():
    """只保留汉字；々不展开，作为非汉字剔除。"""
    from nonebot_plugin_awmc_helper.text_norm import han_skeleton

    assert han_skeleton("橙の幻想郷の音頭") == han_skeleton("橙幻想乡音头")
    assert han_skeleton("千本桜") == han_skeleton("千本樱")
    assert han_skeleton("神々が恋した幻想郷") == han_skeleton("神恋幻想乡")
    assert han_skeleton("神恋幻想乡") != han_skeleton("神神恋幻想乡")
    assert han_skeleton("零號車輛") == han_skeleton("〇号车辆")
    assert han_skeleton("True Love Song") == ""
    assert han_skeleton("ラグトレイン") == ""


def test_full_text_normalization_keeps_nfkc_case_and_quote_compatibility():
    from nonebot_plugin_awmc_helper.constants import normalize_text

    assert normalize_text("ＤＸチルノ") == "dxチルノ"
    assert normalize_text("撫チルノ") == normalize_text("抚チルノ")
    assert normalize_text("発売前夜") == normalize_text("发卖前夜")
    assert normalize_text("「化物語」") == normalize_text("“化物语”")
    assert normalize_text("ボックスワンターバ〜ン") == normalize_text(
        "ボックスワンターバ～ン"
    )
