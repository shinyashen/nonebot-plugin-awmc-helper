"""chuni-const 定数补充源解析（纯函数，无网络）。

上游：unknnownnn003/chuni-const（SDHD 客户端 HDD dump 观察值）——
``site/data/manifest.json`` 的 ``index`` 键给出当前 catalog 文件名（带
sha12，内容变化自动换名）；catalog gz 内含 ``versions``（22 代起止日期）、
``songs``（2,308 曲，id 形如 ``sdhd:A001:LUMINOUS:0:2490``，``num`` = 官方
id 与落雪/otoge 同空间）、``cells``（4,445 个定数状态点
``[state, const×100, None, 'hdd_observed', designer, display_level]``）。

价值（2026-12-03 实测交叉验证）：官方未公布定数的谱面（otoge 历史曲 EXP
段、历代未公布代）有 **HDD 机台内部真值**——ALIVE(2490) EXP = 9.00
（恰合 gamerch「<10 级定数=标级」社区规则），且已公布谱面与落雪逐曲一致
（RE Aoharu/B.B.K.K.B.K.K./タイガーランペイージ 三曲五难度全对）。

边界（D12）：日服 HDD dump、无 CN 区服——只回填 **JP 侧** 无定数谱面
（``chart.version_cn is None``），CN 谱面恒以落雪为准不覆盖。
"""

import gzip
import json

# chuni-const 难度键 → 融合层 ChuDifficulty.value（0–4；WE 无定数不入）
DIFF_MAP = {"BAS": 0, "ADV": 1, "EXP": 2, "MAS": 3, "ULT": 4}


def parse_catalog(payload: "bytes | str") -> "dict[int, dict[int, float]]":
    """catalog gz → ``{官方 id: {difficulty.value: 定数}}``（当前态）。

    每谱面每难度取**最新版本键**的状态点（marks 键 = 版本序号升序追加，
    cells 数组与之逐位对齐）；``const×100`` 还原为一位小数定数。无 marks /
    cell 缺值（下架等）的谱面不出表。
    """
    if isinstance(payload, bytes):
        payload = gzip.decompress(payload).decode("utf-8")
    data = json.loads(payload) if isinstance(payload, str) else payload
    cells = data.get("cells") or []
    out: "dict[int, dict[int, float]]" = {}
    for song in data.get("songs") or []:
        num = song.get("num")
        if not isinstance(num, int):
            continue
        consts = out.setdefault(num, {})
        for chart in song.get("charts") or []:
            diff = DIFF_MAP.get(chart.get("d") or "")
            marks = chart.get("marks") or {}
            cell_refs = chart.get("cells") or []
            if diff is None or not marks or not cell_refs:
                continue
            try:
                # cells 为交错数组（版本键, cell 索引）成对追加；marks 键 =
                # versions 0-based 下标——取最新版本键对上的 cell 索引
                pairs = list(zip(cell_refs[0::2], cell_refs[1::2]))
                latest_key = max(int(k) for k in marks)
                cell_idx = next(ci for vk, ci in pairs if vk == latest_key)
            except (ValueError, StopIteration, IndexError):
                continue
            if not isinstance(cell_idx, int) or not 0 <= cell_idx < len(cells):
                continue
            cell = cells[cell_idx]
            if not cell or not cell[1]:
                continue
            consts[diff] = round(cell[1] / 100.0, 2)
        if not consts:
            out.pop(num, None)
    return out


__all__ = ["DIFF_MAP", "parse_catalog"]
