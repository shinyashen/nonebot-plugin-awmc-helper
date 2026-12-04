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
