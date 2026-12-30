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


def test_safe_title_folding_covers_latin_greek_and_cyrillic():
    """标准转写只折叠固定文字关系，多字符结果保持为字符串。"""
    from nonebot_plugin_awmc_helper.text_norm import fold_title_text

    assert fold_title_text("RONDØ") == "rondo"
    assert fold_title_text("GIGANTØMAKHIA") == "gigantomakhia"
    assert fold_title_text("ÅMARA") == "amara"
    assert fold_title_text("Löschen") == "loschen"
    assert fold_title_text("Ωκεανος") == "okeanos"
    assert fold_title_text("χρόνος") == "chronos"
    assert fold_title_text("ΘΕΑ") == "thea"
    assert fold_title_text("МУЗЫКА") == "muzyka"
    # 假名组合记号、韩文音节和未知符号不做全局去音调。
    assert fold_title_text("かがみ") == "かがみ"
    assert fold_title_text("한글") == "한글"
    assert fold_title_text("🎵") == "🎵"


def test_safe_title_folding_covers_complete_greek_and_russian_alphabets():
    """标准转写完整覆盖两种字母表，不把上下文字母留给原字符。"""
    from nonebot_plugin_awmc_helper.text_norm import fold_title_text

    for alphabet in (
        "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ",
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
    ):
        for char in alphabet:
            folded = fold_title_text(char)
            assert folded != char
            assert folded.isascii()


def test_title_match_tiers_exact_readings_and_leetspeak():
    """新投影与人工读法排在原文字四档之后，歧义方案互不传递。"""
    from nonebot_plugin_awmc_helper.text_norm import (
        title_match_tier,
        build_query_search_key,
        build_title_search_key,
    )

    def tier(title: str, query: str) -> int | None:
        return title_match_tier(
            build_title_search_key(title),
            build_query_search_key(query),
        )

    assert tier("RONDØ", "rondo") == 4
    assert tier("RONDØ", "rondø") == 0
    assert tier("Ωκεανος", "okeanos") == 4
    assert tier("Destr0yer", "destroyer") == 8
    assert tier("CO5M1C R4ILR0AD", "cosmic railroad") == 8
    assert tier("HYP3RTRIBE", "hypertribe") == 8
    assert tier("N3V3R G3T OV3R", "never get over") == 8
    assert tier("N3V3R G3T OV3R", "never") == 9
    # leetspeak 是共享双向投影：普通标题也可由带数字的写法命中。
    assert tier("NEVER GET OVER", "n3v3r g3t ov3r") == 8
    assert tier("NEVER GET OVER", "n3ver") == 9
    assert tier("FLΛME/FRΦST", "flamefrost") == 6
    assert tier("HeinousЯeaper", "heinous reaper") == 6
    assert tier("HeinousЯeaper", "heinousreaper") == 6

    # 1 的 I/L 是相互独立的方案，不能由 1 把 I 与 L 传递合并。
    assert tier("111", "III") == 8
    assert tier("111", "LLL") == 8
    assert tier("III", "LLL") is None
    # 纯数字查询不走 leet 投影，避免一个 3 扩散到所有 E 标题。
    assert tier("E", "3") is None
    assert tier("3", "3") == 0
    # 单字查询不走视觉读法或 leet，避免查 A 扩散到 A/4/@/Λ 等全部节点。
    assert tier("4", "A") is None
    assert tier("Λzure Vixen", "A") is None
    assert tier("Λzure Vixen", "azure") == 7
    assert tier("Λzure Vixen", "azure vixen") == 6
    # ∀ 是独立数学符号，不解释成字母 A；原符号精确匹配保持不变。
    assert tier("∀", "∀") == 0
    assert tier("∀", "A") is None

    # 人工视觉读法仍只属于标明的标题，不能传播 Λ↔A/L。
    assert tier("ALTERATION", "Λlteration") is None
    assert tier("A", "Λ") is None
    assert tier("L", "A") is None
    # 仅标点的紧凑形式为空，不能把所有人工读法都变成命中。
    assert tier("HeinousЯeaper", "///") is None
