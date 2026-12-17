"""Run desktop operations in the Windows session where the user is logged in."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import os
import secrets
from dataclasses import asdict
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener
from pathlib import Path

from .desktop import Capture, CaptureChanged, DesktopError, DesktopState, Display, Frame
from .windows import WindowsDesktop, process_session_id

APP_DIR = Path(os.environ["LOCALAPPDATA"]) / "AstrBot-ComputerUse"
KEY_FILE = APP_DIR / "desktop.key"


def _credentials(*, initialize: bool = False) -> tuple[str, bytes]:
    if initialize:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        try:
            with KEY_FILE.open("xb") as stream:
                stream.write(secrets.token_bytes(32))
        except FileExistsError:
            pass
    try:
        key = KEY_FILE.read_bytes()
    except FileNotFoundError as exc:
        raise DesktopError(
            "我还没有连上 Windows 桌面。请在登录的 Windows 账户安装并启动电脑助手。"
        ) from exc
    pipe = r"\\.\pipe\AstrBot-ComputerUse-" + hashlib.sha256(key).hexdigest()[:24]
    return pipe, key


def _display(data: dict) -> Display:
    return Display(data["name"], tuple(data["bounds"]), data["primary"])


def _state(data: dict) -> DesktopState:
    return DesktopState(
        tuple(_display(display) for display in data["displays"]),
        data["foreground"],
        data["focus"],
        tuple(data["window_bounds"]) if data["window_bounds"] else None,
    )


class DesktopBridge:
    def _request(self, command: str, *, guard=None, **options):
        pipe, key = _credentials()
        payload = json.dumps(
            {"command": command, **options}, ensure_ascii=False
        ).encode("utf-8")
        if len(payload) > 65536:
            raise DesktopError("这段输入超过桌面助手单次传输容量，请分段发送。")
        try:
            with Client(pipe, family="AF_PIPE", authkey=key) as connection:
                if guard:
                    guard()
                connection.send_bytes(payload)
                for _ in range(300):
                    if guard:
                        guard()
                    if connection.poll(0.05):
                        response = json.loads(connection.recv_bytes())
                        break
                else:
                    raise DesktopError("桌面助手响应超时，请重新查看屏幕。")
        except (EOFError, OSError, AuthenticationError) as exc:
            raise DesktopError(
                "我还没有连上 Windows 桌面。请确认已登录，且当前账户的电脑助手正在运行。"
            ) from exc
        if error := response.get("error"):
            exception = CaptureChanged if response.get("changed") else DesktopError
            raise exception(error)
        return response.get("result")

    def state(self) -> DesktopState:
        return _state(self._request("state"))

    def capture(self, monitor, region, max_side, *, expected_display=None) -> Capture:
        result = self._request(
            "capture",
            monitor=monitor,
            region=region,
            max_side=max_side,
            expected_display=asdict(expected_display) if expected_display else None,
        )
        return Capture(
            _state(result["state"]),
            result["monitor"],
            tuple(result["bounds"]),
            tuple(result["size"]),
            result["captured_at"],
            tuple(result["cursor"]) if result["cursor"] is not None else None,
            base64.b64decode(result["image"]),
        )

    def execute(self, frame: Frame, action: str, args: dict, guard) -> None:
        self._request(
            "execute", frame=asdict(frame), action=action, args=args, guard=guard
        )


def _handle(desktop: WindowsDesktop, connection, request: dict):
    def guard():
        # The client closes the pipe when the chat cancels or its deadline expires.
        if connection.poll():
            raise DesktopError("桌面操作已停止。")

    match request["command"]:
        case "state":
            return asdict(desktop.state())
        case "capture":
            expected = request["expected_display"]
            capture = desktop.capture(
                request["monitor"],
                request["region"],
                request["max_side"],
                expected_display=_display(expected) if expected else None,
            )
            result = asdict(capture)
            result["image"] = base64.b64encode(capture.image).decode("ascii")
            return result
        case "execute":
            frame = request["frame"]
            frame["state"] = _state(frame["state"])
            desktop.execute(Frame(**frame), request["action"], request["args"], guard)
            return None
        case _:
            raise DesktopError("电脑助手收到未知操作，请检查插件和助手版本。")


def serve() -> None:
    if process_session_id() == 0:
        raise DesktopError("请在已登录的 Windows 桌面启动电脑助手。")
    pipe, key = _credentials(initialize=True)
    desktop = WindowsDesktop()
    with Listener(pipe, family="AF_PIPE", authkey=key) as listener:
        while True:
            try:
                with listener.accept() as connection:
                    if not connection.poll(3):
                        continue
                    request = json.loads(connection.recv_bytes(65536))
                    try:
                        response = {"result": _handle(desktop, connection, request)}
                    except DesktopError as exc:
                        response = {
                            "error": str(exc),
                            "changed": isinstance(exc, CaptureChanged),
                        }
                    except Exception:
                        logging.exception("Desktop helper request failed")
                        response = {"error": "电脑助手执行失败，请重试。"}
                    connection.send_bytes(json.dumps(response).encode())
            except (EOFError, OSError, AuthenticationError, ValueError):
                continue


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--status", action="store_true")
    if parser.parse_args().status:
        print(f"桌面助手已连接，显示器 {len(DesktopBridge().state().displays)} 台。")
    else:
        try:
            serve()
        except Exception:
            logging.basicConfig(filename=APP_DIR / "desktop.log", level=logging.ERROR)
            logging.exception("Desktop helper stopped")
            raise


if __name__ == "__main__":
    main()
