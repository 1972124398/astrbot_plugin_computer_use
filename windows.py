from __future__ import annotations

import ctypes as ct
import io
import re
import time
from contextlib import contextmanager
from ctypes import wintypes as wt

from .desktop import (
    VK,
    Capture,
    CaptureChanged,
    DesktopError,
    DesktopState,
    Display,
    Frame,
)

DESKTOP_READOBJECTS = 0x0001
UOI_NAME = 2
DPI_PER_MONITOR_V2 = -4
MONITOR_PRIMARY = 1
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSE_MOVE = 0x0001
MOUSE_ABSOLUTE = 0x8000
MOUSE_VIRTUAL_DESKTOP = 0x4000
MOUSE_WHEEL, MOUSE_HWHEEL = 0x0800, 0x1000
BUTTONS = {
    "left": (0x0002, 0x0004),
    "right": (0x0008, 0x0010),
    "middle": (0x0020, 0x0040),
}
KEY_EXTENDED, KEY_UP, KEY_UNICODE = 0x0001, 0x0002, 0x0004
EXTENDED_KEYS = {
    VK[key]
    for key in (
        "win",
        "insert",
        "delete",
        "home",
        "end",
        "pageup",
        "pagedown",
        "left",
        "right",
        "up",
        "down",
    )
}


class MonitorInfo(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("monitor", wt.RECT),
        ("work", wt.RECT),
        ("flags", wt.DWORD),
        ("device", wt.WCHAR * 32),
    ]


class GuiThreadInfo(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD),
        ("flags", wt.DWORD),
        ("active", wt.HWND),
        ("focus", wt.HWND),
        ("capture", wt.HWND),
        ("menu_owner", wt.HWND),
        ("move_size", wt.HWND),
        ("caret", wt.HWND),
        ("caret_rect", wt.RECT),
    ]


class MouseInput(ct.Structure):
    _fields_ = [
        ("x", wt.LONG),
        ("y", wt.LONG),
        ("data", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("extra", ct.c_size_t),
    ]


class KeyboardInput(ct.Structure):
    _fields_ = [
        ("key", wt.WORD),
        ("scan", wt.WORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("extra", ct.c_size_t),
    ]


class InputPayload(ct.Union):
    # MOUSEINPUT is the largest union member and provides the native INPUT alignment.
    _fields_ = [("mouse", MouseInput), ("keyboard", KeyboardInput)]


class Input(ct.Structure):
    _fields_ = [("type", wt.DWORD), ("payload", InputPayload)]


MONITOR_CALLBACK = ct.WINFUNCTYPE(
    wt.BOOL, wt.HMONITOR, wt.HDC, ct.POINTER(wt.RECT), wt.LPARAM
)


def mouse(flags: int, *, x: int = 0, y: int = 0, data: int = 0) -> Input:
    return Input(INPUT_MOUSE, InputPayload(mouse=MouseInput(x, y, data, flags, 0, 0)))


def key(vk: int, *, up: bool = False, unit: int | None = None) -> Input:
    flags = (
        KEY_UNICODE
        if unit is not None
        else (KEY_EXTENDED if vk in EXTENDED_KEYS else 0)
    )
    if up:
        flags |= KEY_UP
    return Input(
        INPUT_KEYBOARD, InputPayload(keyboard=KeyboardInput(vk, unit or 0, flags, 0, 0))
    )


def text_events(text: str) -> list[Input]:
    events = []
    for char in text:
        if char in ("\n", "\t"):
            vk = VK["enter"] if char == "\n" else VK["tab"]
            events.extend((key(vk), key(vk, up=True)))
            continue
        encoded = char.encode("utf-16-le")
        for index in range(0, len(encoded), 2):
            unit = int.from_bytes(encoded[index : index + 2], "little")
            events.extend((key(0, unit=unit), key(0, up=True, unit=unit)))
    return events


def process_session_id() -> int:
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.ProcessIdToSessionId.argtypes = (wt.DWORD, ct.POINTER(wt.DWORD))
    kernel.ProcessIdToSessionId.restype = wt.BOOL
    session = wt.DWORD()
    if not kernel.ProcessIdToSessionId(kernel.GetCurrentProcessId(), ct.byref(session)):
        raise DesktopError("无法读取当前 Windows 会话。")
    return session.value


class WindowsDesktop:
    def __init__(self):
        self.user = ct.WinDLL("user32", use_last_error=True)
        self.kernel = ct.WinDLL("kernel32", use_last_error=True)
        self.wts = ct.WinDLL("wtsapi32", use_last_error=True)
        try:
            self._bind_functions()
        except AttributeError as exc:
            raise DesktopError(
                "Windows 版本缺少所需的 DPI 接口，请使用更新的 Windows 10/11。"
            ) from exc

    def _bind_functions(self) -> None:
        handle, dword = wt.HANDLE, wt.DWORD
        definitions = (
            (self.user, "SetThreadDpiAwarenessContext", handle, (handle,)),
            (
                self.user,
                "EnumDisplayMonitors",
                wt.BOOL,
                (wt.HDC, ct.POINTER(wt.RECT), MONITOR_CALLBACK, wt.LPARAM),
            ),
            (
                self.user,
                "GetMonitorInfoW",
                wt.BOOL,
                (wt.HMONITOR, ct.POINTER(MonitorInfo)),
            ),
            (self.user, "GetForegroundWindow", wt.HWND, ()),
            (
                self.user,
                "GetGUIThreadInfo",
                wt.BOOL,
                (dword, ct.POINTER(GuiThreadInfo)),
            ),
            (self.user, "GetWindowRect", wt.BOOL, (wt.HWND, ct.POINTER(wt.RECT))),
            (self.user, "GetCursorPos", wt.BOOL, (ct.POINTER(wt.POINT),)),
            (self.user, "GetDoubleClickTime", wt.UINT, ()),
            (self.user, "WindowFromPoint", wt.HWND, (wt.POINT,)),
            (self.user, "GetAncestor", wt.HWND, (wt.HWND, wt.UINT)),
            (self.user, "OpenInputDesktop", handle, (dword, wt.BOOL, dword)),
            (self.user, "CloseDesktop", wt.BOOL, (handle,)),
            (self.user, "GetThreadDesktop", handle, (dword,)),
            (
                self.user,
                "GetUserObjectInformationW",
                wt.BOOL,
                (handle, ct.c_int, ct.c_void_p, dword, ct.POINTER(dword)),
            ),
            (self.user, "GetAsyncKeyState", ct.c_short, (ct.c_int,)),
            (self.user, "SendInput", wt.UINT, (wt.UINT, ct.POINTER(Input), ct.c_int)),
            (self.kernel, "GetCurrentThreadId", dword, ()),
            (
                self.wts,
                "WTSQuerySessionInformationW",
                wt.BOOL,
                (handle, dword, ct.c_int, ct.POINTER(ct.c_void_p), ct.POINTER(dword)),
            ),
            (self.wts, "WTSFreeMemory", None, (ct.c_void_p,)),
        )
        for library, name, result, arguments in definitions:
            function = getattr(library, name)
            function.restype = result
            function.argtypes = arguments

    @contextmanager
    def _physical_pixels(self):
        previous = self.user.SetThreadDpiAwarenessContext(DPI_PER_MONITOR_V2)
        if not previous:
            raise DesktopError("无法使用 Windows 每显示器 DPI 坐标。")
        try:
            yield
        finally:
            self.user.SetThreadDpiAwarenessContext(previous)

    def _desktop_name(self, handle) -> str:
        name = ct.create_unicode_buffer(256)
        size = wt.DWORD()
        if handle and self.user.GetUserObjectInformationW(
            handle, UOI_NAME, name, ct.sizeof(name), ct.byref(size)
        ):
            return name.value
        return ""

    def _has_active_session(self) -> bool:
        buffer = ct.c_void_p()
        size = wt.DWORD()
        # WTS_CURRENT_SESSION, WTSConnectState, WTSActive
        if not self.wts.WTSQuerySessionInformationW(
            None, 0xFFFFFFFF, 8, ct.byref(buffer), ct.byref(size)
        ):
            return False
        try:
            return bool(
                buffer.value
                and size.value >= ct.sizeof(ct.c_int)
                and ct.cast(buffer, ct.POINTER(ct.c_int)).contents.value == 0
            )
        finally:
            self.wts.WTSFreeMemory(buffer)

    def _foreground(self) -> int:
        input_desktop = self.user.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        if input_desktop:
            try:
                active_name = self._desktop_name(input_desktop)
                thread_desktop = self.user.GetThreadDesktop(
                    self.kernel.GetCurrentThreadId()
                )
                if (
                    active_name
                    and active_name == self._desktop_name(thread_desktop)
                    and self._has_active_session()
                ):
                    return self.user.GetForegroundWindow() or 0
            finally:
                self.user.CloseDesktop(input_desktop)
        raise DesktopError(
            "Windows 桌面不可用。请解锁并保持桌面会话连接，在登录的用户会话中运行 AstrBot。"
        )

    def _state(self) -> DesktopState:
        foreground = self._foreground()
        focus, window_bounds = self._window_state(foreground)
        displays = []

        @MONITOR_CALLBACK
        def collect(handle, _dc, _rect, _data):
            info = MonitorInfo()
            info.size = ct.sizeof(info)
            if not self.user.GetMonitorInfoW(handle, ct.byref(info)):
                return False
            rect = info.monitor
            displays.append(
                Display(
                    info.device,
                    (rect.left, rect.top, rect.right, rect.bottom),
                    bool(info.flags & MONITOR_PRIMARY),
                )
            )
            return True

        if not self.user.EnumDisplayMonitors(None, None, collect, 0) or not displays:
            raise DesktopError("没有找到可用的显示器。")
        displays.sort(key=lambda display: (not display.primary, display.name))
        return DesktopState(tuple(displays), foreground, focus, window_bounds)

    def _window_state(self, foreground: int):
        gui = GuiThreadInfo()
        gui.size = ct.sizeof(gui)
        focus = (
            gui.focus
            if foreground and self.user.GetGUIThreadInfo(0, ct.byref(gui))
            else None
        )
        rect = wt.RECT()
        bounds = None
        if foreground and self.user.GetWindowRect(foreground, ct.byref(rect)):
            bounds = (rect.left, rect.top, rect.right, rect.bottom)
        return focus, bounds

    def _cursor(self) -> tuple[int, int] | None:
        point = wt.POINT()
        if self.user.GetCursorPos(ct.byref(point)):
            return point.x, point.y
        return None

    def state(self) -> DesktopState:
        with self._physical_pixels():
            return self._state()

    def capture(
        self,
        monitor: int,
        region: list[int] | tuple[int, int, int, int] | None,
        max_side: int,
        *,
        expected_display: Display | None = None,
    ) -> Capture:
        try:
            from PIL import Image, ImageGrab
        except ImportError as exc:
            raise DesktopError(
                "缺少 Pillow，请安装插件的 requirements.txt 后重载。"
            ) from exc
        with self._physical_pixels():
            state = self._state()
            monitor = monitor or 1
            if not 1 <= monitor <= len(state.displays):
                raise DesktopError(
                    f"显示器编号应为 1–{len(state.displays)}，也可以用 0 选择主屏。"
                )
            display = state.displays[monitor - 1]
            if expected_display is not None and display != expected_display:
                raise DesktopError("显示器布局已变化，请重新选择屏幕。")
            left, top, right, bottom = display.bounds
            if region is not None:
                x, y, width, height = region
                if not (
                    width
                    and height
                    and x + width <= right - left
                    and y + height <= bottom - top
                ):
                    raise DesktopError(
                        "裁剪区域超出所选显示器范围，宽度和高度须大于零。"
                    )
                left, top, right, bottom = (
                    left + x,
                    top + y,
                    left + x + width,
                    top + y + height,
                )
            bounds = (left, top, right, bottom)
            try:
                with ImageGrab.grab(
                    bbox=bounds, include_layered_windows=True, all_screens=True
                ) as image:
                    captured_at = time.monotonic()
                    cursor = self._cursor()
                    if self._state() != state:
                        raise CaptureChanged(
                            "截图期间窗口、焦点或显示器布局发生变化，请重新截图。"
                        )
                    image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                    buffer = io.BytesIO()
                    image.save(buffer, "JPEG", quality=86, subsampling=0)
                    return Capture(
                        state,
                        monitor,
                        bounds,
                        image.size,
                        captured_at,
                        cursor,
                        buffer.getvalue(),
                    )
            except OSError as exc:
                raise DesktopError(
                    "Windows 截图失败，请检查桌面是否解锁并保持连接。"
                ) from exc

    def _send(self, events: list[Input], releases: list[Input] | None = None) -> None:
        if self.user.SendInput(
            len(events), (Input * len(events))(*events), ct.sizeof(Input)
        ) == len(events):
            return
        if releases:
            self.user.SendInput(
                len(releases), (Input * len(releases))(*releases), ct.sizeof(Input)
            )
        raise DesktopError(
            "Windows 未完整接收输入。请检查焦点、活动桌面和应用权限，再截图确认结果。"
        )

    def _drag(self, start, end, down, up, guard, position) -> None:
        self._send([position(*start), down], [up])
        try:
            for step in range(1, 13):
                time.sleep(0.025)
                guard()
                x = (start[0] * (12 - step) + end[0] * step) // 12
                y = (start[1] * (12 - step) + end[1] * step) // 12
                self._send([position(x, y)])
        finally:
            self._send([up])

    def execute(self, frame: Frame, action: str, args: dict, guard) -> None:
        with self._physical_pixels():
            if self._state() != frame.state:
                raise DesktopError("窗口位置、焦点或显示器布局已变化，请重新截图。")
            # A held real modifier or mouse button changes the meaning of synthetic input.
            if any(
                self.user.GetAsyncKeyState(vk) < 0
                for vk in (0x01, 0x02, 0x04, 0x10, 0x11, 0x12, 0x5B, 0x5C)
            ):
                raise DesktopError(
                    "检测到实体键盘修饰键或鼠标按钮仍被按住，请松开后重试。"
                )
            guard()
            if action == "press":
                keys = args["keys"]
                releases = [key(vk, up=True) for vk in reversed(keys)]
                self._send([key(vk) for vk in keys] + releases, releases)
                return
            if action == "type":
                self._type(frame, args["text"], guard)
                return

            bounds = [display.bounds for display in frame.state.displays]
            left, top = min(rect[0] for rect in bounds), min(rect[1] for rect in bounds)
            width = max(rect[2] for rect in bounds) - left
            height = max(rect[3] for rect in bounds) - top

            def position(x, y):
                nx = min(65535, ((x - left) * 65536 + width - 1) // width)
                ny = min(65535, ((y - top) * 65536 + height - 1) // height)
                return mouse(
                    MOUSE_MOVE | MOUSE_ABSOLUTE | MOUSE_VIRTUAL_DESKTOP, x=nx, y=ny
                )

            start = frame.point(args["x"], args["y"])
            move = position(*start)
            if action == "move":
                self._send([move])
                return
            if action == "scroll":
                direction = args["direction"]
                flags = MOUSE_HWHEEL if direction in ("left", "right") else MOUSE_WHEEL
                delta = args.get("steps", 3) * (
                    120 if direction in ("up", "right") else -120
                )
                self._send([move, mouse(flags, data=delta)])
                return
            down, up = (mouse(flag) for flag in BUTTONS[args.get("button", "left")])
            if action == "drag":
                end = frame.point(args["to_x"], args["to_y"])
                self._drag(start, end, down, up, guard, position)
                return
            if action == "double_click":
                self._double_click(start, move, down, up, guard)
            else:
                self._send([move, down, up], [up])

    def _double_click(self, point, move, down, up, guard) -> None:
        def target():
            window = self.user.WindowFromPoint(wt.POINT(*point))
            return self.user.GetAncestor(window, 2) if window else None  # GA_ROOT

        original_target = target()
        if not original_target:
            raise DesktopError("双击位置没有可用的窗口，请重新观察。")
        guard()
        self._send([move, down, up], [up])
        interval = min(0.045, self.user.GetDoubleClickTime() / 3000)
        time.sleep(interval)
        try:
            self._foreground()
            if target() != original_target:
                raise DesktopError("双击位置的窗口已变化，请重新观察。")
            guard()
            self._send([move, down, up], [up])
        except DesktopError as exc:
            raise DesktopError(f"第一次单击已提交。{exc}") from exc

    def _type(self, frame: Frame, text: str, guard) -> None:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        sent = 0
        # Check focus again after keys such as Tab or Enter that may switch controls.
        for match in re.finditer(r"[^\n\t]{1,32}|[\n\t]", text):
            chunk = match.group()
            events = text_events(chunk)
            try:
                if (
                    self.user.GetForegroundWindow() != frame.state.foreground
                    or self._window_state(frame.state.foreground)
                    != (frame.state.focus, frame.state.window_bounds)
                ):
                    raise DesktopError("键盘焦点已变化，请重新截图。")
                guard()
                self._send(events, events[1::2])
            except DesktopError as exc:
                if sent:
                    raise DesktopError(
                        f"已提交前 {sent} 个字符的输入。{exc} 请核对实际内容后再继续。"
                    ) from exc
                raise
            sent += len(chunk)
            if sent < len(text):
                time.sleep(0.02)
