"""按游戏划分的数据层子包：每游戏一个独立包（架构定案 D1/D2）。

- :mod:`.chunithm`：中二节奏数据层（枚举/模型/落雪直连/otoge-db 解析/融合管线/
  同曲匹配），**禁 import nonebot / sqlmodel**（只依赖 httpx/pydantic/标准库），
  成熟后整体平移拆独立 PyPI 包；NoneBot 侧胶水（写库/调度/枢纽重算）在 core
  侧模块（``core.chunithm_db`` / ``core.work``）。
"""
