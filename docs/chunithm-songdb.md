# 中二节奏数据层设计（CHUNITHM · C 系列）

> 状态：C0（数据层底座）与 C1（查歌族接入）已实现，本文随里程碑滚动更新。
> 定位：中二节奏（CHUNITHM）数据层的设计事实源——包形态、数据源、表结构、
> 融合规则、跨游戏枢纽、运行时视图与查歌族、测试纪律。多游戏总体架构
> （D1–D17 定案）与实现期决策过程见项目内部文档（不入库）；本文只写
> 已定案的设计事实。
> 舞萌侧对标的规范表设计（多源融合思路）同样见内部文档，本文不重复。

## 1. 包形态与依赖边界（C0）

中二数据层建仓内子包 `core/games/chunithm/`，**禁 import nonebot / sqlmodel /
maimai_py**（只依赖 httpx/pydantic/标准库），成熟后零成本平移拆独立 PyPI 包。
NoneBot 侧胶水（拉取调度、store 读写封装、枢纽重算编排）在 core 侧模块：

| 模块 | 层 | 职责 |
|---|---|---|
| `core/games/chunithm/enums.py` | 纯库 | 难度/clear/fc/fullchain/rank 枚举 + rating 10 色档阈值 + 版本表 |
| `core/games/chunithm/models.py` | 纯库 | 落雪 payload 1:1 模型（ChuSong/ChuChart/ChuScore/ChuPlayer/ChuBests/ChuTrophy 等，对照 Rikka `_schema.py`） |
| `core/games/chunithm/lxns.py` | 纯库 | 落雪 CHUNITHM 直连客户端（`song/list?notes=true`、`alias/list`、trophy/character/plate/icon list，公开端点免鉴权） |
| `core/games/chunithm/otoge.py` | 纯库 | otoge-db `music-ex` 三文件解析（JP 基线） |
| `core/games/chunithm/fusion.py` | 纯库 | 融合管线（落雪 CN ∪ otoge JP → 表行中间结构）+ WE 归原曲 + CN 视图物化 + 指纹 |
| `core/games/chunithm/work.py` | 纯库 | 跨游戏同曲匹配纯算法 |
| `core/chunithm_db.py` | 胶水 | 拉取 → 融合 → 写库 → 指纹；每日 4:35 独立任务；CN 运行时视图入口 |
| `core/work.py` | 胶水 | `music_work` 重算编排 + 别名读时继承 + 黑名单消费 |

客户端注入约定：包内客户端接受外部 `httpx.AsyncClient`（core 胶水注入智能
代理 client；`maimai.lxns.net` 属国内直连域，行为等价裸建），测试经 respx 拦截。

## 2. 数据源（C0 选型结论）

| 源 | 角色 | 说明 |
|---|---|---|
| 落雪 LXNS CHUNITHM API | **CN 主源**（规范表基线 + CN 运行时视图来源） | `song/list?notes=true`：曲库+定数+物量+谱师+WE 一站覆盖（免鉴权）；`alias/list` 别名 807 曲；地位对标舞萌侧「落雪 CN 视图」 |
| otoge-db `chunithm/data/` | **JP 基线**（JP/INTL/删除曲入库） | `music-ex.json` 现役 + `-intl.json` 国际服在位 + `-deleted.json` 删除记录；`version` = 曲初登场代名；地位对标舞萌侧 otoge-db 日服源 |
| 水鱼 chunithmprober | 不入曲库 | 结构脏（历史 WE 索引错位、ds=0 哨兵、版本口径混用）；仅 C2 起作查分备选源 |
| chuni-const（unknnownnn003） | **定数补充源**（C1 接入） | SDHD HDD dump 观察值（日服无 CN）：官方未公布谱面的机台内部定数真值（otoge 历史曲 EXP 段实测有解，已公布谱面与落雪逐曲交叉验证一致）；manifest.index 解析当前 catalog 文件名（sha12 随内容换名）。仅回填 JP 侧无定数谱面（D12），CN 恒落雪 |

- **落雪 CN 实测口径（2026-12-03）**：1,466 曲 / 5,790 谱面全物量零缺失；
  WE 谱 52 张全部为独立 8xxx 条目（恒单张谱、全带 `origin_id`）；锁曲 76；
  分类中文七类；BPM int。
- **otoge-db 实测口径**：现役 1,790 条目（含 WE 独立条目 79）、id 为字符串
  数字但与落雪**同官方 id 空间**（交集 1,458）；国际服在位 1,674；删除记录
  161（当前删除 = 记录 ∖ 现役）。

## 3. 区服双轨版本（D12 定案）

中二 CN/JP **区服独立建模，不做舞萌式 carry-forward 推导**：

- **CN 版本码**：落雪数字码，500 步进两段（旧框 10000–15500、新框 20000–24000），
  语义 = 国服批次码；
- **JP 版本代名**：otoge `version` 字符串 = 曲**初登场代**（22 代，2026-12
  时点止于 Mate；各代初收录日时间带严格单调，已全量验证）；
- 两轨独立推进，**映射表仅作显示用**（`CN_VERSION_NAMES` 按码取该批次主流
  日服代名）：逐曲对拍实测存在批次混入（每批 1–2 曲），不做数据换算；
  国服当前 X-VERSE（24000），落后日服约 2 代，日服 X-VERSE-X/Mate 尚未进国服。

定数无历史推导：中二历史定数源零散（chuni-const 22 代矩阵为 dump 观察值），
C0 只存当前态（落雪 `level_value` / otoge `lev_*_i`）；bas/adv 官方不公布
定数（恒 NULL）；WE 无定数（源值 0 语义 = 无）。

## 4. WE 谱（定位 = 中二的宴谱）

WE 的数据定位与舞萌宴谱一一对应，行为语义（C1+）按舞萌宴谱先例对齐：

| 舞萌宴谱 | 中二 WE 谱 |
|---|---|
| 独立 id 段（6 位 diff_id） | 独立条目 id 段（8xxx） |
| 归宿主展示（折基曲） | `origin_id` 直接指宿主（落雪）/ norm_title 宿主匹配（otoge） |
| kanji 标记 | kanji + star（星级） |
| 不计 B50 | 不计 rating |
| 查歌搜索域不含宴谱 | 搜索域不含 WE（C1 查歌族落地时对齐） |
| 别名挂宿主（根 id 折叠） | 别名挂宿主（chu_alias song_id 即宿主 id） |

融合规则（C0 已实现）：

- **落雪侧**：WE 条目（8xxx、恒单张谱、`origin_id` 齐全）不建独立行，谱面
  归挂 `origin_id` 原曲；原曲未收录国服（4/52）→ 以 WE 条目元数据补建原曲行；
- **otoge 侧**：WE 独立条目经宿主匹配（norm_title 相等的非 WE 条目）归挂；
  落雪已有同 `we_id` 行 → 跳过（CN 主源数据为准）；无宿主且 CN 亦无 →
  独立建 JP 行（song_id = WE 条目自身 id）；
- 谱面 PK 含 `we_id`（WE 条目官方 id）：落雪/otoge 的 WE 条目同官方 id 空间
  （同 kanji 条目 44/52 id 重叠实测）；otoge 实测 Random ×6 张同 kanji 同
  star、仅条目 id 各异——`we_kanji` 表达不了，作展示列；同 `we_id` 即同一张
  谱，承担跨源对齐。

## 5. 表结构（store.py，统一 SQLite 硬规则）

表定义一律进 `core/store.py`；包内只用纯模型（表行中间结构 `ChuSongData` /
`ChuChartData`，字段 = 表列语义）。

### 5.1 中二规范表族

| 表 | PK | 说明 |
|---|---|---|
| `chu_song` | `id`（官方 id，落雪/otoge 同空间） | CN∪JP 并集；`version_cn`=落雪码（NULL = 国服未收录）、`version_jp`=otoge 代名；分类/日期按区服分列（`genre_cn` 中文 / `genre_jp` catname、`date_cn`/`date_jp` YYYYMMDD）；`locked`=落雪 B50 不可入；`is_new`/`intl` 来自 otoge |
| `chu_chart` | `song_id + difficulty(0–5) + we_id` | `we_id` = WE 条目官方 id（非 WE 恒 0），区分同宿主多张 WE 并跨源对齐；`we_kanji`/`star` 展示列；`level_value` 定数（bas/adv/WE 恒 NULL）；`version_cn` NULL = JP 来源行；物量 JSON（None = 未收录）；`origin_id` = WE 归原曲 |
| `chu_alias` | `source + song_id + alias` | 远端别名快照（source=lxns 整源替换），对标舞萌 `song_alias` |

**缺失/降级语义**（对标舞萌「只让列从空变满」）：

- otoge 缺档 → 键级合并 CN 行（JP 列与 JP-only 行保留旧值，不回填不清空）；
- 落雪缺档 → 整轮放弃写库（库内现状即快照降级，指纹不变）；
- **删除判定（Q71，2026-12-03 实装）**：CN = 落雪条目移出（closed-world
  「在列→消失」，实测中二落雪删除为整条移出而非 disabled 留列）+
  `disabled` 打标兼收（融合层 disabled 曲行照常建、CN 列不设——CN 视图
  排除，复活即回；舞萌侧同一原则按 SD/DX/宴组粒度执行，落雪明确禁用
  压过水鱼滞后在列）；JP = otoge 现役缺席（拉取成功轮才判定，缺档轮跳过），
  整表替换行删除语义（复活自动重建，与「行保留」用户面等价）；
  检测可观测 = 刷新统计 `removals` + 下架清单 warning 日志。

### 5.2 跨游戏枢纽表族

| 表 | PK | 说明 |
|---|---|---|
| `music_work` | `work_id`（自增） | 抽象音乐作品；`canonical_title/artist` 人工成员优先，否则排序首个成员 |
| `music_work_member` | `work_id + game + song_id` | 挂接 (maimai, 根 id) ↔ (chunithm, 官方 id)；`match_method` auto/manual；`locked` 人工覆写永不撤销 |
| `work_alias_exclude` | `game + song_id + alias_norm` | 别名继承黑名单（`alias` 存原文展示） |
| `cross_game_link` | 五元组 | 联动/移植关系，**结构一期打底、数据与查询二期**（本期空表） |

### 5.3 本地别名分游戏

`local_alias` 加 `game` 列（唯一约束 `(game, song_id, alias)` 三列化——
song_id 空间跨游戏重叠；旧库一次性迁移脚本不入库，部署机手动执行）。
`add_local_alias` **跨游戏共享写入**（D7 拍板项）：对 `music_work` 已挂接的
同曲默认双游戏生效（写入侧内联 member 查询，单向传递防环；挂接建立后新加
别名自然共享，存量别名不回溯——读时继承已覆盖交集曲展示）。

## 6. 同曲挂接（music_work，宁可漏合绝不误合）

自动挂接要求 **双条件**（D7）：`norm_title` 相等（NFKC+去空白+小写）**且**
曲师归一有交集——曲师归一剥全部「」出处段（中二署名常带出处，如
`ClariS「リコリス・リコイル」`）后按 `/、feat.、vs` 等分隔切署名单元集合，
交集非空才算。同名不同曲（ALIVE、东方同名同人曲）靠人工覆写 `locked=True`
兜底；禁止仅凭标题归并。

重算（`core.work.rebuild_music_work`，全量幂等）：

- `manual`/`locked` 成员与所在作品永不撤销；
- auto 行每次全量重建（双条件不再满足的对自然拆除）；
- 两侧分别在**不同**人工作品中的对跳过（人工裁定优先）；
- 触发点 = 舞萌全量刷新末尾 + 中二刷新末尾，`schedule_rebuild` 后台轻量
  执行、防重入、失败只记日志（D14 独立容错，不阻塞任一侧刷新）。

## 7. 别名读时继承（D7）

- 物理快照各游戏独立（舞萌 `song_alias`+`local_alias(game=maimai)` / 中二
  `chu_alias`+`local_alias(game=chunithm)`），**禁止物理混写**；
- 读时融合 `core.work.aliases_of(game, song_id)` → `(native, inherited)`：
  消歧优先级 **当前游戏原生 > 跨游戏继承**；继承经 `strip_chart_prefix`
  剥一层谱面类型前后缀（舞萌宴汉字动态集，剥自对方曲的谱面形态）+
  `normalize_text` 归一去重 + `work_alias_exclude` 黑名单过滤；
- 「有什么别名」展示按 native/inherited 分开标注（C1 接入查歌族时落地）；
- 中二别名仅落雪 807 曲单源，经 `work_id` 继承舞萌别名即刻补齐交集曲覆盖。

## 8. 指纹与运行时视图

- **指纹**：`fusion.fingerprint(catalog)`（曲+谱全字段 JSON 序列化 MD5），
  写库后**从库重读**构造（库内真实状态为唯一口径），进程变量 +
  kv（`chu_songdb_fp`）双持久，冷启动回填；
- **CN 运行时视图**（双出口）：
  - `chunithm_db.chu_songs()` 物化落雪 API 形态 `ChuSong` 列表（`version_cn`
    非空的曲与谱面），供 C2 查分链路消费；
  - **查歌族直接消费表行中间结构**（`ChuSongData`）：`core/chunithm_songs.py`
    的 :class:`ChunithmSongService` 缓存并集 catalog，CN 视图 = `is_cn` 行、
    **JP 视图** = `is_jp` 行（`fusion.to_jp_view` 物化，返回表行中间结构——
    JP 版本为 otoge 代名字符串、分类为日文 catname，`ChuSong.version: int`
    塞不下，两视图各走各的出口）；缓存随指纹失效，本地别名变更走
    `reload_aliases()` 热更新；
- **WE 搜索域排除**（对齐舞萌排宴谱先例）：「WE-only 独立行」（宿主已删/
  从未以非 WE 形态在役，如 8090 Title 招）不进标题/曲师/BPM/定数/谱师/别名
  搜索域，仅 id 直查可达（宿主行的 WE 谱面随宿主详情展示）；
- **别名索引**：native（`chu_alias` 快照 + 本地 `local_alias(game=chunithm)`）
  ∪ inherited（`core.work.aliases_of` 跨游戏继承，剥谱面前缀 + 黑名单）
  全量进索引，未命中剥一层谱面前后缀重查；展示层按 native/inherited 分开
  标注（「本游戏别名」/「跨游戏共用」）；
- 源挂 → 库不动 → 指纹不变 → 视图稳定（快照降级语义天然成立，对标舞萌
  「空数据=失败→快照降级」）。

## 9. 查歌族接入（C1）

- **指令分派**（D3/D5）：复用指令 handler 内按会话生效游戏分派——
  查歌族（查歌/定数查歌/bpm查歌/曲师查歌/谱师查歌）、`<名称>是什么歌`、
  `id <数字>`、`<名称|id>有什么别名`、`添加本地别名` 在中二态走中二曲库；
  显式游戏前缀（`中二查歌`/`chu 查歌`/`中二 id 321`/`chu 13定数表`、
  `mai 查歌` 反向穿透舞萌）单次执行，词表与边界规则单源
  `core/games/registry.py`（**与舞萌既有语义冲突的形态不识别**——
  「中二50/中二定数表」保持舞萌 combo 类别语义，守护测试锁定）；
- **标题检索**（2026-12-09 与舞萌共用）：完整标题归一（大小写/全半角/
  简繁/异体）之外增加“汉字骨架”，忽略假名、符号、英文和数字；
  `橙幻想乡音头` 可直接命中 `橙の幻想郷音頭`。`々` 不展开，`〇/零` 同类；
- **日服 fallback**：CN 视图未命中 → JP 视图兜底 +「日服限定」标注
  （单结果标注/列表逐条 + 列表级说明，措辞复用舞萌单源）；
- **呈现形态**（薄荷主题出图；C1 期的纯文本形态自 C2 渲染接入后替代）：
  1 首出详情卡（曲绘 / ID / BPM / 分类 / 版本 Logo + 各难度标级定数行；
  WE 槽渲染待接线，`adapt.we_label_of` 已备）；2–5 首文本列表；>5 首列表图
  （双列曲卡 24/页，页脚页码按全量结果计，有下一页时图后附翻页提示）；
  日服兜底单结果的限定标注在图前；素材缺失降级文本链。
- **中二定数表**（2026-12-05 条件化 + 免绑定）：`<条件>定数表` 过滤
  EXPERT/MASTER/ULTIMA 定数域（bas/adv 官方不公布、WE 无定数）——单标级/
  单定数为连续网格（定数降序、每格标定数），其余谱面类条件按标级大组分节
  （节内定数降序），成绩类条件提示不适用；图为纯曲库封面网格**未绑定可查**
  （成绩只用于文本降级行尾染色，无凭据时行尾无染色并附绑定提示）；
  翻页对齐舞萌（显式页码只渲该页、默认发全合并转发、越界提示页数，
  单页行数 `CHU_TABLE_PAGE_ROWS`）。
- **分数列表**（2026-12-05 对齐舞萌）：`<条件>分数列表`（旧名「成绩列表」
  同效）双游戏分派，中二侧 = 条件过滤（同条件50 词表）后**分数降序**
  80/页（与舞萌 `score_list_page` 同源钳制）；显式 `chu/mai` 头穿透、
  群关静默。
- **谱师查歌**（2026-12-05 对齐舞萌）：core.designer 等价类包含式（查询
  别名/假名折叠/curated 名义串与舞萌谱师查歌、随心配 S-10 单源），精确
  命中置前，匹配域 = 非 WE 谱面署名。
- **游戏前缀穿透**（2026-12-05 补对称）：`mai b50` / `mai minfo` /
  `chu minfo`（连同既有 `chu b50`）任意游戏态单次执行对应游戏，不切换
  当前游戏；priority 1 先于条件组合查询松匹配（冲突分析见
  multigame-architecture §6.4 定案 53）。
- **推分参数**（2026-12-05，Q77② A+B）：`中二推分 [标级|定数] [目标分数]`
  ——目标分数线（900,000–1,009,000）改写边际（`ds + 目标档加成 − 当前
  rating`，宽卡评级章随目标线）；裸标级/定数过滤候选；缺省目标 SSS+。
- **详情卡 Ra 增益角标**（2026-12-05，Q72）：查歌/是什么歌/id 的 C4 详情卡，
  Ra/容错表 SSS+ 列数值右上角薄荷上标 `+x.xx`（推到 SSS+ 的 Ra 增益，与
  推分同口径）；仅绑定用户显示（best-effort，未绑定零开销零版式变化），
  已 SSS+/未游玩行无角标（设计说明
  `local/scratch/q72_detail_score/DESIGN.md`）。

## 10. 调度与容错（D14）

- 每日 4:35 独立 scheduler job（错开舞萌 4:05 全量管线）；
- 中二链路全 try：落雪失败整轮放弃、otoge 失败仅 CN 合并、任一异常只记
  日志——**中二源挂不阻塞舞萌管线**（独立 job 天然隔离 + 舞萌侧挂接点
  `work.schedule_rebuild` 同为后台轻量任务）；
- 冷启动：规范表为空（首启/新库）后台全量刷新（`awmc_startup_tasks` 门禁
  与舞萌共用）；指纹自 kv 恢复。

## 11. 测试纪律（D16）

| 层 | 文件 | 依赖 |
|---|---|---|
| 纯库层 | `tests/test_chu_<模块>.py` | **纯 pytest + respx，禁 nonebot/nonebug/fake.py**（未来拆包测试整体平移） |
| 跨游戏枢纽 | `tests/test_core_work.py` | 可用插件栈 fixture |
| 胶水管线 | `tests/test_core_chunithm_db.py` | 同上（写库/指纹/容错） |
| 中二造数 | `tests/chu_fixtures.py` | 真实快照裁剪（同 `songdb_fixtures.py` 口径）；**中二样例绝不进 `mocks.py`**（与传分仓逐字节同步契约） |

快照入 `tests/data/snapshots/chu_*.json` + `meta.json` 溯源；「真实快照原型、
（构造）补位注明理由、版本推进连断言重算」规则照旧。

## 12. 边界与里程碑状态

- **C0（✅ 2026-12-03）**：数据层底座全部落地。当时不做项的去向：JP
  fallback 视图 → **C1 已落地**（`to_jp_view` + 查歌族）；水鱼曲库对账
  （结构脏）继续不做；中二删除判定（JP 已删曲 `version_jp` 置 NULL 的
  closed-world 规则）留待后续；收藏品列表入库（C5 称号族）；小时级轮询
  （每日刷新够用，落雪曲库更新频率远低于舞萌国服双源）。
- **C1（✅ 2026-12-03）**：共享协议 `GameId`/`SongBrief`/`GameAdapter` +
  舞萌/中二薄适配器、查歌族中二分派 + 日服 fallback + WE 搜索域排除、
  中二定数表（文本版）、别名族复用（native/inherited 分组 + 本地别名
  game=chunithm）；游戏级开关与「切换游戏」、帮助双视角入口（§9）。
- **C2（✅ 2026-12-04）**：`user_game_profile` 每游戏档案拆表（站点凭据两游戏
  通用留 `user_binding`，舞萌侧读路径镜像 + 双写）、落雪/水鱼双查分源
  （`ChuLxnsSource` 个人 API + 好友码开发者 API + `Capability.TREND`；
  `ChuDivingFishSource` 公开 `query/player` + `player/records` Bearer/Import-Token）、
  绑定按数据源不分游戏（原「绑定中二落雪」指令已撤销；「绑定落雪」完成后
  自动同步中二侧）、`数据源`/`主题`/`我的绑定`
  按游戏隔离、复用 `core/binding.py` 的 `@代查` 双游戏、b50（B30+N20）薄荷成绩卡
  （`core/render/chu/b50.py`，C8 三栏头部 + C1 行卡）与 `b50`/`chu b50`/`中二50`
  双游戏分派。
  - **一次性迁移规范**：非简单列新增的数据迁移（C0 `local_alias` 三列唯一约束、
    C2 存量 `user_binding` → `user_game_profile(game='maimai')` 回填）一律不进
    运行时 `init_db`，均以幂等一次性脚本交付（停服手动跑一次）；运行时对
    「旧行无档案」保持自洽（读回落绑定列、写懒建档）。
- **已知边界（C1 期）**：`chu_alias` 快照为整源替换（source=lxns 单源）；
  别名仅落雪 807 曲，交集曲覆盖靠 `music_work` 继承（D7）；「中二50」类
  combo 条件字面在中二态静默（舞萌类别语义保留；C2 起按会话生效游戏
  分派字面语义）；**国服已删曲不入表**（落雪整条移出后所有视图不可查；
  水鱼虽留存其数据，经用户拍板不做补充入表——存储与视图保持落雪单源
  口径）；水鱼仅作定数交叉对账，不作为删除/在列信号（保留历史条目、
  永不缺席）。
