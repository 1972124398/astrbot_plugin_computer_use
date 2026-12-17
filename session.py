from __future__ import annotations

import asyncio
import math
import secrets
import time
from dataclasses import dataclass, field
from threading import Event

from .desktop import (
    OBSERVE_VALIDATOR,
    Capture,
    CaptureChanged,
    DesktopError,
    DesktopState,
    Frame,
    action_args,
    get_backend,
    validate_options,
)

FRAME_LIFETIME = 120
POST_ACTION_DELAY = 0.22


@dataclass(frozen=True)
class Owner:
    origin: str
    sender: str


@dataclass
class Session:
    owner: Owner
    deadline: float
    read_only: bool
    revoked: Event = field(default_factory=Event)
    frame: Frame | None = None

    def guard(self) -> None:
        if self.revoked.is_set() or time.monotonic() >= self.deadline:
            raise DesktopError("桌面会话已停止或到期，请发送 /cu start 重新开启。")


@dataclass(frozen=True)
class InputResult:
    screenshot: tuple[Frame, bytes] | None = None
    observation_error: str = ""


class DesktopSession:
    def __init__(self, minutes: int, image_max_side: int, allow_input: bool):
        self.minutes = minutes
        self.image_max_side = image_max_side
        self.allow_input = allow_input
        self.current: Session | None = None
        self.backend = None
        self.worker: asyncio.Task | None = None
        self.closed = False
        self.revision = 0

    def _active(self) -> Session | None:
        if self.current and time.monotonic() >= self.current.deadline:
            self._revoke()
        return self.current

    def _revoke(self) -> None:
        self.revision += 1
        if self.current:
            self.current.revoked.set()
            self.current = None

    async def start(
        self, owner: Owner, *, read_only: bool, duration_seconds: int | None = None
    ) -> Session:
        if self.closed:
            raise DesktopError("插件正在重载，请稍后重试。")
        session = self._active()
        if session and session.owner != owner:
            raise DesktopError(
                "已有其他管理员私聊在使用桌面。可发送 /cu stop 停止当前会话。"
            )
        revision = self.revision
        await self.probe()
        if self.closed:
            raise DesktopError("插件正在重载，请稍后重试。")
        if self.revision != revision:
            raise DesktopError("桌面会话状态已变化，请重新发送 /cu start。")
        self._revoke()
        self.current = Session(
            owner,
            time.monotonic() + (duration_seconds or self.minutes * 60),
            read_only or not self.allow_input,
        )
        return self.current

    def session_for(self, owner: Owner, *, exclusive: bool = True) -> Session | None:
        session = self._active()
        if session is not None and session.owner != owner:
            if exclusive:
                raise DesktopError("其他管理员私聊正在使用桌面。")
            return None
        return session

    def release(self, session: Session) -> None:
        if self.current is session:
            self._revoke()

    def verify(self, session: Session) -> None:
        session.guard()
        if self.current is not session:
            raise DesktopError("桌面会话已切换，请重新开始这次协助。")

    def stop(self) -> bool:
        active = self._active() is not None
        self._revoke()
        return active

    def status(self, owner: Owner, *, automatic: bool = False) -> str:
        session = self._active()
        if session is None:
            if automatic:
                return "桌面空闲，可以直接聊天。"
            return "未开启。发送 /cu start 开启控制，或 /cu start view 开启只读会话。"
        if session.owner != owner:
            return "其他管理员私聊正在使用桌面。"
        mode = "只读" if session.read_only else "可操作"
        seconds = math.ceil(session.deadline - time.monotonic())
        return f"已开启（{mode}），剩余 {max(0, seconds)} 秒。"

    def _require(self, owner: Owner) -> Session:
        session = self._active()
        if self.closed or session is None or session.owner != owner:
            raise DesktopError("请先在当前管理员私聊中发送 /cu start 开启桌面会话。")
        return session

    async def _run(self, func, *args, cancelled: Event | None = None):
        if self.worker and not self.worker.done():
            raise DesktopError("正在处理另一个桌面操作，请等它完成后重试。")
        worker = asyncio.create_task(asyncio.to_thread(func, *args))
        # Keep the desktop busy until the native call actually finishes, even after caller cancellation.
        self.worker = worker
        worker.add_done_callback(self._finish)
        try:
            return await asyncio.shield(worker)
        except asyncio.CancelledError:
            if cancelled is not None:
                cancelled.set()
            raise

    def _finish(self, worker: asyncio.Task) -> None:
        if self.worker is worker:
            self.worker = None
        if not worker.cancelled():
            worker.exception()

    async def probe(self) -> DesktopState:
        if self.closed:
            raise DesktopError("插件正在重载，请稍后重试。")
        if self.backend is None:
            self.backend = get_backend()
        return await self._run(self.backend.state)

    async def observe(
        self,
        owner: Owner,
        options: dict,
        *,
        usable_for_input: bool = True,
        preferred_monitor: int = 0,
    ) -> tuple[Frame, bytes]:
        session = self._require(owner)
        validate_options(OBSERVE_VALIDATOR, options)
        monitor = int(options.get("monitor", 0))
        region = options.get("region")
        if region is not None:
            region = [int(value) for value in region]

        def capture_screen():
            session.guard()
            target = monitor
            if "monitor" not in options and preferred_monitor:
                state = self.backend.state()
                if preferred_monitor <= len(state.displays):
                    target = preferred_monitor
            return self._capture(session.guard, target, region, self.image_max_side)

        capture = await self._run(capture_screen)
        return self._make_frame(session, capture, usable_for_input=usable_for_input)

    def _capture(self, guard, *args, **kwargs) -> Capture:
        try:
            return self.backend.capture(*args, **kwargs)
        except CaptureChanged:
            guard()
            return self.backend.capture(*args, **kwargs)

    def _make_frame(
        self, session: Session, capture: Capture, *, usable_for_input: bool
    ) -> tuple[Frame, bytes]:
        session.guard()
        frame = Frame(
            secrets.token_hex(8),
            capture.state,
            capture.monitor,
            capture.bounds,
            *capture.size,
            capture.captured_at,
            capture.cursor,
        )
        if usable_for_input:
            session.frame = frame
        return frame, capture.image

    async def act(self, owner: Owner, options: dict) -> InputResult:
        session = self._require(owner)
        if session.read_only:
            raise DesktopError(
                "当前会话为只读。允许输入时，可发送 /cu start 开启控制。"
            )
        args = action_args(options)
        frame = session.frame
        if (
            frame is None
            or options["frame_id"] != frame.id
            or time.monotonic() - frame.captured_at >= FRAME_LIFETIME
        ):
            raise DesktopError(
                "截图已失效。请调用 computer_use_observe 获取一张新截图。"
            )
        if self.worker and not self.worker.done():
            raise DesktopError("正在处理另一个桌面操作，请等它完成后重试。")
        session.frame = None
        cancelled = Event()

        def guard():
            session.guard()
            if cancelled.is_set():
                raise DesktopError("桌面操作已取消。")

        def execute():
            if time.monotonic() - frame.captured_at >= FRAME_LIFETIME:
                raise DesktopError("截图已过期，请重新观察。")
            guard()
            self.backend.execute(frame, options["action"], args, guard)
            if not options.get("observe_after", True):
                return None, ""
            cancelled.wait(POST_ACTION_DELAY)
            try:
                guard()
                capture = self._capture(
                    guard,
                    frame.monitor,
                    frame.region,
                    self.image_max_side,
                    expected_display=frame.state.displays[frame.monitor - 1],
                )
                return capture, ""
            except DesktopError as exc:
                return None, str(exc)
            except Exception as exc:
                return None, f"截图过程中发生异常（{type(exc).__name__}）。"

        capture, observation_error = await self._run(execute, cancelled=cancelled)
        if capture is not None:
            try:
                return InputResult(
                    screenshot=self._make_frame(session, capture, usable_for_input=True)
                )
            except DesktopError as exc:
                observation_error = str(exc)
        return InputResult(observation_error=observation_error)

    async def close(self) -> None:
        self.closed = True
        self._revoke()
        if self.worker:
            await asyncio.gather(asyncio.shield(self.worker), return_exceptions=True)
