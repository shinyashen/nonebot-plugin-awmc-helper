"""人工审核的特殊标题检索读法。

这里只保存原字符无法按常规规则得到的标题读法。条目以精确原标题为键，
不是曲目别名：不参与别名展示、投票或增删，也不写数据库。上游改名后条目
自然失效，避免把旧标题的读法套到新标题上。

人工读法只用于数字/字母候选规则或通用转写不能表达的标题特定视觉用法；常见
leetspeak 单字符替换由共享匹配层统一处理，不在这里逐首登记。

当前依据：

- 现有远端别名中的 ``music prayer``、``flame frost``、``khymexa``、
  ``rex``；
- faux Cyrillic 社区的 ``Я → R`` 约定；
- 曲名本身可唯一确认的希腊字母视觉用法。
"""

from __future__ import annotations

# 读法保留便于审核的显示形式；匹配时仍经过完整归一、重音折叠和空白/标点
# 紧凑化，因此大小写及 ``heinous reaper`` / ``heinousreaper`` 都等价。
_TITLE_READINGS: dict[str, tuple[str, ...]] = {
    "MUSIC PЯAYER": ("music prayer",),
    "HeinousЯeaper": ("heinous reaper",),
    "FLΛME/FRΦST": ("flame/frost",),
    "KHYMΞXΛ": ("khymexa",),
    "ℝ∈Χ LUNATiCA": ("rex lunatica",),
    "Λzure Vixen": ("azure vixen",),
    "Λlteration": ("alteration",),
    "βlαnoir": ("blanoir",),
}


def title_readings(title: str) -> tuple[str, ...]:
    """返回精确原标题的人工检索读法；未收录时返回空元组。"""

    return _TITLE_READINGS.get(title, ())
