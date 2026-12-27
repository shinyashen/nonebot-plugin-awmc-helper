"""落雪页面 HUD 资源的并发装载与中止释放语义。"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any, Protocol
from dataclasses import dataclass
from urllib.parse import urljoin
from collections.abc import Callable, Sequence, Awaitable

import httpx

from .pack import read_pack

SCENE_FILE = "chunithm-hud.bin"
TEXTURE_DIRECTORY = "hud/"


class HudLoadAbortedError(RuntimeError):
    """HUD 加载已中止。"""

    name = "AbortError"


class AbortSignalHandle(Protocol):
    @property
    def aborted(self) -> bool: ...

    async def wait(self) -> None: ...

    def add_callback(self, callback: Callable[[], None]) -> Callable[[], None]: ...


class CancellationSignal:
    """Python 侧等价于 ``AbortController.signal`` 的最小实现。"""

    def __init__(self) -> None:
        self._event = asyncio.Event()
        self._callbacks: list[Callable[[], None]] = []

    @property
    def aborted(self) -> bool:
        return self._event.is_set()

    async def wait(self) -> None:
        await self._event.wait()

    def abort(self) -> None:
        if self._event.is_set():
            return
        self._event.set()
        callbacks = tuple(self._callbacks)
        self._callbacks.clear()
        for callback in callbacks:
            callback()

    def add_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        if self.aborted:
            callback()
            return lambda: None
        self._callbacks.append(callback)

        def remove() -> None:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

        return remove


class FetchResponse(Protocol):
    status_code: int
    content: bytes


Fetcher = Callable[
    [str, AbortSignalHandle],
    Awaitable[FetchResponse | bytes],
]
SceneReader = Callable[[bytes], Any]
TextureLoader = Callable[[Any, str, AbortSignalHandle], Awaitable[Sequence[Any]]]
JacketLoader = Callable[[bytes], Awaitable[Any] | Any]


@dataclass(slots=True)
class HudResources:
    """页面 HUD host 所需的已装载资源。"""

    hud: Any
    song: Any
    images: Sequence[Any]
    jacket: Awaitable[Any | None]
    expects_jacket: bool
    _release_images: Callable[[], None]
    _dispose: Callable[[], None]
    _jacket_image: Callable[[], Any | None]

    def release_images(self) -> None:
        self._release_images()

    def dispose(self) -> None:
        self._dispose()


def _close_image(image: Any) -> None:
    close = getattr(image, "close", None)
    if callable(close):
        close()


def _consume_result(task: asyncio.Future[Any]) -> None:
    if not task.cancelled():
        task.exception()


async def _default_fetch(
    url: str,
    signal: AbortSignalHandle,
) -> httpx.Response:
    if signal.aborted:
        raise HudLoadAbortedError("HUD loading was aborted")
    async with httpx.AsyncClient(follow_redirects=True) as client:
        response = await client.get(url)
    if signal.aborted:
        raise HudLoadAbortedError("HUD loading was aborted")
    return response


async def _fetch_ok(
    url: str,
    signal: AbortSignalHandle,
    fetcher: Fetcher | None,
) -> bytes:
    if signal.aborted:
        raise HudLoadAbortedError("HUD loading was aborted")
    response = (
        await _default_fetch(url, signal) if fetcher is None else fetcher(url, signal)
    )
    if inspect.isawaitable(response):
        response = await response
    if isinstance(response, bytes):
        status, content = 200, response
    else:
        status = getattr(response, "status_code", getattr(response, "status", None))
        content = getattr(response, "content", getattr(response, "body", None))
    if type(status) is not int or not isinstance(content, bytes):
        raise TypeError("HUD 资源响应必须提供整数 status 与 bytes content")
    if not 200 <= status < 300:
        raise RuntimeError(f"{url} returned {status}")
    return content


async def load_hud_resources(
    *,
    base: str,
    page_url: str,
    song: Awaitable[Any],
    jacket_url: Awaitable[str | None],
    signal: AbortSignalHandle,
    fetcher: Fetcher | None = None,
    read_scene: SceneReader = read_pack,
    load_texture_images: TextureLoader | None = None,
    load_jacket: JacketLoader | None = None,
) -> HudResources:
    """并行装载 HUD scene、曲绘、谱面信息与依赖 scene 的纹理图像。"""
    if signal.aborted:
        raise HudLoadAbortedError("HUD loading was aborted")
    disposed = False
    decoded_images: Sequence[Any] = ()
    jacket_image: Any | None = None
    tasks: set[asyncio.Future[Any]] = set()

    async def read_image_bytes(data: bytes) -> bytes:
        return data

    decode_jacket = load_jacket or read_image_bytes

    def release_images() -> None:
        nonlocal decoded_images
        for image in decoded_images:
            _close_image(image)
        decoded_images = ()

    def dispose() -> None:
        nonlocal disposed, jacket_image
        if disposed:
            return
        disposed = True
        remove_listener()
        for task in tuple(tasks):
            if not task.done():
                task.cancel()
        release_images()
        _close_image(jacket_image)
        jacket_image = None

    remove_listener = signal.add_callback(dispose)

    def task_of(awaitable: Awaitable[Any]) -> asyncio.Future[Any]:
        task = asyncio.ensure_future(awaitable)
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return task

    jacket_url_task = task_of(jacket_url)

    async def load_jacket_resource() -> Any | None:
        nonlocal jacket_image
        url = await jacket_url_task
        if not url:
            return None
        resolved = urljoin(page_url, url)
        raw = await _fetch_ok(resolved, signal, fetcher)
        loaded = decode_jacket(raw)
        if inspect.isawaitable(loaded):
            loaded = await loaded
        if disposed:
            _close_image(loaded)
            return None
        jacket_image = loaded
        return loaded

    jacket_task = task_of(load_jacket_resource())
    jacket_task.add_done_callback(_consume_result)

    async def read_hud() -> Any:
        scene_url = urljoin(base, SCENE_FILE)
        return read_scene(await _fetch_ok(scene_url, signal, fetcher))

    hud_task = task_of(read_hud())

    async def read_images() -> Sequence[Any]:
        nonlocal decoded_images
        scene = await hud_task
        texture_base = urljoin(base, TEXTURE_DIRECTORY)
        images = (
            await load_texture_images(scene, texture_base, signal)
            if load_texture_images is not None
            else ()
        )
        if disposed:
            for image in images:
                _close_image(image)
            return ()
        decoded_images = images
        return images

    images_task = task_of(read_images())
    song_task = task_of(song)
    abort_task = task_of(signal.wait())

    try:
        remaining = {hud_task, song_task, images_task, jacket_url_task}
        while remaining:
            done, _pending = await asyncio.wait(
                remaining | {abort_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if abort_task in done or signal.aborted:
                raise HudLoadAbortedError("HUD loading was aborted")
            for task in done:
                remaining.discard(task)
                task.result()
        hud = await hud_task
        loaded_song = await song_task
        images = await images_task
        selected_jacket_url = await jacket_url_task
        if disposed or signal.aborted:
            raise HudLoadAbortedError("HUD loading was aborted")

        def resources_dispose() -> None:
            dispose()

        resources = HudResources(
            hud=hud,
            song=loaded_song,
            images=images,
            jacket=jacket_task,
            expects_jacket=bool(selected_jacket_url),
            _release_images=release_images,
            _dispose=resources_dispose,
            _jacket_image=lambda: jacket_image,
        )
        return resources
    except BaseException:
        dispose()
        raise


__all__ = [
    "SCENE_FILE",
    "TEXTURE_DIRECTORY",
    "AbortSignalHandle",
    "CancellationSignal",
    "FetchResponse",
    "Fetcher",
    "HudLoadAbortedError",
    "HudResources",
    "JacketLoader",
    "SceneReader",
    "TextureLoader",
    "load_hud_resources",
]
