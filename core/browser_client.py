"""壳这一侧的浏览器遥控器：起进程、发指令、收结果（13l）。

**为什么要一个进程**：见 core/browser_pack.py 的说明——QtWebEngine 只能在它
自己那套 venv 里跑，壳这边不 import 它一个类，也就不会被它的 ABI 拽住。

**为什么不是线程池**：浏览器窗口只有一个，指令必须排队一条条走；
所以这里只留一条管道 + 一个读线程，谁要结果谁等自己的 id。
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from core import browser_pack


class BrowserError(RuntimeError):
    pass


class Client:
    def __init__(self):
        self._proc = None
        self._reader = None
        self._lock = threading.RLock()
        self._pending: dict[int, dict] = {}
        self._next_id = 0
        self._ready = threading.Event()
        self.events: list[dict] = []           # 最近的状态推送（标题/地址），界面可以读
        self.on_event = None                   # 界面挂一个回调就能实时显示
        self._log_path = None

    # ---------- 起停

    def _spawn(self) -> None:
        st = browser_pack.state()
        if st["status"] != "installed":
            raise BrowserError("浏览器包还没装好：" + (st.get("why") or "去设置里装一下"))
        d = browser_pack.dirs()
        py = browser_pack.python()
        out = Path(browser_pack.home.ROOT) / "data" / "browser" / "shots"
        out.mkdir(parents=True, exist_ok=True)
        cmd = [str(py), str(d["host"]),
               "--profile", str(d["profile"]),
               "--out", str(out)]
        if getattr(self, "hidden", False):
            cmd.append("--start-hidden")
        self._log_path = Path(browser_pack.home.ROOT) / "data" / "logs"
        self._log_path.mkdir(parents=True, exist_ok=True)
        self._err = open(self._log_path / "browser-host.err.log", "a",
                         encoding="utf-8", errors="replace")
        self._proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._err,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._reader = threading.Thread(target=self._read, name="browser-host",
                                        daemon=True)
        self._reader.start()
        if not self._ready.wait(25):
            self.stop()
            raise BrowserError("浏览器进程 25 秒没起来，看 data/logs/browser-host.err.log")

    def _read(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:                  # noqa: BLE001  silent-ok: 一条坏行不该打断整条通道
                continue
            if msg.get("op") == "ready":
                self._ready.set()
                continue
            if msg.get("op") == "event":
                ev = {"kind": msg.get("kind"), "value": msg.get("value"),
                      "at": time.time()}
                self.events.append(ev)
                del self.events[:-40]
                if self.on_event is not None:
                    try:
                        self.on_event(ev)
                    except Exception:          # noqa: BLE001  silent-ok: 界面回调自己出错不该连累通道
                        pass
                continue
            box = self._pending.pop(int(msg.get("id") or 0), None)
            if box is not None:
                box["msg"] = msg
                box["ev"].set()
        # 进程没了：所有等着的都醒过来，别让人干等到超时
        for i in list(self._pending):
            box = self._pending.pop(i)
            box["msg"] = {"ok": False, "error": "浏览器进程退出了"}
            box["ev"].set()
        self._ready.set()

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> dict:
        with self._lock:
            if not self.running():
                self._spawn()
            return self.call("state")

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                try:
                    proc.stdin.write('{"id":0,"op":"quit"}\n')
                    proc.stdin.flush()
                except Exception:              # noqa: BLE001  silent-ok: 管道已经断了就直接杀
                    pass
                proc.wait(timeout=3)
        except Exception:                      # noqa: BLE001
            try:
                proc.kill()
            except OSError:                    # silent-ok: 已经退出就没什么可杀
                pass
        try:
            if self._err:
                self._err.close()
        except Exception:                      # noqa: BLE001  silent-ok: 日志句柄关不掉不影响停
            pass

    # ---------- 发指令

    def call(self, op: str, timeout: float = 60.0, **kw) -> dict:
        if not self.running():
            self.start()
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise BrowserError("浏览器进程不在")
        with self._lock:
            self._next_id += 1
            i = self._next_id
            box = {"ev": threading.Event(), "msg": None}
            self._pending[i] = box
            payload = {"id": i, "op": op}
            payload.update({k: v for k, v in kw.items() if v is not None})
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except Exception as e:            # noqa: BLE001
                self._pending.pop(i, None)
                raise BrowserError(f"指令发不出去（进程可能已经没了）：{e}")
        if not box["ev"].wait(timeout):
            self._pending.pop(i, None)
            raise BrowserError(f"「{op}」等了 {int(timeout)} 秒没回话")
        msg = box["msg"] or {"ok": False, "error": "没有结果"}
        if not msg.get("ok"):
            raise BrowserError(str(msg.get("error") or "失败"))
        return msg


CLIENT = Client()


def ui_available() -> bool:
    """有没有图形界面（浏览器窗口只能在有桌面会话时起）。"""
    return sys.platform.startswith("win") or bool(
        __import__("os").environ.get("DISPLAY"))
