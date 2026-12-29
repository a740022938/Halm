"""侧车生命周期 supervisor 测试（S7f / D05+E03 + P2-6 代次号）。

验六件事：
    1. 启动按 order、**一台失败不挡别人**，失败原因逐台记账；
    2. 关停**逆序**，一台关不掉不影响别的；
    3. 重启策略：`never` 不动手、`on-fail` 不健康才重拉、次数到顶停手；
    4. `healthy` 没给探针时退回「running」；探针抛异常算不健康（不炸主管）；
    5. `LatestGen` 只有最后一次发起算数（P2-6：预热线程晚回来别覆盖新结果）；
    6. MCP 那边登记进 supervisor 时，`restart` / `order` 从侧车 manifest 取到。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import supervisor as sup_mod  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


class Fake:
    """一台假服务：记下谁起谁停，能自己「坏掉」。"""

    def __init__(self, name, log, order=0, fail_start=False, healthy=True):
        self.name = name
        self.log = log
        self.order = order
        self.fail_start = fail_start
        self.up = False
        self._healthy = healthy
        self.start_calls = 0
        self.stop_calls = 0

    def start(self):
        self.start_calls += 1
        if self.fail_start:
            raise RuntimeError(f"{self.name} 起不来（假装的）")
        self.up = True
        self.log.append(f"start:{self.name}")

    def stop(self):
        self.stop_calls += 1
        self.up = False
        self.log.append(f"stop:{self.name}")

    def healthy(self):
        return self.up and self._healthy


def main():
    print("1. 启动按 order，失败不挡别人")
    log = []
    s = sup_mod.Supervisor()
    a = Fake("a", log, order=30)
    b = Fake("b", log, order=10, fail_start=True)
    c = Fake("c", log, order=20)
    for f in (a, b, c):
        s.add(sup_mod.Service(f.name, start=f.start, stop=f.stop, healthy=f.healthy, order=f.order))
    got = s.start_all()
    check("三台都有回执", len(got) == 3, str([(g["name"], g["ok"]) for g in got]))
    check("按 order 起（b 起不来所以没进日志）", log == ["start:c", "start:a"], str(log))
    check("失败的那台记了原因", any(not g["ok"] and "假装的" in g["error"] for g in got),
          str([g["error"] for g in got if not g["ok"]]))
    check("成功的两台在跑", s.health() == {"a": True, "b": False, "c": True}, str(s.health()))

    print("2. 关停逆序")
    log.clear()
    s.stop_all()
    check("后起的先关", log == ["stop:a", "stop:c", "stop:b"], str(log))

    print("3. 重启策略")
    log.clear()
    box = {"up": True}

    def h():
        return box["up"]

    svc = sup_mod.Service("x", start=lambda: log.append("start:x"),
                          stop=lambda: log.append("stop:x"), healthy=h, restart=sup_mod.ON_FAIL)
    s.add(svc)
    ok, r = s.ensure("x")
    check("健康时不重拉", ok and log == [], str(log))
    box["up"] = False
    ok, r = s.ensure("x")
    check("不健康时按 on-fail 重拉一次", log == ["stop:x", "start:x"], str(log))
    check("重拉后代数 +1", svc.gen == 1, str(svc.gen))
    check("重拉后仍不健康 → ensure 报不可用", not ok, str(r))
    box["up"] = True
    qt = sup_mod.Service("q", start=lambda: None, healthy=lambda: False,
                         restart=sup_mod.NEVER, max_restarts=0)
    s.add(qt)
    before = qt.gen
    ok, r = s.ensure("q")
    check("never 策略不动手", not ok and qt.gen == before and "never" in r.get("error", ""),
          f"{qt.gen} {r}")
    lim = sup_mod.Service("lim", start=lambda: None, stop=lambda: None,
                          healthy=lambda: False, restart=sup_mod.ON_FAIL, max_restarts=2)
    s.add(lim)
    for _ in range(4):
        s.heal("lim")
    check("重拉次数到顶停手", lim.restarts == 2, str(lim.restarts))

    print("4. 探针缺失与探针抛异常")
    plain = sup_mod.Service("plain", start=lambda: None)
    plain.start()
    check("没给探针 → 看 running", plain.healthy() is True)

    def boom():
        raise RuntimeError("探针自己炸了")

    bad = sup_mod.Service("bad", start=lambda: None, healthy=boom)
    bad.start()
    check("探针抛异常算不健康且不炸主管", bad.healthy() is False)
    check("快照能直接给界面用", set(s.snapshot()[0]) >= {"name", "running", "healthy", "restart", "gen"},
          str(sorted(s.snapshot()[0]))[:120])

    print("5. LatestGen（P2-6 代次号）")
    g = sup_mod.LatestGen()
    t1 = g.issue("mcp")
    t2 = g.issue("mcp")
    check("先发的已经过期", not g.is_current("mcp", t1))
    check("后发的算数", g.is_current("mcp", t2))
    check("别的 key 互不干扰", g.current("web") == 0)

    print("6. MCP 登记：restart / order 从 manifest 取")
    from core import mcp
    from core import mcpcfg
    mf = mcpcfg.manifest_of("browser") or {}
    check("manifest 声明了 restart", mf.get("restart") in sup_mod.RESTARTS, str(mf.get("restart")))
    mgr = mcp.Manager()
    mgr._build_supervisor({"browser": {"command": "x", "enabled": True}}, None)
    one = mgr.sup.get("browser")
    check("登记成一台服务", one is not None)
    check("策略取自 manifest", one and one.restart == mf.get("restart"), str(one and one.restart))
    check("顺序取自 manifest", one and one.order == int(mf.get("order") or 0),
          str(one and one.order))
    mgr.close()
    check("close 之后服务表清空", mgr.sup.names() == [], str(mgr.sup.names()))

    ok = all(checks)
    print(f"\nsupervisor 测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
