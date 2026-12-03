"""中二节奏渲染（mint 主题，C1 查歌族出图）。

模块导览：

- :mod:`.kit`：色板/字体/面板与文字原语/薄荷动态底图（mint 定稿像素级
  移植，勿改槽位坐标与字号）；
- :mod:`.chart_info`：谱面详情卡（C4 定稿 1200×1300，查歌单曲命中出口）；
- :mod:`.song_list`：搜歌列表（C7 曲卡 408×128 双列网格，多结果出口）；
- :mod:`.adapt`：ChuSongData 表行 → 版式 dict 的唯一适配口径；
- :mod:`.assets`：曲绘在线缓存（落雪 CDN → localstore）与版本 Logo 映射。

主题结构（D17）：素材 ``static/chu/<theme>/``（mint 首个）+ 主题间共用
``static/chu/version/``（22 代 Logo）与 ``static/chu/font/``；追加新主题
仅新增目录与 :data:`.kit.DEFAULT_CHU_THEME` 注册，零结构改动。
"""
