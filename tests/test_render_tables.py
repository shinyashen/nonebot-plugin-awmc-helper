"""core/render 定数表底图管线：table_template 底图生成、rating_table 盖章、
网格必须画谱面级展示 id（DX=根 id+10000）。"""

from pathlib import Path

import pytest
from mocks import requires_assets
from maimai_py import SongType, LevelIndex


@pytest.fixture
async def db(tmp_path: Path):
    from nonebot_plugin_awmc_helper.core import store

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    yield
    store.set_db_file(None)


@pytest.fixture
async def songs(db):
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service(song_service)
    yield
    song_service._ready.clear()


@pytest.mark.asyncio
@requires_assets
async def test_table_template_overlay(songs, tmp_path, monkeypatch):
    """NB 体系端到端：生成定数表底图 → DrawRatingTable 盖章 → 出非空 PNG。

    底图目录隔离到 tmp：xdist 并行下真实目录的底图写入会与
    test_ds_table_command 的期望渲染竞争（同图期望依赖稳定的磁盘状态）。
    """
    from nonebot_plugin_awmc_helper.constants import THEME_CIRCLE, THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.render.rating_table import draw_rating_table

    monkeypatch.setattr(
        table_template, "rating_table_dir", lambda: tmp_path / "rating_table"
    )
    entries = []
    for song in await song_service.get_all():
        for d in song.get_difficulties():
            if d.type != SongType.UTAGE and d.level == "13":
                entries.append((song, d))
    assert entries

    total = await table_template.generate_rating_template(
        "13", song_service, theme=THEME_PRISM_PLUS
    )
    assert total > 0
    assert (table_template.rating_table_dir() / "13.png").exists()

    # 默认主题（CIRCLE）另存主题后缀文件，不改写 PRiSM 兼容裸名
    total_circle = await table_template.generate_rating_template(
        "13", song_service, theme=THEME_CIRCLE
    )
    assert total_circle > 0
    assert (table_template.rating_table_dir() / "13-circle.png").exists()

    # 无成绩 → 空盖章但统计头正常；出非空 PNG
    png = draw_rating_table("13", None, [], entries, theme=THEME_PRISM_PLUS)
    assert png is not None
    assert png.startswith(b"\x89PNG\r\n")


@requires_assets
@pytest.mark.asyncio
async def test_rating_grid_per_type_id(songs, monkeypatch):
    """定数表/等级完成表底图网格 id 必须为谱面级展示 id（DX=根 id+10000）。

    素材与毛玻璃卡打桩后用 text 间谍捕获绘制串：199 的 DX 谱应画 10199，
    根 id「199」不得出现；lv1-14 网格与 lv15 大图两条路径都查。
    """
    from PIL import Image as PILImage
    from PIL import ImageDraw
    from mocks import make_diff

    from nonebot_plugin_awmc_helper.constants import chart_display_id
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template

    class _StubAssets:
        @staticmethod
        def pic(name, theme="prism_plus"):
            return PILImage.new("RGBA", (200, 200))

        @staticmethod
        def cover(song_id):
            return PILImage.new("RGBA", (400, 400))

    monkeypatch.setattr(table_template, "assets", _StubAssets())
    monkeypatch.setattr(table_template, "generate_frosted_card", lambda bg, box: bg)

    drawn: list[str] = []
    orig_text = ImageDraw.ImageDraw.text

    def spy(self, xy, text, *a, **kw):
        drawn.append(str(text))
        return orig_text(self, xy, text, *a, **kw)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", spy)

    song = await song_service.by_id(199)
    assert song is not None
    dx = song.get_difficulty(SongType.DX, LevelIndex.MASTER)
    assert dx is not None
    assert chart_display_id(song, dx) == 10199

    table_template._rating_grid([(song, dx)])
    assert "10199" in drawn
    assert "199" not in drawn

    drawn.clear()
    low = make_diff(
        type=SongType.STANDARD,
        level_index=LevelIndex.BASIC,
        level="1",
        level_value=1.0,
    )
    table_template._rating_grid([(song, low)])
    assert "199" in drawn  # 1 级谱面也必须真正落格（1神完成表）

    drawn.clear()
    lv15 = make_diff(
        type=SongType.DX,
        level_index=LevelIndex.MASTER,
        level="15",
        level_value=15.0,
    )
    table_template._rating_grid_15([(song, lv15)])
    assert "10199" in drawn
    assert "199" not in drawn

    # 生成式底图与表头配色跟随主题，而不是固定 PRiSM。
    prism = table_template._rating_grid([(song, dx)], theme="prism_plus")
    circle = table_template._rating_grid([(song, dx)], theme="circle")
    assert prism.getpixel((0, 0)) != circle.getpixel((0, 0))


def test_table_groups_include_levels_below_7():
    """低等级不再沿用 Hoshino by_level_list 的 lv7 截断。

    ``1神完成表`` 会先筛出 1 级谱面，再走 ``group_by_ds`` 底图与盖章；
    两组函数若仍过滤 ``level_value < 7``，结果会退化成有表头无谱面的空网格。
    """
    from mocks import make_diff, make_song
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core.render.table_layout import (
        group_by_ds,
        group_by_level,
    )

    song = make_song(
        8100,
        "（构造）1级完成表",
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.BASIC,
                level="1",
                level_value=1.0,
            )
        ],
    )
    entries = [(song, song.difficulties.standard[0])]
    assert group_by_ds(entries) == {"1.0": entries}
    assert group_by_level(entries) == {"1": entries}


@pytest.mark.asyncio
async def test_refresh_all_rating_tables_covers_all_levels(monkeypatch):
    """预渲染枚举覆盖完整 LEVEL_LIST，不再只预热 lv7–15。"""
    from nonebot_plugin_awmc_helper.constants import THEMES, LEVEL_LIST
    from nonebot_plugin_awmc_helper.core.render import table_template

    calls: list[tuple[str, str]] = []

    async def fake_generate(level, song_service, *, theme):
        calls.append((level, theme))
        return 1

    monkeypatch.setattr(table_template, "generate_rating_template", fake_generate)
    total, failed = await table_template.refresh_all_rating_tables(None)

    assert failed == []
    assert total == len(LEVEL_LIST) * len(THEMES)
    assert {level for level, _ in calls} == set(LEVEL_LIST)
    assert len(calls) == len(LEVEL_LIST) * len(THEMES)


@pytest.mark.asyncio
async def test_rating_template_draw_offloads_loop(songs, monkeypatch, tmp_path):
    """定数表底图绘制段让出事件循环（L-6）：绘制跑在工作线程，
    绘制进行中事件循环仍可调度其它协程（同步实现会卡死循环调度）。"""
    import time
    import asyncio
    import threading

    from PIL import Image as PILImage

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template

    loop_thread = threading.get_ident()
    draw_threads: list[int] = []
    draw_done = threading.Event()

    def fake_grid(entries, *, theme="circle"):
        draw_threads.append(threading.get_ident())
        time.sleep(0.05)  # 模拟数百张封面加载/缩放的绘制耗时
        draw_done.set()
        return PILImage.new("RGBA", (10, 10))

    monkeypatch.setattr(table_template, "_rating_grid", fake_grid)
    monkeypatch.setattr(
        table_template, "rating_table_dir", lambda: tmp_path / "rating_table"
    )

    ticks_during_draw = 0

    async def ticker():
        nonlocal ticks_during_draw
        while not draw_threads:  # noqa: ASYNC110 — 等绘制开始，让出即测试目的
            await asyncio.sleep(0)
        while not draw_done.is_set():  # 绘制进行中，循环应能继续调度本协程
            ticks_during_draw += 1
            await asyncio.sleep(0)

    await asyncio.gather(
        table_template.generate_rating_template("13", song_service),
        ticker(),
    )

    assert draw_threads, "绘制入口未被调用"
    assert all(t != loop_thread for t in draw_threads), "绘制跑在事件循环线程内"
    assert ticks_during_draw > 0, "绘制期间事件循环未调度其它协程"


@requires_assets
@pytest.mark.asyncio
async def test_level_header_suffix_centered(monkeypatch):
    """表头 QoL（2026-10-01）：表型说明（定数表/完成表）随表头整体水平居中；
    「Level. xx」整段日文字体（RODIN），条件串与后缀统一中文字体（HAN）。
    font() 进程级 lru_cache 同参同对象，按 is 断言字体口径。"""
    from PIL import Image as PILImage
    from PIL import ImageDraw

    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.render.fonts import (
        FONT_HAN,
        FONT_RODIN,
        font,
    )

    dr = ImageDraw.Draw(PILImage.new("RGBA", (1400, 400)))
    drawn: list[tuple[tuple, str, object]] = []
    orig_text = ImageDraw.ImageDraw.text

    def spy(self, xy, text, *a, **kw):
        drawn.append((xy, str(text), kw.get("font")))
        return orig_text(self, xy, text, *a, **kw)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", spy)

    # 单等级（13定数表）：Level. 前缀 + 等级（RODIN）+ 表型说明（HAN）
    table_template.draw_level_header(dr, "13", 220, suffix="定数表")
    assert [t for _, t, _ in drawn] == ["Level.", "13", " 定数表"]
    assert drawn[0][2] is font(70, FONT_RODIN)
    assert drawn[1][2] is font(100, FONT_RODIN)
    assert drawn[2][2] is font(70, FONT_HAN)
    total = sum(dr.textlength(t, font=f) for _, t, f in drawn)
    assert abs(drawn[0][0][0] - (700 - total / 2)) < 1.0  # 块居中于画布中轴

    # 条件版（东方定数表）：无 Level. 前缀，条件串与后缀全 HAN
    drawn.clear()
    table_template.draw_level_header(dr, "东方", 220, prefix=None, suffix="定数表")
    assert [t for _, t, _ in drawn] == ["东方", " 定数表"]
    assert drawn[0][2] is font(100, FONT_HAN)
    assert drawn[1][2] is font(70, FONT_HAN)


def test_pack_level_groups():
    """条件版分页打包（2026-10-27 定案 40 行/页）：等级组整组不拆、凑满即
    分页；单组超限独占一页；小条件单页。pack 只读组长度，条目用占位对象。"""
    from nonebot_plugin_awmc_helper.core.render.table_layout import pack_level_groups

    def group(n):
        return [object()] * n  # 13 列：n 张 → ceil(n/13) 行

    # 两组各 31 行（400 张）：打包超 40 → 拆两页，整组不拆
    pages = pack_level_groups({"14": group(400), "13": group(400)}, cols=13)
    assert [sum(len(v) for v in p.values()) for p in pages] == [400, 400]

    # 小条件（术力口体量 30 行）：单页且分组原样透传
    pages = pack_level_groups({"14": group(100), "13": group(290)}, cols=13)
    assert len(pages) == 1
    assert list(pages[0]) == ["14", "13"]

    # 单组超限（如单等级大组 >520 张）：独占一页，谱面零丢弃
    pages = pack_level_groups({"13": group(600), "12": group(50)}, cols=13)
    assert [sum(len(v) for v in p.values()) for p in pages] == [600, 50]

    # 空表：单页空 dict（渲染侧空守卫兜底）
    assert pack_level_groups({}, cols=13) == [{}]

    # 组序保持（标级降序入参 → 页内同序）
    pages = pack_level_groups({"14+": group(1), "14": group(1)}, cols=13)
    assert list(pages[0]) == ["14+", "14"]


@pytest.mark.asyncio
@requires_assets
async def test_cond_ds_table_paged_bytes(monkeypatch):
    """条件定数表分页（2026-10-27）：超 40 行返回逐页 PNG，表头带
    「定数表 i/n」；单页（含小条件）保持既往「定数表」后缀逐像素不变。"""
    from PIL import Image as PILImage
    from PIL import ImageDraw
    from mocks import make_bulk_level_songs

    from nonebot_plugin_awmc_helper.constants import (
        THEME_CIRCLE,
        THEME_PRISM_PLUS,
    )
    from nonebot_plugin_awmc_helper.core.render import table_template

    themes: list[str] = []

    async def fake_base_image(entries, level=None, *, use_file=True, theme="circle"):
        themes.append(theme)
        return PILImage.new("RGBA", (1400, 1000))

    monkeypatch.setattr(table_template, "rating_table_base_image", fake_base_image)
    drawn: list[str] = []
    orig_text = ImageDraw.ImageDraw.text

    def spy(self, xy, text, *a, **kw):
        drawn.append(str(text))
        return orig_text(self, xy, text, *a, **kw)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", spy)

    def entries_of(*songs_bulk):
        return [
            (song, diff)
            for bulk in songs_bulk
            for song in bulk
            for diff in song.get_difficulties()
        ]

    # 两组各 400 张（各 31 行）→ 2 页；表头 = 条件串 + 「定数表 i/n」
    bulk = entries_of(
        make_bulk_level_songs(400, level="14", level_value=14.2),
        make_bulk_level_songs(400, level="13+", level_value=13.7, song_id_base=31000),
    )
    pngs = await table_template.rating_table_cond_text_bytes(
        bulk, "东方", theme=THEME_PRISM_PLUS
    )
    assert len(pngs) == 2
    assert themes == [THEME_PRISM_PLUS, THEME_PRISM_PLUS]
    assert all(p.startswith(b"\x89PNG\r\n") for p in pngs)
    assert drawn.count(" 定数表 1/2") == 1
    assert drawn.count(" 定数表 2/2") == 1
    assert "东方" in drawn

    # 单页（术力口体量 30 行）：后缀保持「定数表」，无 i/n
    drawn.clear()
    themes.clear()
    small = entries_of(
        make_bulk_level_songs(290, level="14", level_value=14.2),
        make_bulk_level_songs(52, level="13+", level_value=13.7, song_id_base=31000),
    )
    pngs = await table_template.rating_table_cond_text_bytes(
        small, "东方", theme=THEME_CIRCLE
    )
    assert len(pngs) == 1
    assert themes == [THEME_CIRCLE]
    assert " 定数表 1/1" not in drawn
    assert " 定数表" in drawn


@requires_assets
@pytest.mark.asyncio
async def test_cond_table_score_match_per_chart_type(songs, monkeypatch):
    """同曲 SD/DX 同槽成绩必须分谱对位（14+ 完成表 11103 事故回归）。

    根 id 空间下同曲 SD/DX 谱面同槽同键（199：SD 紫 13.3 / DX 紫 13.0），
    匹配键缺谱面类型时成绩 dict 后到者胜——DX 槽（展示 10199）会被列表
    里靠后的 SD 成绩覆盖。键补类型后各格取各自谱面的成绩（2026-11-29 修）。
    """
    from PIL import Image as PILImage
    from maimai_py import RateType, SongType, LevelIndex, ScoreExtend

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import rating_table
    from nonebot_plugin_awmc_helper.core.render.rating_table import (
        draw_rating_table_cond,
    )

    class _RecordAssets:
        """记录评级章入参的桩：贴章顺序 = 网格盖章顺序（组内定数降序）。"""

        def __init__(self):
            self.badges: "list[float]" = []

        def pic(self, name, theme="prism_plus"):
            return PILImage.new("RGBA", (10, 10))

        @staticmethod
        def static_path():
            return Path("__nonexistent__")  # 全曲徽章素材不存在 → 跳过

        def rate_badge_of_achievement(self, ach, theme, size=None):
            self.badges.append(ach)
            return None  # 章素材缺失 → 跳过贴章（与既有渲染守卫同语义）

    stub = _RecordAssets()
    monkeypatch.setattr(rating_table, "assets", stub)

    song = await song_service.by_id(199)
    assert song is not None
    sd = song.get_difficulty(SongType.STANDARD, LevelIndex.MASTER)
    dx = song.get_difficulty(SongType.DX, LevelIndex.MASTER)
    assert sd is not None
    assert dx is not None
    assert sd.level == dx.level == "13"  # 同根同槽：事故形态锚点

    def score(type_, ach):
        return ScoreExtend(
            id=199,
            level="13",
            level_index=LevelIndex.MASTER,
            achievements=ach,
            fc=None,
            fs=None,
            dx_score=2000,
            dx_rating=0,
            play_count=None,
            play_time=None,
            rate=RateType._from_achievement(ach),
            type=type_,
            title=song.title,
            level_value=13.0,
            level_dx_score=3000,
            dx_star=None,
            version=26000,
        )

    # 成绩序故意 DX 在前 SD 在后：旧键 (根 id, 槽位) 下后到者胜，DX 格错盖 SD 成绩
    scores = [score(SongType.DX, 100.5), score(SongType.STANDARD, 99.5)]
    entries = [(song, sd), (song, dx)]
    im = PILImage.new("RGBA", (1400, 800))
    draw_rating_table_cond(
        im, None, scores, entries, header_text="13", header_prefix="Level."
    )
    # 盖章顺序 = 组内定数降序（SD 13.3 → DX 13.0）：各自拿到自己的成绩
    assert stub.badges == [99.5, 100.5]
