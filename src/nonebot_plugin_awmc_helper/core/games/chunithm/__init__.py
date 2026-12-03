"""中二节奏（CHUNITHM）数据层（架构定案 D1：仓内独立子包孵化）。

模块导览：

- :mod:`.enums`：难度/clear/fc/fullchain/rank 枚举 + rating 色档阈值 + 版本表；
- :mod:`.models`：落雪 API 形态模型（ChuSong/ChuChart/ChuScore/ChuPlayer/
  ChuBests 等，对照 Rikka ``_schema.py`` 与落雪 payload，勿自造）；
- :mod:`.lxns`：落雪 CHUNITHM 直连客户端（曲库/别名/收藏品列表，公开免鉴权；
  玩家族端点随 C2 查分扩展）；
- :mod:`.otoge`：otoge-db ``music-ex`` 日服基线解析；
- :mod:`.fusion`：落雪 CN 主源 ∪ otoge-db JP 基线 → 规范表行中间结构（区服
  独立建模 D12，CN 数字码 / JP 代名双轨存）+ WE 归原曲；
- :mod:`.work`：跨游戏同曲匹配纯算法（norm_title + 曲师归一交集，宁可漏合
  绝不误合，D7）。

硬纪律（D1 可拆出边界）：本包**禁 import nonebot / sqlmodel / maimai_py**，
只依赖 httpx/pydantic/标准库；对 store 的读写封装与 NoneBot 调度在 core 侧
胶水模块完成。
"""
