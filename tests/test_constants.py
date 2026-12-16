"""constants 派生表与 maimai_py 的同步性（上游对齐回归）。

导入须放函数内：nonebot 驱动在 session 级 fixture 中初始化，
模块导入期（收集阶段）尚未就绪。
"""


def test_achievement_list_from_coefficient_table():
    """阈值表自 SCORE_COEFFICIENT_TABLE 推导：剔除哨兵行后与原手抄一致。"""
    from nonebot_plugin_awmc_helper.constants import ACHIEVEMENT_LIST

    assert ACHIEVEMENT_LIST == [
        50,
        60,
        70,
        75,
        80,
        90,
        94,
        97,
        98,
        99,
        99.5,
        100,
        100.5,
    ]


def test_version_display_names_incl_magical():
    """MAGiCAL(27000) 已入库枚举，显示名走 VERSION_TO_ZH 精确命中（带前缀）。"""
    from nonebot_plugin_awmc_helper.constants import version_zh

    assert version_zh(27000) == "舞萌DX MAGiCAL"
    assert version_zh(26500) == "舞萌DX CiRCLE PLUS"
    assert version_zh(26000) == "舞萌DX CiRCLE"
    assert version_zh(30000) == "30000"  # FUTURE 占位枚举不设显示名，回落原码


def test_zh_to_genre_covers_official_and_aliases():
    """官方中/日文名以库 name_to_genre 为基底，别名入口本地补充。"""
    from maimai_py import Genre

    from nonebot_plugin_awmc_helper.constants import ZH_TO_GENRE

    assert ZH_TO_GENRE["流行&动漫"] == Genre.POPSアニメ
    assert ZH_TO_GENRE["POPSアニメ"] == Genre.POPSアニメ
    assert ZH_TO_GENRE["音击&中二节奏"] == Genre.オンゲキCHUNITHM
    assert ZH_TO_GENRE["宴"] == Genre.宴会場
    assert ZH_TO_GENRE["东方"] == Genre.東方Project


def test_plate_chars_align_with_library():
    """牌单派生口径：舞/霸特牌置首 + plate_to_version 键序（=发售序）×
    「版本 ≤ current_version」× 排除初——库推进 current_version 后新牌自动纳入。"""
    from maimai_py import Version, current_version, plate_to_version

    from nonebot_plugin_awmc_helper.constants import PLATE_CHARS

    derived = "舞霸" + "".join(
        ch
        for ch, ver in plate_to_version.items()
        if ver <= current_version and ch != "初"
    )
    assert PLATE_CHARS == derived
    assert PLATE_CHARS.startswith("舞霸")
    # 国服「舞萌DX2027」合并 CiRCLE / CiRCLE PLUS：丸、回同代进入牌单；
    # 初与 FUTURE 占位「未」仍不进。
    assert {"丸", "回"} <= set(PLATE_CHARS)
    assert not ({"初", "未"} & set(PLATE_CHARS))
    assert current_version is Version.MAIMAI_DX_CIRCLE
    assert plate_to_version["丸"] is Version.MAIMAI_DX_CIRCLE
    assert plate_to_version["回"] is Version.MAIMAI_DX_CIRCLE


def test_era_year_mapping_tracks_cn_annual_packages():
    """国服年号按一年两代合并口径：2026=PRiSM PLUS，2027=CiRCLE。"""
    from maimai_py import Version

    from nonebot_plugin_awmc_helper.constants import ERA_YEAR_TO_CODE

    assert ERA_YEAR_TO_CODE[2026] == Version.MAIMAI_DX_PRISM_PLUS.value
    assert ERA_YEAR_TO_CODE[2027] == Version.MAIMAI_DX_CIRCLE.value


def test_cn_level_cutoff_uses_later_component_version():
    """国服合并包查询定数时使用所含后一个日服版本的最终调整。"""
    from maimai_py import Version

    from nonebot_plugin_awmc_helper.constants import cn_level_cutoff_version

    # 历史双版本包：BASE + BASE_PLUS。
    assert (
        cn_level_cutoff_version(Version.MAIMAI_DX.value) == Version.MAIMAI_DX_PLUS.value
    )
    assert (
        cn_level_cutoff_version(Version.MAIMAI_DX_SPLASH.value)
        == Version.MAIMAI_DX_SPLASH_PLUS.value
    )
    # 当前双版本包：CiRCLE + CiRCLE PLUS。
    assert (
        cn_level_cutoff_version(Version.MAIMAI_DX_CIRCLE.value)
        == Version.MAIMAI_DX_CIRCLE_PLUS.value
    )
    # 舞萌DX2026 本身就是单版本特例（PRiSM PLUS）；批次码仍保留自身，
    # 以便包含同代后续批次产生的定数变化。
    assert (
        cn_level_cutoff_version(Version.MAIMAI_DX_PRISM_PLUS.value)
        == Version.MAIMAI_DX_PRISM_PLUS.value
    )
    assert cn_level_cutoff_version(25503) == 25503
    assert cn_level_cutoff_version(26005) == Version.MAIMAI_DX_CIRCLE_PLUS.value


def test_cn_level_cutoff_supports_plus_first_package():
    """PLUS 起始的合并包按牌表分组取到下一 BASE，不依赖 `_PLUS` 命名。"""
    from maimai_py import Version

    from nonebot_plugin_awmc_helper.constants import (
        _cn_level_cutoff_from_plate_maps,
    )

    cn_plate_to_version = {
        "甲": Version.MAIMAI_DX_PLUS,
        "乙": Version.MAIMAI_DX_PLUS,
    }
    jp_plate_to_version = {
        "甲": Version.MAIMAI_DX_PLUS,
        "乙": Version.MAIMAI_DX_SPLASH,
    }
    assert (
        _cn_level_cutoff_from_plate_maps(
            Version.MAIMAI_DX_PLUS.value,
            cn_plate_to_version,
            jp_plate_to_version,
        )
        == Version.MAIMAI_DX_SPLASH.value
    )
    # 同代批次码也落到该包尾，而不是被当成单版本保留。
    assert (
        _cn_level_cutoff_from_plate_maps(
            Version.MAIMAI_DX_PLUS.value + 3,
            cn_plate_to_version,
            jp_plate_to_version,
        )
        == Version.MAIMAI_DX_SPLASH.value
    )


def test_b15_cutoff_uses_previous_nominal_generation():
    """B15 从 2027/CiRCLE 起包含上一名义版本，而非数值相邻码。"""
    from maimai_py import Version

    from nonebot_plugin_awmc_helper.constants import b15_cutoff_version

    # 国服 2027 的上一代是 2026=PRiSM PLUS；批次码落到同一包。
    assert (
        b15_cutoff_version(Version.MAIMAI_DX_CIRCLE.value)
        == Version.MAIMAI_DX_PRISM_PLUS.value
    )
    assert (
        b15_cutoff_version(Version.MAIMAI_DX_CIRCLE.value + 5)
        == Version.MAIMAI_DX_PRISM_PLUS.value
    )
    # 规则生效前（舞萌DX2026）仍是自身。
    assert (
        b15_cutoff_version(Version.MAIMAI_DX_PRISM_PLUS.value)
        == Version.MAIMAI_DX_PRISM_PLUS.value
    )
    # 日服 CiRCLE 的上一代是 PRiSM PLUS；MAGiCAL 的上一代是 CiRCLE PLUS。
    assert (
        b15_cutoff_version(Version.MAIMAI_DX_CIRCLE.value, jp=True)
        == Version.MAIMAI_DX_PRISM_PLUS.value
    )
    assert (
        b15_cutoff_version(Version.MAIMAI_DX_MAGICAL.value, jp=True)
        == Version.MAIMAI_DX_CIRCLE_PLUS.value
    )


def test_dx_version_codes_matches_enum_slice():
    """DX 版本轴 = 枚举 MAIMAI_DX..MAIMAI_DX_CIRCLE_PLUS 值切片（01 文档 14 列）。"""
    from maimai_py import Version

    from nonebot_plugin_awmc_helper.constants import DX_VERSION_CODES

    assert DX_VERSION_CODES == [
        v.value
        for v in Version
        if Version.MAIMAI_DX.value <= v.value <= Version.MAIMAI_DX_CIRCLE_PLUS.value
    ]
    assert len(DX_VERSION_CODES) == 14


def test_source_name_table_preserves_accurate_jp_versions():
    """同名源版本在本地表保留日服精确码，覆盖库表的国服合并口径。"""
    from maimai_py import Version

    from nonebot_plugin_awmc_helper.constants import SOURCE_NAME_TO_VERSION

    assert all(isinstance(v, Version) for v in SOURCE_NAME_TO_VERSION.values())
    assert (
        SOURCE_NAME_TO_VERSION["maimai でらっくす CiRCLE PLUS"]
        is Version.MAIMAI_DX_CIRCLE_PLUS
    )
    assert (
        SOURCE_NAME_TO_VERSION["maimai でらっくす MAGiCAL"] is Version.MAIMAI_DX_MAGICAL
    )
    # 两个命名域的代表条目仍在：dschange 英文域 + でらっくす PLUS 补收
    assert SOURCE_NAME_TO_VERSION["maimai DX Splash"] == Version.MAIMAI_DX_SPLASH
    assert SOURCE_NAME_TO_VERSION["maimai でらっくす PLUS"] == Version.MAIMAI_DX_PLUS
    assert SOURCE_NAME_TO_VERSION["maimai MiLK PLUS"] == Version.MAIMAI_MILK_PLUS
    assert "maimai DX FUTURE" not in SOURCE_NAME_TO_VERSION  # 占位枚举不生成名字


def test_jp_version_image_matches_dx_names():
    """日服 logo 表 = _DX_VERSION_NAMES 官方尾名派生（文件名随表）；旧框版本不收。"""
    from maimai_py import Version

    from nonebot_plugin_awmc_helper.constants import (
        JP_VERSION_IMAGE,
        _DX_VERSION_NAMES,
    )

    assert JP_VERSION_IMAGE == dict(_DX_VERSION_NAMES)
    assert JP_VERSION_IMAGE[Version.MAIMAI_DX_SPLASH] == "SPLASH"
    assert JP_VERSION_IMAGE[Version.MAIMAI_DX_PLUS] == "PLUS"
    assert JP_VERSION_IMAGE[Version.MAIMAI_DX_MAGICAL] == "MAGiCAL"
    assert Version.MAIMAI_FINALE not in JP_VERSION_IMAGE
    assert Version.MAIMAI_DX_FUTURE not in JP_VERSION_IMAGE  # 占位枚举无 logo


def test_cn_version_image_uses_annual_logos():
    """国服年号 logo 显式映射 2026/2027，不依赖 CiRCLE 反向表碰撞。"""
    from maimai_py import Version

    from nonebot_plugin_awmc_helper.constants import CN_VERSION_IMAGE

    assert CN_VERSION_IMAGE == {
        Version.MAIMAI_DX_PRISM_PLUS: "舞萌DX 2026",
        Version.MAIMAI_DX_CIRCLE: "舞萌DX 2027",
    }


def test_version_to_zh_covers_all_real_members():
    """显示名覆盖除 FUTURE 占位外的全部枚举成员（派生改动防漏）；规则与特例抽查。"""
    from maimai_py import Version

    from nonebot_plugin_awmc_helper.constants import VERSION_TO_ZH

    assert set(VERSION_TO_ZH) == set(Version) - {Version.MAIMAI_DX_FUTURE}
    assert Version.MAIMAI_DX_FUTURE not in VERSION_TO_ZH  # 占位枚举无显示名
    assert VERSION_TO_ZH[Version.MAIMAI] == "maimai"
    assert VERSION_TO_ZH[Version.MAIMAI_MILK_PLUS] == "maimai MiLK PLUS"
    assert VERSION_TO_ZH[Version.MAIMAI_DX] == "舞萌DX"  # 品牌名即初代版本名
    assert VERSION_TO_ZH[Version.MAIMAI_DX_SPLASH] == "舞萌DX SPLASH"
    assert VERSION_TO_ZH[Version.MAIMAI_DX_MAGICAL] == "舞萌DX MAGiCAL"


def test_rate_file_derived_from_rate_to_zh():
    """素材名后缀表由 RATE_TO_ZH 派生：显示名的 + 写作小写 p。"""
    from nonebot_plugin_awmc_helper.constants import RATE_FILE, RATE_TO_ZH

    assert RATE_FILE == {m.name: zh.replace("+", "p") for m, zh in RATE_TO_ZH.items()}
    assert RATE_FILE["SSSP"] == "SSSp"
    assert RATE_FILE["SSP"] == "SSp"


def test_level_index_tables_share_axis():
    """难度表同轴：元表派生的键集/顺序/反向映射一致。"""
    from maimai_py import LevelIndex

    from nonebot_plugin_awmc_helper.constants import (
        LEVEL_INDEX_EN,
        LEVEL_INDEX_BY_EN,
        DIFF_DISPLAY_NAMES,
        COLOR_TO_LEVEL_INDEX,
    )

    assert COLOR_TO_LEVEL_INDEX == {
        "绿": LevelIndex.BASIC,
        "黄": LevelIndex.ADVANCED,
        "红": LevelIndex.EXPERT,
        "紫": LevelIndex.MASTER,
        "白": LevelIndex.ReMASTER,
    }
    assert LEVEL_INDEX_EN == ("basic", "advanced", "expert", "master", "remaster")
    assert LEVEL_INDEX_BY_EN == {
        "basic": LevelIndex.BASIC,
        "advanced": LevelIndex.ADVANCED,
        "expert": LevelIndex.EXPERT,
        "master": LevelIndex.MASTER,
        "remaster": LevelIndex.ReMASTER,
    }
    assert DIFF_DISPLAY_NAMES == ("Basic", "Advanced", "Expert", "Master", "Re:Master")


def test_plate_kinds_roster_and_validity():
    """牌单例外表（素材包 mai/plate_version 全量实证，26 组牌头）：

    舞代仅 将/极/神/舞舞，霸仅 者（唯一「者」尾牌），**真无将**（仅 极/神/舞舞，
    原版 Hoshino 亦硬编码拒绝「真将」），**初整代无牌**（牌单自真起）；其余
    版本四牌齐全，超出者判否。
    """
    from nonebot_plugin_awmc_helper.core.plates import (
        plate_kinds,
        is_valid_plate,
        plate_kinds_of,
        plate_kinds_hint,
    )

    assert plate_kinds_of("舞") == ("将", "极", "神", "舞舞")
    assert plate_kinds_of("霸") == ("者",)
    assert plate_kinds_of("樱") == ("将",)
    # 真无将：真实牌单只有 极/神/舞舞；预渲染取首个牌种（极）锚定底图
    # （2026-10-11 修——历史口径直接跳过导致整代真牌只能查询时现场生成）
    assert plate_kinds("真") == ("极", "神", "舞舞")
    assert plate_kinds_of("真") == ("极",)
    assert not is_valid_plate("真", "将")
    assert is_valid_plate("真", "极")
    assert plate_kinds("初") == ()
    assert plate_kinds_of("初") == ()
    for kind in ("将", "极", "神", "舞舞", "者"):
        assert not is_valid_plate("初", kind)
    assert is_valid_plate("舞", "将")
    assert is_valid_plate("霸", "者")
    for kind in ("者",):
        assert not is_valid_plate("舞", kind)
    for kind in ("将", "极", "神", "舞舞"):
        assert not is_valid_plate("霸", kind)
    # 四牌版本：四牌之内均有效，超出（者）判否
    for kind in ("将", "极", "神", "舞舞"):
        assert is_valid_plate("樱", kind)
    assert not is_valid_plate("樱", "者")
    # 提示文案由牌单派生
    assert plate_kinds_hint("真") == "真代牌为 真极/真神/真舞舞"
    assert plate_kinds_hint("舞") == "舞代牌为 舞将/舞极/舞神/舞舞舞"
    assert plate_kinds_hint("初") == "国服没有「初」代牌子"


def test_plate_traditional_form_normalized():
    """繁体/和制牌字先归一再查牌单（L-3）：maimai_py plate_aliases 认可的
    写法（暁将/櫻極）不得被本地牌单先行拒绝；简体行为不变。"""
    from nonebot_plugin_awmc_helper.core.plates import (
        plate_kinds,
        is_valid_plate,
        plate_kinds_hint,
    )

    # 繁体版本字/牌字归一后与简体同判
    assert is_valid_plate("暁", "将") is is_valid_plate("晓", "将")
    assert is_valid_plate("櫻", "極") is is_valid_plate("樱", "极")
    assert is_valid_plate("暁", "将")
    assert is_valid_plate("櫻", "極")
    assert is_valid_plate("櫻", "將")
    # 归一不放宽牌单收紧：樱者 繁简写法均判否
    assert not is_valid_plate("櫻", "者")
    assert not is_valid_plate("樱", "者")
    # 牌单读表同样归一
    assert plate_kinds("暁") == plate_kinds("晓")
    # 提示文案以归一后的简体牌字输出
    assert plate_kinds_hint("暁") == plate_kinds_hint("晓")
    assert "晓将" in plate_kinds_hint("暁")


def test_plate_version_range_zhen_includes_first_gen():
    """真牌范围含初代：初代曲国服无自己的牌，只落在真牌范围内（下界前移）。

    对齐库 ``MaimaiPlates._configure``（真 = [初, 真]）与原版 Hoshino
    （``VERSION_MAP["真"] = ([真, 初], ...)``、柚子牌表「真」键含初代曲）；
    其余牌字下界即本代，上界为下一牌字版本码 -1。
    """
    from nonebot_plugin_awmc_helper.core.plates import plate_version_range

    assert plate_version_range("真") == (10000, 11999)
    assert plate_version_range("超") == (12000, 12999)
    assert plate_version_range("彩") == (25500, 25999)
    # 国服 2027 合并 CiRCLE / CiRCLE PLUS：丸/回共同覆盖当前 26000 段。
    assert plate_version_range("丸") == (26000, 26000)
    assert plate_version_range("回") == (26000, 26000)


def test_chart_display_id_rules():
    """展示 id 规则：SD=根 id、DX=根 id+10000、宴=diff_id。"""
    from mocks import make_song, make_utage
    from maimai_py import SongType

    from nonebot_plugin_awmc_helper.constants import chart_display_id

    song = make_song(835, "DisplayId")
    sd_diff = song.get_difficulties(SongType.STANDARD)[0]
    dx_diff = song.get_difficulties(SongType.DX)[0]
    assert chart_display_id(song, sd_diff) == 835
    assert chart_display_id(song, dx_diff) == 10835
    utage = make_utage(diff_id=119670)
    assert chart_display_id(song, utage) == 119670


def test_ds_text_always_one_decimal():
    """定数显示统一入口：整值定数恒带一位小数（14.0 不缩写为 14）。"""
    from nonebot_plugin_awmc_helper.constants import ds_text

    assert ds_text(14.0) == "14.0"
    assert ds_text(13.5) == "13.5"
    assert ds_text(7.0) == "7.0"
    # int 形态（上游模型无强转，脏数据直接透传）同样不得丢小数
    assert ds_text(13) == "13.0"
