"""CHUNITHM 关闭 Stage 后的 Field、音符与长条渲染。

渲染器直接执行资源包中的公开 shader，并使用参考页的固定 play camera。这里刻意
不读取 Stage 索引；世界坐标、轨道、Wall、Mask、divider 与音符均来自主 pack。
"""

from __future__ import annotations

import math
import random
from typing import Any
from pathlib import Path
from dataclasses import dataclass
from collections.abc import Mapping, Iterable
from typing_extensions import Self

import numpy as np

from .hud import HudOverlay, HudChartInfo
from .pack import Pack, Ktx2Image, PackFormatError, parse_ktx2
from .scene import read_mesh
from .resources import EngineAssets
from ...games.chunithm.chart_preview.lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuSegment,
    LxchuAirSlide,
    LxchuObjectKind,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    MUSIC_PADDING_SECONDS,
    LxchuLifecycle,
    LxchuJudgeComponent,
)

NOTE_CAMERA_SQUARE = np.array(
    [
        4.086851119995117,
        0,
        0,
        0,
        0,
        3.9319334030151367,
        -1.1145637035369873,
        -175.0793914794922,
        0,
        -0.27290138602256775,
        -0.9627354741096497,
        56.915069580078125,
        0,
        -0.27271944284439087,
        -0.9620936512947083,
        57.87712860107422,
    ],
    dtype="f4",
)

_TAP_MODELS = (81, 80, 79, 78, 77, 76, 75, 74, 73, 72, 71, 70, 69, 68, 67, 66)
_TAP_ALT0_MODELS = (
    97,
    96,
    95,
    94,
    93,
    92,
    91,
    90,
    89,
    88,
    87,
    86,
    85,
    84,
    83,
    82,
)
_TAP_ALT1_MODELS = (
    113,
    112,
    111,
    110,
    109,
    108,
    107,
    106,
    105,
    104,
    103,
    102,
    101,
    100,
    99,
    98,
)
_FLICK_MODELS = (
    129,
    128,
    127,
    126,
    125,
    124,
    123,
    122,
    121,
    120,
    119,
    118,
    117,
    116,
    115,
    114,
)
_MINE_MODELS = (
    145,
    144,
    143,
    142,
    141,
    140,
    139,
    138,
    137,
    136,
    135,
    134,
    133,
    132,
    131,
    130,
)
_HOLD_HEAD_MODELS = (
    49,
    48,
    47,
    46,
    45,
    44,
    43,
    42,
    41,
    40,
    39,
    38,
    37,
    36,
    35,
    34,
)
_HOLD_TAIL_MODELS = (
    65,
    64,
    63,
    62,
    61,
    60,
    59,
    58,
    57,
    56,
    55,
    54,
    53,
    52,
    51,
    50,
)
_HOLD_TAIL_AIR_MODELS = (
    289,
    288,
    287,
    286,
    285,
    284,
    283,
    282,
    281,
    280,
    279,
    278,
    277,
    276,
    275,
    274,
)
_SLIDE_HEAD_MODELS = (
    17,
    16,
    15,
    14,
    13,
    12,
    11,
    10,
    9,
    8,
    7,
    6,
    5,
    4,
    3,
    2,
)
_SLIDE_JOINT_MODELS = (
    33,
    32,
    31,
    30,
    29,
    28,
    27,
    26,
    25,
    24,
    23,
    22,
    21,
    20,
    19,
    18,
)
_CRUSH_HEAD_MODELS = (
    305,
    304,
    303,
    302,
    301,
    300,
    299,
    298,
    297,
    296,
    295,
    294,
    293,
    292,
    291,
    290,
)
_CRUSH_FIRST_MODELS = (
    407,
    406,
    405,
    404,
    403,
    402,
    401,
    400,
    399,
    398,
    397,
    396,
    395,
    394,
    393,
    392,
)
_CRUSH_REST_MODELS = (
    389,
    388,
    387,
    386,
    385,
    384,
    383,
    382,
    381,
    380,
    379,
    378,
    377,
    376,
    375,
    374,
)
_AIR_MODELS = (
    161,
    160,
    159,
    158,
    157,
    156,
    155,
    154,
    153,
    152,
    151,
    150,
    149,
    148,
    147,
    146,
    177,
    176,
    175,
    174,
    173,
    172,
    171,
    170,
    169,
    168,
    167,
    166,
    165,
    164,
    163,
    162,
    177,
    176,
    175,
    174,
    173,
    172,
    171,
    170,
    169,
    168,
    167,
    166,
    165,
    164,
    163,
    162,
    193,
    192,
    191,
    190,
    189,
    188,
    187,
    186,
    185,
    184,
    183,
    182,
    181,
    180,
    179,
    178,
    209,
    208,
    207,
    206,
    205,
    204,
    203,
    202,
    201,
    200,
    199,
    198,
    197,
    196,
    195,
    194,
    209,
    208,
    207,
    206,
    205,
    204,
    203,
    202,
    201,
    200,
    199,
    198,
    197,
    196,
    195,
    194,
)
_AIR_DIRECTION = {
    "up": 0,
    "upright": 1,
    "upleft": 2,
    "down": 3,
    "downright": 4,
    "downleft": 5,
}
# 落雪关闭 Stage 后仍保留 field 自己的调色：divider 第 5 项为紫红色，barline
# 第 0 项为金黄色。Stage 只负责覆盖这一默认 theme，不参与我们的离线资源集。
_NO_STAGE_DIVIDER_COLOR = 5
_NO_STAGE_BARLINE_COLOR = 0
_WALL_DEFAULT_RAW_ID = 0

_BAND_VERTEX = """
#version 300 es
in vec3 aPosition;
in vec2 aUv;
uniform mat4 uViewProjection;
out vec2 vUv;
void main() {
    vUv = aUv;
    gl_Position = uViewProjection * vec4(aPosition, 1.0);
}
"""
_BAND_FRAGMENT = """
#version 300 es
precision highp float;
uniform sampler2D uTexture0;
uniform vec4 uColorNear;
uniform vec4 uColorFar;
in vec2 vUv;
out vec4 color;
void main() {
    vec4 texel = texture(uTexture0, vUv);
    vec4 tint = mix(uColorNear, uColorFar, vUv.y);
    color = vec4(tint.rgb, texel.a * tint.a);
}
"""


def camera_view_projection(width: int, height: int) -> np.ndarray:
    """参考页的 play camera；仅宽屏时缩放 x，与页面逐位一致到 float32。"""
    matrix = NOTE_CAMERA_SQUARE.copy()
    if width > height:
        matrix[0] = np.float32(matrix[0] / np.float32(width / height))
    return matrix


def lane_position(lane: int, width: int) -> float:
    """16 分割 lane 的模型中心，保持参考实现的 float32 运算顺序。"""
    lane_f = np.float32(lane)
    return float(
        np.float32(
            np.float32(np.float32(lane_f - 8) + np.float32(lane_f - 8))
            + np.float32(
                np.float32(np.float32(lane_f + np.float32(width)) - 8)
                + np.float32(np.float32(lane_f + np.float32(width)) - 8)
            )
        )
    )


def depth_at(note_ms: float, now_ms: float, speed: float = 6.4) -> float:
    """默认无 display offset 时的判定线深度。"""
    frame_delta = np.float32(np.float32(note_ms) - np.float32(now_ms)) * np.float32(
        0.06
    )
    value = np.float32(np.float32(np.float32(1.5) * frame_delta) * np.float32(speed))
    return float(np.float32(-65.0 - value))


def _width_index(width: int) -> int:
    return max(0, min(15, width - 1))


def _model_for_note(
    note: LxchuNote,
    *,
    variant: bool = False,
    alternate: bool = False,
    tail: bool = False,
) -> int:
    index = _width_index(note.width)
    tap_models = (
        _TAP_ALT1_MODELS
        if alternate and variant
        else _TAP_ALT0_MODELS
        if variant
        else _TAP_MODELS
    )
    if note.kind is LxchuObjectKind.TAP:
        return tap_models[index]
    if note.kind is LxchuObjectKind.FLICK:
        return _FLICK_MODELS[index]
    if note.kind is LxchuObjectKind.MINE:
        return _MINE_MODELS[index]
    if note.kind is LxchuObjectKind.HOLD:
        if variant:
            return tap_models[index]
        if tail:
            return (_HOLD_TAIL_AIR_MODELS if note.attachments else _HOLD_TAIL_MODELS)[
                index
            ]
        return _HOLD_HEAD_MODELS[index]
    if note.kind is LxchuObjectKind.CRUSH:
        return _CRUSH_HEAD_MODELS[index]
    if variant:
        return tap_models[index]
    return _SLIDE_HEAD_MODELS[index]


def _note_model_flags(notes: Iterable[LxchuNote]) -> tuple[tuple[bool, ...], ...]:
    """复刻 EX tap/hold/slide 的模型变体与同位置 alternate 选择。"""
    variant: list[bool] = []
    alternate: list[bool] = []
    seen: set[tuple[int, int, int]] = set()
    for note in notes:
        marked = (
            note.kind
            in {
                LxchuObjectKind.TAP,
                LxchuObjectKind.HOLD,
                LxchuObjectKind.SLIDE,
            }
            and note.ex_effect is not None
        )
        key = (note.start_tick, note.lane, note.width)
        variant.append(marked)
        alternate.append(marked and key in seen)
        if marked:
            seen.add(key)
    return tuple(variant), tuple(alternate)


def _air_model(direction: str, width: int) -> int:
    direction_index = _AIR_DIRECTION.get(direction, 0)
    return _AIR_MODELS[direction_index * 16 + _width_index(width)]


def _texture_key(name: str) -> str:
    return f"tex/{name}/rgba8"


def _world_matrix(
    x: float, y: float, z: float, sx: float, sy: float, sz: float
) -> np.ndarray:
    return np.array(
        [
            [sx, 0.0, 0.0, x],
            [0.0, sy, 0.0, y],
            [0.0, 0.0, sz, z],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype="f4",
    )


def _affine_matrix(values: Iterable[float]) -> np.ndarray:
    values = tuple(values)
    if len(values) != 12:
        return np.eye(4, dtype="f4")
    return np.array(
        [
            [values[0], values[1], values[2], values[3]],
            [values[4], values[5], values[6], values[7]],
            [values[8], values[9], values[10], values[11]],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype="f4",
    )


@dataclass(slots=True)
class _UploadedMesh:
    vao: Any
    buffers: tuple[Any, ...]
    index_count: int
    index_type: str


@dataclass(slots=True)
class _Drawable:
    program: Any
    mesh: _UploadedMesh
    texture: Any | None
    uniforms: Mapping[str, Any]
    world: np.ndarray
    color: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0)


class ChunithmGlRenderer:
    """一个线程独占的 headless GL 渲染器。"""

    def __init__(
        self,
        assets: EngineAssets,
        score: LxchuScore,
        *,
        width: int = 1280,
        height: int = 720,
        backend: str = "egl",
        hud_chart: HudChartInfo | None = None,
        jacket: bytes | None = None,
        font_path: Path | None = None,
    ) -> None:
        try:
            import moderngl
        except ImportError as exc:
            raise RuntimeError("中二动态谱面需要安装 moderngl") from exc
        if width <= 0 or height <= 0:
            raise ValueError("画布尺寸必须为正")
        self._mgl = moderngl
        self.assets = assets
        self.score = score
        self.width = width
        self.height = height
        self.ctx = moderngl.create_context(
            standalone=True,
            backend=backend,  # type: ignore[arg-type]
        )
        self._owned: list[Any] = []
        try:
            self.ctx.enable(moderngl.BLEND | moderngl.DEPTH_TEST)
            self.ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
            self.ctx.depth_func = "<="
            self.fbo = self.ctx.simple_framebuffer(
                (width, height), components=4, samples=0
            )
            self._owned.append(self.fbo)
            self._programs: dict[str, Any] = {}
            self._textures: dict[str, Any] = {}
            self._meshes: dict[tuple[str, str], _UploadedMesh] = {}
            self._upload_textures()
            self._field_programs()
            self._band_program = self.ctx.program(
                vertex_shader=_BAND_VERTEX,
                fragment_shader=_BAND_FRAGMENT,
            )
            self._owned.append(self._band_program)
            self._vp = camera_view_projection(width, height)
            self._vp_upload = np.ascontiguousarray(self._vp.reshape(4, 4).T)
            self._hud = (
                HudOverlay(
                    assets.hud,
                    hud_chart,
                    jacket=jacket,
                    font_path=font_path,
                    width=width,
                    height=height,
                )
                if hud_chart is not None
                else None
            )
            self._hud_score = 0
            self._hud_combo = 0
            self._effect_font_path = font_path
            self._lifecycle = LxchuLifecycle(score)
            self._judgments = self._lifecycle.judgments
            self._note_variant, self._note_alternate = _note_model_flags(score.notes)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        for resource in reversed(self._owned):
            try:
                resource.release()
            except Exception:
                pass
        self._owned.clear()
        try:
            self.ctx.release()
        except Exception:
            pass

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _upload_textures(self) -> None:
        for entry in self.assets.textures.entries.values():
            if entry.kind != "texture":
                continue
            try:
                image = parse_ktx2(self.assets.textures.read(entry.name))
                self._textures[entry.name] = self._upload_ktx2(image)
            except (PackFormatError, ValueError):
                # 桌面端 BC 纹理不会进入 rgba8 档；该项仍保留明确失败点。
                continue

    def _upload_ktx2(self, image: Ktx2Image) -> Any:
        if image.faces != 1:
            raise ValueError("动态谱面不支持 cubemap 纹理")
        if image.vk_format != 37:
            raise ValueError(f"不支持 KTX2 vkFormat {image.vk_format}")
        texture = self.ctx.texture(
            (image.width, image.height),
            4,
            dtype="f1",
        )
        self._owned.append(texture)
        data = image.read_level(0)
        expected = image.width * image.height * 4
        if len(data) != expected:
            raise ValueError(f"KTX2 基级大小不匹配：{len(data)} != {expected}")
        texture.write(data)
        texture.build_mipmaps()
        texture.filter = self._mgl.LINEAR_MIPMAP_LINEAR, self._mgl.LINEAR
        texture.repeat_x = False
        texture.repeat_y = False
        return texture

    def _texture(self, name: str) -> Any:
        try:
            return self._textures[_texture_key(name)]
        except KeyError as exc:
            raise RuntimeError(f"缺少纹理 {name}") from exc

    def _program(self, name: str, pack: Pack | None = None) -> Any:
        if name in self._programs:
            return self._programs[name]
        source_pack = pack or self.assets.main
        entry = source_pack.entries.get(f"shader/{name}")
        if entry is None:
            entry = source_pack.entries.get(f"field/shader/{name}")
        if entry is None:
            raise RuntimeError(f"缺少 shader {name}")
        vertex, fragment = source_pack.read(entry.name).split(b"\0", 1)
        program = self.ctx.program(
            vertex_shader=vertex.decode(),
            fragment_shader=fragment.decode(),
        )
        self._programs[name] = program
        self._owned.append(program)
        return program

    def _field_programs(self) -> None:
        for name in (
            "track",
            "wall",
            "80bd236c_1e297a2e",
            "8922abef_8d4b65cb",
        ):
            if self.assets.main.entries.get(f"field/shader/{name}"):
                self._program(name)

    def _mesh(self, name: str, program: Any) -> _UploadedMesh:
        key = (name, str(program))
        known = self._meshes.get(key)
        if known:
            return known
        mesh = read_mesh(self.assets.main, name)
        buffers: list[Any] = []
        content: list[tuple[Any, str, str]] = []
        for attr_name, attr in mesh.attributes.items():
            location = _attribute_location(program, attr_name)
            if location < 0:
                continue
            if (
                attr_name == "aColor"
                and mesh.layout is not None
                and "color" in mesh.layout
                and mesh.stride is not None
            ):
                color = np.ndarray(
                    shape=(mesh.vertex_count, 4),
                    dtype="u1",
                    buffer=mesh.vertex_data,
                    offset=attr.offset,
                    strides=(mesh.stride, 1),
                )
                data = np.ascontiguousarray(color.astype("f4") / 255.0)
            else:
                data = np.ascontiguousarray(mesh.attribute(attr_name).astype("f4"))
            buffer = self.ctx.buffer(data.tobytes())
            buffers.append(buffer)
            content.append((buffer, f"{attr.size}f", attr_name))
        index_dtype = "<u2" if mesh.index_type == "u16" else "<u4"
        index_data = np.ascontiguousarray(mesh.indices().astype(index_dtype))
        index_buffer = self.ctx.buffer(index_data.tobytes())
        buffers.append(index_buffer)
        vao = self.ctx.vertex_array(
            program,
            content,
            index_buffer=index_buffer,
            index_element_size=2 if mesh.index_type == "u16" else 4,
        )
        uploaded = _UploadedMesh(
            vao=vao,
            buffers=tuple(buffers),
            index_count=mesh.index_count,
            index_type=mesh.index_type,
        )
        self._owned.extend([vao, *buffers])
        self._meshes[key] = uploaded
        return uploaded

    def _uniform_matrix(self, program: Any, name: str, matrix: np.ndarray) -> None:
        uniform = program.get(name, None)
        if uniform is None:
            return
        uniform.write(np.ascontiguousarray(matrix.reshape(4, 4).T).tobytes())

    def _set_uniform(self, program: Any, name: str, value: object) -> None:
        uniform = program.get(name, None)
        if uniform is None:
            return
        if hasattr(uniform, "value"):
            try:
                uniform.value = value
            except (TypeError, ValueError):
                pass

    def _apply_material_uniforms(
        self, program: Any, uniforms: Mapping[str, Any]
    ) -> None:
        for name, raw in uniforms.items():
            if not isinstance(raw, Mapping):
                continue
            value = raw.get("value")
            if name in {"uTexture0", "uTexture1", "uTexture2"}:
                continue
            self._set_uniform(program, name, value)
        if "uUvOffsetScale" not in uniforms:
            self._set_uniform(program, "uUvOffsetScale", (0.0, 0.0, 1.0, 1.0))
        self._set_uniform(program, "uAlphaTestEnabled", False)
        self._set_uniform(program, "uAlphaFunc", 8)
        self._set_uniform(program, "uAlphaRef", 0.0)
        self._set_uniform(program, "uDepthBias", 0.0)

    def _draw_mesh(
        self,
        drawable: _Drawable,
        *,
        blending: bool = True,
        additive: bool = False,
        depth_test: bool = True,
        depth_write: bool = False,
    ) -> None:
        if depth_test:
            self.ctx.enable(self._mgl.DEPTH_TEST)
        else:
            self.ctx.disable(self._mgl.DEPTH_TEST)
        self.ctx.depth_mask = depth_write  # type: ignore[attr-defined]
        if blending:
            self.ctx.enable(self._mgl.BLEND)
            self.ctx.blend_func = (
                (self._mgl.SRC_ALPHA, self._mgl.ONE)
                if additive
                else (self._mgl.SRC_ALPHA, self._mgl.ONE_MINUS_SRC_ALPHA)
            )
        else:
            self.ctx.disable(self._mgl.BLEND)
        self._uniform_matrix(drawable.program, "uWorld", drawable.world)
        self._uniform_matrix(drawable.program, "uViewProjection", self._vp)
        self._apply_material_uniforms(drawable.program, drawable.uniforms)
        if drawable.texture is not None:
            drawable.texture.use(0)
            self._set_uniform(drawable.program, "uTexture0", 0)
        drawable.mesh.vao.render(
            self._mgl.TRIANGLES,
            vertices=drawable.mesh.index_count,
        )

    def _field_drawable(
        self,
        *,
        mesh_name: str,
        program_name: str,
        texture_name: str | None,
        uniforms: Mapping[str, Any] | None = None,
        world: np.ndarray | None = None,
    ) -> _Drawable:
        program = self._program(program_name)
        return _Drawable(
            program=program,
            mesh=self._mesh(mesh_name, program),
            texture=self._texture(texture_name) if texture_name else None,
            uniforms=uniforms or {},
            world=world if world is not None else np.eye(4, dtype="f4"),
        )

    def _wall_drawable(self) -> _Drawable:
        """按 wall template 构造 12 个顶点的动态 ground wall。"""
        meta = _meta(self.assets.main, "field/wall/meta")
        stride = int(meta["stride"])
        count = int(meta["count"])
        template = self.assets.main.read("field/wall/template")
        z_bytes = self.assets.main.read("field/wall/z")
        z_values = np.frombuffer(z_bytes, dtype="<u4")
        raw_id = _WALL_DEFAULT_RAW_ID
        if not 0 <= raw_id < len(z_values):
            raise ValueError("field wall raw id 越界")
        z = float(
            np.frombuffer(z_values[raw_id : raw_id + 1].tobytes(), dtype="<f4")[0]
        )
        positions = np.empty((count, 3), dtype="f4")
        colors = np.empty((count, 4), dtype="f4")
        uvs = np.empty((count, 2), dtype="f4")
        for vertex in range(count):
            offset = vertex * stride
            positions[vertex] = np.frombuffer(
                template[offset : offset + 12], dtype="<f4"
            )
            positions[vertex, 2] = z
            # 模板按 b,g,r,a 存色；引擎上传为线性 float。
            colors[vertex] = np.frombuffer(
                template[offset + 12 : offset + 16],
                dtype="u1",
            )[::-1] / np.float32(255.0)
            uvs[vertex] = np.frombuffer(
                template[offset + 16 : offset + 24],
                dtype="<f4",
            )
        indices = np.asarray(meta["indices"], dtype="<u2")
        program = self._program("wall")
        buffers = [
            self.ctx.buffer(np.ascontiguousarray(positions).tobytes()),
            self.ctx.buffer(np.ascontiguousarray(colors).tobytes()),
            self.ctx.buffer(np.ascontiguousarray(uvs).tobytes()),
            self.ctx.buffer(np.ascontiguousarray(indices).tobytes()),
        ]
        vao = self.ctx.vertex_array(
            program,
            [
                (buffers[0], "3f", "aPosition"),
                (buffers[1], "4f", "aColor"),
                (buffers[2], "2f", "aUv0"),
            ],
            index_buffer=buffers[3],
            index_element_size=2,
        )
        self._owned.extend([vao, *buffers])
        return _Drawable(
            program=program,
            mesh=_UploadedMesh(
                vao=vao,
                buffers=tuple(buffers),
                index_count=len(indices),
                index_type="u16",
            ),
            texture=self._texture(str(meta["textureId"])),
            uniforms={},
            world=np.eye(4, dtype="f4"),
        )

    def _render_field(self) -> None:
        main = self.assets.main
        static = _field_static_drawables(self, main)
        divider_options = _meta(main, "field/divider-options")
        default_row = int(divider_options.get("defaultRow", 0))
        if default_row > 0:
            divider = self._field_drawable(
                mesh_name=str(_meta(main, f"field/divider/{default_row}")["mesh"]),
                program_name=str(
                    _meta(main, f"field/divider/{default_row}")["program"]
                ),
                texture_name=str(
                    _meta(main, f"field/divider/{default_row}")["byColor"][
                        _NO_STAGE_DIVIDER_COLOR
                    ]
                ),
                uniforms=_meta(main, f"field/divider/{default_row}").get(
                    "uniforms", {}
                ),
                world=_affine_matrix(
                    _meta(main, f"field/divider/{default_row}").get("world3x4", ())
                ),
            )
            self._draw_mesh(divider, blending=True, depth_test=True, depth_write=False)
        for item in static:
            self._draw_mesh(item, blending=True, depth_test=True, depth_write=False)
        self._render_barlines()

    def _render_barlines(self) -> None:
        bar_meta = _meta(self.assets.main, "field/barline")
        if not self.score.notes:
            return
        max_tick = max(note.end_tick for note in self.score.notes)
        color_index = min(
            len(bar_meta["byColor"]) - 1,
            _NO_STAGE_BARLINE_COLOR,
        )
        program = self._program(str(bar_meta["program"]))
        mesh = self._mesh(str(bar_meta["mesh"]), program)
        texture = self._texture(str(bar_meta["byColor"][color_index]))
        uniforms = bar_meta.get("uniforms", {})
        base_world = _affine_matrix(bar_meta.get("world3x4", ()))
        positions: list[float] = []
        for tick in range(384, max_tick + 384, 384):
            note_ms = self.score.timeline.ms_at_tick(tick)
            z = depth_at(note_ms, self._frame_ms)
            if not -550.0 <= z <= 40.0:
                continue
            positions.append(z)
        for z in sorted(positions, key=lambda value: abs(value + 65.0))[:1]:
            scale = _barline_scale(self._vp, z)
            world = base_world.copy()
            world[2, 2] = scale
            world[2, 3] = z
            self._draw_mesh(
                _Drawable(
                    program=program,
                    mesh=mesh,
                    texture=texture,
                    uniforms=uniforms,
                    world=world,
                ),
                blending=True,
                depth_test=True,
                depth_write=False,
            )

    def _render_note(
        self,
        model_id: int,
        matrix: np.ndarray,
        *,
        allowed_passes: set[int] | None = None,
    ) -> None:
        entry = self.assets.main.entries.get(f"note/model/{model_id}")
        if entry is None:
            return
        meta = entry.meta
        program_name = str(meta.get("program", ""))
        if not program_name:
            return
        program = self._program(program_name)
        meshes = meta.get("meshes")
        materials = meta.get("materials")
        if not isinstance(meshes, list) or not isinstance(materials, list):
            return
        for mesh_name in meshes:
            mesh_id = str(mesh_name)
            material = next(
                (
                    item
                    for item in materials
                    if isinstance(item, Mapping) and item.get("mesh") == mesh_id
                ),
                {},
            )
            material_pass = material.get("pass")
            if (
                allowed_passes is not None
                and type(material_pass) is int
                and material_pass not in allowed_passes
            ):
                continue
            texture_names = material.get("textureNames", ())
            texture = None
            if isinstance(texture_names, list) and texture_names:
                texture = self._texture(str(texture_names[0]))
            mesh_matrix = _mesh_matrix(self.assets.main, mesh_id)
            composed = matrix @ mesh_matrix
            commands = material.get("renderState", {})
            command_rows = (
                commands.get("commands", []) if isinstance(commands, Mapping) else []
            )
            command_map = {
                int(row[0]): int(row[1])
                for row in command_rows
                if isinstance(row, list) and len(row) == 2
            }
            self._draw_mesh(
                _Drawable(
                    program=program,
                    mesh=self._mesh(mesh_id, program),
                    texture=texture,
                    uniforms=material.get("uniforms", {}),
                    world=composed,
                ),
                blending=True,
                additive=command_map.get(20) == 2,
                depth_test=True,
                depth_write=False,
            )

    def _render_flat_note(self, index: int, note: LxchuNote, note_ms: float) -> None:
        if note.kind is LxchuObjectKind.CRUSH:
            return
        z = depth_at(note_ms, self._frame_ms)
        if not -550.0 <= z <= 40.0:
            return
        model_id = _model_for_note(
            note,
            variant=self._note_variant[index],
            alternate=self._note_alternate[index],
        )
        x = lane_position(note.lane, note.width)
        sx = np.float32(note.width) / np.float32(
            _model_units(self.assets.main, model_id)
        )
        matrix = _world_matrix(x, 0.0, z, float(sx), 1.0, 1.0)
        self._render_note(model_id, matrix)

    def _render_long_band(self, note: LxchuNote) -> None:
        if (
            note.kind in {LxchuObjectKind.SLIDE, LxchuObjectKind.CRUSH}
            and note.segments
        ):
            previous_lane = note.lane
            previous_width = note.width
            for segment in note.segments:
                self._render_segment_band(
                    note,
                    segment,
                    start_lane=previous_lane,
                    start_width=previous_width,
                )
                previous_lane = segment.lane
                previous_width = segment.width
            return
        head_ms = self.score.timeline.ms_at_tick(note.start_tick)
        end_ms = self.score.timeline.ms_at_tick(note.end_tick)
        head_z = depth_at(head_ms, self._frame_ms)
        tail_z = depth_at(end_ms, self._frame_ms)
        if tail_z < -550.0 or head_z > 40.0:
            return
        clamped_head = min(40.0, head_z)
        clamped_tail = max(-550.0, tail_z)
        if clamped_head - clamped_tail > 0.25:
            self._render_band(note, clamped_tail, clamped_head)

    def _render_segment_band(
        self,
        note: LxchuNote,
        segment: LxchuSegment,
        *,
        start_lane: int,
        start_width: int,
    ) -> None:
        """按两个关节的中心和宽度裁出可见 band，而不是把整条谱面压到单 lane。"""
        start_ms = self.score.timeline.ms_at_tick(segment.start_tick)
        end_ms = self.score.timeline.ms_at_tick(segment.end_tick)
        start_z = depth_at(start_ms, self._frame_ms)
        end_z = depth_at(end_ms, self._frame_ms)
        if max(start_z, end_z) < -550.0 or min(start_z, end_z) > 40.0:
            return
        start_x = lane_position(start_lane, start_width)

        def clipped(axis: float, z: float) -> tuple[float, float]:
            if -550.0 <= z <= 40.0:
                return axis, z
            other_z = end_z if z == start_z else start_z
            other_axis = end_x if z == start_z else start_x
            bound = -550.0 if z < -550.0 else 40.0
            span = z - other_z
            if abs(span) < 1e-8:
                return axis, bound
            ratio = (bound - z) / span
            return axis + (other_axis - axis) * ratio, bound

        end_x = lane_position(segment.lane, segment.width)
        start_x, start_z = clipped(start_x, start_z)
        end_x, end_z = clipped(end_x, end_z)
        near_x, far_x, near_z, far_z = (
            (start_x, end_x, start_z, end_z)
            if start_z >= end_z
            else (end_x, start_x, end_z, start_z)
        )
        start_half = np.float32(start_width) * np.float32(2.0)
        end_half = np.float32(segment.width) * np.float32(2.0)
        near_half, far_half = (
            (start_half, end_half) if start_z >= end_z else (end_half, start_half)
        )
        if note.kind is LxchuObjectKind.CRUSH:
            near = (0.94, 0.24, 0.92, 0.36)
            far = (0.10, 0.82, 0.98, 0.24)
            texture_name = "ntt_airlad_line"
        else:
            near = (0.08, 0.36, 0.98, 0.82)
            far = (0.10, 0.86, 0.92, 0.82)
            texture_name = "chu_notes_slide_line_v10"
        self._draw_band_quad(
            near_x=near_x,
            far_x=far_x,
            near_z=near_z,
            far_z=far_z,
            near_half=float(near_half),
            far_half=float(far_half),
            texture_name=texture_name,
            near=near,
            far=far,
        )

    def _render_long_markers(self, index: int, note: LxchuNote) -> None:
        head_ms = self.score.timeline.ms_at_tick(note.start_tick)
        end_ms = self.score.timeline.ms_at_tick(note.end_tick)
        head_z = depth_at(head_ms, self._frame_ms)
        tail_z = depth_at(end_ms, self._frame_ms)
        if head_z <= 40.0 and head_z >= -550.0:
            self._render_flat_note(index, note, head_ms)
        if tail_z <= 40.0 and tail_z >= -550.0:
            model_id = _model_for_note(
                note,
                variant=self._note_variant[index],
                alternate=self._note_alternate[index],
                tail=True,
            )
            x = lane_position(note.lane, note.width)
            sx = np.float32(note.width) / np.float32(
                _model_units(self.assets.main, model_id)
            )
            self._render_note(
                model_id,
                _world_matrix(x, 0.0, tail_z, float(sx), 1.0, 1.0),
            )
        if note.kind is LxchuObjectKind.SLIDE:
            self._render_slide_joints(index, note)

    def _render_slide_joints(self, index: int, note: LxchuNote) -> None:
        """在闭合关节处绘制滑块标记；仅链尾关节受挂接 AIR 的模型变体影响。"""
        for segment_index, segment in enumerate(note.segments):
            last = segment_index == len(note.segments) - 1
            if not segment.shown and not last:
                continue
            end_ms = self.score.timeline.ms_at_tick(segment.end_tick)
            z = depth_at(end_ms, self._frame_ms)
            if not -550.0 <= z <= 40.0:
                continue
            if last and note.attachments:
                model_id = _HOLD_TAIL_AIR_MODELS[_width_index(segment.width)]
            else:
                model_id = _SLIDE_JOINT_MODELS[_width_index(segment.width)]
            x = lane_position(segment.lane, segment.width)
            sx = np.float32(segment.width) / np.float32(
                _model_units(self.assets.main, model_id)
            )
            self._render_note(
                model_id,
                _world_matrix(x, 0.0, z, float(sx), 1.0, 1.0),
            )

    def _render_crush(self, note: LxchuNote) -> None:
        """Crush 是 AIR ladder 式分段轨迹；每个采样点使用独立的第一/后续模型。"""
        previous_lane = note.lane
        previous_width = note.width
        for segment in note.segments:
            self._render_segment_band(
                note,
                segment,
                start_lane=previous_lane,
                start_width=previous_width,
            )
            previous_lane = segment.lane
            previous_width = segment.width
        points: list[tuple[int, int, int, float]] = [
            (
                note.start_tick,
                note.lane,
                note.width,
                float(note.crush_height_tenths or 10) * 0.1,
            )
        ]
        points.extend(
            (
                segment.end_tick,
                segment.lane,
                segment.width,
                float(segment.height_tenths) * 0.1,
            )
            for segment in note.segments
        )
        # Crush 标记由 `_compose_crush_marker` 在屏幕空间合成。它的 pack 模型由
        # 多条实例化 effect pass 组成，直接逐个 mesh 绘制会把辅助特效当成实体格子。

    def _compose_crush_marker(self, frame: np.ndarray) -> np.ndarray:
        """绘制离判定线最近的 Crush 采样；marker 在 CP1 中保持可读的铬色 X 轮廓。"""
        candidates: list[tuple[float, float, int, int, float]] = []
        for note in self.score.notes:
            if note.kind is not LxchuObjectKind.CRUSH:
                continue
            note_ms = self.score.timeline.ms_at_tick(note.start_tick)
            z = depth_at(note_ms, self._frame_ms)
            if -550.0 <= z <= 40.0:
                candidates.append(
                    (
                        z,
                        note_ms,
                        note.lane,
                        note.width,
                        float(note.crush_height_tenths or 10) * 0.1,
                    )
                )
        if not candidates:
            return frame

        from PIL import Image, ImageDraw, ImageFilter

        _z, note_ms, lane, width, height = min(
            candidates,
            key=lambda item: abs(item[0] + 120.0),
        )
        z = depth_at(note_ms, self._frame_ms)
        y = np.float32(
            np.float32(
                np.float32(np.float32(height) - np.float32(1.0))
                * np.float32(3.8934998512268066)
            )
            + np.float32(0.14999961853027344)
        )
        point = self._vp.reshape(4, 4) @ np.array(
            [lane_position(lane, width), float(y), z, 1.0],
            dtype="f4",
        )
        center_x = float((point[0] / point[3] + 1.0) * 0.5 * self.width)
        center_y = float((1.0 - point[1] / point[3]) * 0.5 * self.height)
        size = float(np.clip(38.0 + abs(z) * 0.22, 48.0, 120.0))
        layer = Image.new("RGBA", (self.width, self.height))
        draw = ImageDraw.Draw(layer)
        dark = (42, 42, 48, 235)
        chrome = (228, 228, 232, 255)
        for angle in (-1.0, 1.0):
            draw.line(
                (
                    center_x - size,
                    center_y - angle * size * 0.42,
                    center_x + size,
                    center_y + angle * size * 0.42,
                ),
                fill=chrome,
                width=max(3, round(size * 0.07)),
            )
            draw.line(
                (
                    center_x - size * 0.72,
                    center_y - angle * size * 0.3,
                    center_x + size * 0.72,
                    center_y + angle * size * 0.3,
                ),
                fill=dark,
                width=max(1, round(size * 0.025)),
            )
        glow = layer.filter(ImageFilter.GaussianBlur(size * 0.08))
        image = Image.fromarray(frame, "RGB").convert("RGBA")
        image.alpha_composite(glow)
        image.alpha_composite(layer)
        return np.asarray(image.convert("RGB"))

    def _render_band(self, note: LxchuNote, far_z: float, near_z: float) -> None:
        x = lane_position(note.lane, note.width)
        half_width = float(np.float32(note.width) * 2.0)
        if note.kind is LxchuObjectKind.CRUSH:
            near = (0.78, 0.08, 0.12, 0.96)
            far = (1.0, 0.58, 0.08, 0.88)
        elif note.kind in {LxchuObjectKind.HOLD, LxchuObjectKind.SLA}:
            near = (0.46, 0.18, 0.72, 0.94)
            far = (1.0, 0.82, 0.08, 0.92)
        else:
            near = (0.08, 0.36, 0.98, 0.82)
            far = (0.10, 0.86, 0.92, 0.82)
        self._draw_band_quad(
            near_x=x,
            far_x=x,
            near_z=near_z,
            far_z=far_z,
            near_half=half_width,
            far_half=half_width,
            texture_name=(
                "chu_notes_holdjoint_v10"
                if note.kind in {LxchuObjectKind.HOLD, LxchuObjectKind.SLA}
                else "chu_notes_slide_line_v10"
            ),
            near=near,
            far=far,
        )

    def _draw_band_quad(
        self,
        *,
        near_x: float,
        far_x: float,
        near_z: float,
        far_z: float,
        near_half: float,
        far_half: float,
        texture_name: str,
        near: tuple[float, float, float, float],
        far: tuple[float, float, float, float],
    ) -> None:
        texture = self._texture(texture_name)
        vertices = np.array(
            [
                near_x - near_half,
                0.0,
                near_z,
                0.0,
                0.0,
                near_x + near_half,
                0.0,
                near_z,
                1.0,
                0.0,
                far_x - far_half,
                0.0,
                far_z,
                0.0,
                1.0,
                near_x + near_half,
                0.0,
                near_z,
                1.0,
                0.0,
                far_x + far_half,
                0.0,
                far_z,
                1.0,
                1.0,
                far_x - far_half,
                0.0,
                far_z,
                0.0,
                1.0,
            ],
            dtype="f4",
        )
        buffer = self.ctx.buffer(vertices.tobytes())
        vao = self.ctx.vertex_array(
            self._band_program,
            [(buffer, "3f 2f", "aPosition", "aUv")],
        )
        try:
            texture.use(0)
            self._uniform_matrix(self._band_program, "uViewProjection", self._vp)
            self._set_uniform(self._band_program, "uTexture0", 0)
            self._set_uniform(self._band_program, "uColorNear", near)
            self._set_uniform(self._band_program, "uColorFar", far)
            self.ctx.enable(self._mgl.BLEND)
            self.ctx.blend_func = self._mgl.SRC_ALPHA, self._mgl.ONE_MINUS_SRC_ALPHA
            self.ctx.enable(self._mgl.DEPTH_TEST)
            self.ctx.depth_mask = False  # type: ignore[attr-defined]
            vao.render(self._mgl.TRIANGLES, vertices=6)
        finally:
            vao.release()
            buffer.release()

    def _render_air(
        self,
        note: LxchuNote,
        attachment: LxchuAir | LxchuAirHold | LxchuAirSlide,
    ) -> None:
        if isinstance(attachment, LxchuAir):
            tick = note.end_tick
            direction = attachment.direction
        elif isinstance(attachment, LxchuAirHold):
            tick = attachment.end_tick
            direction = "up"
        else:
            tick = attachment.segments[-1].end_tick
            direction = "up"
        air_ms = self.score.timeline.ms_at_tick(tick)
        z = depth_at(air_ms, self._frame_ms)
        if not -550.0 <= z <= 40.0:
            return
        model_id = _air_model(direction, note.width)
        x = lane_position(note.lane, note.width)
        sx = np.float32(note.width) / np.float32(
            _model_units(self.assets.main, model_id)
        )
        if direction in {"upleft", "downright"}:
            sx = -sx
        self._render_note(
            model_id,
            _world_matrix(x, 0.0, z, float(sx), 1.0, 1.2999999523162842),
        )

    def _render_notes(self) -> None:
        visible: list[tuple[float, int, LxchuNote, float]] = []
        for index, note in enumerate(self.score.notes):
            note_ms = self.score.timeline.ms_at_tick(note.start_tick)
            z = depth_at(note_ms, self._frame_ms)
            end_ms = self.score.timeline.ms_at_tick(note.end_tick)
            end_z = depth_at(end_ms, self._frame_ms)
            if (-550.0 <= z <= 40.0) or (-550.0 <= end_z <= 40.0):
                visible.append((z, index, note, note_ms))
        visible.sort(key=lambda item: item[0])
        # 所有 band 先画，再由音符头/尾/AIR 覆盖；否则同刻长条会吞掉 TAP。
        for _z, _index, note, _note_ms in visible:
            if note.kind is LxchuObjectKind.CRUSH:
                continue
            if note.end_tick > note.start_tick:
                self._render_long_band(note)
        for _z, index, note, note_ms in visible:
            if note.kind is LxchuObjectKind.CRUSH:
                self._render_crush(note)
                continue
            if note.end_tick > note.start_tick:
                self._render_long_markers(index, note)
            else:
                self._render_flat_note(index, note, note_ms)
            for attachment in note.attachments:
                self._render_air(note, attachment)

    def _render_effects(self) -> None:
        """自动播放判定线打击光效；按绝对时刻重建，不依赖上一帧。"""
        texture = self._texture("chu_notes_tap_01_v110")
        for judgment in self._judgments:
            age_ms = self._frame_ms - judgment.time_ms
            if age_ms < -8.0 or age_ms > 240.0:
                continue
            progress = max(0.0, min(1.0, age_ms / 240.0))
            note = self.score.notes[judgment.note_index]
            x = lane_position(note.lane, note.width)
            width = max(4.0, float(note.width) * 5.0 * (1.0 + progress * 1.6))
            z = -55.0
            alpha = 0.72 * (1.0 - progress)
            vertices = np.array(
                [
                    x - width,
                    -5.5,
                    z,
                    0.0,
                    0.0,
                    x + width,
                    -5.5,
                    z,
                    1.0,
                    0.0,
                    x - width,
                    5.5,
                    z,
                    0.0,
                    1.0,
                    x + width,
                    -5.5,
                    z,
                    1.0,
                    0.0,
                    x + width,
                    5.5,
                    z,
                    1.0,
                    1.0,
                    x - width,
                    5.5,
                    z,
                    0.0,
                    1.0,
                ],
                dtype="f4",
            )
            buffer = self.ctx.buffer(vertices.tobytes())
            vao = self.ctx.vertex_array(
                self._band_program,
                [(buffer, "3f 2f", "aPosition", "aUv")],
            )
            try:
                texture.use(0)
                self._uniform_matrix(
                    self._band_program,
                    "uViewProjection",
                    self._vp,
                )
                self._set_uniform(self._band_program, "uTexture0", 0)
                self._set_uniform(
                    self._band_program,
                    "uColorNear",
                    (1.0, 0.86, 0.2, alpha),
                )
                self._set_uniform(
                    self._band_program,
                    "uColorFar",
                    (1.0, 0.86, 0.2, alpha),
                )
                self.ctx.enable(self._mgl.BLEND)
                self.ctx.blend_func = self._mgl.SRC_ALPHA, self._mgl.ONE
                self.ctx.enable(self._mgl.DEPTH_TEST)
                self.ctx.depth_mask = False  # type: ignore[attr-defined]
                vao.render(self._mgl.TRIANGLES, vertices=6)
            finally:
                vao.release()
                buffer.release()

    def _compose_judgment_overlay(self, frame: np.ndarray) -> np.ndarray:
        """合成自动判定文字、火花与冲击环。

        effect graph 尚未接入时，这一层仍完全由绝对判定事件决定，保证 seek 与
        后续线程池分段可复现。
        """
        from PIL import Image, ImageDraw, ImageFont, ImageFilter

        recent = [
            item
            for item in self._judgments
            if item.phase == 0 and -8.0 <= self._frame_ms - item.time_ms <= 520.0
        ]
        if not recent:
            return frame
        image = Image.fromarray(frame, "RGB").convert("RGBA")
        glow = Image.new("RGBA", image.size)
        draw = ImageDraw.Draw(glow)
        font_path = self._effect_font_path
        title_font = (
            ImageFont.truetype(str(font_path), max(20, round(self.height * 0.04)))
            if font_path is not None and font_path.exists()
            else ImageFont.load_default()
        )
        small_font = (
            ImageFont.truetype(str(font_path), max(12, round(self.height * 0.021)))
            if font_path is not None and font_path.exists()
            else ImageFont.load_default()
        )
        view = self._vp.reshape(4, 4)
        for item in recent[-6:]:
            note = self.score.notes[item.note_index]
            point = view @ np.array(
                [lane_position(note.lane, note.width), 0.0, -65.0, 1.0],
                dtype="f4",
            )
            center_x = float((point[0] / point[3] + 1.0) * 0.5 * self.width)
            base_y = float((1.0 - point[1] / point[3]) * 0.5 * self.height)
            age = self._frame_ms - item.time_ms
            fade = max(0.0, 1.0 - age / 520.0)
            alpha = round(230 * fade)
            gold = (255, 214, 36, alpha)
            outline = (94, 47, 0, alpha)
            rng = random.Random(item.note_index * 1009 + item.step)
            # 参考页的自动判定是持续约半秒的发光粒子云，而非单圈闪光。
            halo = Image.new("RGBA", image.size)
            halo_draw = ImageDraw.Draw(halo)
            halo_radius = round(self.height * (0.035 + 0.055 * (1.0 - fade)))
            halo_draw.ellipse(
                (
                    center_x - halo_radius,
                    base_y - halo_radius * 0.32,
                    center_x + halo_radius,
                    base_y + halo_radius * 0.32,
                ),
                fill=(255, 205, 36, round(90 * fade)),
            )
            halo = halo.filter(ImageFilter.GaussianBlur(self.height * 0.012))
            glow.alpha_composite(halo)
            for particle in range(30):
                spread = (rng.random() - 0.5) * self.width * 0.16
                rise = self.height * (0.02 + rng.random() * 0.14) * (0.25 + age / 520)
                px = center_x + spread
                py = base_y - rise
                size = 1 + rng.random() * 2.4
                draw.ellipse(
                    (px - size, py - size, px + size, py + size),
                    fill=(255, rng.randint(210, 245), 32, round(alpha * 0.85)),
                )
            for ray in range(10):
                angle = math.tau * ray / 10 + rng.random() * 0.28
                inner = 18 + rng.random() * 16
                outer = 52 + rng.random() * 120
                draw.line(
                    (
                        center_x + math.cos(angle) * inner,
                        base_y + math.sin(angle) * inner * 0.45,
                        center_x + math.cos(angle) * outer,
                        base_y + math.sin(angle) * outer * 0.45,
                    ),
                    fill=gold,
                    width=2,
                )
            for radius in (24, 38, 56):
                draw.arc(
                    (
                        center_x - radius,
                        base_y - radius * 0.34,
                        center_x + radius,
                        base_y + radius * 0.34,
                    ),
                    start=0,
                    end=360,
                    fill=gold,
                    width=2,
                )
            text_y = base_y - self.height * 0.24 - age / 520.0 * self.height * 0.05
            if item.component is not LxchuJudgeComponent.NOTE:
                draw.text(
                    (center_x, text_y - 46),
                    "AIR",
                    font=small_font,
                    anchor="mm",
                    fill=gold,
                    stroke_width=2,
                    stroke_fill=outline,
                )
            draw.text(
                (center_x, text_y),
                "JUSTICE!",
                font=title_font,
                anchor="mm",
                fill=gold,
                stroke_width=2,
                stroke_fill=outline,
            )
            draw.text(
                (center_x, text_y + 30),
                "CRITICAL",
                font=small_font,
                anchor="mm",
                fill=gold,
                stroke_width=1,
                stroke_fill=outline,
            )
        glow = glow.filter(ImageFilter.GaussianBlur(self.height * 0.004))
        image.alpha_composite(glow)
        return np.asarray(image.convert("RGB"))

    def render(self, seconds: float) -> bytes:
        """渲染一个 RGB24 帧。"""
        self._frame_ms = seconds * 1000.0
        hud_seconds = max(0.0, seconds - MUSIC_PADDING_SECONDS)
        snapshot = self._lifecycle.snapshot(round(hud_seconds * 120))
        self._hud_score = snapshot.hud.score
        self._hud_combo = snapshot.hud.combo
        self.fbo.use()
        self.ctx.viewport = (0, 0, self.width, self.height)
        # 关闭背景并隐藏 Stage 后，画布基准仍是纯黑；轨道/墙体自己提供所有层次。
        self.ctx.clear(0.0, 0.0, 0.0, 1.0, depth=1.0)
        self._render_field()
        self._render_notes()
        self._render_effects()
        self.ctx.finish()
        data = self.fbo.read(components=3)
        # GL 原点在左下，视频帧原点在左上。
        frame = np.frombuffer(data, dtype="u1").reshape(self.height, self.width, 3)
        frame = np.ascontiguousarray(frame[::-1])
        frame = self._compose_crush_marker(frame)
        frame = self._compose_judgment_overlay(frame)
        if self._hud is not None:
            from PIL import Image

            image = Image.fromarray(frame, "RGB").convert("RGBA")
            hud = self._hud.render(
                score=max(0, self._hud_score),
                combo=max(0, self._hud_combo),
                counts=(max(0, self._hud_combo), 0, 0, 0),
                total=len(self._lifecycle.hud_judgments),
            )
            image.alpha_composite(hud)
            frame = np.asarray(image.convert("RGB"))
        return np.ascontiguousarray(frame).tobytes()

    def set_hud(self, *, score: int, combo: int) -> None:
        """设置下一帧 HUD 的分数与连击。"""
        self._hud_score = score
        self._hud_combo = combo


def _attribute_location(program: Any, name: str) -> int:
    try:
        return int(program[name].location)
    except (KeyError, AttributeError):
        return -1


def _meta(pack: Pack, name: str) -> Mapping[str, Any]:
    entry = pack.entries.get(name)
    if entry is None or not isinstance(entry.meta, Mapping):
        raise RuntimeError(f"缺少资源表 {name}")
    return entry.meta


def _field_static_drawables(
    renderer: ChunithmGlRenderer, pack: Pack
) -> list[_Drawable]:
    result: list[_Drawable] = []
    for entry in pack.entries.values():
        if not entry.name.startswith("field/static/"):
            continue
        meshes = entry.meta.get("meshes")
        if not isinstance(meshes, list):
            continue
        for raw in meshes:
            if not isinstance(raw, Mapping):
                continue
            textures = raw.get("textures")
            texture_name: str | None = None
            if isinstance(textures, list) and textures:
                first = textures[0]
                if isinstance(first, Mapping) and isinstance(first.get("id"), str):
                    texture_name = str(first["id"])
            result.append(
                renderer._field_drawable(
                    mesh_name=str(raw["mesh"]),
                    program_name=str(raw["program"]),
                    texture_name=texture_name,
                    uniforms=raw.get("uniforms", {}),
                    world=_affine_matrix(raw.get("world3x4", ())),
                )
            )
    return result


def _mesh_matrix(pack: Pack, mesh_name: str) -> np.ndarray:
    entry = pack.entries.get(mesh_name)
    if entry is None:
        return np.eye(4, dtype="f4")
    values = entry.meta.get("worldMatrix3x4")
    return _affine_matrix(values if isinstance(values, list) else ())


def _model_units(pack: Pack, model_id: int) -> float:
    entry = pack.entries.get(f"note/model/{model_id}")
    if entry is None:
        return 1.0
    units = entry.meta.get("units")
    if isinstance(units, (int, float)) and units > 0:
        return float(units)
    return 1.0


def _barline_scale(view_projection: np.ndarray, z: float) -> float:
    m = view_projection
    y = np.float32(np.float32(m[6] * z + m[7]) / np.float32(m[14] * z + m[15]))

    def ground_z(screen_y: float) -> float:
        denominator = np.float32(screen_y * m[14] - m[6])
        return float(np.float32(m[7] - screen_y * m[15]) / denominator)

    offset = np.float32(10 / 1080)
    return float(
        np.float32(
            np.float32(ground_z(y - offset) - ground_z(y + offset))
            * np.float32(0.3448275625705719)
        )
    )


def probe_gl(backend: str = "egl") -> dict[str, str]:
    """初始化和释放一个最小上下文，供启动诊断使用。"""
    try:
        import moderngl
    except ImportError as exc:
        raise RuntimeError("未安装 moderngl") from exc
    context = moderngl.create_context(
        standalone=True,
        backend=backend,  # type: ignore[arg-type]
    )
    try:
        return {
            key: str(context.info.get(key))
            for key in ("GL_VENDOR", "GL_RENDERER", "GL_VERSION")
        }
    finally:
        context.release()


__all__ = [
    "NOTE_CAMERA_SQUARE",
    "ChunithmGlRenderer",
    "camera_view_projection",
    "depth_at",
    "lane_position",
    "probe_gl",
]
