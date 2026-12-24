"""core/render 牌子渲染：plate_progress 进度总览卡（R7）与 plate_table_draw
各牌种达标判定边界。"""

import pytest
from mocks import requires_assets


@pytest.fixture
async def songs(tmp_path):
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.songs import song_service

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    await seed_service(song_service)
    yield
    song_service._ready.clear()
    store.set_db_file(None)


@requires_assets
def test_plate_progress_card_smoke():
    import io
    from pathlib import Path

    from PIL import Image

    from nonebot_plugin_awmc_helper.core.render.plate_progress import (
        plate_progress_bytes,
    )

    def slot(li, cleared, total, n_items):
        items = [(231 + (i * 37) % 700, li, 13.0 - i * 0.1) for i in range(n_items)]
        return {"level_index": li, "cleared": cleared, "total": total, "items": items}

    slots = [slot(li, 40 - li * 5, 52 - li * 4, 3 + li * 5) for li in (3, 2, 1, 0)]
    png = plate_progress_bytes(
        "樱",
        "极",
        service="DivingFish",
        slots=slots,
        total_count=52,
        completed_count=28,
    )
    im = Image.open(io.BytesIO(png))
    assert im.size[0] == 1400
    assert im.size[1] > 900

    # 牌名繁体映射：樱极 → 櫻極.png 存在于素材包
    assert Path("static/mai/plate_version/櫻極.png").exists()

    # 日服增量包牌头：回 归一后的素材查找走 简→繁 映射（廻），丸 直查
    from nonebot_plugin_awmc_helper.core.render.assets import Assets

    assert Assets.plate_version("回", "将") is not None
    assert Assets.plate_version("丸", "极") is not None


@requires_assets
def test_plate_progress_card_follows_theme():
    """牌子进度底图必须按用户主题切换，不能固定 PRiSM。"""
    import io

    from PIL import Image

    from nonebot_plugin_awmc_helper.constants import THEME_CIRCLE, THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.render.plate_progress import (
        plate_progress_bytes,
    )

    slots = [
        {"level_index": li, "cleared": 1, "total": 2, "items": [(26 + li, li, 13.0)]}
        for li in (3, 2, 1, 0)
    ]
    kwargs = {
        "service": "DivingFish",
        "slots": slots,
        "total_count": 8,
        "completed_count": 4,
    }
    prism = Image.open(
        io.BytesIO(plate_progress_bytes("舞", "将", theme=THEME_PRISM_PLUS, **kwargs))
    )
    circle = Image.open(
        io.BytesIO(plate_progress_bytes("舞", "将", theme=THEME_CIRCLE, **kwargs))
    )
    assert prism.size == circle.size
    assert prism.getpixel((0, 0)) != circle.getpixel((0, 0))


@requires_assets
def test_plate_grid_circle_theme_adapts_variable_height():
    """CIRCLE 完成表底图按内容行数自适应高度，并与 PRISM 使用不同底图。"""
    from mocks import make_diff, make_song
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.constants import THEME_CIRCLE, THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.render import table_template

    songs = [
        make_song(
            8100 + i,
            f"（构造）完成表定高样曲 {i}",
            diffs=[
                make_diff(
                    type=SongType.DX,
                    level_index=LevelIndex.MASTER,
                    version=26000,
                )
            ],
        )
        for i in range(14)
    ]
    entries = [(song, song.difficulties.dx[0]) for song in songs]

    small = table_template._plate_grid(entries[:2], theme=THEME_CIRCLE)
    large = table_template._plate_grid(entries, theme=THEME_CIRCLE)
    prism = table_template._plate_grid(entries, theme=THEME_PRISM_PLUS)

    assert small.width == large.width == prism.width == 1400
    assert large.height > small.height
    assert prism.size == large.size
    assert large.getpixel((0, 0)) != prism.getpixel((0, 0))


def test_plate_credit_follows_theme_with_circle_stroke(monkeypatch):
    """CIRCLE 底部署名改主题粉并补白描边；PRiSM 历史无描边不变。"""
    from PIL import Image

    from nonebot_plugin_awmc_helper.constants import THEME_CIRCLE, THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.render.tools import TITLE_BLUE, CIRCLE_PINK

    calls: list[dict] = []
    monkeypatch.setattr(
        table_template,
        "draw_credit",
        lambda *args, **kwargs: calls.append(kwargs),
    )
    im = Image.new("RGBA", (1400, 1800))

    table_template._credit(im, 1800, THEME_CIRCLE)
    table_template._credit(im, 1800, THEME_PRISM_PLUS)

    assert calls[0]["color"] == CIRCLE_PINK
    assert calls[0]["stroke"] == 3
    assert calls[1]["color"] == TITLE_BLUE
    assert calls[1]["stroke"] == 0


def test_plate_rate_badge_uses_theme(monkeypatch):
    """「者/将」评级章按当前主题取对应素材。"""
    from types import SimpleNamespace

    from PIL import Image

    from nonebot_plugin_awmc_helper.constants import THEME_CIRCLE
    from nonebot_plugin_awmc_helper.core.render import plate_table_draw
    from nonebot_plugin_awmc_helper.core.render.assets import assets

    seen: list[tuple[str, tuple[int, int] | None]] = []

    def fake_rate_badge(rate, theme, size=None):
        seen.append((theme, size))
        return Image.new("RGBA", (80, 36))

    monkeypatch.setattr(assets, "rate_badge", fake_rate_badge)
    icon, offset = plate_table_draw._plate_icon(
        "将", SimpleNamespace(achievements=100.5), THEME_CIRCLE
    )

    assert icon is not None
    assert offset == (0, 22)
    assert seen == [(THEME_CIRCLE, (80, 36))]


@requires_assets
def test_cover_cell_dx_display_id_hits_root_cover():
    """DX 展示 id 封面回归（2026-10-24）：进度总览 items 传 chart_display_id
    （DX = 根 id + DX_ID_OFFSET，如 835 → 10835），draw_cover_cell 曾直接按
    该值找封面文件——素材包/日服缓存封面都按根 id 命名，DX 封面全落 0.png
    占位（SD 展示 id 恰等于根 id 故无症状）。归一取图后展示 id 与根 id 同图，
    id 小字仍显示调用方传入的展示 id。"""
    from PIL import Image, ImageDraw

    from nonebot_plugin_awmc_helper.core.render.tools import (
        CELL_COVER_80,
        draw_cover_cell,
    )
    from nonebot_plugin_awmc_helper.core.render.assets import assets

    def cell(song_id: int, id_text: str) -> bytes:
        im = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        draw_cover_cell(
            im,
            dr,
            10,
            10,
            song_id=song_id,
            id_text=id_text,
            cover_size=CELL_COVER_80,
            border=assets.pic("border_table_base.png"),
            font_size=16,
            fill=(255, 255, 255, 255),
        )
        return im.crop((10, 10, 90, 90)).tobytes()

    # 素材包实证：cover/835.png（DX 根 id）存在且非占位图
    assert assets.cover_candidates(835)[0].exists()
    # DX 展示 id 归一根 id 取图：与根 id 直取同图、与 0.png 占位不同
    # （id_text 固定同串排除 id 小字位数差异——小字仍由调用方传展示 id）
    assert cell(10835, "835") == cell(835, "835") != cell(0, "835")


@pytest.mark.asyncio
async def test_plate_qualified_kinds(songs):
    """各牌种达标判定边界：舞舞须 FSD/FSDp（曾把方向写反漏 FSDp、误纳 Sync/FS/FSP）。

    判定单源于 core.plates.plate_score_ok（完成表盖章与本地判牌共用）。
    """
    from maimai_py import FCType, FSType, RateType, SongType, LevelIndex, ScoreExtend

    from nonebot_plugin_awmc_helper.core.plates import plate_score_ok as _qualified

    def score(fs=None, fc=None, ach=100.0):
        return ScoreExtend(
            id=1,
            level="13+",
            level_index=LevelIndex.MASTER,
            achievements=ach,
            fc=fc,
            fs=fs,
            dx_score=None,
            dx_rating=250.0,
            play_count=1,
            play_time=None,
            rate=RateType.SSSP,
            type=SongType.STANDARD,
            title="t",
            level_value=13.0,
            level_dx_score=0,
            dx_star=None,
            version=15000,
        )

    # 舞舞：仅 FSD/FSDp 达标
    assert _qualified("舞舞", score(fs=FSType.FSD))
    assert _qualified("舞舞", score(fs=FSType.FSDP))
    for fs in (FSType.SYNC, FSType.FS, FSType.FSP):
        assert not _qualified("舞舞", score(fs=fs))
    assert not _qualified("舞舞", score(fs=None))
    # 极/神：枚举值越小越强
    assert _qualified("极", score(fc=FCType.FC))
    assert _qualified("极", score(fc=FCType.APP))
    assert not _qualified("极", score())
    assert _qualified("神", score(fc=FCType.AP))
    assert _qualified("神", score(fc=FCType.APP))
    assert not _qualified("神", score(fc=FCType.FC))
    # 者/将：达成率阈值
    assert _qualified("者", score(ach=80.0))
    assert not _qualified("者", score(ach=79.9))
    # 将 = ≥SSS（100.0；S=97/S+=98/SS=99/SS+=99.5/SSS=100/SSS+=100.5 大将）
    assert _qualified("将", score(ach=100.0))
    assert not _qualified("将", score(ach=99.9999))
    assert not _qualified("将", None)


def test_plate_latest_header_fallback(tmp_path, monkeypatch):
    """未牌头图回退（2026-10-05 定案）：素色框缓存存在即返回，缺失返回 None。

    未 无牌图（现行代不会有当版本牌字）：Assets.plate_version 对「未」落
    官方デフォルト素色框（jp_cover 启动预缓存）；monkeypatch 打在 assets
    模块函数上（render/__init__ 把 assets 名字绑成了单例实例）。
    """
    import importlib

    from PIL import Image

    assets_mod = importlib.import_module(
        "nonebot_plugin_awmc_helper.core.render.assets"
    )
    seeded = tmp_path / "UI_Plate_default.png"
    Image.new("RGBA", (396, 63), "#aacfff").save(seeded)
    monkeypatch.setattr(assets_mod, "default_plate_path", lambda: seeded)

    from nonebot_plugin_awmc_helper.core.render import assets

    img = assets.plate_version("未", "将")
    assert img is not None
    assert img.size == (396, 63)
    # 缓存缺失 → None（完成表/进度头图静默跳过贴图，不抛）
    monkeypatch.setattr(
        assets_mod, "default_plate_path", lambda: tmp_path / "missing.png"
    )
    assert assets.plate_version("未", "将") is None


@requires_assets
@pytest.mark.asyncio
async def test_plate_template_name_split_by_view(songs, tmp_path, monkeypatch):
    """底图名分口径（2026-10-05 修同名冲突）：CN 裸名、JP 带 -jp 后缀。

    共用牌字（华 等）两口径区间/曲集都异——CN 华（20000-20999）含 20000
    段、JP 华（20500-20999）不含——同名底图会让日服查询读到 CN 预渲染
    网格、叠章错位（未牌预览改造时发现的历史隐患）。
    """
    from mocks import make_diff, make_song, sample_songs, seed_service

    from nonebot_plugin_awmc_helper.constants import THEME_CIRCLE, THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.render.plate_table_draw import (
        draw_plate_table,
    )

    # 测试注入集当 JP 视图（真实 jp_all 走 songdb 规范表，与 tables 测试同规）
    real_get_all = song_service.get_all

    async def fake_jp_all():
        return await real_get_all()

    monkeypatch.setattr(song_service, "jp_all", fake_jp_all)

    out = tmp_path / "plate_table"
    monkeypatch.setattr(table_template, "plate_table_dir", lambda: out)

    # 注入构造曲：20050 仅 CN 华含、20600 两口径都含 → 两口径必出不同网格
    extra = [
        make_song(8011, "（构造）DX 早期曲", diffs=[make_diff(version=20050)]),
        make_song(8012, "（构造）DX PLUS 曲", diffs=[make_diff(version=20600)]),
    ]
    await seed_service(song_service, [*sample_songs(), *extra])

    n_cn = await table_template.generate_plate_template(
        "华", "将", song_service, theme=THEME_PRISM_PLUS
    )
    n_jp = await table_template.generate_plate_template(
        "华", "将", song_service, jp=True, theme=THEME_PRISM_PLUS
    )
    assert n_cn == 2
    assert n_jp == 1
    assert (out / "华将.png").exists()
    assert (out / "华将-jp.png").exists()
    assert (out / "华将.png").read_bytes() != (out / "华将-jp.png").read_bytes()

    n_circle_cn = await table_template.generate_plate_template(
        "华", "将", song_service, theme=THEME_CIRCLE
    )
    n_circle_jp = await table_template.generate_plate_template(
        "华", "将", song_service, jp=True, theme=THEME_CIRCLE
    )
    assert n_circle_cn == 2
    assert n_circle_jp == 1
    assert (out / "华将-circle.png").exists()
    assert (out / "华将-circle-jp.png").exists()
    assert (out / "华将-circle.png").read_bytes() != (out / "华将.png").read_bytes()

    # 读图同规：JP 底图缺失时 JP 查询视为缺失（None → fallback 现场生成），
    # CN 查询不受影响照读裸名
    (out / "华将-jp.png").unlink()
    base = {"version": "华", "kind": "将", "play_result": [], "entries": [], "page": 1}
    assert draw_plate_table(jp=True, theme=THEME_PRISM_PLUS, **base) is None
    assert draw_plate_table(jp=False, theme=THEME_PRISM_PLUS, **base) is not None
    assert draw_plate_table(jp=True, theme=THEME_CIRCLE, **base) is not None


@pytest.mark.asyncio
async def test_refresh_all_plate_tables_renders_both_themes(monkeypatch):
    """手动更新完成表一次烘培全部可用主题，不能只留下默认一套。"""
    from nonebot_plugin_awmc_helper.constants import THEMES, PLATE_CHARS
    from nonebot_plugin_awmc_helper.core.render import table_template

    calls: list[tuple[str, str, str]] = []

    async def fake_generate(version, kind, song_service, **kwargs):
        calls.append((kwargs["theme"], version, kind))
        return 1

    monkeypatch.setattr(table_template, "generate_plate_template", fake_generate)
    total, failed = await table_template.refresh_all_plate_tables(None)

    assert total == len(calls) == len(PLATE_CHARS) * len(THEMES)
    assert failed == []
    assert {theme for theme, _, _ in calls} == set(THEMES)
    for theme in THEMES:
        assert {version for t, version, _ in calls if t == theme} == set(PLATE_CHARS)


@requires_assets
@pytest.mark.asyncio
async def test_plate_sidecar_written_and_heals(songs, tmp_path, monkeypatch):
    """封面缺口留档与查询期愈合（2026-10-05）：生成时缺失写 sidecar；
    缺口封面本地可得即重渲清档；无进展限频重试、仅推进时间戳。"""
    import json
    import time

    from mocks import make_diff, make_song, sample_songs, seed_service

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import jp_cover, table_template

    real_get_all = song_service.get_all

    async def fake_jp_all():
        return await real_get_all()

    monkeypatch.setattr(song_service, "jp_all", fake_jp_all)
    out = tmp_path / "plate_table"
    monkeypatch.setattr(table_template, "plate_table_dir", lambda: out)
    cache = tmp_path / "jp_covers"
    monkeypatch.setattr(jp_cover, "jp_cache_dir", lambda: cache)

    song = make_song(8013, "（构造）待补封面曲", diffs=[make_diff(version=20600)])
    await seed_service(song_service, [*sample_songs(), song])

    responses = [[8013]]  # 首轮报缺失，之后补齐

    async def fake_ensure_many(ids, **kw):
        return responses.pop(0) if responses else []

    monkeypatch.setattr(jp_cover, "ensure_many", fake_ensure_many)

    await table_template.generate_plate_template("华", "将", song_service)
    sidecar = table_template.plate_sidecar_file("华", "将", 1)
    assert sidecar.exists()
    assert json.loads(sidecar.read_text())["missing"] == [8013]

    # 缺口未补 & 时间戳新鲜：直接用旧底图，不触发网络重试
    png = await table_template.draw_plate_table_with_fallback(
        "华", "将", [], [], page=1, song_service=song_service
    )
    assert png is not None
    assert sidecar.exists()

    # 缺口封面被他路补齐（本地可得）：重渲并清档
    cache.mkdir(parents=True, exist_ok=True)
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGBA", (4, 4), (12, 34, 56, 255)).save(buffer, format="PNG")
    (cache / "8013.png").write_bytes(buffer.getvalue())
    png = await table_template.draw_plate_table_with_fallback(
        "华", "将", [], [], page=1, song_service=song_service
    )
    assert png is not None
    assert not sidecar.exists()

    # 时间戳过期 + 无进展（仍缺失）：限频重试一轮，仅推进时间戳不重渲
    stale_ts = time.time() - 7200
    sidecar.write_text(json.dumps({"missing": [8014], "ts": stale_ts}))
    responses.append([8014])  # 重试仍失败
    png = await table_template.draw_plate_table_with_fallback(
        "华", "将", [], [], page=1, song_service=song_service
    )
    assert png is not None
    assert sidecar.exists()
    assert json.loads(sidecar.read_text())["ts"] > stale_ts

    # 时间戳过期 + 重试补齐：重渲清档
    sidecar.write_text(json.dumps({"missing": [8014], "ts": stale_ts}))
    responses.append([])  # 重试成功
    png = await table_template.draw_plate_table_with_fallback(
        "华", "将", [], [], page=1, song_service=song_service
    )
    assert png is not None
    assert not sidecar.exists()


@requires_assets
@pytest.mark.asyncio
async def test_plate_template_filtered_by_yuzu_list(songs, tmp_path, monkeypatch):
    """柚子牌单过筛（Q60）：白名单滤曲 + 舞/霸 ReM 槽名单收口 + 指纹失效重渲。

    构造曲（牌单成员身份取自真实快照）：
    - 8（True Love Song）：真单计入 → 真/舞都出（柚子尚未跟进其日服删除）；
    - 44（ハッピーシンセサイザ）：真/舞单均排除 → 全部不出；
    - 70（ジングルベル）：真单排除、舞单计入且在舞ReMASTER 名单 → 真不出、
      舞出主+ReM 两张（逐牌策展粒度锚点）；
    - 17（Future）：真/舞单计入且在名单 → 真/舞各出主+ReM 两张；
    - 131（Link，v14000 橙代区间）：舞单计入但不在 ReM 名单（模拟 DX 时代
      追加的旧曲 ReM）→ ReM 谱面被收口剔除、舞只出主谱。
    """
    from mocks import (
        make_diff,
        make_song,
        seed_service,
        load_yuzu_plate,
        seed_plate_cache,
    )
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.constants import THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template

    out = tmp_path / "plate_table"
    monkeypatch.setattr(table_template, "plate_table_dir", lambda: out)

    def sd(level_index, version=11000):
        return make_diff(
            type=SongType.STANDARD,
            level_index=level_index,
            version=version,
        )

    await seed_service(
        song_service,
        [
            make_song(8, "（构造）真代曲-柚子计入", diffs=[sd(LevelIndex.MASTER)]),
            make_song(44, "（构造）真代曲-柚子排除", diffs=[sd(LevelIndex.MASTER)]),
            make_song(
                70,
                "（构造）真代曲-仅舞计入",
                diffs=[sd(LevelIndex.MASTER), sd(LevelIndex.ReMASTER)],
            ),
            make_song(
                17,
                "（构造）真代曲-ReM名单内",
                diffs=[sd(LevelIndex.MASTER), sd(LevelIndex.ReMASTER)],
            ),
            make_song(
                131,
                "（构造）橙代曲-ReM名单外",
                diffs=[sd(LevelIndex.MASTER, 14000), sd(LevelIndex.ReMASTER, 14000)],
            ),
        ],
    )
    seed_plate_cache(load_yuzu_plate())

    # 真（区间 10000-11999，非舞 4 槽口径）：8 一张、17 主+ReM 两张；
    # 44/70 真单排除、131 版本出区间 → 3
    assert (
        await table_template.generate_plate_template(
            "真", "极", song_service, theme=THEME_PRISM_PLUS
        )
        == 3
    )
    # 舞：8 一张、70 主+ReM 两张（名单内）、17 两张、131 仅主谱一张
    # （ReM 名单外收口；无收口时会多算一张）→ 6
    assert (
        await table_template.generate_plate_template(
            "舞", "者", song_service, theme=THEME_PRISM_PLUS
        )
        == 6
    )
    assert (out / "真极.png").exists()
    assert (out / "舞-1.png").exists()

    # 指纹落库且与当前牌单一致 → 查询不触发重渲
    from nonebot_plugin_awmc_helper.core.plate_source import (
        cn_plate_ids,
        admission_fingerprint,
    )

    fp = admission_fingerprint(await cn_plate_ids("真"), bypass=())
    assert await store.kv_get("plate_fp:真极") == fp
    stale_fp = await store.kv_get("plate_fp:真极")

    # 牌单变化（真单剔除 8）→ 指纹失效 → 查询侧重渲并刷新指纹
    snapshot = load_yuzu_plate()
    seed_plate_cache({**snapshot, "真": [x for x in snapshot["真"] if x != 8]})
    png = await table_template.draw_plate_table_with_fallback(
        "真",
        "极",
        [],
        [],
        page=1,
        song_service=song_service,
        theme=THEME_PRISM_PLUS,
    )
    assert png is not None
    assert await store.kv_get("plate_fp:真极") != stale_fp


@requires_assets
@pytest.mark.asyncio
async def test_plate_template_legacy_no_fp_rerenders(songs, tmp_path, monkeypatch):
    """无指纹记录（升级前旧底图）判失效：首查重渲并补写指纹（一次性自愈）。"""
    from mocks import load_yuzu_plate, seed_plate_cache

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.constants import THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template

    out = tmp_path / "plate_table"
    monkeypatch.setattr(table_template, "plate_table_dir", lambda: out)
    seed_plate_cache(load_yuzu_plate())

    # 先正常生成（底图 + 指纹），再删指纹 kv 模拟存量部署（底图在、无指纹）
    assert (
        await table_template.generate_plate_template(
            "真", "极", song_service, theme=THEME_PRISM_PLUS
        )
        > 0
    )
    from sqlmodel import delete

    async with store.session() as session:
        await session.exec(
            delete(store.KvCache).where(store.KvCache.key == "plate_fp:真极")
        )
        await session.commit()
    assert await store.kv_get("plate_fp:真极") is None

    # 首查判失效 → 重渲并补写指纹（一次性惰性自愈）
    png = await table_template.draw_plate_table_with_fallback(
        "真",
        "极",
        [],
        [],
        page=1,
        song_service=song_service,
        theme=THEME_PRISM_PLUS,
    )
    assert png is not None
    assert await store.kv_get("plate_fp:真极") is not None


@requires_assets
@pytest.mark.asyncio
async def test_plate_cross_type_charts(songs, tmp_path, monkeypatch):
    """跨类型追加谱面（2026-10-11 类型门槛移除）：同曲 DX 条目归熊&华、
    SD 条目归宙&星；盖章只认曲内条目类型，他牌条目成绩不串槽。"""
    from mocks import make_diff, make_song, make_score, seed_service
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.render.plate_table_draw import (
        draw_plate_table,
    )

    out = tmp_path / "plate_table"
    monkeypatch.setattr(table_template, "plate_table_dir", lambda: out)

    song = make_song(
        8031,
        "（构造）DX曲追加SD谱",
        diffs=[
            make_diff(type=SongType.DX, level_index=LevelIndex.MASTER, version=20003),
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                version=22005,
            ),
        ],
    )
    await seed_service(song_service, [song])

    # DX 条目（20003）→ 熊&华 1 格；SD 条目（22005）→ 宙&星 1 格（门槛移除前为 0）
    assert await table_template.generate_plate_template("熊", "将", song_service) == 1
    assert await table_template.generate_plate_template("宙", "将", song_service) == 1

    # 盖章：SD 成绩清 Master 槽；混入 DX 成绩（他牌条目）不得改变成图
    entries = [(song, d) for d in song.difficulties.standard]
    base = draw_plate_table("宙", "将", [], entries, page=1)
    stamped = draw_plate_table(
        "宙", "将", [make_score(8031, song_type=SongType.STANDARD)], entries, page=1
    )
    polluted = draw_plate_table(
        "宙",
        "将",
        [
            make_score(8031, song_type=SongType.STANDARD),
            make_score(8031, song_type=SongType.DX),
        ],
        entries,
        page=1,
    )
    assert base is not None
    assert stamped is not None
    assert polluted is not None
    assert stamped != base  # SD 成绩产生盖章
    assert polluted == stamped  # DX 成绩（他牌条目）不串槽


@requires_assets
@pytest.mark.asyncio
async def test_plate_rem_score_outside_scope(songs, tmp_path, monkeypatch):
    """回归（舞将完成表 IndexError）：牌内无 ReM 谱的曲收到 SD ReM 成绩。

    旧曲的 Re:MASTER 谱多为 DX 时代追加（版本区间外；2026-10-11 类型门槛
    移除后以条目版本归属牌），牌子完成表该曲只有 4 槽；成绩对位仅按类型
    守卫时区间外 ReM 成绩过类型关 → slots[4] IndexError，舞/霸完成表全员
    崩。修后按（类型, 槽位）组合守卫：区间外 ReM 成绩跳过不盖章，区间内
    ReM（FiNALE 代追加）正常入第 5 槽。
    """
    from mocks import make_diff, make_song, make_score, seed_service
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.render.plate_table_draw import (
        draw_plate_table,
    )

    out = tmp_path / "plate_table"
    monkeypatch.setattr(table_template, "plate_table_dir", lambda: out)

    no_rem = make_song(
        8041,
        "（构造）旧曲DX追加ReM不在牌",
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                version=16000,
            ),
        ],
    )
    with_rem = make_song(
        8042,
        "（构造）旧曲FiNALE代ReM在牌",
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                version=16000,
            ),
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.ReMASTER,
                level="13+",
                level_value=13.8,
                version=19900,
            ),
        ],
    )
    await seed_service(song_service, [no_rem, with_rem])
    assert await table_template.generate_plate_template("舞", "将", song_service) == 3

    entries = [(s, d) for s in (no_rem, with_rem) for d in s.get_difficulties()]
    base = draw_plate_table("舞", "将", [], entries, page=1)
    out_rem = draw_plate_table(
        "舞",
        "将",
        [make_score(8041, li=LevelIndex.ReMASTER, song_type=SongType.STANDARD)],
        entries,
        page=1,
    )
    in_rem = draw_plate_table(
        "舞",
        "将",
        [make_score(8042, li=LevelIndex.ReMASTER, song_type=SongType.STANDARD)],
        entries,
        page=1,
    )
    assert base is not None
    assert out_rem == base  # 区间外 ReM 成绩被守卫跳过（旧代码在此 IndexError）
    assert in_rem is not None
    assert in_rem != base  # 区间内 ReM 正常入槽盖章
