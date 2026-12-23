"""统一 SQLite 存储（localstore 数据目录 ``awmc.db``）。

全部运行时数据集中在一个 SQLite 库：
- ``user_binding``：用户绑定（platform + user_id → 站点级凭据/每游戏字段镜像）；
- ``user_game_profile``：每游戏档案（D6 拆表：service/theme/好友码/NET 凭据
  按游戏独立；站点级凭据留 user_binding，舞萌侧两表双写）；
- ``group_switch``：群级开关的**显式覆盖**（部署级默认值走 .env 配置）；
- ``local_alias``：本地别名（热更新进曲库别名索引）；
- ``arcade`` 族：机厅 / 机厅别名 / 群订阅 / 人数变更流水；
- ``kv_cache``：拉取数据的持久快照（曲库刷新成功后例行写入，断网降级用）。

不入库的只有三类：素材与预渲染图片（static/ 文件）、.env 配置、纯内存态
（绑定回填会话、进行中的猜歌局）。

所有时间字段统一 naive 本地时（`NaiveDatetime` 标注）：sqlmodel≥0.0.43 的
DateTime 绑定强制要求 tzinfo，显式标注以维持既有存储格式与读写行为。

SQLModel 全局 metadata 边界（三仓共知）：SQLModel 表默认注册到同一全局
metadata，任一仓 ``create_all`` 会把其他仓已加载模型的**空表**也建出来。
表名三仓约定不重名（现状已满足：主仓 arcade 族 / arcade 仓 *_entry 族 /
score-updater wechat_binding/play_count 族），空表无行、无实际影响；根治
需独立 MetaData（SQLModel 支持有限，先调研，见主仓
``local/code-review-3rd-deferred-structure.md`` 搁置项）。新表命名保持
跨仓不重名。
"""

import json
import sqlite3
from typing import Any, ClassVar, cast
from pathlib import Path
from datetime import datetime

from nonebot import logger
from pydantic import NaiveDatetime
from sqlmodel import Field, SQLModel, col, delete, select
from sqlalchemy import (
    Table,
    Column,
    MetaData,
    TextClause,
    UniqueConstraint,
    or_,
    func,
    text,
    update,
    inspect,
)
from sqlalchemy.exc import OperationalError as SAOperationalError
from sqlalchemy.pool import NullPool
from sqlalchemy.dialects import sqlite
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from nonebot_plugin_localstore import get_data_dir
from sqlmodel.ext.asyncio.session import AsyncSession

from ..constants import (
    SERVICE_NET,
    DX_ID_OFFSET,
    QQ_PLATFORMS,
    SERVICE_LXNS,
    DEFAULT_THEME,
    SERVICE_DIVINGFISH,
)

# Python 3.12 起 sqlite3 内置 datetime adapter 标为弃用；显式注册同格式适配器，
# 消除每次写时间列时的 DeprecationWarning，并保持既有
# ``YYYY-MM-DD HH:MM:SS.ffffff`` 落库格式不变。
sqlite3.register_adapter(datetime, lambda value: value.isoformat(" "))

# 游戏注册键：单一事实源在 core.games.protocol（多游戏共享协议，D2），
# 本模块 re-export 供枢纽层与本地别名的 game 列消费（core.work 同样从
# 本模块 re-export，既有导入面不变）
from .games.protocol import GAME_MAIMAI, GAME_CHUNITHM

# ---------------------------------------------------------------------------
# 表定义
# ---------------------------------------------------------------------------


class TableBase(SQLModel):
    """表模型公共基类：``__tablename__`` 的静态类型在此收口。

    SQLModel 自身的 ``__tablename__`` 声明自相矛盾（``ClassVar[str | Callable]``
    注解与 ``declared_attr`` 方法并存，sqlmodel 0.0.46 未修），子类任何覆写
    形态都会触发 ``reportIncompatibleVariableOverride``——该规则在
    pyproject 定向关闭（见 pyproject 注释），上游修复后移除本基类。
    """

    __tablename__: ClassVar[str] = ""


class UserBinding(TableBase, table=True):
    """用户绑定：(platform, user_id) → 查分器凭据与显示偏好。"""

    __tablename__ = "user_binding"  # type: ignore[reportGeneralTypeIssues]

    platform: str = Field(primary_key=True)
    user_id: str = Field(primary_key=True)
    service: str = Field(default=SERVICE_DIVINGFISH)  # divingfish / lxns / net
    divingfish_username: str | None = Field(default=None)
    divingfish_import_token: str | None = Field(default=None)
    # 水鱼 OAuth 设备码绑定：映射本体在授权服务器侧（ref 摘要换票），
    # 本地只存「已完成 consent」标志与水鱼用户 ID（诊断/展示用）
    divingfish_oauth: bool = Field(default=False)
    divingfish_sub: str | None = Field(default=None)
    # OAuth subject 冻结值（"ref:<sha256 摘要>"，consent 建立时点的派生结果）。
    # ref 是授权服务器侧的 opaque 句柄，consent 一经建立即不可再变——此后
    # divingfish_username 只作公开查询键，可自由修正（自愈/换绑）而不再
    # 反向影响 OAuth 身份（修正前派生值随用户名变、会把 consent 甩掉）
    divingfish_ref: str | None = Field(default=None)
    lxns_friend_code: int | None = Field(default=None)
    lxns_token: str | None = Field(default=None)
    # 落雪 OAuth refresh_token（maimai-py 暂无刷新流程，先落库防迁移丢失）
    lxns_refresh_token: str | None = Field(default=None)
    # 日服 NET 凭据（SEGA ID + 密码；NET 无第三方 API，仅能凭账号登录官方站）
    net_sega_id: str | None = Field(default=None)
    net_password: str | None = Field(default=None)
    theme: str = Field(default=DEFAULT_THEME)  # circle / prism_plus
    # 当前游戏偏好（多游戏框架 C1，D4）：个人切换（「切换游戏」指令），
    # 默认舞萌；群内游戏级开关关闭时由解析层自动降级（core.games.registry），
    # 本列恒存用户显式选择
    active_game: str = Field(default=GAME_MAIMAI)
    bound_at: NaiveDatetime = Field(default_factory=datetime.now)


class UserGameProfile(TableBase, table=True):
    """每游戏用户档案（D6 修正版，multigame-architecture §1.14）：service/
    theme/lxns_friend_code/net_* 按游戏独立——双修玩家舞萌用 NET/水鱼、中二
    用落雪是常态，共用一个 service 字段必然冲突；落雪好友码舞萌 ≠ 中二。

    站点级凭据**不进本表**（落雪 OAuth token 链、水鱼 OAuth ref/sub/oauth
    标志、divingfish_username、divingfish_import_token——账号级一次授权两
    游戏通用，留 user_binding）。舞萌 profile 与 user_binding 同名五列由
    BindingService 单点**双写**：本表是每游戏字段的权威读源（读路径镜像到
    UserBinding 内存字段），user_binding 列保留供兄弟仓直读兼容（D13）。
    """

    __tablename__ = "user_game_profile"  # type: ignore[reportGeneralTypeIssues]

    platform: str = Field(primary_key=True)
    user_id: str = Field(primary_key=True)
    game: str = Field(primary_key=True)  # maimai / chunithm（core.games.protocol）
    service: str
    """该游戏的默认查分器（舞萌 divingfish/lxns/net；中二 lxns/divingfish）。"""
    theme: str
    """该游戏的渲染主题（舞萌 prism_plus/circle；中二 mint，D17）。"""
    lxns_friend_code: int | None = Field(default=None)
    """落雪好友码（每游戏独立：OAuth token 响应 = 舞萌码；中二个人 API
    ChuPlayer.friend_code = 中二码；中二侧仅 @代查他人的开发者 API 消费）。"""
    net_sega_id: str | None = Field(default=None)
    """日服 NET SEGA ID（仅舞萌，D6 修正版归 profile(maimai)）。"""
    net_password: str | None = Field(default=None)
    bound_at: NaiveDatetime = Field(default_factory=datetime.now)


class GroupSwitch(TableBase, table=True):
    """群级开关的显式覆盖：未覆盖的群取 .env 部署级默认值。"""

    __tablename__ = "group_switch"  # type: ignore[reportGeneralTypeIssues]

    group_id: str = Field(primary_key=True)
    feature: str = Field(primary_key=True)  # alias_push / guess
    enabled: bool


class LocalAlias(TableBase, table=True):
    """本地别名（``game`` 列分游戏：舞萌/中二各一行），唯一约束三列防重。

    多游戏区分（2026-12-03 C0 起）：song_id 空间跨游戏重叠（舞萌 id 39 与中二
    id 39 是不同曲），唯一约束必须含 ``game``；存量行经
    :func:`_rebuild_local_alias_for_game` 补 ``game='maimai'``。
    """

    __tablename__ = "local_alias"  # type: ignore[reportGeneralTypeIssues]
    __table_args__ = (
        UniqueConstraint("game", "song_id", "alias", name="uq_local_alias"),
    )

    id: int | None = Field(default=None, primary_key=True)
    game: str = Field(default=GAME_MAIMAI, index=True)
    song_id: int = Field(index=True)
    alias: str = Field(index=True)
    created_by: str = ""
    created_at: NaiveDatetime = Field(default_factory=datetime.now)


class Arcade(TableBase, table=True):
    """机厅：华立官方数据（is_custom=False，id 为官方 id）或自定义（id≥10000）。

    ``person`` 为本地排卡人数（每日 4 点同步后清零），机器数 ``machines`` 来自华立。
    """

    __tablename__ = "arcade"  # type: ignore[reportGeneralTypeIssues]

    id: int = Field(primary_key=True)
    name: str = Field(index=True)
    address: str = ""
    province: str = ""
    mall: str = ""
    machines: int = 0
    person: int = 0
    is_custom: bool = False
    updated_by: str = ""
    updated_at: NaiveDatetime = Field(default_factory=datetime.now)


class ArcadeAlias(TableBase, table=True):
    """机厅别称，用于 `<店名>多少人` 等指令的模糊定位。"""

    __tablename__ = "arcade_alias"  # type: ignore[reportGeneralTypeIssues]
    __table_args__ = (UniqueConstraint("alias", name="uq_arcade_alias"),)

    id: int | None = Field(default=None, primary_key=True)
    arcade_id: int = Field(index=True)
    alias: str


class ArcadeSubscription(TableBase, table=True):
    """群订阅：订阅后人数指令只对本群订阅的机厅生效。"""

    __tablename__ = "arcade_subscription"  # type: ignore[reportGeneralTypeIssues]

    group_id: str = Field(primary_key=True)
    arcade_id: int = Field(primary_key=True)


class ArcadeCountLog(TableBase, table=True):
    """人数变更流水：记录操作人与时间。"""

    __tablename__ = "arcade_count_log"  # type: ignore[reportGeneralTypeIssues]

    id: int | None = Field(default=None, primary_key=True)
    arcade_id: int = Field(index=True)
    delta: int
    machines: int  # 变更后的机台数
    operator_id: str
    created_at: NaiveDatetime = Field(default_factory=datetime.now)


class KvCache(TableBase, table=True):
    """拉取数据的持久快照（key 形如 ``songs_snapshot``），断网降级与冷启动加速。"""

    __tablename__ = "kv_cache"  # type: ignore[reportGeneralTypeIssues]

    key: str = Field(primary_key=True)
    payload: str  # JSON
    updated_at: NaiveDatetime = Field(default_factory=datetime.now)


# ---------------------------------------------------------------------------
# 歌曲规范表（01-Data-structure.md 1:1；日服全集 ∪ 国服信息，见 song-db-design §4）
# ---------------------------------------------------------------------------


class SongRow(TableBase, table=True):
    """歌曲主表：id 0–9999（宴折基曲），并集 ≈1900 行。"""

    __tablename__ = "song"  # type: ignore[reportGeneralTypeIssues]

    id: int = Field(primary_key=True)
    title: str = Field(index=True)
    artist: str = ""
    genre: str = ""  # 日文流派名（maimai_py Genre 值域）
    bpm: str = ""  # 01 文档 str（各源 int/str 混存 → 统一 TEXT）
    image_url: str | None = None  # otoge-db 官方封面哈希名


class SongSheetGroup(TableBase, table=True):
    """谱面组（sd/dx/utage）：``version`` = 组（曲）登场版本（song-db-design §2.3）。

    组内谱面可晚于组登场（组内后补谱面——旧曲 ReM 追加等，2026-10-11 起日服
    视图物化按定数历史首点逐谱面取登场版本，不变式由「组内一致」放宽为
    「谱面登场版本 ≥ 组版本」）；``version_cn`` = 国服更新版本，NULL = 国服
    未上线（国服逐谱面 version 未落库，今日与组级零分歧）；``date`` = 日服
    更新（宴为复活）日期，8 位 int。
    """

    __tablename__ = "song_sheet_group"  # type: ignore[reportGeneralTypeIssues]

    song_id: int = Field(primary_key=True)
    kind: str = Field(primary_key=True)  # sd / dx / utage
    version: int | None = None
    version_cn: int | None = None
    date: int | None = None


class SongChart(TableBase, table=True):
    """谱面：level_id sd/dx 取 0–4，宴取 6 位机台内部 id 的右起第 5 位。

    ``notes_left``/``notes_right`` 仅 buddy 谱使用，为 ``[tap,hold,slide,touch,break]``
    的 JSON。
    """

    __tablename__ = "song_chart"  # type: ignore[reportGeneralTypeIssues]

    song_id: int = Field(primary_key=True)
    kind: str = Field(primary_key=True)
    level_id: int = Field(primary_key=True)
    designer: str | None = None
    notes_tap: int = 0
    notes_hold: int = 0
    notes_slide: int = 0
    notes_touch: int = 0
    notes_break: int = 0
    kanji: str | None = None  # 仅 utage
    comment: str | None = None  # 仅 utage（otoge-db 原生字段）
    is_buddy: bool = False  # 仅 utage
    notes_left: str | None = None  # JSON
    notes_right: str | None = None  # JSON


class SongChartLevel(TableBase, table=True):
    """定数历史（``level`` 数组的关系化，只存变化点，读取方 carry-forward）。

    ``version`` = 该定数自此版本起生效；语义为日服序列（song-db-design §4.4），
    国服当前定数经 §5.3 规则推导，不入本表。
    """

    __tablename__ = "song_chart_level"  # type: ignore[reportGeneralTypeIssues]

    song_id: int = Field(primary_key=True)
    kind: str = Field(primary_key=True)
    level_id: int = Field(primary_key=True)
    version: int = Field(primary_key=True)
    level_value: float | None = None  # 宴为标级推导值（+/无+ → .7/.0）


class DanCourse(TableBase, table=True):
    """段位表（gallery.yaml 解析入库）：一个版本一张普通/真段位表。"""

    __tablename__ = "dan_course"  # type: ignore[reportGeneralTypeIssues]

    gallery_id: str = Field(primary_key=True)  # magical-dan / circle-plus-dan-intl…
    kind: str = Field(index=True)  # normal / shin（random 段位不建 course）
    version: int = Field(index=True)  # maimai_py Version 码


class DanGrade(TableBase, table=True):
    """段位（一个段位表内的一段）：段名 + 血量规则五元组。"""

    __tablename__ = "dan_grade"  # type: ignore[reportGeneralTypeIssues]

    gallery_id: str = Field(primary_key=True)
    dan_id: str = Field(primary_key=True)  # 段位种名 id（1dan..ura_kaiden）
    sort: int = Field(index=True)  # 段位序（初段 0 起依官方顺序）
    name_ja: str  # 日文正名（初段…裏皆伝）
    life: int  # 初始血量
    damage_great: int  # GREAT 扣血
    damage_good: int  # GOOD 扣血
    damage_miss: int  # MISS 扣血
    clear_bonus: int  # 每曲 CLEAR 回复


class DanSheet(TableBase, table=True):
    """段位课题曲：gallery sheetExpr 三段键 + 规范表 join 结果。

    ``song_id`` 为 JP 视图曲 id，标题无法对上（削除曲等）为 NULL——渲染层
    仅标题展示 + 默认封面兜底。
    """

    __tablename__ = "dan_sheet"  # type: ignore[reportGeneralTypeIssues]

    gallery_id: str = Field(primary_key=True)
    dan_id: str = Field(primary_key=True)
    idx: int = Field(primary_key=True)  # 曲序 0..3
    title: str  # gallery 原题（日服原题）
    kind: str  # std / dx
    difficulty: str  # basic..remaster
    song_id: int | None = Field(default=None, index=True)


class DanRandom(TableBase, table=True):
    """随机段位档位（全版本同值，单表即全量）：显示等级区间 + 实测定数区间。"""

    __tablename__ = "dan_random"  # type: ignore[reportGeneralTypeIssues]

    dan_id: str = Field(primary_key=True)  # random_expert_1..4 / random_master_1..4
    difficulty: str  # expert / master
    name_ja: str  # 初級/中級/上級/超上級
    level_range: str  # 显示等级区间原文（"14~14+"）
    ds_lo: float  # 定数区间下缘
    ds_hi: float  # 定数区间上缘
    ds_source: str  # measured（BUDDiES 时代社区实测）/ derived（标级跨度推导）
    life: int
    damage_great: int
    damage_good: int
    damage_miss: int
    clear_bonus: int


class SongAlias(TableBase, table=True):
    """远端别名持久化快照（yuzu/lxns/munet 拉取后整源替换）：离线重启时兜底可用。"""

    __tablename__ = "song_alias"  # type: ignore[reportGeneralTypeIssues]

    source: str = Field(primary_key=True)  # 键域 = core.provider.ALIAS_SOURCES
    song_id: int = Field(primary_key=True)
    alias: str = Field(primary_key=True)


class SongSourceRaw(TableBase, table=True):
    """源始 JSON 留档（基建）：otoge-db 无 id，键用 ``title:<曲名>``。"""

    __tablename__ = "song_source_raw"  # type: ignore[reportGeneralTypeIssues]

    source: str = Field(
        primary_key=True
    )  # lxns / divingfish / maimaiinfo / otoge-db / extra:<名称>
    song_id: str = Field(primary_key=True)  # 曲 id 字符串或 title:<曲名>
    payload: str  # JSON
    fetched_at: NaiveDatetime = Field(default_factory=datetime.now)


class SongPending(TableBase, table=True):
    """信息不足暂存（基建）：主键（机台内部 id）不可得的曲目，补足后批量归并。

    字段级缺失不算 pending（仍入主表、列置空）；pending 只承载阻塞性缺失。
    """

    __tablename__ = "song_pending"  # type: ignore[reportGeneralTypeIssues]

    source: str = Field(primary_key=True)
    key: str = Field(primary_key=True)  # 无 id 时 title:<曲名>，有 id 后为 id 字符串
    reason: str = "missing_id"
    payload: str  # JSON，该源原始条目（归并时的输入）
    first_seen: NaiveDatetime = Field(default_factory=datetime.now)
    last_seen: NaiveDatetime = Field(default_factory=datetime.now)
    attempts: int = 0
    """归并重试计数（``flush_pending`` 每轮未归并 +1、``upsert_pending`` +1）：
    消费方为 MuNET 批次补充（``munet._PENDING_MAX_ATTEMPTS`` 阈值跳过超限
    候选，防每晚空转）；用户可见的 pending 查歌路径不受该计数限制。"""


# ---------------------------------------------------------------------------
# 中二节奏规范表族（core.games.chunithm.fusion 产物落库；区服独立建模 D12）
# 结构设计见 docs/chunithm-songdb.md（对外公开版）
# ---------------------------------------------------------------------------


class ChuSongRow(TableBase, table=True):
    """中二曲目主表：官方 id（落雪/otoge-db 同 id 空间），CN∪JP 并集。

    CN/JP 版本双轨（D12）：``version_cn`` = 落雪数字批次码（None = 国服未收录）、
    ``version_jp`` = otoge 初登场代名（None = 日服已删/缺档）；分类/日期按区服
    分列，不做舞萌式 carry-forward 推导。
    """

    __tablename__ = "chu_song"  # type: ignore[reportGeneralTypeIssues]

    id: int = Field(primary_key=True)
    title: str = Field(index=True)
    artist: str = ""
    bpm: str = ""  # 各源 int/str 混存 → 统一 TEXT（同舞萌 song.bpm）
    genre_cn: str | None = None  # 落雪中文分类（CN 口径）
    genre_jp: str | None = None  # otoge catname 日文原值（JP 口径）
    image: str | None = None  # otoge 官方曲绘哈希名
    version_cn: int | None = None
    version_jp: str | None = None
    date_cn: int | None = None  # 国服上线日 YYYYMMDD
    date_jp: int | None = None  # 日服初收录日 YYYYMMDD
    is_new: bool = False  # otoge newflag（日服当前版本新曲）
    intl: bool = False  # 国际服在位
    locked: bool = False  # 落雪 locked（B50 不可入）
    rights: str | None = None
    map: str | None = None


class ChuChartRow(TableBase, table=True):
    """中二谱面：PK 含 ``we_id``（WE 条目官方 id）区分同宿主多张 WE 谱。

    落雪/otoge 的 WE 条目同官方 id 空间（同 kanji 条目 44/52 id 重叠实测），
    ``we_id`` 同时承担跨源对齐（同 id 即同一张谱）；otoge 实测 Random ×6 张
    同 kanji 同 star、仅条目 id 各异——``we_kanji`` 表达不了，作展示列。
    ``origin_id`` 为 WE 归原曲展示的原曲 id（落雪 ``origin_id`` / otoge 宿主
    匹配同值）；物量存 JSON（``ChuNotes`` dump，None = 未收录）——中二无舞萌式
    分项 SQL 过滤需求，一次性物化全读。
    """

    __tablename__ = "chu_chart"  # type: ignore[reportGeneralTypeIssues]

    song_id: int = Field(primary_key=True)
    difficulty: int = Field(primary_key=True)  # 0-5（5 = WE）
    we_id: int = Field(primary_key=True, default=0)  # WE 条目官方 id（非 WE 0）
    we_kanji: str = ""  # WE 汉字（展示列，不参与主键）
    level: str = ""  # 标级串（WE "0"）
    level_value: float | None = None  # 定数（bas/adv 官方不公布恒 None；WE None）
    note_designer: str | None = None
    version_cn: int | None = None  # None = JP 来源行（国服未收录）
    release_date_cn: int | None = None  # 国服上线日 YYYYMMDD
    notes: str | None = None  # ChuNotes dump JSON（None = 未收录）
    chart_link: str | None = None  # sdvx.in 谱面相对路径（otoge JP 字段）
    star: int | None = None  # WE 星级
    origin_id: int | None = None  # WE 归原曲


class ChuAliasRow(TableBase, table=True):
    """中二远端别名快照（source=lxns 拉取后整源替换；对标舞萌 song_alias）。

    本地中二别名不在此表——落 ``local_alias``（game 列区分游戏，跨游戏共享
    写入见 :func:`add_local_alias`）。
    """

    __tablename__ = "chu_alias"  # type: ignore[reportGeneralTypeIssues]

    source: str = Field(primary_key=True)
    song_id: int = Field(primary_key=True)
    alias: str = Field(primary_key=True)


# ---------------------------------------------------------------------------
# 跨游戏枢纽层（架构定案 D7/D8：音乐作品 → 各游戏曲目挂接 + 别名继承黑名单）
# ---------------------------------------------------------------------------


class MusicWork(TableBase, table=True):
    """抽象音乐作品：跨游戏同曲归并的枢纽实体。

    ``canonical_*`` 为挂接成员的展示基准（人工挂接成员优先，否则首个成员）；
    行由 :func:`rebuild_music_work` 维护，不设人工编辑面。
    """

    __tablename__ = "music_work"  # type: ignore[reportGeneralTypeIssues]

    work_id: int | None = Field(default=None, primary_key=True)
    canonical_title: str = ""
    canonical_artist: str = ""
    updated_at: NaiveDatetime = Field(default_factory=datetime.now)


class MusicWorkMember(TableBase, table=True):
    """作品成员挂接：``(game, song_id)`` ↔ ``work_id``。

    ``locked=True``（人工挂接/覆写）永不随重算撤销；``auto`` 行每次重算全量
    重建（双条件不再满足即拆除，宁缺勿滥）。"""

    __tablename__ = "music_work_member"  # type: ignore[reportGeneralTypeIssues]

    work_id: int = Field(primary_key=True, index=True)
    game: str = Field(primary_key=True)  # maimai / chunithm
    song_id: int = Field(primary_key=True)
    match_method: str = "auto"  # auto / manual（games.chunithm.work 常量）
    locked: bool = False


class WorkAliasExclude(TableBase, table=True):
    """跨游戏别名继承黑名单（game, song_id, alias_norm）：命中即不继承。

    舞萌宴谱梗等游戏专属别名不跨游戏的收口（D7）；``alias_norm`` 为
    ``normalize_text`` 归一键，``alias`` 存原文供展示。
    """

    __tablename__ = "work_alias_exclude"  # type: ignore[reportGeneralTypeIssues]

    game: str = Field(primary_key=True)
    song_id: int = Field(primary_key=True)
    alias_norm: str = Field(primary_key=True)
    alias: str = ""
    created_by: str = ""
    created_at: NaiveDatetime = Field(default_factory=datetime.now)


class CrossGameLink(TableBase, table=True):
    """跨游戏联动/移植关系（D8：结构一期打底，查询与数据源二期）。

    典型数据源 = 华立服务号「舞萌丨中二」每期联动情报手工 YAML（沿用
    songdb 补充源模式）；``unlocked_by_default`` 标注联动解锁随大版本常态
    解禁（不标会把老早能直接打的曲推给玩家）。本期无写入方，空表。
    """

    __tablename__ = "cross_game_link"  # type: ignore[reportGeneralTypeIssues]

    target_game: str = Field(primary_key=True)
    target_song_id: int = Field(primary_key=True)
    source_game: str = Field(primary_key=True)
    source_song_id: int = Field(primary_key=True)
    relation_type: str = Field(primary_key=True)  # 联动解锁 / 移植…
    region: str | None = None  # cn / jp（联动情报按区服区分，D8）
    condition_text: str | None = None
    unlocked_by_default: bool = False


# ---------------------------------------------------------------------------
# 引擎管理
# ---------------------------------------------------------------------------

_engine: AsyncEngine | None = None
_db_file: Path | None = None


def db_file() -> Path:
    global _db_file
    if _db_file is None:
        _db_file = get_data_dir("nonebot_plugin_awmc_helper") / "awmc.db"
    return _db_file


def create_plugin_engine(data_dir: Path | str, filename: str) -> AsyncEngine:
    """生态通用引擎工厂：``<data_dir>/<filename>`` 的 aiosqlite 异步引擎。

    把「db_file 拼路径 + create_async_engine」样板从本仓的 localstore 默认
    目录/``set_db_file`` 测试重定向机制中解耦出来，供 awmc 生态同构插件
    复用——机厅仓（nonebot-plugin-awmc-arcade）与传分仓
    （nonebot-plugin-awmc-score-updater）的引擎管理样板与本仓逐行同构，
    后续换用本工厂与 :func:`init_plugin_db`（先主仓落地，兄弟仓择机切换）。
    返回的引擎不入本仓全局单例，生命周期归调用方（用完 ``dispose()``）。

    用 NullPool：会话归还即真正关闭底层 aiosqlite 连接，不留池化连接——
    否则引擎被丢弃（set_db_file 重置/测试清理）时池中连接被 GC，产生
    「deleted before being closed」ResourceWarning。SQLite 文件库每次
    会话开一个连接（aiosqlite 每连接一线程）开销毫秒级，无需池化。
    """
    return create_async_engine(
        f"sqlite+aiosqlite:///{Path(data_dir) / filename}",
        poolclass=NullPool,
    )


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        path = db_file()
        _engine = create_plugin_engine(path.parent, path.name)
    return _engine


def set_db_file(path: Path | None) -> None:
    """测试用：重置引擎并指向指定文件；传 None 恢复 localstore 默认路径。"""
    global _engine, _db_file
    _engine = None
    _db_file = path


async def init_plugin_db(engine: AsyncEngine, metadata: MetaData) -> None:
    """生态通用幂等建表：对 engine 执行 create_all，「already exists」按幂等成功忽略。

    create_all 的存在性检查与 CREATE 之间存在竞态：多进程同时初始化同一个
    库文件（如 pytest-xdist 共享默认路径）时会收到 "table already exists"，
    对 SQLite 而言即幂等成功，忽略之；本轮事务内自己已建的表由下次调用补齐。
    参数收 metadata 而非绑死 SQLModel.metadata：调用方传各自的表元数据
    （三仓现均用 SQLModel 全局 metadata，连带建出其他仓空表的语义见模块
    docstring）。

    ⚠️ 竞态可能**连续多轮**命中（N 个 worker 的 check/CREATE 交错），单轮
    重试在 xdist 高并发下仍可再次撞 already-exists（2026-10-06 CI py3.14
    实锤），故有界循环重试至收敛；非竞态 OperationalError 照常上抛。
    """
    for _ in range(3):
        try:
            async with engine.begin() as conn:
                await conn.run_sync(metadata.create_all)
            return
        except (SAOperationalError, sqlite3.OperationalError) as e:
            if "already exists" not in str(e):
                raise
    raise RuntimeError("create_all 连续多轮 already-exists 未收敛（异常高并发）")


async def init_db() -> None:
    """建表（幂等）+ 旧库补列。

    模型新增**简单列**（str/bool/int/float/时间，带常量默认或可空）由
    :func:`_migrate_columns` 的自动迁移覆盖，无需手工登记 DDL；类型变更等
    复杂迁移走同函数的 ``_MIGRATE_COLUMNS`` 特例通道。

    ⚠️ 拆表类迁移（如 D6 user_game_profile 回填）**不走运行时自动迁移**，
    一律一次性脚本（2026-12-04 用户拍板，对齐 local_alias game 列迁移先例）
    ——见 ``local/scratch/migrate_user_game_profile.py``，部署机停服手动执行
    一次。运行时对「绑定行有、档案行无」的状态自洽：读路径回落绑定列原值、
    写路径经 BindingService 懒建档，缺脚本不致错，脚本仅做一次性对齐。
    """
    await init_plugin_db(get_engine(), SQLModel.metadata)
    await _migrate_columns()
    await _normalize_service_preferences()
    await _migrate_default_theme_to_circle()


# SQLite 方言实例（列类型 → DDL 片段编译用；无状态，模块级复用）
_SQLITE_DIALECT = sqlite.dialect()


def _own_tables() -> dict[str, Table]:
    """本模块定义的表（表名 → Table）。

    SQLModel 全局 metadata 三仓共享（见模块 docstring），自动迁移只对本
    模块定义的模型负责；兄弟仓的表由兄弟仓自己的初始化流程补列。
    """
    tables: dict[str, Table] = {}
    for cls in globals().values():
        if (
            isinstance(cls, type)
            and issubclass(cls, SQLModel)
            and cls.__module__ == __name__
            # 表基类（TableBase，静态注解收口用）不是表：无运行时 __table__
            and hasattr(cls, "__table__")
        ):
            # __tablename__/__table__ 由 SQLModel 运行时注入，静态类型上
            # 不可见，故经 getattr 取
            name = getattr(cls, "__tablename__")
            tables[name] = cast(Table, getattr(cls, "__table__"))
    return tables


def _sqlite_default_literal(value: Any) -> str | None:
    """Python 简单标量 → SQLite DEFAULT 字面量；不可渲染返回 None。

    None 视为「无默认值」而非 ``DEFAULT NULL``（可空列旧行读 NULL 即模型
    语义，无需显式子句）。
    """
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return None


def _column_default_sql(column: Column) -> str | None:
    """模型列可自动迁移的服务端默认值片段；拿不到返回 None。

    优先 ``server_default``（模型显式声明；str 按 SQLAlchemy 语义原样内联，
    引号转义由声明方负责）；否则取 Python 侧常量默认（``Field(default=常量)``
    生成的标量 ColumnDefault）。``default_factory``（callable）无法变成
    服务端默认，返回 None。
    """
    server_default = column.server_default
    if server_default is not None:
        arg = getattr(server_default, "arg", None)
        if isinstance(arg, TextClause):
            return str(arg)
        if isinstance(arg, str):
            return arg
        return _sqlite_default_literal(arg)
    default = column.default
    if default is not None and getattr(default, "is_scalar", False):
        return _sqlite_default_literal(getattr(default, "arg"))
    return None


def _auto_add_column_sql(table: str, column: Column) -> str | None:
    """按模型列定义生成 ``ALTER TABLE … ADD COLUMN``；无法自动迁移返回 None。

    列类型以对 SQLite 方言的编译结果为准（str→VARCHAR、bool→BOOLEAN、
    int→INTEGER、NaiveDatetime→DATETIME、float→FLOAT）。SQLite 约束：
    ADD COLUMN 带 NOT NULL 必须同时给非 NULL 常量默认值——NOT NULL 列
    （如 default_factory 时间的必填列）凑不齐即不可自动迁移，走特例通道。
    """
    default_sql = _column_default_sql(column)
    if not column.nullable and default_sql is None:
        return None
    parts = [
        f"ALTER TABLE {table} ADD COLUMN {column.name}",
        column.type.compile(_SQLITE_DIALECT),
    ]
    if not column.nullable:
        parts.append("NOT NULL")
    if default_sql is not None:
        parts.append(f"DEFAULT {default_sql}")
    return " ".join(parts)


_MIGRATE_COLUMNS: dict[str, dict[str, str]] = {}
"""复杂迁移特例通道（表名 → 列名 → 手写 DDL）。

自动迁移（:func:`_auto_add_column_sql`）已覆盖「模型新增简单列」场景——
给模型加带常量默认或可空的简单列**无需再在此登记**。本表只留自动迁移
不适用的特例：数据回填、类型变更、带子查询的 DDL 等；同一列在此登记时
手写 DDL 优先于自动推导。截至 2026-10-04 为空：原 5 条
（lxns_refresh_token / net_sega_id / net_password / divingfish_sub 为可空
VARCHAR、divingfish_oauth 为 bool NOT NULL DEFAULT 0）已逐条核对，全部
可由自动迁移等价生成，迁入自动路径。
"""


async def _migrate_columns() -> None:
    """旧库补列：create_all 不会修改已存在的表，靠本函数对齐模型列集。

    单事务多表一次遍历：inspect 取本仓各表现有列集后，``_MIGRATE_COLUMNS``
    特例 DDL 优先执行（列名不再出现在模型列集亦可，如回填临时列），其余
    缺失列按模型定义自动生成 ADD COLUMN；已存在的列不重复添加（幂等）。
    自动迁移不可为的缺失列（如 default_factory 时间的 NOT NULL 列）
    log.warning 提醒登记特例通道或调整模型定义，不中断建库。
    """
    tables = _own_tables()
    async with get_engine().begin() as conn:

        def _existing(sync_conn):
            inspector = inspect(sync_conn)
            present = set(inspector.get_table_names())
            return {
                name: (
                    {col["name"] for col in inspector.get_columns(name)}
                    if name in present
                    else None  # 表不存在（create_all 已先行提交建出，防御竞态）
                )
                for name in tables
            }

        schema = await conn.run_sync(_existing)
        for name, existing in schema.items():
            if existing is None:
                continue
            manual = _MIGRATE_COLUMNS.get(name, {})
            for col_name, ddl in manual.items():
                if col_name not in existing:
                    await conn.execute(text(ddl))
            for column in tables[name].columns:
                if column.name in existing or column.name in manual:
                    continue
                ddl = _auto_add_column_sql(name, column)
                if ddl is None:
                    # error 而非 warning：旧库该列将永久缺失，运行期触该列的
                    # SQL 才爆 no such column，建库期就该高优暴露
                    logger.error(
                        "store：列 %s.%s 无法自动迁移（NOT NULL 且无可用的"
                        "服务端默认值，如 default_factory 时间列），请登记"
                        " _MIGRATE_COLUMNS 特例通道或将列改为可空/常量默认",
                        name,
                        column.name,
                    )
                    continue
                await conn.execute(text(ddl))


_DEFAULT_THEME_MIGRATION_KEY = "migrate_default_theme_circle_v1"


async def _normalize_service_preferences() -> None:
    """清掉数据库迁移后可能残留的悬空数据源选择。

    迁移曾在校验失败时清空落雪 Token，却保留 ``service='lxns'``；此后查询会
    把旧选择误当成已绑定落雪。这里把「当前数据源无可用凭据」统一清成空串，
    不自动改选另一个数据源——用户必须显式重新绑定或发送「数据源」选择，
    避免跨源静默换一份成绩。舞萌档案是绑定行的镜像，同步为空；中二档案按
    自己的好友码与站点级凭据分别判定。

    幂等执行：有效选择保持原值，空串不会再次命中条件；以后凭据被迁移或
    人工清理后也能自动回收悬空状态。
    """
    qq_platforms = tuple(sorted(QQ_PLATFORMS))
    qq_marks = ", ".join(f":qq_{i}" for i in range(len(qq_platforms)))
    qq_params = {f"qq_{i}": value for i, value in enumerate(qq_platforms)}
    async with get_engine().begin() as conn:
        bindings = await conn.execute(
            text(
                f"""
                UPDATE user_binding
                SET service = ''
                WHERE service IS NULL
                   OR service NOT IN (:divingfish, :lxns, :net)
                   OR (
                       service = :lxns
                       AND COALESCE(lxns_token, '') = ''
                       AND lxns_friend_code IS NULL
                   )
                   OR (
                       service = :net
                       AND (
                           COALESCE(net_sega_id, '') = ''
                           OR COALESCE(net_password, '') = ''
                       )
                   )
                   OR (
                       service = :divingfish
                       AND platform NOT IN ({qq_marks})
                       AND COALESCE(divingfish_username, '') = ''
                       AND COALESCE(divingfish_import_token, '') = ''
                       AND NOT (
                           divingfish_oauth = 1
                           AND (
                               COALESCE(divingfish_ref, '') <> ''
                               OR COALESCE(divingfish_sub, '') <> ''
                           )
                       )
                   )
                """
            ),
            {
                "divingfish": SERVICE_DIVINGFISH,
                "lxns": SERVICE_LXNS,
                "net": SERVICE_NET,
                **qq_params,
            },
        )
        # 舞萌档案无条件跟随绑定行，清除历史双写漂移。
        await conn.execute(
            text(
                """
                UPDATE user_game_profile
                SET service = COALESCE(
                    (
                        SELECT b.service
                        FROM user_binding AS b
                        WHERE b.platform = user_game_profile.platform
                          AND b.user_id = user_game_profile.user_id
                    ),
                    ''
                )
                WHERE game = :maimai
                """
            ),
            {"maimai": GAME_MAIMAI},
        )
        profiles = await conn.execute(
            text(
                f"""
                UPDATE user_game_profile
                SET service = ''
                WHERE game = :chunithm
                  AND (
                      service IS NULL
                      OR service NOT IN (:divingfish, :lxns)
                      OR (
                          service = :lxns
                          AND lxns_friend_code IS NULL
                          AND COALESCE(
                              (
                                  SELECT b.lxns_token
                                  FROM user_binding AS b
                                  WHERE b.platform = user_game_profile.platform
                                    AND b.user_id = user_game_profile.user_id
                              ),
                              ''
                          ) = ''
                      )
                      OR (
                          service = :divingfish
                          AND platform NOT IN ({qq_marks})
                          AND COALESCE(
                              (
                                  SELECT b.divingfish_username
                                  FROM user_binding AS b
                                  WHERE b.platform = user_game_profile.platform
                                    AND b.user_id = user_game_profile.user_id
                              ),
                              ''
                          ) = ''
                      )
                  )
                """
            ),
            {
                "chunithm": GAME_CHUNITHM,
                "divingfish": SERVICE_DIVINGFISH,
                "lxns": SERVICE_LXNS,
                **qq_params,
            },
        )
    cleared_bindings = int(bindings.rowcount or 0)
    cleared_profiles = int(profiles.rowcount or 0)
    if cleared_bindings or cleared_profiles:
        logger.warning(
            f"store：清除了悬空数据源选择（绑定 {cleared_bindings} 条、"
            f"档案 {cleared_profiles} 条），相关用户需重新绑定或显式选择数据源"
        )


async def _migrate_default_theme_to_circle() -> None:
    """一次性把历史默认主题 ``prism_plus`` 切到 CIRCLE。

    旧模型把默认值直接持久化进两表，无法从数据区分「从未设置」与「显式
    选择 PRiSM PLUS」。2026-12-16 用户要求默认主题切到 CIRCLE，因此以
    kv 标记执行一次全量迁移；迁移后用户再显式选择 PRiSM PLUS 不会被
    后续启动覆盖。
    """
    async with get_engine().begin() as conn:
        migrated = (
            await conn.execute(
                text("SELECT 1 FROM kv_cache WHERE key = :key"),
                {"key": _DEFAULT_THEME_MIGRATION_KEY},
            )
        ).scalar_one_or_none()
        if migrated:
            return
        await conn.execute(
            update(UserBinding)
            .where(col(UserBinding.theme) == "prism_plus")
            .values(theme=DEFAULT_THEME)
        )
        await conn.execute(
            update(UserGameProfile)
            .where(
                col(UserGameProfile.game) == GAME_MAIMAI,
                col(UserGameProfile.theme) == "prism_plus",
            )
            .values(theme=DEFAULT_THEME)
        )
        columns = {
            row[1] for row in await conn.execute(text("PRAGMA table_info(kv_cache)"))
        }
        if "updated_at" in columns:
            await conn.execute(
                text(
                    "INSERT OR IGNORE INTO kv_cache (key, payload, updated_at) "
                    "VALUES (:key, :payload, :updated_at)"
                ),
                {
                    "key": _DEFAULT_THEME_MIGRATION_KEY,
                    "payload": json.dumps(True),
                    "updated_at": datetime.now(),
                },
            )
        else:
            # 极端旧库的 kv_cache 尚未补 updated_at 时，迁移标记仍可写入。
            await conn.execute(
                text(
                    "INSERT OR IGNORE INTO kv_cache (key, payload) "
                    "VALUES (:key, :payload)"
                ),
                {
                    "key": _DEFAULT_THEME_MIGRATION_KEY,
                    "payload": json.dumps(True),
                },
            )


def session() -> AsyncSession:
    """会话上下文（core 内模块与测试统一入口；AsyncSession 本身即异步 CM）。"""
    return AsyncSession(get_engine(), expire_on_commit=False)


async def _delete_row(model: type[SQLModel], *conds: Any) -> bool:
    """「查行 → 删 → 提交」DAO 底座：命中删除返回 True，未命中 False。

    带级联的删除（如 delete_arcade）留在各自函数体内——级联必须与主行
    同一事务提交，不并入本助手。
    """
    async with session() as db:
        row = (await db.exec(select(model).where(*conds))).first()
        if row is None:
            return False
        await db.delete(row)
        await db.commit()
        return True


async def _add_if_absent(model: type[SQLModel], *conds: Any, row: SQLModel) -> bool:
    """「exists → 否则 add」DAO 底座：已存在返回 False，否则写入提交返回 True。

    保持既有先查询后写入的语义，不用 on_conflict_do_nothing（sqlite 方言
    风险最小；唯一约束仍兜底并发双写）。
    """
    async with session() as db:
        exists = (await db.exec(select(model).where(*conds))).first()
        if exists:
            return False
        db.add(row)
        await db.commit()
        return True


# ---------------------------------------------------------------------------
# 通用 CRUD
# ---------------------------------------------------------------------------


async def get_binding(platform: str, user_id: str) -> UserBinding | None:
    async with session() as db:
        return (
            await db.exec(
                select(UserBinding).where(
                    UserBinding.platform == platform, UserBinding.user_id == user_id
                )
            )
        ).first()


async def get_lxns_refreshable_bindings() -> list[UserBinding]:
    """全部持有 refresh_token 的绑定（落雪令牌每日保活任务用）。"""
    async with session() as db:
        return list(
            await db.exec(
                select(UserBinding).where(
                    col(UserBinding.lxns_refresh_token).is_not(None)
                )
            )
        )


async def save_binding(binding: UserBinding) -> None:
    async with session() as db:
        db.add(binding)
        await db.commit()


async def delete_binding(platform: str, user_id: str) -> bool:
    return await _delete_row(
        UserBinding, UserBinding.platform == platform, UserBinding.user_id == user_id
    )


# ---------------------------------------------------------------------------
# 每游戏档案（D6 拆表）：CRUD 仅经 BindingService 消费（子插件禁止直读写库）
# ---------------------------------------------------------------------------


async def get_profile(platform: str, user_id: str, game: str) -> UserGameProfile | None:
    async with session() as db:
        return await _get_profile_in(db, platform, user_id, game)


async def _get_profile_in(
    db: AsyncSession, platform: str, user_id: str, game: str
) -> UserGameProfile | None:
    """会话内档案行读取（:func:`get_profile` 与档案 upsert 共用查询）。"""
    return (
        await db.exec(
            select(UserGameProfile).where(
                UserGameProfile.platform == platform,
                UserGameProfile.user_id == user_id,
                UserGameProfile.game == game,
            )
        )
    ).first()


async def save_profile(profile: UserGameProfile) -> None:
    async with session() as db:
        db.add(profile)
        await db.commit()


async def save_profile_from_binding(
    platform: str, user_id: str, game: str, binding: UserBinding
) -> None:
    """绑定行五字段 → 档案行 upsert（BindingService 双写的档案侧）。

    读-改-写非原子：同一用户并发写档案的窗口内后到者覆盖前到者，与绑定行
    自身的并发语义一致（save_binding 同构），不额外加锁。
    """
    async with session() as db:
        row = await _get_profile_in(db, platform, user_id, game)
        if row is None:
            row = UserGameProfile(
                platform=platform,
                user_id=user_id,
                game=game,
                service=binding.service,
                theme=binding.theme,
                lxns_friend_code=binding.lxns_friend_code,
                net_sega_id=binding.net_sega_id,
                net_password=binding.net_password,
            )
        else:
            row.service = binding.service
            row.theme = binding.theme
            row.lxns_friend_code = binding.lxns_friend_code
            row.net_sega_id = binding.net_sega_id
            row.net_password = binding.net_password
        db.add(row)
        await db.commit()


async def delete_profiles(platform: str, user_id: str) -> int:
    """删除用户全部游戏档案（解绑），返回删除行数。"""
    async with session() as db:
        rows = (
            await db.exec(
                select(UserGameProfile).where(
                    UserGameProfile.platform == platform,
                    UserGameProfile.user_id == user_id,
                )
            )
        ).all()
        for row in rows:
            await db.delete(row)
        await db.commit()
        return len(rows)


async def get_group_switch(group_id: str, feature: str) -> bool | None:
    """返回群级覆盖值；未覆盖返回 None（调用方取 .env 默认值）。"""
    async with session() as db:
        row = (
            await db.exec(
                select(GroupSwitch).where(
                    GroupSwitch.group_id == group_id, GroupSwitch.feature == feature
                )
            )
        ).first()
        return row.enabled if row else None


async def get_switch(group_id: str, feature: str, default: bool) -> bool:
    """生效开关：群级显式覆盖优先，否则取部署级默认值。"""
    override = await get_group_switch(group_id, feature)
    return default if override is None else override


async def set_group_switch(group_id: str, feature: str, enabled: bool) -> None:
    async with session() as db:
        row = (
            await db.exec(
                select(GroupSwitch).where(
                    GroupSwitch.group_id == group_id, GroupSwitch.feature == feature
                )
            )
        ).first()
        if row is None:
            row = GroupSwitch(group_id=group_id, feature=feature, enabled=enabled)
        else:
            row.enabled = enabled
        db.add(row)
        await db.commit()


async def add_local_alias(
    song_id: int,
    alias: str,
    created_by: str,
    *,
    game: str = GAME_MAIMAI,
    propagate: bool = True,
) -> bool:
    """添加本地别名（单游戏写入），重复返回 False。

    **跨游戏共享写入**（D7 拍板项，2026-12-03）：``propagate=True``（默认）时
    经 ``music_work_member`` 查该曲已挂接的其他游戏同曲成员，一并写入对方
    游戏行——「添加本地别名」对已挂接同曲默认双游戏生效。共享写入只单向
    传递（对方写入不再二次传播，防环）；对方曲库未加载（无 member）时仅写
    本游戏行，挂接建立后新加的别名自然可共享（存量别名不回溯补写——挂接
    重算不触发别名迁移，读时继承已覆盖交集曲展示）。
    """
    added = await _add_if_absent(
        LocalAlias,
        col(LocalAlias.game) == game,
        LocalAlias.song_id == song_id,
        LocalAlias.alias == alias,
        row=LocalAlias(game=game, song_id=song_id, alias=alias, created_by=created_by),
    )
    if not (added and propagate):
        return added
    async with session() as db:
        others = (
            await db.exec(
                select(MusicWorkMember).where(
                    col(MusicWorkMember.work_id).in_(
                        select(MusicWorkMember.work_id).where(
                            col(MusicWorkMember.game) == game,
                            col(MusicWorkMember.song_id) == song_id,
                        )
                    ),
                    MusicWorkMember.game != game,
                )
            )
        ).all()
    for member in others:
        await _add_if_absent(
            LocalAlias,
            col(LocalAlias.game) == member.game,
            LocalAlias.song_id == member.song_id,
            LocalAlias.alias == alias,
            row=LocalAlias(
                game=member.game,
                song_id=member.song_id,
                alias=alias,
                created_by=created_by,
            ),
        )
    return added


async def get_local_aliases(game: str = GAME_MAIMAI) -> list[LocalAlias]:
    """读取单游戏的本地别名（舞萌语境的既有调用方经默认参数自动收窄）。"""
    async with session() as db:
        rows = (
            await db.exec(select(LocalAlias).where(col(LocalAlias.game) == game))
        ).all()
        return list(rows)


async def get_utage_kanji() -> dict[int, set[str]]:
    """宴谱汉字映射（根 id → {kanji}）：谱面类型前缀剥离的动态依据。"""
    async with session() as db:
        rows = (
            await db.exec(
                select(SongChart.song_id, SongChart.kanji).where(
                    col(SongChart.kind) == "utage",
                    col(SongChart.kanji).is_not(None),  # type: ignore[arg-type]
                )
            )
        ).all()
    result: dict[int, set[str]] = {}
    for song_id, kanji in rows:
        if kanji:
            result.setdefault(song_id, set()).add(kanji)
    return result


async def save_song_aliases(source: str, items: dict[int, list[str]]) -> None:
    """整源替换远端别名快照（单事务；items 为根 id → 别名列表）。

    远端数据存在同曲完全重复的别名（柚子源实测），入库前按 (song_id, alias)
    精确去重，否则整源写入触发唯一约束整体失败。
    """
    async with session() as db:
        # SQLModel 已弃用 db.execute，delete 一律走 exec
        await db.exec(delete(SongAlias).where(col(SongAlias.source) == source))
        seen: set[tuple[int, str]] = set()
        for song_id, aliases in items.items():
            for alias in aliases:
                if (song_id, alias) in seen:
                    continue
                seen.add((song_id, alias))
                db.add(SongAlias(source=source, song_id=song_id, alias=alias))
        await db.commit()


async def song_image_url(song_id: int) -> str | None:
    """曲绘文件名（otoge-db 官方图名；日服封面在线拉取用），无则 None。"""
    async with session() as db:
        row = (await db.exec(select(SongRow).where(col(SongRow.id) == song_id))).first()
    return row.image_url if row else None


async def song_image_urls(song_ids: list[int]) -> dict[int, str]:
    """批量曲绘文件名映射（仅含**有**文件名的 id；批量补齐封面用）。"""
    unique = list(dict.fromkeys(song_ids))
    if not unique:
        return {}
    async with session() as db:
        rows = (
            await db.exec(
                select(SongRow.id, SongRow.image_url).where(col(SongRow.id).in_(unique))
            )
        ).all()
    return {sid: url for sid, url in rows if url}


async def load_song_aliases(sources: list[str]) -> dict[int, list[str]]:
    """读取若干源的别名快照（根 id → 别名列表）。"""
    async with session() as db:
        rows = (
            await db.exec(select(SongAlias).where(col(SongAlias.source).in_(sources)))
        ).all()
    merged: dict[int, list[str]] = {}
    for row in rows:
        merged.setdefault(row.song_id, []).append(row.alias)
    return merged


async def list_song_titles() -> set[str]:
    """规范表全部曲名（批次补充的 title-diff 候选过滤用）。"""
    async with session() as db:
        rows = (await db.exec(select(SongRow))).all()
    return {row.title for row in rows if row.title}


async def song_kind_index() -> dict[int, tuple[str, frozenset[str]]]:
    """全库歌曲的 (title, 已有谱面组 kind 集)，批次「标题+组类型」差分用。

    返回 ``{song_id: (title, kinds)}``（title 为空的不返回）；kinds 含
    sd/dx/utage 全量，消费方按需取用。谱面组追加候选的判定依据是
    otoge 侧分组字段与这里的 kind 集合做差。
    """
    async with session() as db:
        song_rows = (await db.exec(select(SongRow))).all()
        group_rows = (await db.exec(select(SongSheetGroup))).all()
    kinds: dict[int, set[str]] = {}
    for group in group_rows:
        kinds.setdefault(group.song_id, set()).add(group.kind)
    return {
        row.id: (row.title, frozenset(kinds.get(row.id, ())))
        for row in song_rows
        if row.title
    }


async def song_group_facts(song_ids: list[int]) -> dict[int, dict]:
    """指定曲的标题与 sd/dx 组版本/日期现值（MuNET 批次既有曲校正用）。

    返回 ``{song_id: {"title": str, "groups": {kind: {"version", "date"}}}}``；
    只取 sd/dx（宴组不参与 MuNET 批次校正），库中不存在的曲不返回。
    """
    async with session() as db:
        song_rows = (
            await db.exec(select(SongRow).where(col(SongRow.id).in_(song_ids)))
        ).all()
        group_rows = (
            await db.exec(
                select(SongSheetGroup).where(
                    col(SongSheetGroup.song_id).in_(song_ids),
                    col(SongSheetGroup.kind).in_(("sd", "dx")),
                )
            )
        ).all()
    out: dict[int, dict] = {
        row.id: {"title": row.title, "groups": {}} for row in song_rows
    }
    for group in group_rows:
        if (info := out.get(group.song_id)) is not None:
            info["groups"][group.kind] = {
                "version": group.version,
                "date": group.date,
            }
    return out


async def upsert_song_aliases(source: str, items: dict[int, list[str]]) -> int:
    """增量写入远端别名快照（不整源替换，已存在的 (song_id, alias) 跳过）。

    版本批次补充等小批量写入用；全量走查用 :func:`save_song_aliases` 整源替换。
    返回新写入行数。
    """
    added = 0
    async with session() as db:
        existing = {
            (row.song_id, row.alias)
            for row in (
                await db.exec(select(SongAlias).where(col(SongAlias.source) == source))
            ).all()
        }
        for song_id, aliases in items.items():
            for alias in aliases:
                if (song_id, alias) in existing:
                    continue
                existing.add((song_id, alias))
                db.add(SongAlias(source=source, song_id=song_id, alias=alias))
                added += 1
        await db.commit()
    return added


async def prune_song_aliases(source: str, keep_song_ids: set[int]) -> int:
    """删除某源中 song_id 不在 keep 集内的别名行，返回删除行数。

    断点续走的走查不能整源替换（会裁剪此前各晚增量），改「增量 upsert +
    目标集外清理」达到与远端对齐的等价语义；keep 集 = 本轮走查覆盖的根 id。
    """
    async with session() as db:
        result = await db.exec(
            delete(SongAlias).where(
                col(SongAlias.source) == source,
                col(SongAlias.song_id).not_in(keep_song_ids),
            )
        )
        await db.commit()
    return int(result.rowcount or 0)


async def list_alias_walk_targets() -> list[int]:
    """MuNET 别名全量走查的组级 id 集（升序）。

    MuNET 条目 id 沿官方机台内部 id 编码（§2.2）：SD 组=曲 id、SD+DX 双组曲的
    DX 组=曲 id+10000、**仅 DX 组的曲（无 sd 组）MuNET 直接用曲 id**（如
    パズルリボン DX-only = 1449）。宴谱挂在基曲条目上，无需单独 id。
    """
    async with session() as db:
        songs = (await db.exec(select(SongRow))).all()
        groups = (await db.exec(select(SongSheetGroup))).all()
    kinds: dict[int, set[str]] = {}
    for g in groups:
        kinds.setdefault(g.song_id, set()).add(g.kind)
    targets: set[int] = set()
    for row in songs:
        song_kinds = kinds.get(row.id, set())
        if not song_kinds:
            continue  # 无组歌曲不在 MuNET 上
        targets.add(row.id)  # SD 组 / 仅 DX 组 / 仅宴组都用曲 id
        if "sd" in song_kinds and "dx" in song_kinds:
            targets.add(row.id + DX_ID_OFFSET)  # 双组曲的 DX 组
    return sorted(targets)


async def kv_get(key: str) -> Any | None:
    async with session() as db:
        row = (await db.exec(select(KvCache).where(KvCache.key == key))).first()
        return json.loads(row.payload) if row else None


# ---------------------------------------------------------------------------
# 中二节奏 DAO（融合管线写库与 C1 查询消费；表行转换在 core.chunithm_db）
# ---------------------------------------------------------------------------


async def replace_chu_catalog(
    songs: list["ChuSongRow"], charts: list["ChuChartRow"]
) -> None:
    """单事务整表替换中二规范表（融合产物重建轮调用，对标 songdb State.save）。

    仅在 CN 主源（落雪）拉取成功时调用——主源缺席不整表覆盖，库内现状即
    快照降级。
    """
    async with session() as db:
        await db.exec(delete(ChuChartRow))
        await db.exec(delete(ChuSongRow))
        for row in songs:
            db.add(row)
        for row in charts:
            db.add(row)
        await db.commit()


async def load_chu_catalog() -> tuple[list["ChuSongRow"], list["ChuChartRow"]]:
    """读全量中二规范表（视图物化/指纹冷启动恢复用）。"""
    async with session() as db:
        songs = list((await db.exec(select(ChuSongRow))).all())
        charts = list((await db.exec(select(ChuChartRow))).all())
    return songs, charts


async def save_chu_aliases(source: str, items: dict[int, list[str]]) -> None:
    """整源替换中二远端别名快照（单事务，同 :func:`save_song_aliases` 口径）。"""
    async with session() as db:
        await db.exec(delete(ChuAliasRow).where(col(ChuAliasRow.source) == source))
        seen: set[tuple[int, str]] = set()
        for song_id, aliases in items.items():
            for alias in aliases:
                if (song_id, alias) in seen:
                    continue
                seen.add((song_id, alias))
                db.add(ChuAliasRow(source=source, song_id=song_id, alias=alias))
        await db.commit()


async def load_chu_aliases(sources: list[str]) -> dict[int, list[str]]:
    """读取若干源的中二别名快照（song_id → 别名列表）。"""
    async with session() as db:
        rows = (
            await db.exec(
                select(ChuAliasRow).where(col(ChuAliasRow.source).in_(sources))
            )
        ).all()
    merged: dict[int, list[str]] = {}
    for row in rows:
        merged.setdefault(row.song_id, []).append(row.alias)
    return merged


# ---------------------------------------------------------------------------
# 跨游戏枢纽 DAO（music_work 重算与别名继承消费；写入编排见 core.work）
# ---------------------------------------------------------------------------


async def load_music_work_members(
    game: str | None = None,
) -> list[MusicWorkMember]:
    """读成员挂接（``game=None`` 全量；带 game 过滤单游戏成员）。"""
    async with session() as db:
        stmt = select(MusicWorkMember)
        if game is not None:
            stmt = stmt.where(col(MusicWorkMember.game) == game)
        return list((await db.exec(stmt)).all())


async def list_game_song_entries(game: str) -> list[tuple[int, str, str]]:
    """读单游戏全部曲条目 (id, title, artist)（同曲匹配重算输入）。"""
    model = SongRow if game == GAME_MAIMAI else ChuSongRow
    async with session() as db:
        rows = (await db.exec(select(model.id, model.title, model.artist))).all()
    return [(int(r[0]), str(r[1]), str(r[2])) for r in rows]


async def rebuild_work_tables(
    auto_members: list[MusicWorkMember], work_canonicals: dict[int, tuple[str, str]]
) -> int:
    """单事务重建 auto 挂接（core.work 计算产物落库）。

    删除全部 auto 行与失去成员的孤儿 work 行，插入新 auto 行与 work 行
    （canonical 更新覆盖、已存在的 locked/manual 成员行不动）。返回删除的
    孤儿 work 数。
    """
    async with session() as db:
        members = list((await db.exec(select(MusicWorkMember))).all())
        await db.exec(
            delete(MusicWorkMember).where(col(MusicWorkMember.match_method) == "auto")
        )
        keep_works = {m.work_id for m in members if m.match_method != "auto"}
        keep_works |= {m.work_id for m in auto_members}
        works = list((await db.exec(select(MusicWork))).all())
        for w in works:
            if w.work_id not in keep_works:
                await db.delete(w)
        for member in auto_members:
            db.add(member)
        for work in works:
            if work.work_id in work_canonicals:
                title, artist = work_canonicals[work.work_id]
                work.canonical_title = title
                work.canonical_artist = artist
                work.updated_at = datetime.now()
        for work_id, (title, artist) in work_canonicals.items():
            if all(w.work_id != work_id for w in works):
                db.add(
                    MusicWork(
                        work_id=work_id,
                        canonical_title=title,
                        canonical_artist=artist,
                    )
                )
        await db.commit()
        orphaned = len(works) - len(keep_works)
        return max(orphaned, 0)


async def work_peers_of(game: str, song_id: int) -> list[MusicWorkMember]:
    """该曲所在作品的其他游戏成员（本地别名共享写入与读时继承用）。"""
    async with session() as db:
        return list(
            (
                await db.exec(
                    select(MusicWorkMember).where(
                        col(MusicWorkMember.work_id).in_(
                            select(MusicWorkMember.work_id).where(
                                col(MusicWorkMember.game) == game,
                                col(MusicWorkMember.song_id) == song_id,
                            )
                        ),
                        MusicWorkMember.game != game,
                    )
                )
            ).all()
        )


async def load_alias_excludes(game: str) -> dict[int, set[str]]:
    """读别名继承黑名单（game → {song_id: {alias_norm}}）。"""
    from ..constants import normalize_text

    async with session() as db:
        rows = (
            await db.exec(
                select(WorkAliasExclude).where(col(WorkAliasExclude.game) == game)
            )
        ).all()
    result: dict[int, set[str]] = {}
    for row in rows:
        # 归一算法升级后，存量行的 alias_norm 可能是旧键；原文仍在，
        # 读时重算可避免黑名单静默失效。
        key = normalize_text(row.alias) if row.alias else row.alias_norm
        result.setdefault(row.song_id, set()).add(key)
    return result


async def add_alias_exclude(
    game: str, song_id: int, alias: str, created_by: str = ""
) -> bool:
    """加入继承黑名单（alias_norm 归一入键），重复返回 False。"""
    from ..constants import normalize_text

    norm = normalize_text(alias)
    async with session() as db:
        rows = (
            await db.exec(
                select(WorkAliasExclude).where(
                    WorkAliasExclude.game == game,
                    WorkAliasExclude.song_id == song_id,
                )
            )
        ).all()
        if any(normalize_text(row.alias or row.alias_norm) == norm for row in rows):
            return False
        db.add(
            WorkAliasExclude(
                game=game,
                song_id=song_id,
                alias_norm=norm,
                alias=alias,
                created_by=created_by,
            )
        )
        await db.commit()
        return True


async def remove_alias_exclude(game: str, song_id: int, alias: str) -> bool:
    """移除黑名单（按归一键匹配）。"""
    from ..constants import normalize_text

    norm = normalize_text(alias)
    async with session() as db:
        rows = (
            await db.exec(
                select(WorkAliasExclude).where(
                    WorkAliasExclude.game == game,
                    WorkAliasExclude.song_id == song_id,
                )
            )
        ).all()
        matched = [
            row for row in rows if normalize_text(row.alias or row.alias_norm) == norm
        ]
        if not matched:
            return False
        for row in matched:
            await db.delete(row)
        await db.commit()
        return True


async def kv_set(key: str, payload: Any) -> None:
    data = json.dumps(payload, ensure_ascii=False)
    now = datetime.now()
    async with session() as db:
        # upsert：读后写非原子，同键并发双写后到者会撞主键 IntegrityError
        stmt = sqlite.insert(KvCache).values(key=key, payload=data, updated_at=now)
        stmt = stmt.on_conflict_do_update(
            index_elements=[KvCache.key], set_={"payload": data, "updated_at": now}
        )
        # SQLModel Session.execute() 已 @deprecated（0.0.46 起）；exec() 接受
        # UpdateBase（含 Insert）且不触发弃用告警
        await db.exec(stmt)
        await db.commit()


# ---------------------------------------------------------------------------
# 机厅 CRUD（M6 使用，表结构先统一定义在此）
# ---------------------------------------------------------------------------


async def get_arcade(arcade_id: int) -> Arcade | None:
    async with session() as db:
        return (await db.exec(select(Arcade).where(Arcade.id == arcade_id))).first()


async def get_arcade_by_ids(ids: list[int]) -> list[Arcade]:
    """按 id 批量取机厅（保持入参顺序，缺失跳过）。"""
    if not ids:
        return []
    async with session() as db:
        rows = list(
            (await db.exec(select(Arcade).where(col(Arcade.id).in_(ids)))).all()
        )
    by_id = {a.id: a for a in rows}
    return [by_id[i] for i in ids if i in by_id]


async def get_arcades_by_name(keyword: str) -> list[Arcade]:
    """按名称/地址/别称模糊查找机厅（名称/地址/别称均走 SQL LIKE）。"""
    # 用户输入面：转义 LIKE 通配符（% _ \），否则单输 % 命中全表
    kw = keyword.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    async with session() as db:
        rows = list(
            (
                await db.exec(
                    select(Arcade).where(
                        or_(
                            col(Arcade.name).ilike(f"%{kw}%", escape="\\"),
                            col(Arcade.address).ilike(f"%{kw}%", escape="\\"),
                        )
                    )
                )
            ).all()
        )
        alias_rows = list(
            (
                await db.exec(
                    select(ArcadeAlias).where(
                        col(ArcadeAlias.alias).ilike(f"%{kw}%", escape="\\")
                    )
                )
            ).all()
        )
        if alias_rows:
            seen = {r.id for r in rows}
            extra_ids = [a.arcade_id for a in alias_rows if a.arcade_id not in seen]
            if extra_ids:
                rows += list(
                    (
                        await db.exec(
                            select(Arcade).where(col(Arcade.id).in_(extra_ids))
                        )
                    ).all()
                )
    return rows


async def get_all_arcades() -> list[Arcade]:
    async with session() as db:
        return list((await db.exec(select(Arcade))).all())


async def save_arcade(arcade: Arcade) -> None:
    async with session() as db:
        db.add(arcade)
        await db.commit()


async def update_arcade_count(
    arcade_id: int,
    field: str,
    mode: str,
    amount: int,
    *,
    updated_by: str | None = None,
    touch: bool = True,
) -> int | None:
    """原子更新机厅排卡人数/机台数，返回更新后的值（行不存在返回 None）。

    「+1」类高频打卡走**相对增量**单语句 UPDATE，而非读快照→内存算→整行
    回写——后者的并发窗口里两人同时 +1 会各写同一个值（丢更新），整行回写
    还会顺带覆盖其它列的并发变更。``mode``：inc（钳下限 0 前的相对加）、
    dec（下限钳 0 的相对减）、set（绝对值；并发下最后写入者胜，语义自洽）。
    SQLite ≥3.35 支持单语句 RETURNING（Python 3.12 自带的 sqlite3 均满足）。

    ``updated_by``/``touch``：默认记录操作人与时间；传 None/False 可只改数值
    （如管理侧改机台数不产生「最近上报人」语义）。
    """
    fields_map = {"person": Arcade.person, "machines": Arcade.machines}
    if field not in fields_map:
        raise ValueError(f"未知更新字段：{field}")
    column = col(fields_map[field])
    if mode == "inc":
        expr = column + amount
    elif mode == "dec":
        expr = func.max(column - amount, 0)
    elif mode == "set":
        expr = amount
    else:
        raise ValueError(f"未知更新模式：{mode}")
    values: dict[str, Any] = {field: expr}
    if updated_by is not None:
        values["updated_by"] = updated_by
    if touch:
        values["updated_at"] = datetime.now()
    async with session() as db:
        # db.exec 对 UPDATE…RETURNING 返回 Row 元组（SQLModel 的 exec 是
        # select 语义的薄封装），取首列；不用 db.execute 是为免全库唯二
        # 触发 SQLModel 的「请用 exec」弃用告警
        row = (
            await db.exec(
                update(Arcade)
                .where(col(Arcade.id) == arcade_id)
                .values(**values)
                .returning(column)
            )
        ).first()
        await db.commit()
    return row[0] if row is not None else None


async def upsert_arcades(arcades: list["Arcade"]) -> None:
    """按主键批量覆盖（华立官方同步用；单事务，保留本地字段）。

    存量行一次 ``in_()`` 取回建 dict——华立全量同步上千机厅，逐行 SELECT 是 N+1。
    """
    async with session() as db:
        ids = [arcade.id for arcade in arcades]
        existing: dict[int, Arcade] = {}
        if ids:
            rows = (await db.exec(select(Arcade).where(col(Arcade.id).in_(ids)))).all()
            existing = {row.id: row for row in rows}
        for arcade in arcades:
            row = existing.get(arcade.id)
            if row:
                arcade.is_custom = row.is_custom
                arcade.person = row.person
                arcade.updated_by = row.updated_by
                arcade.updated_at = row.updated_at
                await db.delete(row)
            db.add(arcade)
        await db.commit()


async def delete_arcade(arcade_id: int) -> bool:
    async with session() as db:
        row = (await db.exec(select(Arcade).where(Arcade.id == arcade_id))).first()
        if row is None:
            return False
        await db.delete(row)
        for sub in (
            await db.exec(
                select(ArcadeSubscription).where(
                    ArcadeSubscription.arcade_id == arcade_id
                )
            )
        ).all():
            await db.delete(sub)
        for al in (
            await db.exec(select(ArcadeAlias).where(ArcadeAlias.arcade_id == arcade_id))
        ).all():
            await db.delete(al)
        await db.commit()
        return True


async def remove_arcade_alias_by_name(alias: str) -> bool:
    return await _delete_row(ArcadeAlias, ArcadeAlias.alias == alias)


async def get_arcade_aliases_by_ids(arcade_ids: set[int]) -> list[ArcadeAlias]:
    """按机厅 id 集合取别名（订阅列表匹配用，免全表拉取后 Python 过滤）。"""
    if not arcade_ids:
        return []
    async with session() as db:
        return list(
            (
                await db.exec(
                    select(ArcadeAlias).where(
                        col(ArcadeAlias.arcade_id).in_(arcade_ids)
                    )
                )
            ).all()
        )


async def add_arcade_alias(arcade_id: int, alias: str) -> bool:
    return await _add_if_absent(
        ArcadeAlias,
        ArcadeAlias.alias == alias,
        row=ArcadeAlias(arcade_id=arcade_id, alias=alias),
    )


async def get_subscriptions(group_id: str) -> list[int]:
    async with session() as db:
        rows = (
            await db.exec(
                select(ArcadeSubscription).where(
                    ArcadeSubscription.group_id == group_id
                )
            )
        ).all()
        return [r.arcade_id for r in rows]


async def subscribe(group_id: str, arcade_id: int) -> None:
    await _add_if_absent(
        ArcadeSubscription,
        ArcadeSubscription.group_id == group_id,
        ArcadeSubscription.arcade_id == arcade_id,
        row=ArcadeSubscription(group_id=group_id, arcade_id=arcade_id),
    )


async def unsubscribe(group_id: str, arcade_id: int) -> None:
    await _delete_row(
        ArcadeSubscription,
        ArcadeSubscription.group_id == group_id,
        ArcadeSubscription.arcade_id == arcade_id,
    )


async def reset_all_persons(operator: str = "自动清零") -> int:
    """全部机厅排卡人数清零（每日 4 点同步后调用），返回受影响机厅数。"""
    async with session() as db:
        result = await db.exec(
            update(Arcade).values(
                person=0, updated_by=operator, updated_at=datetime.now()
            )
        )
        await db.commit()
        return result.rowcount


async def add_count_log(
    arcade_id: int, delta: int, machines: int, operator_id: str
) -> None:
    async with session() as db:
        db.add(
            ArcadeCountLog(
                arcade_id=arcade_id,
                delta=delta,
                machines=machines,
                operator_id=operator_id,
            )
        )
        await db.commit()
