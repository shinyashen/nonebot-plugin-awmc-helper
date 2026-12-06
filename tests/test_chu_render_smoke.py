"""中二 mint 渲染冒烟：真实快照 ChuSongData → adapt → 详情/列表出图（素材包依赖）。"""

from pathlib import Path

import pytest
from mocks import requires_assets


@pytest.fixture
def chu_assets_ready():
    """素材包 static/chu 就位断言（渲染冒烟前置）。"""
    from nonebot_plugin_awmc_helper.config import plugin_config

    root = Path(plugin_config.awmc_static_path) / "chu"
    assert (root / "mint" / "chart_info.png").exists(), "mint 主题包未落位"
    assert (root / "font" / "FOT-RodinNTLGPro-B.otf").exists()
    assert (
        root / "version" / "19_verse.png".replace("19_verse.png", "19.png")
    ).exists()
    return root


@requires_assets
@requires_assets
def test_chu_detail_card_score_gains_badge(chu_assets_ready):
    """详情卡 Ra 加分小标（Q72 v2，NB `↑N` 形态）：传入 ``score_gains``
    （{diff: {tier: gain}}）时 Ra/容错表各档位单元格 Ra 数值右上角绘薄荷
    `↑x.xx` 上标 + 说明条尾注；不传时同区域无薄荷像素（版式零变化）。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.render.chu import kit, adapt
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.render.chu.chart_info import render_chart_info

    catalog = chu_fixtures.make_chu_catalog()
    row = catalog[3]
    d = adapt.detail_dict(
        row,
        chu_assets.jacket_image(row.id),
        chu_assets.version_logo_image(row),
    )
    plain = render_chart_info(d)
    mint = kit.TEXT_MINT[:3]

    def _has_badge(im) -> bool:
        # EXPERT 行 Ra 表数据带（ry=964，数值带上半 970..1002）
        region = im.convert("RGB").crop((216, 968, 1014, 1002))
        px = region.load()  # getdata 自 Pillow 12 弃用（14 移除）
        w, h = region.size
        return any(
            all(abs(px[x, y][i] - mint[i]) <= 30 for i in range(3))
            for y in range(h)
            for x in range(w)
        )

    assert not _has_badge(plain)
    d["score_gains"] = {
        "expert": {"SSSp": 2.35, "SSS": 2.2, "S": 0.2},
        "master": {"SSSp": 0.65},
    }
    badged = render_chart_info(d)
    assert badged.size == plain.size
    assert _has_badge(badged)


def test_chu_score_gains_nb_semantics():
    """加分小标纯库语义（Q72 v2，对齐舞萌 NB new_best_score）：总 Rating
    净增益、B30/N20 分侧、侧内替换 / 未满全额入账 / 侧满顶替末位、
    <0.01 隐藏。锚：id3 MASTER 12.5 / ULTIMA 13.7（B30 侧，version 10000）、
    id2816 MASTER 13.2（N20 侧，当前批次 24000）。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.render.chu import adapt
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import (
        ChuBests,
        ChuScore,
    )

    catalog = chu_fixtures.make_chu_catalog()

    def _bests(b30, n20=()):
        return ChuBests(bests=list(b30), selections=[], new_bests=list(n20))

    def _fill():
        return [
            ChuScore(id=2000 + i, level_index=3, score=1_000_000, rating=14.25)
            for i in range(29)
        ]

    # A) 侧内替换：id3 MASTER 既有 14.00 → SSSp 14.65 / SSS 14.50 有增益、
    #    SSp 14.00 平（<0.01 隐藏）、SS 及以下倒退隐藏
    b30 = [ChuScore(id=3, level_index=3, score=1_000_000, rating=14.0), *_fill()]
    # 折算 = 合计差 ÷ 50（官方显示 Rating 口径），<0.01 隐藏
    gains = adapt.score_gains_of(catalog[3], _bests(b30))
    assert gains["master"] == {"SSSp": 0.01, "SSS": 0.01}  # 0.65/50, 0.5/50

    # B) 未入侧且侧满（30 条均为 14.25，id3 MASTER 不在名单）：id3 ULTIMA
    #    → 各档 − 侧内最低 14.25；SS 0.45/50 = 0.009 → 隐藏
    b30_full = [
        ChuScore(id=2000 + i, level_index=3, score=1_000_000, rating=14.25)
        for i in range(30)
    ]
    gains = adapt.score_gains_of(catalog[3], _bests(b30_full))
    assert gains["ultima"] == {"SSSp": 0.03, "SSS": 0.03, "SSp": 0.02}

    # C) 未入侧且未满（25 条 < 30）→ 该档 Ra 全额入账（舞萌 ↑RA 同形）
    b30_short = [
        ChuScore(id=2000 + i, level_index=3, score=1_000_000, rating=14.25)
        for i in range(25)
    ]
    gains = adapt.score_gains_of(catalog[3], _bests(b30_short))
    assert gains["ultima"]["SSSp"] == 0.32  # 15.85/50
    assert gains["ultima"]["S"] == 0.27  # 13.7/50

    # D) 分侧：id2816 MASTER（当前批次 → N20 侧）；B30 里同键的 15.30 不
    #    参与（侧别隔离），N20 满（20 条，最低 15.00）→ SSSp 15.35−15.00
    n20 = [
        ChuScore(id=5000 + i, level_index=3, score=1_000_000, rating=15.0)
        for i in range(20)
    ]
    b30_wrong = [
        ChuScore(id=2000 + i, level_index=3, score=1_000_000, rating=10.0)
        for i in range(29)
    ]
    b30_wrong.append(ChuScore(id=2816, level_index=3, score=1_000_000, rating=15.3))
    gains = adapt.score_gains_of(catalog[2816], _bests(b30_wrong, n20))
    # SSSp 15.35 / SSS 15.20 高于最低 → 有增益；0.35/50 与 0.2/50 均
    # <0.01 → 全部隐藏（空侧表）
    assert "master" not in gains


@requires_assets
@pytest.mark.asyncio
async def test_chu_chart_info_smoke(chu_assets_ready, tmp_path):
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.render.chu import adapt
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import ChuSongData
    from nonebot_plugin_awmc_helper.core.render.chu.chart_info import render_chart_info

    catalog = chu_fixtures.make_chu_catalog()
    row = catalog[3]  # B.B.K.K.B.K.K.（五难度 + WE 宿主）
    assert isinstance(row, ChuSongData)
    jacket = chu_assets.jacket_image(row.id, theme="mint")  # 无缓存 → 占位图
    logo = chu_assets.version_logo_image(row)
    d = adapt.detail_dict(row, jacket, logo)
    assert d["diffs"][3]["has_chart"]
    im = render_chart_info(d)
    out = tmp_path / "chu_chart_info.png"
    im.convert("RGB").save(out)
    data = out.read_bytes()
    assert data[:4] == b"\x89PNG"
    assert len(data) > 100_000
    # 出口拍平（2026-12-05 用户报告：斑马纹等半透明像素直出 PNG，QQ 全屏
    # 原图黑底下变灰）——真实卡面管线经 image_to_bytes 后必为 RGB
    from io import BytesIO

    from PIL import Image as PILImage

    from nonebot_plugin_awmc_helper.core.render.tools import image_to_bytes

    sent = PILImage.open(BytesIO(image_to_bytes(im)))
    assert sent.mode == "RGB"


@requires_assets
@pytest.mark.asyncio
async def test_chu_song_list_smoke(chu_assets_ready, tmp_path):
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.render.chu import adapt
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.render.chu.song_list import draw_song_list

    catalog = chu_fixtures.make_chu_catalog()
    rows = sorted(catalog.values(), key=lambda r: r.id)[:10]
    dicts = [
        adapt.list_dict(
            r,
            chu_assets.jacket_image(r.id, theme="mint"),
            chu_assets.version_logo_image(r),
        )
        for r in rows
    ]
    im = draw_song_list(dicts, 1)
    out = tmp_path / "chu_song_list.png"
    im.convert("RGB").save(out)
    data = out.read_bytes()
    assert data[:4] == b"\x89PNG"
    assert len(data) > 100_000


@requires_assets
@pytest.mark.asyncio
async def test_chu_b50_smoke(chu_assets_ready, monkeypatch):
    """中二 b50 卡渲染冒烟：落雪满配名片（称号/段位/OP）与水鱼精简名片
    （无收藏品）双路径。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.sources import ChuB50Result
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.render.chu.b50 import chu_b50_bytes
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import (
        ChuRankType,
        ChuFullComboType,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import (
        ChuBests,
        ChuScore,
        ChuPlayer,
        ChuCollection,
        ChuClassEmblem,
    )

    monkeypatch.setattr(plugin_config, "awmc_assets_online", False)

    async def _no_net(*args, **kwargs):
        return None

    monkeypatch.setattr(chu_assets, "ensure_jackets", _no_net)

    catalog = chu_fixtures.make_chu_catalog()
    sample_b30 = [
        ChuScore(
            id=3,
            level_index=i % 5,
            score=1009500 - i * 100,
            rating=17.15 - i * 0.05,
            song_name="B.B.K.K.B.K.K.",
            level="14+",
            full_combo=(
                ChuFullComboType.AJC
                if i % 3 == 0
                else (ChuFullComboType.AJ if i % 3 == 1 else ChuFullComboType.FC)
            ),
            rank=ChuRankType.SSSP if i < 15 else ChuRankType.SSS,
        )
        for i in range(30)
    ]
    sample_n20 = [
        ChuScore(
            id=2816,
            level_index=3 if i % 2 == 0 else 2,
            score=1008800 - i * 150,
            rating=16.50 - i * 0.04,
            song_name="RE Aoharu",
            level="13",
            full_combo=ChuFullComboType.AJ if i % 2 == 0 else None,
            rank=ChuRankType.SSS,
        )
        for i in range(20)
    ]
    bests = ChuBests(bests=sample_b30, new_bests=sample_n20)

    # 1) 落雪满配名片
    lx_res = ChuB50Result(
        bests=bests,
        rating=16.92,
        player=ChuPlayer(
            name="ｓｈｉｎｙａ☆",
            rating=16.92,
            friend_code=1122334455667,
            level=99,
            class_emblem=ChuClassEmblem(base=6, medal=6),
            over_power=128450.0,
            over_power_progress=96.42,
            trophy=ChuCollection(id=1, name="CHUNITHM X-VERSE", color="rainbow"),
        ),
        player_name="ｓｈｉｎｙａ☆",
    )
    png_lx = await chu_b50_bytes(lx_res, catalog=catalog, service="lxns", theme="mint")
    assert png_lx[:4] == b"\x89PNG"
    assert len(png_lx) > 150_000

    # 2) 水鱼精简名片（player=None，不满格 b30/n20）
    df_res = ChuB50Result(
        bests=ChuBests(bests=sample_b30[:5], new_bests=sample_n20[:3]),
        rating=12.45,
        player=None,
        player_name="DivingFishChu",
    )
    png_df = await chu_b50_bytes(
        df_res, catalog=catalog, service="divingfish", theme="mint"
    )
    assert png_df[:4] == b"\x89PNG"
    assert len(png_df) > 150_000


@requires_assets
@pytest.mark.asyncio
async def test_chu_combo_smoke(chu_assets_ready, monkeypatch):
    """条件50卡双版式冒烟（§6.26）：纯成绩类拆分（30/20 标准卡）与
    含谱面类平铺（flat 50 槽连续排行）；称号条恒为条件口径串。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo
    from nonebot_plugin_awmc_helper.core.render.chu.b50 import chu_combo_bytes
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import (
        ChuScore,
    )

    monkeypatch.setattr(plugin_config, "awmc_assets_online", False)

    async def _no_net(*args, **kwargs):
        return None

    monkeypatch.setattr(chu_assets, "ensure_jackets", _no_net)

    catalog = chu_fixtures.make_chu_catalog()
    rows = [r for r in catalog.values() if r.is_cn]

    def _mk(sid: int, li: int, i: int, **kw) -> ChuScore:
        return ChuScore(
            id=sid,
            level_index=li,
            score=1_009_500 - i * 100,
            rating=17.0 - i * 0.03,
            song_name="B.B.K.K.B.K.K." if sid == 3 else "RE Aoharu",
            level="14+" if li == 3 else "13",
            **kw,
        )

    # 拆分形态（纯成绩类 aj 条件）：旧曲 id 3 ×32 + 新曲 id 2816 ×24
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuFullComboType

    scores = [_mk(3, 3, i, full_combo=ChuFullComboType.AJ) for i in range(32)] + [
        _mk(2816, 3, i, full_combo=ChuFullComboType.AJ) for i in range(24)
    ]
    conds = combo.parse_chu_combo("aj")
    assert conds is not None
    result = combo.run_chu_combo(conds, rows, scores)
    assert isinstance(result, combo.ChuComboResult)
    assert result.flat is False
    png = await chu_combo_bytes(
        result,
        player_name="ｓｈｉｎｙａ☆",
        qqid=10001,
        catalog=catalog,
        service="lxns",
        theme="mint",
    )
    assert png[:4] == b"\x89PNG"
    assert len(png) > 150_000

    # 平铺形态（含谱面类 紫 条件）：MASTER 成绩 12 条
    master_scores = [_mk(3, 3, i) for i in range(12)]
    conds = combo.parse_chu_combo("紫")
    assert conds is not None
    result = combo.run_chu_combo(conds, rows, master_scores)
    assert isinstance(result, combo.ChuComboResult)
    assert result.flat is True
    assert len(result.scores) == 12
    png = await chu_combo_bytes(
        result,
        player_name="ｓｈｉｎｙａ☆",
        qqid=10001,
        catalog=catalog,
        service="lxns",
        theme="mint",
    )
    assert png[:4] == b"\x89PNG"
    assert len(png) > 150_000


@requires_assets
@pytest.mark.asyncio
async def test_chu_chart_info_notes_missing(chu_assets_ready, tmp_path):
    """物量缺失谱面不崩（2026-12-04 线上 TypeError 回归）：JP-only 曲
    otoge 谱面 notes=None → 容错列取 '-'、Ra/AJC OP 照常；无定数且无
    标级下限的槽走占位。"""

    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.render.chu import adapt
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.render.chu.chart_info import render_chart_info

    catalog = chu_fixtures.make_chu_catalog()
    row = catalog[2490]  # ALIVE（JP-only）
    for c in row.charts:
        c.notes = None  # 模拟 otoge 缺物量
    jacket = chu_assets.jacket_image(row.id, theme="mint")
    d = adapt.detail_dict(row, jacket, chu_assets.version_logo_image(row))
    # lv_str 不出现 "(None)"
    assert all("None" not in (ch["lv_str"] or "") for ch in d["diffs"])
    im = render_chart_info(d)
    out = tmp_path / "chu_notes_missing.png"
    im.convert("RGB").save(out)
    assert out.read_bytes()[:4] == b"\x89PNG"


def test_lv_str_of_without_const():
    """lv_str_of：无定数且无法推标级下限（无 level）→ None；有 level 无
    定数 → 只显标级串（不出 ``(None)``）。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chu.adapt import lv_str_of

    assert lv_str_of(None) is None
    ch = SimpleNamespace(level="", level_value=None)
    assert lv_str_of(ch) is None
    ch = SimpleNamespace(level="?", level_value=None)
    assert lv_str_of(ch) == "?"


@requires_assets
@pytest.mark.asyncio
async def test_chu_cover_grid_smoke(chu_assets_ready, monkeypatch):
    """封面网格（C2 v3 契约）：完成表（统计栏 + 评级字/圆章盖章）与
    定数表（无统计栏）双形态出图。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.render.chu import tables as chu_tables
    from nonebot_plugin_awmc_helper.core.chunithm_score import cn_rows_of

    monkeypatch.setattr(plugin_config, "awmc_assets_online", False)

    async def _no_net(*args, **kwargs):
        return None

    monkeypatch.setattr(chu_assets, "ensure_jackets", _no_net)

    catalog = chu_fixtures.make_chu_catalog()
    rows = cn_rows_of(catalog)

    def _mk_cells():
        cells = []
        for row in rows:
            for chart in row.charts:
                if chart.is_we or chart.level != "13":
                    continue
                # 完成表盖章（舞萌评级完成表同构）：恒评级字，白罩达标/黑罩未达标
                if row.id == 2605:
                    mode, rank_key = "rank_pass", "SSS"
                elif row.id == 2816:
                    mode, rank_key = "rank_fail", "Sp"
                elif row.id == 6:
                    mode, rank_key = "rank_pass", "AAA"
                else:
                    mode, rank_key = "plain", None
                cells.append(
                    {
                        "song_id": row.id,
                        "diff_key": chart.difficulty.name.lower(),
                        "mode": mode,
                        "rank_key": rank_key,
                        "circle_key": None,
                        "ds": chart.level_value or 0.0,
                    }
                )
        cells.sort(key=lambda c: -c["ds"])
        return cells

    cells = _mk_cells()
    we = [
        {
            "song_id": 3,
            "diff_key": "worlds_end",
            "mode": "rank_pass",
            "rank_key": "SSSp",
            "circle_key": None,
            "kanji": "戻☆4",
            "ds": 0.0,
        }
    ]
    pages = chu_tables.pack_groups([("13", cells), ("WE", we)])
    counts = {
        "clear_all": "3 / 4",
        "s": "3",
        "sp": "1",
        "ss": "2",
        "sssp_": "1",
        "sss": "1",
        "sssp": "1",
        "fc": "1",
        "aj": "1",
        "ajc": "0",
        "fcn_g": "0",
        "fcn_r": "0",
        "hard": "1",
        "brave": "0",
        "abs": "1",
        "cata": "0",
    }
    im = chu_tables.render_cover_grid(
        pages[0],
        title="13 完成表",
        footer="第 1/1 页 · 共 4 谱面 · 3/4（75.0%）",
        stats=counts,
    )
    assert im.size[0] == 1400
    from nonebot_plugin_awmc_helper.core.render.tools import image_to_bytes

    data = image_to_bytes(im.convert("RGB"))
    assert data[:4] == b"\x89PNG"
    assert len(data) > 150_000

    ds_pages = chu_tables.pack_groups([(f"{c['ds']:.1f}", [c]) for c in cells])
    im2 = chu_tables.render_cover_grid(
        ds_pages[0], title="Level. 13 定数表", footer="第 1/1 页 · 共 3 谱面"
    )
    data2 = image_to_bytes(im2.convert("RGB"))
    assert data2[:4] == b"\x89PNG"
    assert len(data2) > 150_000


@requires_assets
@pytest.mark.asyncio
async def test_chu_conquest_grid_smoke(chu_assets_ready, monkeypatch, tmp_path):
    """版本制霸表（定稿场景②页头 + 舞萌牌单同构格）：**每曲一槽**——
    base 中性框 + MASTER 达标白罩章（银/将评级字、神 AJ 圆章）+ 四难度
    达成点（14×14 @ (6+19·槽, 63)，槽色同页头四难度格）。锚：24000 批次
    = id 2816 RE Aoharu 独曲四难度。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.render.chu import tables as chu_tables
    from nonebot_plugin_awmc_helper.core.render.tools import image_to_bytes
    from nonebot_plugin_awmc_helper.core.chunithm_score import cn_rows_of
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import (
        ChuRankType,
        ChuDifficulty,
    )

    monkeypatch.setattr(plugin_config, "awmc_assets_online", False)

    async def _no_net(*args, **kwargs):
        return None

    monkeypatch.setattr(chu_assets, "ensure_jackets", _no_net)

    catalog = chu_fixtures.make_chu_catalog()
    rows = cn_rows_of(catalog)
    query = conquest.parse_conquest_query("xverse银")
    assert query is not None
    songs = conquest.conquest_song_entries(rows, query.code)
    assert len(songs) == 1  # 锚：RE Aoharu 独曲（BAS/ADV/EXP/MAS 无 ULTIMA）
    row, charts = songs[0]
    master = charts[ChuDifficulty.MASTER]

    def _mk_cell(*, mode, rank_key=None, circle_key=None, dots):
        return {
            "song_id": row.id,
            "diff_key": "master",
            "base_frame": True,
            "mode": mode,
            "rank_key": rank_key,
            "circle_key": circle_key,
            "dots": dots,
            "ds": master.level_value or 0.0,
        }

    # 银档：MASTER 达标白罩评级字 + 全点；神档：AJC 圆章 + 前两难度点
    spirit_cell = _mk_cell(mode="rank_pass", rank_key="SSS", dots=[0, 1, 2, 3])
    legend_cell = _mk_cell(mode="circle_pass", circle_key="AJC", dots=[0, 1])
    groups = [(master.level or "-", [spirit_cell])]
    diff_stats = [
        (diff.name, "1/1", chu_tables._CONQUEST_PROG_COLORS[diff.name.lower()])
        for diff in ChuDifficulty
        if diff
        in (
            ChuDifficulty.BASIC,
            ChuDifficulty.ADVANCED,
            ChuDifficulty.EXPERT,
            ChuDifficulty.MASTER,
        )
    ]
    header = {
        "plate_rel": query.plate_rel,
        "logo_nn": query.gen.gen_no,
        "cond_text": query.cond_text,
        "diff_stats": diff_stats,
    }
    im = chu_tables.render_cover_grid(
        groups,
        title="",
        footer="第 1/1 页 · 共 1 曲 · 银制霸 1/1（100.0%）",
        header=header,
    )
    assert im.size[0] == 1400
    data = image_to_bytes(im.convert("RGB"))
    assert data[:4] == b"\x89PNG"
    assert len(data) > 150_000
    im.convert("RGB").save(tmp_path / "chu_conquest_sheet.png")

    legend = conquest.parse_conquest_query("xverse神")
    assert legend is not None
    im3 = chu_tables.render_cover_grid(
        [(master.level or "-", [legend_cell])],
        title="",
        footer="共 1 曲 · 神达成 0/1（0.0%）",
        header={**header, "plate_rel": legend.plate_rel, "cond_text": legend.cond_text},
    )
    assert image_to_bytes(im3.convert("RGB"))[:4] == b"\x89PNG"
    assert ChuRankType.SSSP is not None  # 评级键命名守护（SSSp 文件名映射）


@requires_assets
@pytest.mark.asyncio
async def test_chu_conquest_preview_title_smoke(
    chu_assets_ready, monkeypatch, tmp_path
):
    """日服领先代预览页（牌未发放 → 色字纯文本称号）：银单色 / 金单色 /
    彩三色渐变三形态出图（2026-12-04 用户拍板）。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.render.chu import tables as chu_tables
    from nonebot_plugin_awmc_helper.core.render.tools import image_to_bytes
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest
    from nonebot_plugin_awmc_helper.core.render.chu.tables import (
        _CONQUEST_PROG_COLORS,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    monkeypatch.setattr(plugin_config, "awmc_assets_online", False)

    async def _no_net(*args, **kwargs):
        return None

    monkeypatch.setattr(chu_assets, "ensure_jackets", _no_net)

    catalog = chu_fixtures.make_chu_catalog()
    rows = [
        r for r in catalog.values() if r.is_jp and not any(c.is_we for c in r.charts)
    ]
    # 构造扩充（真实曲目 + 合理值）：借 3024 SOMA TONE（Mate JP-only）
    # 之外再取若干 JP 行并作预览网格观感
    cell_rows = rows[:16]
    assert cell_rows
    groups = []
    warm = []
    for row in cell_rows:
        master = next(
            (c for c in row.charts if c.difficulty is ChuDifficulty.MASTER),
            None,
        )
        if master is None:
            continue
        groups.append(
            (
                master.level or "-",
                [
                    {
                        "song_id": row.id,
                        "diff_key": "master",
                        "base_frame": True,
                        "mode": "plain",
                        "ds": master.level_value,
                    }
                ],
            )
        )
        warm.append((row.id, row.image))
    query = conquest.parse_conquest_query("xversex银")
    assert query is not None
    assert query.is_preview
    header = {
        "plate_text": f"{query.tier.label} OF {query.version_display}",
        "plate_tier": query.tier.key,
        "logo_nn": query.logo_nn,
        "cond_text": (
            f"{query.version_display} 全曲 BASIC~MASTER 谱面 "
            f"RANK {query.tier.official_rank}（牌未发放 · 预览不计达成）"
        ),
        "diff_stats": [
            (diff.name, "待实装", _CONQUEST_PROG_COLORS[diff.name.lower()])
            for diff in (
                ChuDifficulty.BASIC,
                ChuDifficulty.ADVANCED,
                ChuDifficulty.EXPERT,
                ChuDifficulty.MASTER,
            )
        ],
    }
    await chu_assets.ensure_jackets(warm)
    im = chu_tables.render_cover_grid(
        groups,
        title="",
        footer=f"预览 · 共 {len(groups)} 曲（不计达成标志）",
        header=header,
    )
    assert im.size[0] == 1400
    data = image_to_bytes(im.convert("RGB"))
    assert data[:4] == b"\x89PNG"
    assert len(data) > 100_000
    im.convert("RGB").save(tmp_path / "chu_conquest_preview.png")

    # 金 / 彩两档称号色形态
    for tier_key, qtext in (("tribute", "mate将"), ("legend", "mate彩")):
        q = conquest.parse_conquest_query(qtext)
        assert q is not None
        assert q.is_preview
        im2 = chu_tables.render_cover_grid(
            groups[:4],
            title="",
            footer="预览 · 不计达成标志",
            header={
                **header,
                "plate_text": f"{q.tier.label} OF {q.version_display}",
                "plate_tier": q.tier.key,
                "cond_text": q.cond_text,
            },
        )
        assert image_to_bytes(im2.convert("RGB"))[:4] == b"\x89PNG"


def test_progress_shown_limits():
    """三段总览展示切片：完成 30（仅完成时放宽 60）/ 未完成 30 / 未游玩 100
    ——与舞萌 tables/sheet.py ``_PROGRESS_*`` 同值（此前未游玩段无上限，
    全库条件的未游玩谱面全量铺图、图高随曲库规模失控）。"""
    from nonebot_plugin_awmc_helper.core.render.chu.tables import progress_shown

    def _ids(n: int, prefix: str) -> list[dict]:
        return [{"song_id": f"{prefix}{i}"} for i in range(n)]

    comp, unf, pending = progress_shown(_ids(70, "c"), _ids(40, "u"), _ids(150, "n"))
    assert (len(comp), len(unf), len(pending)) == (30, 30, 100)
    assert comp[-1]["song_id"] == "c29"
    assert pending[-1]["song_id"] == "n99"
    # 仅完成（无未完成/未游玩）→ 完成段放宽到 60；仍有未游玩则回 30
    assert len(progress_shown(_ids(70, "c"), [], [])[0]) == 60
    assert len(progress_shown(_ids(70, "c"), [], _ids(1, "n"))[0]) == 30
    assert progress_shown(_ids(2, "c"), _ids(1, "u"), _ids(3, "n")) == (
        _ids(2, "c"),
        _ids(1, "u"),
        _ids(3, "n"),
    )


def test_chu_credit_text_maps_service_key():
    """卡面署名数据源品牌名映射收口于 chu_credit_text / credit_text（舞萌
    中二同一口径，2026-12-05 定案）：内部键 → SERVICE_DISPLAY；已映射名/
    未登记键原样；缺省 = 落雪曲库键；None 省略 Data from 句。"""
    from nonebot_plugin_awmc_helper.core.render import tools
    from nonebot_plugin_awmc_helper.core.render.chu import kit

    tail = f" Generated by {kit.NICKNAME or 'awmc-helper'} BOT"
    for text in (kit.chu_credit_text, tools.credit_text):
        assert text("lxns").endswith(" Data from Lxns-Network." + tail)
        assert text("divingfish").endswith(" Data from Diving-Fish." + tail)
        assert text("net").endswith(" Data from maimai NET (JP)." + tail)
        assert text("Lxns-Network").endswith(" Data from Lxns-Network." + tail)
        assert text("unknown-source").endswith(" Data from unknown-source." + tail)
    # 缺省差异是仅有的不对称：中二缺省 = 落雪曲库键，舞萌缺省不带数据源句
    assert kit.chu_credit_text() == "Designed by shinya. Data from Lxns-Network." + tail
    assert tools.credit_text() == tools.credit_text(None)
    assert "LXNS" not in kit.chu_credit_text()
    assert kit.chu_credit_text(None) == "Designed by shinya." + tail


@requires_assets
@pytest.mark.asyncio
async def test_chu_progress_and_rise_sections_smoke(chu_assets_ready, monkeypatch):
    """进度三段总览 + 推分推荐冒烟：

    - 三段按展示上限截断出图（70/40/150 → 30/30/100，图高按截断后条数计）；
    - 推分双栏每栏只画前 5 行，画布高度按**截断后**行数计（回归：入参超 5
      条时按全量条数撑高，卡与页脚之间留出整段空白）。
    """
    import chu_fixtures

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.render.chu import tables as chu_tables
    from nonebot_plugin_awmc_helper.core.render.tools import image_to_bytes
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import (
        ChuRankType,
        ChuFullComboType,
    )

    monkeypatch.setattr(plugin_config, "awmc_assets_online", False)

    async def _no_net(*args, **kwargs):
        return None

    monkeypatch.setattr(chu_assets, "ensure_jackets", _no_net)
    rows = sorted(chu_fixtures.make_chu_catalog().values(), key=lambda r: r.id)
    jacket = chu_assets.jacket_image(rows[0].id, theme="mint")  # 无缓存 → 占位图

    def _card(i: int) -> dict:
        row = rows[i % len(rows)]
        return {
            "diff_key": "master",
            "jacket": jacket,
            "song_id": str(row.id),
            "title": row.title,
            "score_str": "1,009,000",
            "ds_str": "14.0",
            "ra_str": "16.15",
            "rank": ChuRankType.SSSP,
            "fc": ChuFullComboType.FC,
        }

    cells = [{"song_id": r.id, "diff_key": "master"} for r in rows for _ in r.charts]
    cells = (cells * -(-150 // len(cells)))[:150]
    im = chu_tables.render_progress_sections(
        [_card(i) for i in range(70)],
        [_card(i) for i in range(40)],
        cells,
        title="进度（全库）：70/260（26.9%）",
        goal="通关",
        service="lxns",
    )
    # 160 顶 + 已完成/未完成各 6 行卡（140 + 6×114）+ 未游玩 5 行网格
    # （63 + 5×65 + 20）+ 160 底
    assert im.size == (1400, 160 + 2 * (140 + 6 * 114) + (63 + 5 * 65 + 20) + 160)
    assert image_to_bytes(im.convert("RGB"))[:4] == b"\x89PNG"

    def _rise(i: int) -> dict:
        row = rows[i % len(rows)]
        return {
            "diff_key": "master",
            "diff_label": "MASTER",
            "song_id": row.id,
            "title": row.title,
            "old_ach": "99.50%",
            "old_ra": "15.20",
            "new_ach": "100.90%",
            "new_ra": "15.85",
            "old_rank": "SSS",
            "new_rank": "SSS+",
            "ds": 13.7,
            "gain": 0.65,
        }

    tall = chu_tables.render_rise_sections(
        [_rise(i) for i in range(10)], [_rise(i) for i in range(2)], service="lxns"
    )
    five = chu_tables.render_rise_sections(
        [_rise(i) for i in range(5)], [_rise(i) for i in range(2)], service="lxns"
    )
    # 5 行画布：末卡底 120 + 4×140 + 150，页脚区 160（= 990）
    assert tall.size == five.size == (1400, 120 + 4 * 140 + 150 + 160)
    assert image_to_bytes(tall.convert("RGB"))[:4] == b"\x89PNG"
