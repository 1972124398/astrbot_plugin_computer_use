from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator


class DesktopError(Exception):
    """An expected failure that can be shown to the user or agent."""


class CaptureChanged(DesktopError):
    """The desktop changed while an image was being taken."""


@dataclass(frozen=True)
class Display:
    name: str
    bounds: tuple[int, int, int, int]
    primary: bool


@dataclass(frozen=True)
class DesktopState:
    displays: tuple[Display, ...]
    foreground: int
    focus: int | None = None
    window_bounds: tuple[int, int, int, int] | None = None


@dataclass(frozen=True)
class Capture:
    state: DesktopState
    monitor: int
    bounds: tuple[int, int, int, int]
    size: tuple[int, int]
    captured_at: float
    cursor: tuple[int, int] | None
    image: bytes


@dataclass(frozen=True)
class Frame:
    id: str
    state: DesktopState
    monitor: int
    bounds: tuple[int, int, int, int]
    width: int
    height: int
    captured_at: float
    cursor: tuple[int, int] | None = None

    @property
    def region(self) -> tuple[int, int, int, int]:
        left, top, right, bottom = self.bounds
        monitor_left, monitor_top, _, _ = self.state.displays[self.monitor - 1].bounds
        return left - monitor_left, top - monitor_top, right - left, bottom - top

    def cursor_pixel(self) -> tuple[int, int] | None:
        if self.cursor is None:
            return None
        x, y = self.cursor
        left, top, right, bottom = self.bounds
        if left <= x < right and top <= y < bottom:
            return (x - left) * self.width // (right - left), (
                y - top
            ) * self.height // (bottom - top)
        return None

    def point(self, x: int, y: int) -> tuple[int, int]:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise DesktopError(f"坐标超出截图范围（{self.width} × {self.height}）。")
        left, top, right, bottom = self.bounds
        return (
            left + (2 * x + 1) * (right - left) // (2 * self.width),
            top + (2 * y + 1) * (bottom - top) // (2 * self.height),
        )


def get_backend():
    if sys.platform != "win32":
        raise DesktopError("当前版本需要运行在有交互桌面的 Windows 10/11 上。")
    from .windows import WindowsDesktop, process_session_id

    if process_session_id() == 0:
        from .desktop_bridge import DesktopBridge

        return DesktopBridge()

    return WindowsDesktop()


VK = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "alt": 0x12,
    "esc": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "win": 0x5B,
    **{chr(vk).lower(): vk for vk in (*range(0x30, 0x3A), *range(0x41, 0x5B))},
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}
MODIFIERS = {"ctrl", "alt", "shift", "win"}


def shortcut(keys: list[str]) -> list[int]:
    keys = [key.lower() for key in keys]
    if any(key not in VK for key in keys) or len(set(keys)) != len(keys):
        raise DesktopError(
            "包含不支持或重复的按键。请使用 ctrl、alt、win、shift、字母数字或常用功能键。"
        )
    if any(key not in MODIFIERS for key in keys[:-1]):
        raise DesktopError('快捷键格式为若干修饰键加一个主键，例如 ["ctrl", "a"]。')
    return [VK[key] for key in keys]


def object_schema(properties: dict, *required: str) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


UNSIGNED = {"type": "integer", "minimum": 0}
OBSERVE_SCHEMA = object_schema(
    {
        "monitor": {
            **UNSIGNED,
            "description": "Omit for the configured default. 0 means primary. Other IDs are listed in the result.",
        },
        "region": {
            "type": "array",
            "items": UNSIGNED,
            "minItems": 4,
            "maxItems": 4,
            "description": "Optional crop [left, top, width, height] in the selected monitor's native pixels.",
        },
    }
)
ACTION_FIELDS = {
    "x": UNSIGNED,
    "y": UNSIGNED,
    "to_x": UNSIGNED,
    "to_y": UNSIGNED,
    "button": {"type": "string", "enum": ["left", "right", "middle"]},
    "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
    "steps": {"type": "integer", "minimum": 1, "maximum": 10},
    "text": {"type": "string", "minLength": 1, "maxLength": 1024},
    "keys": {
        "type": "array",
        "minItems": 1,
        "maxItems": 5,
        "uniqueItems": True,
        "items": {"type": "string", "minLength": 1, "maxLength": 12},
    },
}
ACTION_ARGS = {
    "move": (("x", "y"), ()),
    "click": (("x", "y"), ("button",)),
    "double_click": (("x", "y"), ("button",)),
    "drag": (("x", "y", "to_x", "to_y"), ("button",)),
    "scroll": (("x", "y", "direction"), ("steps",)),
    "type": (("text",), ()),
    "press": (("keys",), ()),
}
ACTION_SCHEMA = object_schema(
    {
        "frame_id": {
            "type": "string",
            "description": "ID from the latest screenshot returned by observe or a previous action.",
        },
        "action": {"type": "string", "enum": list(ACTION_ARGS)},
        "observe_after": {
            "type": "boolean",
            "description": "Return a fresh screenshot of the same screen or crop after this input. Defaults to true.",
        },
        **ACTION_FIELDS,
    },
    "frame_id",
    "action",
)
OBSERVE_VALIDATOR = Draft202012Validator(OBSERVE_SCHEMA)
ACTION_VALIDATOR = Draft202012Validator(ACTION_SCHEMA)


def validate_options(validator: Draft202012Validator, options: dict[str, Any]) -> None:
    error = next(validator.iter_errors(options), None)
    if error is not None:
        # Do not echo arbitrary text or arguments back in validation errors.
        field = next(iter(error.path), "请求")
        raise DesktopError(f"{field} 参数缺失、超出范围或格式有误，请检查工具参数。")


def action_args(options: dict[str, Any]) -> dict[str, Any]:
    validate_options(ACTION_VALIDATOR, options)
    action = options["action"]
    required, optional = ACTION_ARGS[action]
    fields = options.keys() - {"action", "frame_id", "observe_after"}
    if not set(required) <= fields <= set(required + optional):
        names = "、".join(required)
        raise DesktopError(f"{action} 需要参数 {names}，请检查传入字段。")
    args = {name: options[name] for name in fields}
    if "keys" in args:
        args["keys"] = shortcut(args["keys"])
    if "text" in args:
        if any(ord(char) < 32 and char not in "\r\n\t" for char in args["text"]):
            raise DesktopError("输入文本含有不支持的控制字符。")
        try:
            args["text"].encode("utf-16-le")
        except UnicodeEncodeError as exc:
            raise DesktopError("输入文本不是有效的 Unicode。") from exc
    for field in ("x", "y", "to_x", "to_y", "steps"):
        if field in args:
            args[field] = int(args[field])
    return args
