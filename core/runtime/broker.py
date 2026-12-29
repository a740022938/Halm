"""TurnBroker：所有一轮对话的**唯一入口**（S7c / 方案 §4.2）。

以前每条入口自己 new 一个 Agent 自己起线程：桌面一份、手机一份、自治再一份。
两个入口撞到同一条会话上就是双写（体检 P1-2：手机聊的几轮被桌面下一次保存
抹掉，反之亦然），全局状态也互相踩（P1）。

这里收三件事：

1. **按 sid 串行**：同一条会话同一时刻只有一个 turn 在跑；不同会话并行。
2. **会话即实例**：`sid → Agent` 注册表由它持有，谁要都拿同一个；副本机制删掉。
3. **每轮造 `TurnContext` 并下发**：谁提交的、算哪一轮、什么权限，全在 ctx 里，
   不靠模块全局。

用法（入口侧）：

    from core.runtime import BROKER
    BROKER.submit(sid, lambda ctx: agent.run(), origin="phone", unattended=True)

`submit` 默认阻塞到这一轮结束；`blocking=False` 时撞上「同一会话正在跑」直接
抛 `Busy`，由入口决定是排队还是告诉用户"电脑正在用这条会话"。

**边界**：这一刀只做入口、串行化、注册表与 ctx 下发。ctx 里的 `perm/scope`
真正被工具执行路径消费是 S7h 的事；现在它们随 ctx 一路带着，工具那层仍是
`registry.call(..., perm=)` 显式传。别急着在这里改工具协议。
"""
from __future__ import annotations

import threading

from core.infra.logging import log
from core.runtime.bus import Bus
from core.runtime.context import TurnContext


class Busy(RuntimeError):
    """同一条会话上已经有一轮在跑，而调用方要的是「不许等」。"""


class TurnBroker:
    def __init__(self, bus: Bus = None) -> None:
        self._lock = threading.RLock()
        self._agents: dict = {}          # sid -> Agent（会话即实例）
        self._gates: dict = {}           # sid -> Lock（串行化用；RLock 允许同线程重入）
        self._live: dict = {}            # sid -> TurnContext（正在跑的那一轮）
        self._order: list = []           # 最近用过的 sid，给界面/排障看
        # 一轮的开始/结束也发总线（S7i）：视图不用再自己猜"它跑完没有"。
        from core.runtime import BUS                 # 延迟取，避免 import 环
        self.bus = bus or BUS

    # ── 注册表：会话即实例 ──────────────────────────────────────────────
    def agent_for(self, sid: str, factory=None):
        """拿这条会话的 Agent。没有就让 `factory()` 造一个并记住。

        `factory` 只在第一次调用时执行；之后同一个 sid 谁要都是同一个实例
        ——「两个 Agent 各写一份同一个会话文件」从根上不可能再发生。
        没有 factory 又没注册过，返回 None（读方不该顺手造实例）。
        """
        sid = str(sid or "")
        if not sid:
            raise ValueError("sid 不能为空")
        with self._lock:
            cur = self._agents.get(sid)
            if cur is not None or factory is None:
                return cur
            made = factory()
            self._agents[sid] = made
            if sid not in self._order:
                self._order.append(sid)
            return made

    def register(self, sid: str, agent) -> None:
        """直接登记一个现成实例（迁移期：入口已经造好了 Agent 的情况）。"""
        sid = str(sid or "")
        if not sid:
            raise ValueError("sid 不能为空")
        with self._lock:
            self._agents[sid] = agent
            if sid not in self._order:
                self._order.append(sid)

    def drop(self, sid: str) -> None:
        """会话被删/被换：把注册表与闸门一起清掉，下次重建。"""
        sid = str(sid or "")
        with self._lock:
            self._agents.pop(sid, None)
            self._gates.pop(sid, None)
            self._live.pop(sid, None)
            if sid in self._order:
                self._order.remove(sid)

    def sessions(self) -> list:
        """注册表里现在有哪些会话（最近用过的在前）。"""
        with self._lock:
            return list(reversed(self._order))

    def agent(self, sid: str):
        with self._lock:
            return self._agents.get(str(sid or ""))

    # ── 串行化闸门 ────────────────────────────────────────────────────
    def gate(self, sid: str) -> threading.RLock:
        sid = str(sid or "")
        with self._lock:
            g = self._gates.get(sid)
            if g is None:
                g = threading.RLock()
                self._gates[sid] = g
            return g

    def busy(self, sid: str) -> str:
        """这条会话现在在跑哪一轮（turn_id）；没在跑返回空串。"""
        with self._lock:
            ctx = self._live.get(str(sid or ""))
            return ctx.turn_id if ctx else ""

    def live(self) -> dict:
        """正在跑的会话 → TurnContext 副本（界面显示"正在电脑上使用"用）。"""
        with self._lock:
            return dict(self._live)

    # ── 提交一轮 ──────────────────────────────────────────────────────
    def submit(self, sid: str, fn, *, perm=None, access: str = "",
               unattended: bool = False, scope=(), origin: str = "desktop",
               extras: dict = None, blocking: bool = True,
               timeout: float = None) -> TurnContext:
        """提交一轮：串行化 + 造 ctx + 跑 fn(ctx)。返回这一轮的 ctx。

        `blocking=False` 且闸门被占时抛 `Busy`（不排队、不阻塞界面线程）；
        `timeout` 是**排队等闸门**的上限，不是这一轮跑多久的上限。
        """
        sid = str(sid or "")
        if not sid:
            raise ValueError("sid 不能为空")
        if not callable(fn):
            raise TypeError("submit 要一个可调用对象（fn(ctx)）")
        gate = self.gate(sid)
        if blocking and timeout is None:
            got = gate.acquire()
        elif blocking:
            got = gate.acquire(timeout=float(timeout))
        else:
            got = gate.acquire(blocking=False)
        if not got:
            raise Busy(f"这条会话正在跑另一轮：{self.busy(sid) or '未知'}")
        ctx = TurnContext.make(sid, perm=perm, access=access,
                               unattended=unattended, scope=scope,
                               origin=origin, extras=extras)
        with self._lock:
            self._live[sid] = ctx
            if sid in self._order:
                self._order.remove(sid)
            self._order.append(sid)
        try:
            log(f"turn 开始 {ctx.brief()}")
            self.bus.publish({"type": "turn_started", "sid": sid,
                              "turn_id": ctx.turn_id, "origin": ctx.origin,
                              "access": ctx.access, "unattended": ctx.unattended})
            out = fn(ctx)
            log(f"turn 结束 {ctx.turn_id} {ctx.age:.1f}s")
            self.bus.publish({"type": "turn_finished", "sid": sid,
                              "turn_id": ctx.turn_id, "origin": ctx.origin,
                              "elapsed": round(ctx.age, 3)})
            return ctx if out is None else out
        except BaseException as e:
            # 跑崩了也要发「结束」：视图只认这一个信号解锁，漏一条界面就一直忙。
            # 顺带把「哪一层崩的、原话是什么、对应哪个错误码」写进事件（S7j）：
            # 界面能显示码，用户报障时把码一给，日志里直接定位。
            from core.infra import errcode
            code = errcode.code_for("core.runtime.broker.submit")
            self.bus.publish({"type": "turn_finished", "sid": sid,
                              "turn_id": ctx.turn_id, "origin": ctx.origin,
                              "elapsed": round(ctx.age, 3), "error": True,
                              "error_text": f"{type(e).__name__}: {e}"[:300],
                              "code": code})
            raise
        finally:
            with self._lock:
                if self._live.get(sid) is ctx:
                    self._live.pop(sid, None)
            gate.release()

    # ── 叫停 ──────────────────────────────────────────────────────────
    def cancel(self, sid: str) -> bool:
        """叫停这条会话上的一轮。返回有没有东西可停。"""
        agent = self.agent(sid)
        if agent is None or not hasattr(agent, "stop"):
            return False
        agent.stop()
        return True

    def cancel_all(self) -> int:
        """叫停注册表里所有还在跑的（退出程序时用）。"""
        n = 0
        for sid in self.sessions():
            if self.busy(sid) and self.cancel(sid):
                n += 1
        return n

    # ── 测试/换配置时重置 ──────────────────────────────────────────────
    def reset(self) -> None:
        """清空注册表与闸门（只给测试和「重载配置」用，别在跑着的时候叫）。"""
        with self._lock:
            self._agents.clear()
            self._gates.clear()
            self._live.clear()
            self._order.clear()


# 进程内唯一的一个。入口一律 `from core.runtime import BROKER`；
# 测试要隔离就 `BROKER.reset()`，不要另外造实例去替它。
BROKER = TurnBroker()
