"""awmc.score_query：查分子插件（b50 / ap50 / star50 / minfo / ginfo）。

- 支持 @某人 代查（b50/minfo/ginfo/star50 系）；
- 未绑定时按部署默认源以 QQ 公开查询（仅水鱼、QQ 平台）；
- ap50 为本地过滤实现（maimai-py 无 AP50 端点）：全量成绩中取 FC=AP/APP 的 RA 前 50；
- star50 系（5/6/7star50，``star50`` 为 5star50 别名）：DX 分数☆驱动的自制
  rating（core.star_rate，2fRATE v3 口径），全量成绩三档同算出 flat 卡。

内部结构：``matchers`` 定义指令入口；``render`` 为结果增强渲染（ginfo 统计卡拼接）。
"""

from nonebot.plugin import PluginMetadata

__plugin_meta__ = PluginMetadata(
    name="awmc.score_query",
    description="舞萌DX 查分：b50/ap50/star50/minfo/ginfo",
    usage="b50 [水鱼用户名]｜ap50｜star50（=5star50）｜6star50｜7star50｜"
    "minfo <曲目ID|曲名|别名>｜ginfo <[难度色]曲目>",
    type="application",
    homepage="https://github.com/shinyashen/nonebot-plugin-awmc-helper",
)

from .matchers import (  # noqa: F401
    b40,
    b50,
    ap50,
    ginfo,
    minfo,
    b40max,
    b50max,
    combo50,
    star5_cmd,
    star6_cmd,
    star7_cmd,
    chu_50_cmd,
    chu_combo50,
    chu_b50_prefix,
    mai_b50_prefix,
    chu_minfo_prefix,
    mai_minfo_prefix,
    chu_recommend_cmd,
    mai_star50_prefix,
)
