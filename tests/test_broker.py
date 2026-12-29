"""TurnBroker 与 TurnContext（S7c）：按会话串行、会话即实例、ctx 下发。

钉的是「两个入口撞同一条会话」这一类事故——桌面和手机各起一个 Agent、各自整文件
覆盖，手机聊的几轮被桌面下一次保存抹掉（体检 P1-2）。这里验：

1. 同一 sid 只会有一个 Agent 实例（副本机制没了）；
2. 同一 sid 的 turn 严格串行，不同 sid 可以并行；
3. `blocking=False` 撞上占用抛 `Busy`，不排队、不阻塞；
4. `TurnContext` 冻结、turn_id 唯一、能带着 perm/access/origin 走到 fn 里；
5. 异常不会被吞、闸门一定释放（否则这条会话就永久卡死）。
"""
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.runtime import BROKER, Busy, TurnContext

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok   " if ok else "  FAIL ") + name + (f" — {detail}" if detail else ""))


class FakeAgent:
    def __init__(self, name="fake"):
        self.name = name
        self.stopped = 0

    def stop(self):
        self.stopped += 1


def main():
    BROKER.reset()

    print("— 注册表：会话即实例 —")
    a1 = BROKER.agent_for("s1", lambda: FakeAgent("one"))
    a2 = BROKER.agent_for("s1", lambda: FakeAgent("two"))
    check("同 sid 拿到同一个实例", a1 is a2, f"{id(a1)} vs {id(a2)}")
    check("factory 只跑一次（第二个没被造出来）", a1.name == "one")
    a3 = BROKER.agent_for("s2", lambda: FakeAgent("three"))
    check("不同 sid 是两个实例", a3 is not a1)
    check("没 factory 也不注册过就返回 None", BROKER.agent_for("s999") is None)
    check("sessions 里有两条", sorted(BROKER.sessions()) == ["s1", "s2"],
          str(BROKER.sessions()))
    check("sid 为空直接报错",
          _raises(ValueError, lambda: BROKER.agent_for("")))
    BROKER.drop("s2")
    check("drop 之后重建", BROKER.agent_for("s2", lambda: FakeAgent("new")).name == "new")
    BROKER.reset()
    check("reset 清空注册表", BROKER.sessions() == [])

    print("— 串行：同一 sid 不并发 —")
    order = []
    gate = threading.Barrier(2)

    def work(ctx):
        order.append(("in", ctx.turn_id))
        time.sleep(0.12)
        order.append(("out", ctx.turn_id))

    def spawn(sid):
        gate.wait()
        BROKER.submit(sid, work)

    t1 = threading.Thread(target=spawn, args=("same",))
    t2 = threading.Thread(target=spawn, args=("same",))
    t1.start(); t2.start(); t1.join(); t2.join()
    check("两条都跑完了", len(order) == 4, str(order))
    check("严格交替（没有 in,in,out,out）",
          order[0][0] == "in" and order[1][0] == "out"
          and order[2][0] == "in" and order[3][0] == "out", str(order))
    check("两轮的 turn_id 不一样", order[0][1] != order[2][1])

    print("— 并行：不同 sid 互不挡 —")
    seen = []
    both_in = threading.Barrier(2, timeout=3)

    def slow(ctx):
        seen.append(ctx.sid)
        both_in.wait(2)        # 两边都能进来说明没互相卡
        time.sleep(0.02)

    t3 = threading.Thread(target=BROKER.submit, args=("p1", slow))
    t4 = threading.Thread(target=BROKER.submit, args=("p2", slow))
    t3.start(); t4.start(); t3.join(); t4.join()
    check("两个会话同刻都在跑", sorted(seen) == ["p1", "p2"], str(seen))

    print("— 占用：blocking=False 抛 Busy —")
    holder = threading.Event()
    release = threading.Event()

    def hold(ctx):
        holder.set()
        release.wait(3)

    th = threading.Thread(target=BROKER.submit, args=("busy1", hold))
    th.start()
    holder.wait(3)
    check("占用时 busy() 能报出 turn_id", bool(BROKER.busy("busy1")))
    check("live() 里能看到这一轮", "busy1" in BROKER.live())
    caught = False
    try:
        BROKER.submit("busy1", lambda ctx: None, blocking=False)
    except Busy:
        caught = True
    check("撞上占用抛 Busy", caught)
    release.set()
    th.join()
    check("跑完 busy 清空", BROKER.busy("busy1") == "")
    check("跑完 live 里也没了", BROKER.live().get("busy1") is None)

    print("— ctx：冻结、唯一、带参数 —")
    box = {}

    def peek(ctx):
        box["ctx"] = ctx
        return ctx

    class P:
        access = "full"

    got = BROKER.submit("c1", peek, perm=P(), unattended=True, origin="phone",
                        scope=("fs:read",), extras={"k": 1})
    ctx = box["ctx"]
    check("fn 拿到的是 TurnContext", isinstance(ctx, TurnContext))
    check("submit 把 ctx 返回来", got is ctx)
    check("sid 对得上", ctx.sid == "c1")
    check("没传 access 就从 perm 取", ctx.access == "full", ctx.access)
    check("无人值守标住了", ctx.unattended is True)
    check("scope 是 frozenset", isinstance(ctx.scope, frozenset) and "fs:read" in ctx.scope)
    check("origin 记得是谁提交的", ctx.origin == "phone")
    check("extras 带着走", ctx.extras.get("k") == 1)
    try:
        ctx.sid = "hack"
        check("ctx 冻结（改不动）", False)
    except Exception:                      # noqa: BLE001  冻结字段赋值必抛
        check("ctx 冻结（改不动）", True)
    check("with_perm 返回新对象、原对象不动",
          ctx.with_perm(P()) is not ctx and ctx.access == "full")
    check("两个 turn 的 id 不同",
          BROKER.submit("c2", lambda c: c).turn_id != ctx.turn_id)
    check("brief() 能拼出一行", "turn=" in ctx.brief() and "origin=phone" in ctx.brief())

    print("— 异常与释放：不许卡死一条会话 —")
    def boom(ctx):
        raise RuntimeError("炸了")

    threw = False
    try:
        BROKER.submit("e1", boom)
    except RuntimeError:
        threw = True
    check("fn 的异常原样抛出，不吞", threw)
    check("异常之后 live 清空", BROKER.live().get("e1") is None)
    check("异常之后闸门已释放（下一条能跑）",
          BROKER.submit("e1", lambda c: "ok") == "ok")
    check("sid 为空提交直接报错", _raises(ValueError, lambda: BROKER.submit("", boom)))
    check("fn 不是可调用对象报 TypeError",
          _raises(TypeError, lambda: BROKER.submit("x1", "not callable")))

    print("— 叫停 —")
    ag = FakeAgent()
    BROKER.register("st1", ag)
    check("cancel 打到 agent.stop", BROKER.cancel("st1") and ag.stopped == 1)
    check("没有 agent 的 sid 返回 False", BROKER.cancel("nobody") is False)
    check("cancel_all 只数正在跑的", BROKER.cancel_all() >= 0)

    BROKER.reset()
    ok = sum(1 for c in checks if c)
    print(f"\nTurnBroker {ok}/{len(checks)}: " + ("通过" if ok == len(checks) else "有失败"))
    return 0 if ok == len(checks) else 1


def _raises(exc, fn):
    try:
        fn()
    except exc:
        return True
    except Exception:                      # noqa: BLE001  抛了别的也算没按契约
        return False
    return False


if __name__ == "__main__":
    sys.exit(main())
