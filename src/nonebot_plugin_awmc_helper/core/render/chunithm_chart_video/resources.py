"""落雪中二动态谱面所需运行时资源。

资源只在运行时下载并缓存到 localstore，不进入仓库。清单和引擎 release 固定后，
同一曲目、难度、渲染器指纹可共享全部只读 pack。
"""

from __future__ import annotations

import json
import hashlib
import tempfile
from typing import Any
from pathlib import Path
from dataclasses import field, replace, dataclass
from urllib.parse import urljoin
from collections.abc import Mapping, Callable, Iterable
from typing_extensions import Self

import httpx

from .pack import Pack, read_pack
from .effects_decoder import (
    EffectBundle,
    EffectResource,
    EffectFormatError,
    EffectManifestEntry,
    EffectTextureManifest,
    EffectResourceManifest,
    decode_bundle,
    parse_effect_manifest,
)

ENGINE_MANIFEST_URL = "https://assets2.lxns.net/chunithm/engine/manifest.json"
CHART_BASE_URL = "https://assets2.lxns.net/chunithm/chart"
MUSIC_BASE_URL = "https://assets2.lxns.net/chunithm/music"
JACKET_BASE_URL = "https://assets2.lxns.net/chunithm/jacket"


class ChartVideoResourceError(RuntimeError):
    """运行时资源下载或格式校验失败。"""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code

    def __reduce__(self):
        """保留 HTTP 状态跨 Pebble 进程传播，供缓存失效策略判断 404/410。"""
        return (
            _restore_chart_video_resource_error,
            (str(self), self.status_code),
        )


def _restore_chart_video_resource_error(
    message: str,
    status_code: int | None,
) -> ChartVideoResourceError:
    return ChartVideoResourceError(message, status_code=status_code)


@dataclass(frozen=True, slots=True)
class EngineManifest:
    """引擎入口清单；Stage 目录只记录，不在本项目中访问。"""

    base_url: str
    stage_url: str

    @property
    def release(self) -> str:
        return self.base_url.rstrip("/").rsplit("/", 1)[-1]


@dataclass(frozen=True, slots=True)
class ChartAssets:
    """一首谱面的运行时输入。"""

    chart_text: str
    audio: bytes | None
    jacket: bytes | None


@dataclass(frozen=True, slots=True)
class EffectBundleSet:
    """按 effect resource 的 graph/texture 引用选取并校验过的 bundle 集合。

    一个 resource 的 graph 与 texture 清单允许来自不同 bundle；调用方通过
    ``effect``/``textures`` 使用 resource id，不自行猜 bundle 文件名。
    """

    manifest: EffectResourceManifest
    manifest_sha256: str
    graph_bundle_urls: Mapping[int, str]
    texture_bundle_urls: Mapping[int, str]
    resolved_bundle_urls: Mapping[str, str]
    bundles: Mapping[str, EffectBundle]
    bundle_sha256: Mapping[str, str]

    def effect(self, resource_id: int) -> EffectResource:
        """读取并校验一个 effect graph。"""
        try:
            bundle_url = self.graph_bundle_urls[resource_id]
        except KeyError as exc:
            raise EffectFormatError(
                f"effect {resource_id} 的 graph 未随所需资源加载"
            ) from exc
        return self.bundles[bundle_url].effect(self.manifest, resource_id)

    def textures(self, resource_id: int) -> EffectTextureManifest | None:
        """读取并校验一个 effect 的纹理清单。"""
        try:
            entry = self.manifest.entries[resource_id]
        except KeyError as exc:
            raise EffectFormatError(f"effect manifest 缺少 {resource_id}") from exc
        if entry.textures_url is None:
            return None
        try:
            bundle_url = self.texture_bundle_urls[resource_id]
        except KeyError as exc:
            raise EffectFormatError(
                f"effect {resource_id} 的纹理清单未随所需资源加载"
            ) from exc
        return self.bundles[bundle_url].textures(self.manifest, resource_id)

    def texture_asset_bundle_url(self, asset_url: str) -> str:
        """返回 canonical texture asset URL 对应的 packed bundle。

        PNG/KTX2 的实际读取仍由纹理层完成，并应使用
        ``EffectTextureLevel.asset_sha256`` 调 ``EffectBundle.read_verified``。
        """
        try:
            return self.resolved_bundle_urls[asset_url]
        except KeyError as exc:
            raise EffectFormatError(
                f"texture asset {asset_url} 不在 resources.json.bundles"
            ) from exc

    def read_texture_asset(
        self,
        asset_url: str,
        asset_sha256: str,
        *,
        fetch: Callable[[str], bytes],
    ) -> bytes:
        """按 manifest mapping 读取 PNG/KTX2，并校验压缩前 entry SHA-256。"""
        bundle_url = self.texture_asset_bundle_url(asset_url)
        bundle = self.bundles.get(bundle_url)
        if bundle is None:
            bundle = EffectBundle(decode_bundle(fetch(bundle_url)))
        return bundle.read_verified(asset_url, asset_sha256)

    @property
    def fingerprint(self) -> str:
        """规范序列化清单选择与已加载输入的 compressed bundle SHA-256。"""
        digest = hashlib.sha256()
        digest.update(self.manifest_sha256.encode())
        for resource_id in sorted(self.graph_bundle_urls):
            entry = self.manifest.entries[resource_id]
            digest.update(
                (
                    f"{resource_id}\0{entry.graph_url}\0{entry.graph_sha256}\0"
                    f"{self.graph_bundle_urls[resource_id]}\0"
                    f"{entry.textures_url or ''}\0{entry.textures_sha256 or ''}\0"
                    f"{self.texture_bundle_urls.get(resource_id, '')}\n"
                ).encode()
            )
        for bundle_url, sha256 in sorted(self.bundle_sha256.items()):
            digest.update(f"{bundle_url}\0{sha256}\n".encode())
        return digest.hexdigest()


def _required_effect_entries(
    manifest: EffectResourceManifest,
    effect_ids: Iterable[int] | None,
) -> tuple[EffectManifestEntry, ...]:
    if effect_ids is None:
        return tuple(manifest.entries[key] for key in sorted(manifest.entries))
    requested = tuple(sorted(set(effect_ids)))
    missing = [
        resource_id for resource_id in requested if resource_id not in manifest.entries
    ]
    if missing:
        raise EffectFormatError(
            "effect manifest 缺少所需 resource：" + ", ".join(map(str, missing))
        )
    return tuple(manifest.entries[resource_id] for resource_id in requested)


def effect_manifest_sha256(raw: Mapping[str, Any]) -> str:
    """稳定序列化 effects manifest 后计算 SHA-256。"""
    canonical = json.dumps(
        raw,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(canonical).hexdigest()


def build_video_source_revision(
    *,
    engine_release: str,
    chart_sha256: str,
    effects_manifest_sha256: str | None,
    stage_id: int | None = None,
    line_color_id: int | None = None,
    resources_fingerprint: str | None = None,
    audio_sha256: str | None = None,
    jacket_sha256: str | None = None,
) -> str:
    """构造渲染与缓存验证共用的谱面视频 source revision。"""
    revision = (
        f"release={engine_release}:chart={chart_sha256}:"
        f"effects={effects_manifest_sha256 or 'none'}"
    )
    if stage_id is not None:
        revision += f":stage={stage_id}:line={line_color_id}"
    if resources_fingerprint is not None:
        revision += f":resources={resources_fingerprint}"
    if audio_sha256 is not None:
        revision += f":audio={audio_sha256}"
    if jacket_sha256 is not None:
        revision += f":jacket={jacket_sha256}"
    return revision


def select_effect_bundle_urls(
    manifest: EffectResourceManifest,
    effect_ids: Iterable[int] | None,
    *,
    manifest_url: str,
) -> tuple[dict[int, str], dict[int, str], dict[str, str]]:
    """从所需 resource 的引用反查 bundle，绝不按 manifest 顺序猜第一个。"""
    resolved = {
        name: urljoin(manifest_url, bundle_url)
        for name, bundle_url in manifest.bundle_urls.items()
    }
    graphs: dict[int, str] = {}
    textures: dict[int, str] = {}
    for entry in _required_effect_entries(manifest, effect_ids):
        try:
            graphs[entry.id] = resolved[entry.graph_url]
        except KeyError as exc:
            raise EffectFormatError(
                f"effect {entry.id} graph {entry.graph_url} 未打包"
            ) from exc
        if entry.textures_url is not None:
            try:
                textures[entry.id] = resolved[entry.textures_url]
            except KeyError as exc:
                raise EffectFormatError(
                    f"effect {entry.id} texture manifest {entry.textures_url} 未打包"
                ) from exc
    return graphs, textures, resolved


def load_effect_bundle_set(
    manifest: EffectResourceManifest,
    effect_ids: Iterable[int] | None,
    *,
    manifest_url: str,
    manifest_sha256: str,
    fetch: Callable[[str], bytes],
) -> EffectBundleSet:
    """下载所需 bundle，并验证每个 graph/texture 清单 entry 可读且哈希一致。"""
    graph_urls, texture_urls, resolved = select_effect_bundle_urls(
        manifest,
        effect_ids,
        manifest_url=manifest_url,
    )
    required_bundle_urls = sorted(set(graph_urls.values()) | set(texture_urls.values()))
    bundles: dict[str, EffectBundle] = {}
    bundle_sha256: dict[str, str] = {}
    for bundle_url in required_bundle_urls:
        compressed = fetch(bundle_url)
        bundles[bundle_url] = EffectBundle(decode_bundle(compressed))
        bundle_sha256[bundle_url] = hashlib.sha256(compressed).hexdigest()

    entries = _required_effect_entries(manifest, effect_ids)
    for entry in entries:
        graph_bundle = bundles[graph_urls[entry.id]]
        graph_bundle.read_verified(entry.graph_url, entry.graph_sha256)
        if entry.textures_url is not None:
            texture_bundle = bundles[texture_urls[entry.id]]
            texture_bundle.read_verified(
                entry.textures_url,
                entry.textures_sha256 or "",
            )
            texture_manifest = texture_bundle.textures(manifest, entry.id)
            if texture_manifest is not None:
                asset_urls = {
                    level.asset_url
                    for texture in texture_manifest.textures
                    for level in texture.levels
                }
                asset_urls.update(
                    url
                    for texture in texture_manifest.textures
                    for url in texture.tiers.values()
                )
                unbundled = sorted(asset_urls - resolved.keys())
                if unbundled:
                    raise EffectFormatError(
                        f"effect {entry.id} texture asset 未打包："
                        + ", ".join(unbundled)
                    )
    return EffectBundleSet(
        manifest=manifest,
        manifest_sha256=manifest_sha256,
        graph_bundle_urls=graph_urls,
        texture_bundle_urls=texture_urls,
        resolved_bundle_urls=resolved,
        bundles=bundles,
        bundle_sha256=bundle_sha256,
    )


@dataclass(frozen=True, slots=True)
class EngineAssets:
    """中二谱面渲染所需的全部引擎资源。"""

    manifest: EngineManifest
    main: Pack
    textures: Pack
    hud: Pack
    sfx: Pack
    judge_timing: bytes
    effects: EffectBundleSet | None = None
    hud_texture_files: Mapping[str, bytes] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        digest.update(self.manifest.release.encode())
        digest.update(hashlib.sha256(self.main.data).digest())
        digest.update(hashlib.sha256(self.textures.data).digest())
        digest.update(hashlib.sha256(self.hud.data).digest())
        digest.update(hashlib.sha256(self.sfx.data).digest())
        digest.update(hashlib.sha256(self.judge_timing).digest())
        if self.effects is not None:
            digest.update(self.effects.fingerprint.encode())
        for url, raw in sorted(self.hud_texture_files.items()):
            digest.update(url.encode())
            digest.update(hashlib.sha256(raw).digest())
        return digest.hexdigest()


def _load_hud_texture_files(
    hud: Pack,
    manifest_url: str,
    *,
    fetch: Callable[[str], bytes],
) -> dict[str, bytes]:
    """读取 HUD manifest 中 ``kind: file`` 的相对 URL，保留其原始 URL 键。"""
    entry = hud.entries.get("hud/scene")
    textures = entry.meta.get("textures") if entry is not None else None
    if not isinstance(textures, list):
        return {}
    files: dict[str, bytes] = {}
    for texture in textures:
        if not isinstance(texture, Mapping):
            continue
        source = texture.get("source")
        if not isinstance(source, Mapping) or source.get("kind") != "file":
            continue
        url = source.get("url")
        if not isinstance(url, str) or not url:
            # 场景解码会给出带纹理编号的精确错误，这里不把缺 URL 当成空图。
            continue
        files[url] = fetch(urljoin(manifest_url, url))
    return files


class ChartResourceStore:
    """以 URL 哈希为名的确定性磁盘缓存。

    该类只做同步 I/O，调用方应在线程池中运行。临时文件写入同目录后原子替换，
    进程取消不会留下半截 pack。
    """

    def __init__(
        self,
        cache_dir: Path,
        *,
        client: httpx.Client | None = None,
        timeout_seconds: float = 120.0,
    ) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._client = client or httpx.Client(
            follow_redirects=True,
            timeout=timeout_seconds,
            headers={"Accept-Encoding": "br, gzip, deflate"},
        )
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _path(self, url: str, suffix: str) -> Path:
        key = hashlib.sha256(url.encode()).hexdigest()
        return self.cache_dir / f"{key}{suffix}"

    def _meta_path(self, url: str) -> Path:
        key = hashlib.sha256(url.encode()).hexdigest()
        return self.cache_dir / f"{key}.http.json"

    def fetch(
        self,
        url: str,
        *,
        suffix: str = ".bin",
        revalidate: bool = False,
    ) -> bytes:
        path = self._path(url, suffix)
        if path.exists() and not revalidate:
            return path.read_bytes()
        headers: dict[str, str] = {}
        meta_path = self._meta_path(url)
        if path.exists() and meta_path.exists():
            try:
                cached_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                cached_meta = {}
            if isinstance(cached_meta.get("etag"), str):
                headers["If-None-Match"] = cached_meta["etag"]
            if isinstance(cached_meta.get("last_modified"), str):
                headers["If-Modified-Since"] = cached_meta["last_modified"]
        try:
            response = self._client.get(url, headers=headers)
            if response.status_code == 304 and path.exists():
                return path.read_bytes()
            response.raise_for_status()
        except httpx.HTTPError as exc:
            response = getattr(exc, "response", None)
            status = response.status_code if response is not None else None
            raise ChartVideoResourceError(
                f"资源下载失败：{url}",
                status_code=status,
            ) from exc
        data = response.content
        if not data:
            raise ChartVideoResourceError(f"资源为空：{url}")
        with tempfile.NamedTemporaryFile(
            dir=self.cache_dir, prefix=".download-", delete=False
        ) as temp:
            temp.write(data)
            temporary = Path(temp.name)
        temporary.replace(path)
        meta = {
            "etag": response.headers.get("etag"),
            "last_modified": response.headers.get("last-modified"),
        }
        with tempfile.NamedTemporaryFile(
            dir=self.cache_dir, prefix=".http-", delete=False
        ) as temp:
            temp.write(json.dumps(meta).encode())
            temporary_meta = Path(temp.name)
        temporary_meta.replace(meta_path)
        return data

    def _json(self, url: str, *, revalidate: bool = False) -> dict[str, Any]:
        data = self.fetch(url, suffix=".json", revalidate=revalidate)
        try:
            parsed = json.loads(data)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ChartVideoResourceError(f"资源不是 JSON：{url}") from exc
        if not isinstance(parsed, dict):
            raise ChartVideoResourceError(f"资源 JSON 顶层不是对象：{url}")
        return parsed

    def manifest(self) -> EngineManifest:
        raw = self._json(ENGINE_MANIFEST_URL, revalidate=True)
        base = raw.get("base")
        stages = raw.get("stages")
        if not isinstance(base, str) or not isinstance(stages, str):
            raise ChartVideoResourceError("引擎清单缺少 base/stages")
        if not base.endswith("/"):
            base += "/"
        if not stages.endswith("/"):
            stages += "/"
        return EngineManifest(base_url=base, stage_url=stages)

    def engine(
        self,
        effect_ids: Iterable[int] | None = None,
        *,
        revalidate: bool = False,
        manifest: EngineManifest | None = None,
    ) -> EngineAssets:
        manifest = manifest or self.manifest()
        main = read_pack(
            self.fetch(
                manifest.base_url + "chunithm.bin",
                revalidate=revalidate,
            )
        )
        texture_manifest = main.entries.get("textures/manifest")
        if texture_manifest is None:
            raise ChartVideoResourceError("主 pack 缺少纹理清单")
        tiers = texture_manifest.meta.get("tiers")
        if not isinstance(tiers, dict) or not isinstance(tiers.get("rgba8"), str):
            raise ChartVideoResourceError("主 pack 缺少 rgba8 纹理档")
        textures = read_pack(
            self.fetch(
                manifest.base_url + str(tiers["rgba8"]),
                revalidate=revalidate,
            )
        )
        hud = read_pack(
            self.fetch(
                manifest.base_url + "chunithm-hud.bin",
                revalidate=revalidate,
            ),
            expected_engine="chunithm",
        )
        hud_texture_files = _load_hud_texture_files(
            hud,
            manifest.base_url + "chunithm-hud.bin",
            fetch=lambda url: self.fetch(
                url,
                suffix=".hud",
                revalidate=revalidate,
            ),
        )
        sfx = read_pack(
            self.fetch(
                manifest.base_url + "chunithm-sfx.bin",
                revalidate=revalidate,
            ),
            expected_engine="chunithm-sfx",
        )
        judge = self.fetch(
            manifest.base_url + "judge-timing.bin",
            revalidate=revalidate,
        )
        effect_manifest_url = manifest.base_url + "effects/resources.json"
        effect_manifest_raw = self._json(effect_manifest_url, revalidate=True)
        try:
            effect_manifest = parse_effect_manifest(effect_manifest_raw)
            manifest_sha256 = effect_manifest_sha256(effect_manifest_raw)
            effects = load_effect_bundle_set(
                effect_manifest,
                effect_ids,
                manifest_url=effect_manifest_url,
                manifest_sha256=manifest_sha256,
                fetch=self.fetch,
            )
        except (EffectFormatError, ValueError) as exc:
            raise ChartVideoResourceError(f"effect 资源格式不合法：{exc}") from exc
        return EngineAssets(
            manifest=manifest,
            main=main,
            textures=textures,
            hud=hud,
            sfx=sfx,
            judge_timing=judge,
            effects=effects,
            hud_texture_files=hud_texture_files,
        )

    def effect_bundles(
        self,
        assets: EngineAssets,
        effect_ids: Iterable[int],
    ) -> EffectBundleSet:
        """按 lifecycle 的 possibleResources 加载 effects bundle。"""
        effects = assets.effects
        if effects is None:
            raise ChartVideoResourceError("引擎资源缺少 effects manifest")
        manifest_url = assets.manifest.base_url + "effects/resources.json"
        try:
            return load_effect_bundle_set(
                effects.manifest,
                effect_ids,
                manifest_url=manifest_url,
                manifest_sha256=effects.manifest_sha256,
                fetch=lambda url: self.fetch(url, revalidate=True),
            )
        except (EffectFormatError, ValueError) as exc:
            raise ChartVideoResourceError(f"effect 资源格式不合法：{exc}") from exc

    def effect_manifest_sha256(self, manifest: EngineManifest) -> str:
        """只读取并哈希 effects manifest，不下载任何 effect bundle。"""
        url = manifest.base_url + "effects/resources.json"
        return effect_manifest_sha256(self._json(url, revalidate=True))

    def chart(self, music_id: int) -> str:
        data = self.fetch(
            f"{CHART_BASE_URL}/{music_id}.txt",
            suffix=".txt",
            revalidate=True,
        )
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ChartVideoResourceError("谱面文件不是 UTF-8") from exc

    def _optional_digest(self, url: str, *, suffix: str) -> str:
        """条件复核可缺资源的摘要；404/410 稳定记为 missing。"""
        try:
            data = self.fetch(url, suffix=suffix, revalidate=True)
        except ChartVideoResourceError as exc:
            if exc.status_code in {404, 410}:
                return "missing"
            raise
        return hashlib.sha256(data).hexdigest()

    def source_revision(
        self,
        music_id: int,
        difficulty: int | None = None,
    ) -> str:
        """构造缓存验证使用的谱面视频 revision。

        传入难度时同时纳入该谱面的 Stage 元数据；effects manifest 每次都做
        条件请求，确保同一 engine release 下清单内容变化也会使缓存失效。
        """
        manifest = self.manifest()
        chart_text = self.chart(music_id)
        stage = None
        document = None
        if difficulty is not None:
            from .stage_metadata import StageMetadataError, StageMetadataStore
            from ...games.chunithm.enums import ChuDifficulty
            from ...games.chunithm.chart_preview import (
                LxchuLifecycle,
                JudgeTimingConfig,
                LxchuRenderSettings,
                parse_lxchu,
                parse_lxchu_score,
            )

            document = parse_lxchu(chart_text, ChuDifficulty(difficulty))
            if document.header.stage is not None:
                try:
                    with StageMetadataStore(self.cache_dir) as stage_store:
                        stage = stage_store.field_metadata(
                            manifest.stage_url + "stages.json",
                            document.header.stage,
                            revalidate=True,
                        )
                except StageMetadataError as exc:
                    raise ChartVideoResourceError(
                        f"Stage 元数据复核失败：{exc}"
                    ) from exc
            assets = self.engine(
                effect_ids=(),
                revalidate=True,
                manifest=manifest,
            )
            judge = JudgeTimingConfig.from_bytes(assets.judge_timing)
            score = parse_lxchu_score(document)
            lifecycle = LxchuLifecycle(
                score,
                LxchuRenderSettings(
                    judge_config=judge,
                    judge_lead_ms=judge.autoplay_threshold_ms,
                ),
            )
            from .effect_requests import build_effect_requests

            possible_resources = build_effect_requests(
                lifecycle.score,
                lifecycle,
            ).possible_resources
            if possible_resources:
                assets = replace(
                    assets,
                    effects=self.effect_bundles(assets, possible_resources),
                )
            resources_fingerprint = assets.fingerprint
        else:
            assets = self.engine(
                effect_ids=(),
                revalidate=True,
                manifest=manifest,
            )
            resources_fingerprint = assets.fingerprint
        origin = music_id
        if document is not None:
            raw_origin = document.header.value("we_origin")
            if raw_origin is not None and raw_origin.isdigit():
                origin = int(raw_origin)
        audio_sha256 = self._optional_digest(
            f"{MUSIC_BASE_URL}/{origin}.mp3",
            suffix=".mp3",
        )
        jacket_sha256 = self._optional_digest(
            f"{JACKET_BASE_URL}/{origin}.png",
            suffix=".png",
        )
        return build_video_source_revision(
            engine_release=manifest.release,
            chart_sha256=hashlib.sha256(chart_text.encode()).hexdigest(),
            effects_manifest_sha256=assets.effects.manifest_sha256
            if assets.effects is not None
            else None,
            stage_id=stage.stage_id if stage is not None else None,
            line_color_id=stage.line_color_id if stage is not None else None,
            resources_fingerprint=resources_fingerprint,
            audio_sha256=audio_sha256,
            jacket_sha256=jacket_sha256,
        )

    def chart_assets(
        self,
        music_id: int,
        *,
        we_origin: int | None = None,
        chart_text: str | None = None,
    ) -> ChartAssets:
        """抓取一首谱面的音频/曲绘。

        ``chart_text`` 由调用方在解析头部后传入，避免为了取得 WE 的
        ``we_origin`` 重复下载同一谱面。音频和曲绘始终使用 origin id，与页面
        ``loadChartInput`` 的 ``we_origin ?? musicId`` 一致。
        """
        origin = music_id if we_origin is None else we_origin
        audio = self._optional_asset(
            f"{MUSIC_BASE_URL}/{origin}.mp3",
            suffix=".mp3",
        )
        jacket = self._optional_asset(
            f"{JACKET_BASE_URL}/{origin}.png",
            suffix=".png",
        )
        return ChartAssets(
            chart_text=chart_text if chart_text is not None else self.chart(music_id),
            audio=audio,
            jacket=jacket,
        )

    def _optional_asset(self, url: str, *, suffix: str) -> bytes | None:
        """仅将明确的 404/410 视为缺失；网络/5xx/空响应/损坏继续失败。"""
        try:
            return self.fetch(url, suffix=suffix, revalidate=True)
        except ChartVideoResourceError as exc:
            if exc.status_code in {404, 410}:
                return None
            raise


__all__ = [
    "CHART_BASE_URL",
    "ENGINE_MANIFEST_URL",
    "ChartAssets",
    "ChartResourceStore",
    "ChartVideoResourceError",
    "EffectBundleSet",
    "EngineAssets",
    "EngineManifest",
    "build_video_source_revision",
    "effect_manifest_sha256",
    "load_effect_bundle_set",
    "select_effect_bundle_urls",
]
