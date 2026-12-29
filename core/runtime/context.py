"""一轮的上下文：`TurnContext`（S7c / 方案 §4.1、§4.2）。

为什么要有这个东西：ACCESS / 权限快照 / 无人值守这些「每轮都可能不一样」的东西，
以前是摆在模块全局里的——桌面正在跑，手机进来一改，两边互相污染（体检 P1-2/P1）。

这里只装**本轮**的信息，跟着这一轮从入口走到工具调用，用完就丢。
它不是全局，也不靠 ContextVar 隐式传播（`threading.Thread` 拿不到父线程的
context，S7a 之后工具是独立线程，隐式传播一定失效）。
"""
from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field, replace

_seq = itertools.count(1)
_seq_lock = threading.Lock()


def new_turn_id() -> str:
    """`t_<毫秒>-<序号>`：日志里能按时间排，同一毫秒内也不会撞。"""
    with _seq_lock:
        n = next(_seq)
    return "t_%d-%d" % (int(time.time() * 1000), n)


@dataclass(frozen=True)
class TurnContext:
    """一轮的身份证 + 本轮参数。**冻结**：跑起来之后谁都不许改它。

    - `sid`      这轮挂在哪个会话上（串行化、事件、认领都按它）
    - `turn_id`  全链路追踪号（S7j 的 trace 用它串）
    - `perm`     权限快照（`tools.registry.Perm`），None 表示用进程级那份
    - `access`   只读/标准/完全（perm 的 label 副本，给日志和界面看）
    - `unattended` 无人可问（手机/自治）：遇到审批一律拒，不挂起
    - `scope`    这一轮被允许的能力域（S7g 之后按域校验，现在只记账）
    - `origin`   谁提交的：desktop / phone / auto / resume / cli
    - `extras`   各入口自己的零碎（比如手机的订阅回调），不参与比较
    """

    sid: str
    turn_id: str = field(default_factory=new_turn_id)
    perm: object = None
    access: str = ""
    unattended: bool = False
    scope: frozenset = frozenset()
    origin: str = "desktop"
    started: float = field(default_factory=time.time)
    extras: dict = field(default_factory=dict)

    @classmethod
    def make(cls, sid: str, perm=None, *, access: str = "",
             unattended: bool = False, scope=(), origin: str = "desktop",
             extras: dict = None) -> "TurnContext":
        """按入口口径造一份。`access` 不传就从 perm 里取。"""
        if not access and perm is not None:
            access = str(getattr(perm, "access", "") or "")
        return cls(sid=str(sid or ""), perm=perm, access=access,
                   unattended=bool(unattended),
                   scope=frozenset(scope or ()), origin=origin,
                   extras=dict(extras or {}))

    def with_perm(self, perm) -> "TurnContext":
        """换一份权限快照（同一次提交里改档用；返回副本，原对象不动）。"""
        return replace(self, perm=perm,
                       access=str(getattr(perm, "access", "") or self.access))

    @property
    def age(self) -> float:
        """这轮已经跑了多久（秒）。看门狗与日志用。"""
        return max(0.0, time.time() - self.started)

    def brief(self) -> str:
        """一行摘要，给日志/事件用。不塞 perm 整份（太大，且带路径）。"""
        bits = [f"turn={self.turn_id}", f"sid={self.sid[:8]}",
                f"origin={self.origin}"]
        if self.access:
            bits.append(f"access={self.access}")
        if self.unattended:
            bits.append("unattended")
        return " ".join(bits)
