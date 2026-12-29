# 核心层 API 参考（core）

子插件只允许通过 `nonebot_plugin_awmc_helper.core` 公开接口访问数据；
maimai_py 仅可在 core 内 import。本文是**精选清单**（第三方扩展最常用的面），
以源码为准；曲库规范表构建（`core/songdb.py`）与每日/轮询管线属内部实现，
不承诺对外稳定。

## client

```python
client: MaimaiClient                      # 唯一进程单例（不得再实例化）
divingfish_provider: DivingFishProvider   # 水鱼 provider（OAuth 凭据启用 Bearer 路径）
divingfish_public_provider: DivingFishProvider  # 水鱼无凭据 provider（公开查询专用）
lxns_provider: LXNSProvider               # 落雪 provider（含开发者 Token）
yuzu_provider: YuzuProvider               # 柚子别名 provider
```

曲库刷新不走删缓存键：日常重建经 `song_service.refresh()`，全量管线经
`core.songdb.full_refresh()`（规范表重建后 provider 指纹变化，缓存自动失效）。

## songs

```python
song_service: SongService   # CN 视图为默认查询面；jp_* 方法走日服视图

await song_service.ensure_loaded() -> MaimaiSongs   # 等待就绪（幂等）
await song_service.load() -> bool                   # 曲库就绪（冷启动重建/快照降级）
await song_service.refresh() -> bool                # 重建规范表并刷新运行时
await song_service.get_all(include_disabled=False) -> list[Song]
await song_service.by_id(id) -> Song | None
await song_service.by_title_fuzzy(title) -> list[Song]       # 子串、忽略大小写
await song_service.by_alias(alias) -> list[Song]             # 柚子+落雪+本地，可多条
await song_service.by_alias_detail(alias)
#   -> (list[Song], 前后缀剥离信息 | None)，带谱面类型前缀剥离重查
await song_service.entries_for_name(name) -> list[...]       # 别名→ID→标题 统一入口
await song_service.by_artist(artist) -> list[Song]
await song_service.by_bpm(min, max) -> list[Song]
await song_service.by_level_value(min_ds, max_ds) -> list[Song]
await song_service.by_note_designer(name) -> list[Song]      # 谱师等价类包含式
await song_service.random(*, song_type, genre, level, level_index, exclude_utage)
await song_service.by_utage_id(diff_id) -> Song | None       # 宴谱 6 位 id
await song_service.aliases_of(song_id) -> list[str] | None   # 反向查别名
await song_service.reload_alias_index() -> None              # 本地别名变更后调用
await song_service.inject(songs) -> None                     # 测试注入（不联网）

# 模块级函数
chart_entries(song) -> list[...]   # 曲谱条目展开（查歌/列表单源）
song_to_dict(song) / song_from_dict(dict)   # Song ↔ 标准字典（快照/注入）
```

## store

```python
await init_db() -> None
# 绑定
await get_binding(platform, user_id) -> UserBinding | None
await save_binding(binding) -> None
await delete_binding(platform, user_id) -> bool
await get_lxns_refreshable_bindings() -> list[UserBinding]   # 落雪保活用
# 群开关（覆盖 / 生效值）
await get_group_switch(group_id, feature) -> bool | None
await get_switch(group_id, feature, default) -> bool
await set_group_switch(group_id, feature, enabled) -> None
# 本地别名
await add_local_alias(song_id, alias, created_by) -> bool
await get_local_aliases() -> list[LocalAlias]
# 曲库规范表（song/song_sheet_group/song_chart/song_chart_level/song_alias/
# song_source_raw/song_pending 表族的读写，经 core.songdb 使用）
await save_song_aliases(...) / load_song_aliases() / upsert_song_aliases(...)
await song_image_url(song_id) -> str | None
# KV 快照
await kv_get(key) -> Any | None
await kv_set(key, payload) -> None
# 机厅
await get_arcade / get_arcade_by_ids / get_all_arcades / get_arcades_by_name
await save_arcade / update_arcade_count / upsert_arcades / delete_arcade
await add_arcade_alias / remove_arcade_alias_by_name
await get_arcade_aliases / get_arcade_aliases_by_ids
await subscribe / unsubscribe / get_subscriptions
await add_count_log / reset_all_persons
```

## binding

```python
binding_service: BindingService
pending_bindings: PendingBindingStore      # 授权码回填会话（内存 TTL）

SERVICE_DIVINGFISH / SERVICE_LXNS          # 服务标识常量（"divingfish"/"lxns"）

await binding_service.ensure(platform, user_id) -> UserBinding   # 自动创建默认源
await binding_service.get(platform, user_id) -> UserBinding | None
await binding_service.unbind(platform, user_id) -> bool
await binding_service.set_service(binding, service) -> None      # 校验落雪凭据
await binding_service.set_theme(binding, theme) -> None
await binding_service.resolve_query(platform, sender_id, at_target)
#   代查目标绑定解析：无 at 自动建行；有 at 只读，QQ 平台未绑定回退水鱼公开查询
await binding_service.refresh_lxns(binding) -> str   # "refreshed"/"dead"/"skip"
await binding_service.bind_divingfish_oauth(...)     # 水鱼 OAuth 凭据落库
await binding_service.bind_lxns(...)                 # 落雪 OAuth token 链落库
await binding_service.bind_net(platform, user_id, sega_id, password)  # 日服 NET

pending_bindings.start(platform, user_id, kind, ttl=1200)
pending_bindings.is_active(platform, user_id, kind=None) -> bool
pending_bindings.consume(platform, user_id) -> str | None
pending_bindings.discard(platform, user_id)
```

## score / sources

```python
score_service: ScoreService

await score_service.get_player(binding) -> Player
await score_service.get_b50(binding) -> MaimaiScores          # b35/b15 + rating
await score_service.get_scores_all(binding) -> MaimaiScores   # 全量成绩
await score_service.get_b50_by_username(username) -> tuple[DivingFishPlayer, MaimaiScores]
await score_service.get_minfo(song, binding|None) -> PlayerSong | None
await score_service.get_plates(binding, plate) -> MaimaiPlates
await score_service.get_my_ranking(binding) -> tuple[RankUser, int] | None
await score_service.notify_fetch_if_needed(binding)           # NET 慢查询前置提示

# 数据源注册表（能力域由各 Source 声明，适用性标注自动派生）
class Capability(str, Enum)   # B50/MINFO/SCORES_ALL/PLATES/PLAYER/MY_RANKING
SOURCES: dict[str, SourceBase]
source_of(service) -> SourceBase      # 未知键抛 UserScoreError，不回落水鱼
command_hints(service) -> str     # 指令支持清单（帮助「数据源」详情用）
support_note(cap) -> str | None   # 能力不支持时的用户提示（无则 None）
UserScoreError                    # message 为用户可读文案（sources 定义）

# 数据站拒绝访问文案（core.score 转导出；自行捕获 maimai-py 异常的第三方用它，勿复刻）
access_denied_hint(exc, service=None) -> str | None
#   「未同意用户协议」与「隐私限制」分开给（maimai-py 两者都抛 PrivacyLimitationError，
#   按服务端原话分类）；service 为 SERVICE_DIVINGFISH / SERVICE_LXNS 时文案指向该站，
#   None 时协议类按水鱼、隐私类给两站合并指引；非此类异常返回 None
DF_AGREEMENT_HINT                 # 水鱼账号未同意用户协议的处置文案（读写通用）
```

## calc

```python
compute_rating(ds, achievement) -> int          # RA（maimai-py ScoreCoefficient）
min_ds_of_ra(ra) -> float                       # 由 RA 反推定数下界
rate_of(achievement) -> str                     # SSS+ 等评级名
score_line(diff, line) -> dict | None           # 分数线容错
rise_recommend(scores, songs, *, level, target, ...) -> list[dict]  # 推分推荐
build_bests(scores) / build_flat_bests(scores)  # B50/B35/B15 组装
```

## chart_card

```python
resolve_card_view(song, binding=None)           # 出卡路由（CN/日服视图、NET 嵌 B50）
await chart_card_bytes(song, ...) -> bytes      # 查歌富卡（多子插件共用单源）
```

## ext（maimai-py 未覆盖的外部 API 直连层）

```python
# yuzu（柚子别名；插件侧惯用 `from ...core.ext import yuzu as yuzu_ext`）
yuzu_client.get_status() -> list[AliasVote]
yuzu_client.get_alias(song_id) -> ServerAlias | None
yuzu_client.get_apply_songs(name) -> ApplySongs | None
yuzu_client.apply_alias(song_id, alias, user_id, group_id) -> str
yuzu_client.agree_alias(tag, user_id) -> str
yuzu_ext.start_alias_push(on_apply) / await yuzu_ext.stop_alias_push()
yuzu_ext.iter_sse(lines) -> AsyncIterator[SSEMessage]   # 断线退避 + Last-Event-ID 续传

# divingfish（水鱼；惯用别名 df_ext）
await df_ext.rating_ranking() -> list[RankUser]     # RA 降序全量
await df_ext.device_authorize(...) / await df_ext.redeem(...)  # OAuth 设备码授权
df_ext.oauth_ready() -> bool
await df_ext.fetch_music_data(...)                  # 曲库数据源（规范表管线用）

# lxns（落雪；惯用别名 lxns_ext）
lxns_ext.oauth_configured() -> bool
lxns_ext.build_authorize_url() -> str
await lxns_ext.fetch_token(code) -> LxnsToken
await lxns_ext.refresh_token(refresh_token) -> LxnsToken  # 每日保活/按需续期共用
lxns_ext.extract_authorization_code(text) -> str | None

# wahlap（华立；惯用别名 wahlap_ext）
await wahlap_ext.fetch_locations() -> list[WahlapArcade]

# net（日服 maimai NET；登录抓取 + 记录页解析）
MaimaiNetClient   # 登录流/玩家页/收藏品装备解析/记录页抓取，错误分类 NetError
```

## utils / forward / http

```python
paginate(data, page, per_page) -> tuple[list, int]
parse_page(args, default=1) -> int                # 指令参数 → 页码（非数字回默认）
group_id_of(session) / is_private_session(session) / user_id_of(session)
handle_errors(fallback, except_with_message=())   # handler 异常兜底装饰器
                                                  # （透传 MatcherException）
slow_notice(text=...)                             # 慢查询中途一次性提示
group_admin(...)                                  # 群管权限（uninfo，多适配器通用）
await notify_superusers(bot, text)                # SUPERUSER 私聊通知
await ensure_group_admin(session)                 # 群管校验（不满足抛权限异常）

await try_send_forward(bot, entries, *, group_id=None, user_id=None) -> bool
#   OB11 合并转发（节点可为文本或 UniMessage；失败/超时返回 False 由调用方降级）

build_smart_transport() -> httpx transport | None # HTTP 智能代理层（未配代理返回 None）
create_smart_client(**kwargs) -> httpx.AsyncClient
maimaidx_ssl_context() -> ssl.SSLContext          # maimaidx.jp 中间证书
```

## render

消费方按子模块导入（`from ...core.render.tools import ...`）；素材访问统一走
`assets` 单例。公开入口精选：

```python
assets.cover(song_id) / assets.pic(name, theme) / assets.canvas(name, theme)
#   pic/canvas 结果只读，canvas 返回副本供就地绘制；素材缺失走 0.png 兜底
font(size, name)                                  # 素材包字体
text_to_image(text, ...) / text_image_bytes(...)  # 长文本转图（发送出口）
image_to_bytes(img) -> bytes
crop_cover_randomly(cover) -> Image               # FFT 频域权重裁剪（猜歌/运势）
await jp_cover.asset_bytes(...)                   # 日服官方素材在线获取

song.song_card_bytes / song_list_bytes            # 查歌谱面卡 / 搜歌列表图
chart_card.chart_card_bytes                       # 查歌富卡（嵌 B50 成绩）
best50.best50_bytes / best50_flat_bytes           # B50 / 条件50 平铺卡
nb_chart.song_chart_info / song_chart_banquet_info  # 谱面详情卡 / 宴谱卡
info.song_play_data / stats.song_global_data      # ginfo 数据组装（曲线/评级分布）
score.DrawScore                                   # 行卡体系（推分/进度/分数列表）
rating_table.draw_rating_table / draw_rating_table_cond     # 定数表叠章
table_template.rating_table_text_bytes / rating_table_cond_text_bytes
plate_table_draw.draw_plate_table                 # 完成表叠章
plate_progress.plate_progress_bytes               # 牌子进度总览
```

渲染坐标与素材引用以 Hoshino 版 maimaiDX 为唯一权威（详见 architecture.md
「渲染坐标规范」）。

## help

```python
help_registry: HelpRegistry              # 帮助注册表进程单例（M10 帮助系统）

help_registry.declare(*, plugin, title, category, description="", commands)
#   子插件帮助块；同 (plugin, category) 整块替换，未知类别自动创建
help_registry.declare_guide(guide: Guide)  # 流程指南（intro/prerequisites 必填）
help_registry.resolve(query, *, include_hidden=False) -> Page
#   消歧顺序：指令 > 类别 > 指南；hidden 指令对普通用户按未命中处理
page_entries(help_registry, page) -> list[str | UniMessage]   # 页面 → 转发节点序列
page_text(help_registry, page) -> str                         # 页面 → 纯文本（降级素材）

@dataclass CommandSpec:   # matcher / name / aliases / brief / detail / example
                          # / scope / capability（core.sources.Capability 值，
                          # 适用性标注由数据源注册表派生）/ hidden
@dataclass Guide:         # key / title / aliases / intro / prerequisites / steps
@dataclass GuideStep:     # text / commands（按名引用）/ image（独立纯图节点）
```

内置类别表（`BUILTIN_CATEGORIES`）：基础 / 绑定 / 查歌 / 别名 / 查分 / 工具 /
表格 / 娱乐 / 排卡 / 管理；内建指南「查分上手」由 `core/help.py` 注册。
声明方式与守卫测试见 [子插件开发指南](subplugin-dev-guide.md)「帮助注册」。

## games（多游戏框架，C1）

```python
# core.games.protocol
GAME_MAIMAI = "maimai"; GAME_CHUNITHM = "chunithm"; GameId = Literal["maimai", "chunithm"]
GAME_DISPLAY: dict[str, str]                 # 注册键 → 显示名（文案单源）
SongBrief(game, song_id, title, artist, category, version, aliases, cover_key)
GameAdapter(Protocol)                        # brief_of / briefs_by_title / briefs_by_artist
                                             # / briefs_by_bpm / briefs_by_level_value
                                             # / briefs_for_name / aliases_of

# core.games.registry
register_adapter(adapter) / adapter_of(game)  # 适配器注册表（模块导入即注册两游戏）
session_game(session, *, explicit=None) -> GameId
#   会话生效游戏：显式前缀 > active_game > 舞萌；群级开关关闭中二自动降级舞萌
resolve_session_game(session, explicit) -> GameId   # ensure 建行形态（handler 用）
game_gate(*games) -> Rule                    # 单游戏专属指令门禁（rule 级静默）
MAI_GATE: Rule                               # 舞萌专属共享门禁单例
strip_game_prefix(text) -> tuple[GameId | None, str]  # 消息头前缀词剥离
GAME_PREFIX_HEADS: dict[str, GameId]         # 前缀词表（边界规则见 docstring）
MAI_GATE / CHU_GATE: Rule                    # 舞萌/中二专属共享门禁单例

# core.chunithm_songs（中二查歌族服务，C1）
chu_song_service: ChunithmSongService        # CN/JP 双视图 + 别名索引（指纹失效）
chu_song_service.ensure_loaded() -> dict[int, ChuSongData]
chu_song_service.search_title / search_artist / search_bpm
                            / search_level_value / search_designer
chu_song_service.resolve_id(song_id) -> tuple[ChuSongData, bool] | None
#   (行, 仅日服)：CN 优先、JP 打标（日服 fallback）
chu_song_service.aliases_of(song_id) -> tuple[native, inherited]
```

`user_binding.active_game` 列（默认 `maimai`）+「切换游戏」指令见
[子插件开发指南](subplugin-dev-guide.md)「多游戏接入」。

## games（中二查分源与每游戏档案，C2）

```python
# core.sources（数据源注册表，键 = (game, service) 二维）
SOURCES: dict[tuple[str, str], SourceBase]
source_of(service) -> SourceBase             # 舞萌面兼容层；未知键抛 UserScoreError（D13 签名不变）
source_for(game, service) -> SourceBase | None   # 二维查表；该游戏无此源返回 None
Capability(str, Enum)                        # B50/MINFO/SCORES_ALL/PLATES/PLAYER
                                             # /MY_RANKING/TREND（TREND 仅落雪中二）
support_note(cap, game=GAME_MAIMAI) -> str | None  # 帮助适用性标注（按游戏面过滤）
ChuSourceBase                                # 中二源基座（chu_b50/chu_player/chu_scores_all/chu_trend）
ChuB50Result(bests, rating, player, player_name, qqid)
#   落雪源 player=ChuPlayer（收藏品/好友码/OP）；水鱼源 player=None（身份走
#   名称 + QQ 头像回退链），rating 恒为官方合计值（含 S10）

# core.binding（每游戏档案与多游戏代查，D6/D11）
binding_service.get_profile(platform, user_id, game) -> UserGameProfile | None
binding_service.profile_of(binding, game) -> UserGameProfile       # 恒建档（发送者侧）
binding_service.resolve_profile(binding, game, *, ensure=False)    # @ 目标只读；
#   无档案且 QQ 平台回落临时水鱼档案（凭 QQ 公开查，查询即弃不落库）
binding_service.has_game_credentials(binding, profile, game) -> bool
resolve_session_query_game(session, event, game)
#   -> (binding | None, profile | None, at_target)   # 复用舞萌 resolve_query 链路
resolve_query_binding_game(session, event, game, *, unbound_hint=None)
#   -> (binding, profile)               # 上者 + 凭据门禁（不足给引导并终止）
SessionGameQueryBinding(game, unbound_hint=None)   # handler DI 依赖工厂形态
```

站点级凭据（落雪 OAuth token 链、水鱼 OAuth）一次授权
舞萌/中二通用，存 `user_binding`；每游戏独立的 `service`/`theme`/落雪好友码/
NET 凭据存 `user_game_profile`，舞萌侧读路径镜像到 `UserBinding` 内存字段
（存量消费面零变化）。「绑定落雪」完成后自动同步中二侧好友码与数据源。
两个国服源的用户凭据均只接受 OAuth；用户名与好友码只作为授权后学到的
公开查询/展示标识，不再单独构成查询凭据。


## games（中二条件组合查询与查分族扩展，C3）

```python
# core.games.chunithm.combo（条件组合查询纯库，禁 nonebot/sqlmodel/maimai_py）
parse_chu_combo(text, *, numeric_level=False)
#   -> list[ChuCond] | None   # None = 零条件/纯数字串/含未识别汉字（静默不回话）
run_chu_combo(conds, rows, scores) -> ChuComboResult | ChuComboEmpty
#   形态二分：含谱面类条件 → flat top50（old_scores 全量）/纯成绩类 → 旧30+新20
filter_chu_scores(conds, rows, scores) -> list[ChuScore] | ChuComboEmpty
#   条件 → 成绩集（不排序不截断；成绩列表消费）
chart_chu_entries(conds, rows)
#   -> list[tuple[ChuSongData, ChuChartData]] | ChuComboEmpty  # 完成表/进度谱面集
conds_title(conds) -> str                    # 条件规范化显示串（称号条/表头单源）
designer_rules_of(designers) -> tuple[_Rule, ...]
set_designer_rules(rules) / set_ongeki_titles(titles)   # 进程态注入（core.chunithm_score 装配）
ChuComboResult(title, flat, old_scores, new_scores, total_rating)
ChuCondType                                  # VERSION/GENERATION/NEWNESS/GENRE/SIDE/
                                             # DIFF/LEVEL/DS/DESIGNER/WE（谱面类，平铺）
                                             # /COMBO/CLEAR/RATE/CUN/KILL（成绩类，拆分）

# core.chunithm_score（查分族 core 侧胶水，子插件共享单源）
await prepare_chu_combo_env()                # 谱师词表 + 音击侧别集注入（幂等）
cn_rows_of(catalog) -> list[ChuSongData]     # CN 视图曲行（执行器消费口径）

# core.games.chunithm.recommend（推分推荐纯库）
recommend_score_up(scores, rows, *, top=10) -> list[RecommendItem]
#   边际 = 推到 SSS+（1,009,000）的 rating 增益（官方档加成 ds+2.15 封顶）；
#   SSS+ 及以上/WE/BAS-ADV 无定数不入候选
bonus_of(score) / chart_rating_of(ds, score)  # 分数档加成与单曲 rating（公式单源）

# core.games.chunithm.conquest（版本制霸完成表纯库）
parse_conquest_query(text) -> ConquestQuery | None
#   「<版本词><银|将|神|金|彩|S|SSS|AJ>」形状解析（版本字必带；
#   未命中 None = 落回条件链）；ConquestQuery.plate_rel/cond_text/trophy_id
conquest_entries(rows, code) / conquest_song_entries(rows, code)
#   逐谱面视图（页头四难度格）/ 每曲一槽视图（排列取 MASTER，
#   舞萌牌单完成表同构）；均限定官方口径 MASTER 及以下（ULTIMA/WE 不参与）
conquest_achieved(score, tier_key) -> bool    # 银≥975,000 / 将≥1,007,500 /
#   神=AJ/AJC（缺字段 ≥1,010,000 兜底）；FAILED 一票否决
song_conquest_dots(charts, score_of, tier_key) -> list[int]  # 四难度达成点槽位
CONQUEST_VERSIONS                             # 20 代冻结表（码/代序/官方 trophy id）

# core.render.chu（C3 渲染出口）
chu_b50_render.chu_combo_bytes(result, *, player=None, player_name, qqid=None,
                               catalog=None, service, theme) -> bytes
#   条件50卡：flat=平铺 50 槽连续排行版式 / 拆分=30+20 标准卡；称号条恒为
#   「条件 · 条数 · 合计 Rating」口径
chu_score_info.match_song_scores(row, scores)
#   -> list[tuple[ChuChartData, ChuScore | None]]  # 普通谱 id+难度、WE we_id/宿主双键
chu_score_info.song_scores_bytes(row, pairs, *, theme) -> bytes  # minfo 中二成绩卡
chu_tables.render_cover_grid(page, *, title, footer, stats=None, show_ds=False,
                             header=None, service, theme) -> Image
#   封面网格；header（定稿场景②制霸页头：Logo ≤156×98 + 官方牌 608×72→490×58
#   + 条件行 + 四难度格）替代标题/统计栏；cell 支持 base_frame（border_table_base
#   中性框）与 dots（四难度达成点 ⌀17 缝 2，舞萌牌单同构）
```

裸数字静默边界与邻接纪律、无印单版本条件、WE 键双注册等实施口径见
`local/reference/multigame-architecture.md` §6.1（内部文档）。

## 谱面与媒体公共接口

第三方扩展须先调用 `require("nonebot_plugin_awmc_helper")`，再从下列模块导入。
扩展自行管理自己的配置和渲染生命周期。

| 模块 | 职责与入口 |
|---|---|
| `core.chart_query`、`core.songs` | 用 `split_color_query` 解析难度，用 `song_service.resolve_raw_chart` 和 `entries_for_name` 定位曲目 |
| `core.simai`、`core.utage` | `parse_simai` 用于物量核对，`pick_utage_suffixes` 返回普通宴谱或双人宴谱左右轨的文件后缀 |
| `core.render.chart_notes` | `parse_site_chart` 返回按 Simai 后缀索引的谱面和时间轴。`select_preview_difficulty` 选择链接对应的分轨，`preview_difficulty_index` 做逆转换 |
| `core.ma2` | `parse_ma2_records` 提供原始记录编号及基本位置，适合核对 TOUCH 顺序，不提供完整 MA2 播放器 |
| `core.render.chart_range`、`core.render.chart_stats` | 时间片段、小节、统计和物量分布 |
| `core.ext.lxns_assets`、`core.ext.moant`、`core.ext.simaihub` | 复用公共网络策略，按资源来源独立调用，扩展决定回退条件 |
| `core.chunithm_songs`、`core.games.chunithm.chart_preview` | 中二曲库、难度、静态谱面定位、C2S 和 lxchu 解析、判定及时间轴。绑定模块的 `scaled_gap` 与 `note_position` 可供播放层复用 |
| `core.ext.sdvx`、`core.render.chu.sdvx_chart` | 按 chart link 获取图层，用 `compose_sdvx_layers` 校验尺寸并合成自然分辨率图片 |
| `core.media` | 使用前在插件初始化阶段 `require("nonebot_plugin_filehost")`。异步调用 `temporary_media_url(path)`，失败返回 None，由调用方限制内联大小 |

主插件没有预览渲染器依赖。帮助通过 `help_registry.declare` 注册，消息转发复用
`core.forward`。请勿从谱面预览扩展反向导入上述能力。
