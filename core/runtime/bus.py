"""事件总线（S7i / D03）：内核发事件，视图订阅；视图发命令，内核接。

为什么要它：现在「一轮跑成什么样」只有**发起那一端**看得见——桌面的 emit 回调是谁传进来的
谁收，手机那边是另一条私有通道。于是同一件事想同时看（桌面 + 手机 + 以后的面板页），
只能各接一根线，接多了必然漏、必然重复。

总线只做三件小事：
    1. **发**：`publish({"type": ..., "sid": ...})`，补 `seq`（整个进程单调递增）与时间戳；
    2. **订**：`subscribe(fn, sid=None)` 只收关心的会话；返回令牌，`unsubscribe` 摘掉；
    3. **补**：`since(sid, seq)` 把落在这之后的最近事件补回来（每会话一个环形缓冲，
       视图晚到、重连、刷新，都能把错过的补上，不用内核知道谁在场）。

**边界**：总线不做线程调度（回调就在发布线程里跑，订阅方自己排队）、不做持久化
（重启即清空，历史在会话目录里）、不认事件内容（只有 `type/sid` 两个约定字段）。
这样它不会长成第二个内核。
"""
from __future__ import annotations

import threading
import time
from collections import deque

# 每会话保留多少条给「晚到的订阅者」补。500 条约等于几十轮的工具往返，
# 比这更远的请去读会话历史（`store.replay`），总线不抢存储的活。
KEEP = 500


class Bus:
    """进程内事件总线。一个进程一个（`core.runtime.BUS`）。"""

    def __init__(self, keep: int = KEEP):
        self._lock = threading.RLock()
        self._seq = 0
        self._subs: dict[int, tuple] = {}          # token -> (fn, sid)
        self._next_token = 0
        self._ring: dict[str, deque] = {}          # sid -> 最近事件
        self._keep = max(1, int(keep))
        self._errors: list = []                    # 订阅方抛异常记在这里，不炸发布方

    # ── 发 ──────────────────────────────────────────────────────────
    def publish(self, event: dict) -> dict:
        """补上 `seq` / `ts`，存一份进环形缓冲，再逐个通知订阅方。

        返回补好字段的那条（调用方可以顺手拿来打日志）。订阅方抛异常只记账，
        **不许把发布方带崩**——一条视图的 bug 不该中断一整轮对话。
        """
        ev = dict(event or {})
        with self._lock:
            self._seq += 1
            ev["seq"] = self._seq
            ev.setdefault("ts", time.time())
            sid = str(ev.get("sid") or "")
            if sid:
                q = self._ring.get(sid)
                if q is None:
                    q = self._ring[sid] = deque(maxlen=self._keep)
                q.append(dict(ev))
            subs = list(self._subs.values())
        for fn, want in subs:
            if want and want != str(ev.get("sid") or ""):
                continue
            try:
                fn(dict(ev))
            except Exception as e:                # noqa: BLE001  订阅方自己的错，记账就行
                self._errors.append((type(e).__name__, str(e)))
                del self._errors[:-50]            # 只留最近 50 条，别把内存吃光
        return ev

    # ── 订 ──────────────────────────────────────────────────────────
    def subscribe(self, fn, sid: str = None) -> int:
        """订阅。`sid` 给了就只收这条会话的事件；不给收全部。返回令牌。"""
        if not callable(fn):
            raise TypeError("订阅要一个可调用对象")
        with self._lock:
            self._next_token += 1
            tok = self._next_token
            self._subs[tok] = (fn, str(sid or ""))
            return tok

    def unsubscribe(self, token: int) -> bool:
        with self._lock:
            return self._subs.pop(int(token), None) is not None

    def subscribers(self) -> int:
        with self._lock:
            return len(self._subs)

    # ── 补 ──────────────────────────────────────────────────────────
    def since(self, sid: str, seq: int = 0) -> list:
        """这条会话在 `seq` 之后的事件（最多 `keep` 条，按发生顺序）。"""
        with self._lock:
            q = self._ring.get(str(sid or ""))
            if not q:
                return []
            return [dict(e) for e in q if int(e.get("seq") or 0) > int(seq or 0)]

    def last_seq(self) -> int:
        with self._lock:
            return self._seq

    # ── 维护 ────────────────────────────────────────────────────────
    def forget(self, sid: str) -> None:
        """忘掉一条会话的缓冲（会话被删时调）。"""
        with self._lock:
            self._ring.pop(str(sid or ""), None)

    def clear(self) -> None:
        """清空订阅与缓冲（测试 / 重新装配用）。"""
        with self._lock:
            self._subs.clear()
            self._ring.clear()
            self._seq = 0
            self._errors.clear()

    def errors(self) -> list:
        with self._lock:
            return list(self._errors)


class Commands:
    """视图 → 内核的命令口（D03 那一半）。

    视图只认**命令名 + 参数**，不 import 内核对象；谁来实现由组装根注册。
    这样 S7l 把视图搬出去的时候，UI 手里不再是 Agent/Broker，而是「发一个命令」。
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._h: dict = {}

    def register(self, name: str, fn) -> None:
        if not name:
            raise ValueError("命令名不能为空")
        if not callable(fn):
            raise TypeError(f"命令 {name} 的处理函数必须可调用")
        with self._lock:
            self._h[name] = fn

    def unregister(self, name: str) -> bool:
        with self._lock:
            return self._h.pop(name, None) is not None

    def names(self) -> list:
        with self._lock:
            return sorted(self._h)

    def send(self, name: str, **kw):
        """发一条命令。没注册就是明确的错（视图别指望「发了没人管」会被静默吞掉）。"""
        with self._lock:
            fn = self._h.get(name)
        if fn is None:
            raise KeyError(f"没有这条命令：{name}（现有：{', '.join(self.names()) or '无'}）")
        return fn(**kw)
