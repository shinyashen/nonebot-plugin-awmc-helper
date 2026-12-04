"""中二查分族 core 侧胶水（C3）：条件组合查询的词表注入与曲库视图装配。

NoneBot 侧子插件（score_query / tables）共用的前置单源——纯 core 无
matcher；谱师词表与音击侧别集都是进程态注入（:mod:`core.games.chunithm.combo`
纯库不主动拉取，D1），由本模块在查询路径上幂等补齐。
"""

from .chunithm_songs import chu_song_service
from .games.chunithm import combo as chu_combo
from .games.chunithm.fusion import ChuSongData


async def prepare_chu_combo_env() -> None:
    """条件组合查询消费前置（幂等，查询路径调用）：

    - **谱师实名词表**：并集曲库全谱面 ``note_designer`` 动态注册为层 1
      规则（复用舞萌 designer 注册机制，§6.21）；曲库未就绪时跳过（非阻塞
      窥探——冷启动窗口谱师词暂不生效，任一查询加载曲库后下一条起生效，
      不在闲聊路径上触发加载，对齐舞萌 ``ensure_designer_rules``）；
    - **音击侧别集**：core.songdb 的 kv 集合惰性加载后注入 combo 纯库
      （§6.24 侧别谓词的跨模块单源）。
    """
    from .songdb import ongeki_titles, ensure_ongeki_titles

    await ensure_ongeki_titles()
    chu_combo.set_ongeki_titles(ongeki_titles())
    if not chu_song_service.is_loaded():
        return
    catalog = await chu_song_service.ensure_loaded()
    designers = {
        c.note_designer
        for row in catalog.values()
        for c in row.charts
        if c.note_designer
    }
    chu_combo.set_designer_rules(chu_combo.designer_rules_of(designers))


def cn_rows_of(catalog: "dict[int, ChuSongData]") -> "list[ChuSongData]":
    """CN 视图曲行（run_chu_combo / filter_chu_scores 消费口径：is_cn 行
    全量，含 WE 挂宿主行——WE 键在执行器内按 we_id/宿主双注册）。"""
    return [r for r in catalog.values() if r.is_cn]
