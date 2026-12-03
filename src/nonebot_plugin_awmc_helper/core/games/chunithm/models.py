"""中二节奏落雪 API 形态模型（对照 Rikka ``_schema.py`` 与落雪 payload 实测，
勿自造字段语义）。

两族模型：

- **API 模型**（本文件）：落雪 payload 1:1 形态（``ChuSong``/``ChuChart``/
  ``ChuScore``/``ChuPlayer``/``ChuBests``/``ChuTrophy``/``ChuCollection``）——
  客户端反序列化产物与运行时视图物化形态（CN 视图 = 落雪口径字段）；
- **表行中间结构**（:mod:`.fusion`）：规范表行语义（CN/JP 双轨字段），由融合
  管线产出、core 侧胶水逐字段转 SQLModel 行——本模块不含存储形态。

payload 实测口径（2026-12-03，落雪 ``song/list?notes=true`` 1466 曲 / 5790 谱面）：

- 曲级可选键：``rights``(102 曲)/``map``(67)/``locked``(76)；``disabled`` 当前
  无曲携带（模型保留默认 False，防上游将来启用）；
- 谱面级可选键：WE 谱专属 ``origin_id``/``kanji``/``star``（52 谱全量携带，
  ``origin_id`` 即原曲 id——WE 归原曲展示的依据）；
- WE 谱 ``level="0"``/``level_value=0``（WE 无标级定数，源值原样保留）。
"""

from pydantic import Field, BaseModel

from .enums import (
    ChuRankType,
    ChuClearType,
    ChuDifficulty,
    ChuFullChainType,
    ChuFullComboType,
)


class ChuNotes(BaseModel):
    """谱面物量（落雪 ``notes``：六分项，``total`` = 五分项合计）。"""

    total: int
    tap: int
    hold: int
    slide: int
    air: int
    flick: int


class ChuChart(BaseModel):
    """中二谱面（落雪 ``difficulties[]`` 条目）。"""

    difficulty: ChuDifficulty
    level: str
    """标级串（WE 为 ``"0"``）。"""
    level_value: float
    """定数（WE 为 0，语义上无定数）。"""
    note_designer: str
    """谱师（落雪 BAS/ADV 也有谱师，与舞萌不同）。"""
    version: int
    """CN 批次版本码（落雪数字码，区服双轨之 CN 侧，D12）。"""
    release_date: str | None = None
    """国服上线日（落雪 ``YYYY-MM-DD``）。"""
    notes: ChuNotes | None = None
    origin_id: int | None = None
    """WE 谱专属：归原曲展示的原曲 id（非 WE 谱为 None）。"""
    kanji: str | None = None
    """WE 谱专属：谱面汉字（如「狂」）。"""
    star: int | None = None
    """WE 谱专属：星级。"""

    @property
    def is_we(self) -> bool:
        return self.difficulty == ChuDifficulty.WORLDS_END


class ChuSong(BaseModel):
    """中二曲目（落雪 ``song/list`` 条目 = CN 视图物化形态）。"""

    id: int
    """官方曲目 id（落雪与 otoge-db 同 id 空间，2026-12-03 id join 交集 1458 实测）。"""
    title: str
    artist: str
    genre: str
    """分类（落雪中文译名：原创/音击舞萌/彩绿/东方Project/niconico/流行 & 动漫/
    其他游戏 七类）。"""
    bpm: int | str
    """BPM（落雪 int，01 式 str 兼容）。"""
    version: int
    """CN 批次版本码（落雪数字码）。"""
    release_date: str | None = None
    """国服上线日。"""
    rights: str | None = None
    map: str | None = None
    locked: bool = False
    """落雪 ``locked``：B50 不可入（活动限定等）。"""
    disabled: bool = False
    """落雪 ``disabled``（当前 payload 无曲携带，保留字段防上游启用）。"""
    difficulties: list[ChuChart] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 玩家成绩族（C2 查分链路消费；模型本期定稿，对照 Rikka ``_schema.py``）
# ---------------------------------------------------------------------------


class ChuScore(BaseModel):
    """中二游玩成绩（落雪 bests/scores/recents 条目）。"""

    id: int
    """曲目 id（落雪 payload ``id``；WE 谱成绩的 id 语义随落雪口径）。"""
    level_index: int
    """难度（落雪 ``level_index`` 0–5，等价 :class:`ChuDifficulty`）。"""
    score: int
    """达成率×10000（1000000 = 100%）。"""
    rating: float | None = None
    over_power: float | None = None
    clear: ChuClearType | None = None
    full_combo: ChuFullComboType | None = None
    full_chain: ChuFullChainType | None = None
    rank: ChuRankType | None = None
    song_name: str | None = None
    """曲名（bests/scores 响应附带；纯成绩列表可能缺省）。"""
    level: str | None = None
    """标级串（同上，响应附带）。"""
    play_time: str | None = None
    upload_time: str | None = None
    last_played_time: str | None = None


class ChuBests(BaseModel):
    """玩家 Rating 构成：Best 30 + Selection 10 + New 20（落雪 ``bests`` 端点）。"""

    bests: list[ChuScore] = Field(default_factory=list)
    """旧曲 Best 30。"""
    selections: list[ChuScore] = Field(default_factory=list)
    """旧曲 Selection 10（候选评分对象曲）。"""
    new_bests: list[ChuScore] = Field(default_factory=list)
    """当前版本 New Best 20。"""

    @property
    def rating(self) -> float:
        """三池合计 Rating（浮点和；展示取整由调用方决定）。"""
        pool = self.bests + self.selections + self.new_bests
        return sum(s.rating or 0.0 for s in pool)


class ChuCollection(BaseModel):
    """收藏品引用（玩家当前装备的称号/角色/名牌/地图图标）。"""

    id: int
    name: str
    color: str | None = None
    level: int | None = None


class ChuClassEmblem(BaseModel):
    """CLASS 勋章（缎带 base + 勋章 medal 两件套）。"""

    base: int = 0
    medal: int = 0


class ChuPlayer(BaseModel):
    """中二玩家信息（落雪 ``player/{friend_code}`` / 个人 API 玩家端点）。"""

    name: str
    rating: float
    friend_code: int
    level: int = 0
    class_emblem: ChuClassEmblem = Field(default_factory=ChuClassEmblem)
    reborn_count: int = 0
    """转生次数。"""
    over_power: float = 0.0
    over_power_progress: float = 0.0
    currency: int = 0
    total_currency: int = 0
    total_play_count: int = 0
    trophy: ChuCollection | None = None
    character: ChuCollection | None = None
    name_plate: ChuCollection | None = None
    map_icon: ChuCollection | None = None
    upload_time: str | None = None
    """数据同步时间。"""


class ChuTrophyRequired(BaseModel):
    """称号达成条件（落雪结构化 ``required``，5,620 称号中 3,925 个携带）。"""

    difficulties: list[int] | None = None
    rank: str | None = None
    full_combo: str | None = None
    full_chain: str | None = None
    songs: list["ChuTrophyRequiredSong"] | None = None


class ChuTrophyRequiredSong(BaseModel):
    """称号条件歌曲。"""

    id: int
    title: str


class ChuTrophy(BaseModel):
    """称号（落雪 ``trophy/list``）。"""

    id: int
    name: str
    color: str = "normal"
    """已知值域 normal/bronze/silver/gold/platina/rainbow/staff/ongeki/maimai；
    开放 str（上游可能追加新色，反序列化不设 Literal 卡死）。"""
    description: str | None = None
    required: list[ChuTrophyRequired] | None = None


class ChuCharacter(BaseModel):
    """角色（落雪 ``character/list``）。"""

    id: int
    name: str
    description: str | None = None


class ChuPlate(BaseModel):
    """名牌（落雪 ``plate/list``）。"""

    id: int
    name: str
    description: str | None = None


class ChuIcon(BaseModel):
    """地图图标（落雪 ``icon/list``）。"""

    id: int
    name: str
    description: str | None = None


class ChuRatingTrend(BaseModel):
    """Rating 趋势（落雪 ``trend`` 端点，C3 消费）。"""

    rating: float
    bests_rating: float
    selections_rating: float
    recents_rating: float | None = None
    new_bests_rating: float | None = None
    date: str | None = None


# 枚举值域再导出（包外统一从 models 取，与 Rikka 组织对齐）
__all__ = [
    "ChuBests",
    "ChuCharacter",
    "ChuChart",
    "ChuClassEmblem",
    "ChuClearType",
    "ChuCollection",
    "ChuDifficulty",
    "ChuFullChainType",
    "ChuFullComboType",
    "ChuIcon",
    "ChuNotes",
    "ChuPlate",
    "ChuPlayer",
    "ChuRankType",
    "ChuRatingTrend",
    "ChuScore",
    "ChuSong",
    "ChuTrophy",
    "ChuTrophyRequired",
    "ChuTrophyRequiredSong",
]
