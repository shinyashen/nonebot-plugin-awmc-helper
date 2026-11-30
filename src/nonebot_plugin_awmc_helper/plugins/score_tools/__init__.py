"""awmc.score_tools：分数线 / linfo 定数历史 / 推分推荐 / 水鱼 RA 排名。

指令：
- `分数线 <难度色><id/别名/曲名> <线>` / `分数线 帮助`（图片出分数线计算卡，
  2026-10-10 升级：查歌解析链 + 等效 GREAT TAP 口径，原「难度色+id」连写
  形态兼容）
- `linfo <难度色><id/别名/曲名>` / `定数历史 …` / `linfo 帮助`（2026-10-16
  新增：单谱面定数变迁时间轴卡，解析链与分数线共用）
- `我要上N分` / `我要在<等级>上加N分` / `mai什么加分`（带推分后缀）
- `查看排名 [页|用户名]` / `我的排名`
"""

from nonebot.plugin import PluginMetadata

__plugin_meta__ = PluginMetadata(
    name="awmc.score_tools",
    description="舞萌DX 分数线/定数历史/推分/排名",
    usage=(
        "分数线 <难度色/宴><id/别名/曲名> <线>｜linfo <难度色><id/别名/曲名>｜"
        "我要上N分｜我要在<等级>上加N分｜查看排名 [页|用户名]｜我的排名"
    ),
    type="application",
    homepage="https://github.com/shinyashen/nonebot-plugin-awmc-helper",
)

# matcher 定义与 handler 在 matchers.py（import 即注册），此处装配式 re-export
# 保持既有调用路径不变（测试经包属性取 score_tools.score_line_cmd 等）
from .matchers import (  # noqa: F401
    RISE_SCORE_PATTERN,
    linfo_cmd,
    rise_score,
    _linfo_spec,
    rating_ranking,
    score_line_cmd,
    _score_line_spec,
    my_rating_ranking,
)
