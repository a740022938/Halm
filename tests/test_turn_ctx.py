"""本轮上下文（TurnContext）绑定测试（S7h / D01-B）。

验六件事：
    1. `bind()` 绑上就按它读，退出还原；**嵌套**时内层跑完回到外层，最外层跑完回到 None；
    2. 两个线程各绑各的，读到的组/停用/回调互不串（这就是「桌面在跑、手机进来改档」）；
    3. `dispatch.run(ctx=…)` 把 ctx 带进**执行工具的那个子线程**——
       工具函数里 `registry.cur()` 拿到的是提交这一轮，不是 None；
    4. 停用清单按本轮判：ctx.disabled 里的工具在 `call()` / `blocked_reason()` 上被拒；
    5. `report()` 的进度回调按本轮走（谁提交的报给谁）；
    6. 内核里**没有**再往 registry 模块全局上写这几个名字的代码（无裸全局的静态护栏）。
"""
import ast
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.runtime.context import TurnContext  # noqa: E402
from core.tools._framework import dispatch, registry as treg  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def main():
    # ---------- 1. 绑定 / 还原 / 嵌套 ----------
    got = []
    c1 = TurnContext.make("s1", disabled={"a"}, active_groups={"meta"},
                          deny_groups={"fs"}, settings={"k": 1},
                          progress=lambda *a: got.append("c1"))
    c2 = TurnContext.make("s2", disabled={"b"}, active_groups=None,
                          deny_groups=(), progress=lambda *a: got.append("c2"))
    check("没绑时读进程默认", treg.cur() is None and treg.cur_active() is None,
          str(treg.cur()))
    with treg.bind(c1):
        check("绑上读到本轮的组", treg.cur_active() == {"meta"}, str(treg.cur_active()))
        check("绑上读到本轮的停用", treg.cur_disabled() == {"a"}, str(treg.cur_disabled()))
        check("绑上读到本轮的锁", treg.cur_deny() == {"fs"}, str(treg.cur_deny()))
        check("绑上读到本轮的设置", treg.cur_settings() == {"k": 1}, str(treg.cur_settings()))
        with treg.bind(c2):
            check("内层盖住外层", treg.cur().sid == "s2", treg.cur().sid)
            check("内层 active=None 表示全量", treg.cur_active() is None)
        check("出内层回到外层", treg.cur().sid == "s1", treg.cur().sid)
        check("出内层停用也还原", treg.cur_disabled() == {"a"}, str(treg.cur_disabled()))
    check("出最外层回到 None", treg.cur() is None)

    # 异常也不留脏绑定
    try:
        with treg.bind(c1):
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    check("抛异常后也还原", treg.cur() is None)

    # ---------- 2. 两线程各绑各的 ----------
    barrier = threading.Barrier(2)
    seen = {}

    def worker(tag, ctx):
        with treg.bind(ctx):
            barrier.wait(timeout=5)          # 两边都绑好了再读，制造真正的并发窗口
            seen[tag] = (treg.cur().sid, treg.cur_disabled(), treg.cur_active(),
                         treg.cur_deny())

    t1 = threading.Thread(target=worker, args=("A", c1), daemon=True)
    t2 = threading.Thread(target=worker, args=("B", c2), daemon=True)
    t1.start(); t2.start(); t1.join(5); t2.join(5)
    check("A 线程读到 A 的", seen.get("A") == ("s1", {"a"}, {"meta"}, {"fs"}), str(seen.get("A")))
    check("B 线程读到 B 的", seen.get("B") == ("s2", {"b"}, None, set()), str(seen.get("B")))
    check("并发互不串", seen.get("A") != seen.get("B"))

    # ---------- 3/4/5. dispatch 把 ctx 带进子线程 ----------
    probe = "t_ctx_probe"
    treg.tool(probe, "上下文探针（测试用）", {"type": "object", "properties": {}},
              group="meta", mode="read")(
        lambda: (f"{treg.cur().origin if treg.cur() is not None else 'none'}|"
                 f"{sorted(treg.cur_active() or [])}|{sorted(treg.cur_deny())}"))
    try:
        cd = TurnContext.make("sd", origin="phone", active_groups={"meta"},
                              deny_groups={"shell"})
        res = dispatch.run(probe, {}, ctx=cd)
        check("子线程里 ctx 生效", res["ok"] and res["output"] == "phone|['meta']|['shell']",
              str(res.get("output") or res))
        res2 = dispatch.run(probe, {})
        check("不传 ctx 时工具看到「没有本轮」，走进程默认",
              res2["ok"] and res2["output"] == "none|[]|[]", str(res2.get("output") or res2))

        # 停用按本轮判
        t = treg.REGISTRY[probe]
        check("本轮没停用它：放行", t.blocked_reason() is None)
        with treg.bind(TurnContext.make("sx", disabled={probe})):
            check("本轮停用它：拒", bool(t.blocked_reason()), str(t.blocked_reason()))
            try:
                treg.call(probe, {}, ctx=TurnContext.make("sy", disabled={probe}))
                denied = False
            except PermissionError:
                denied = True
            check("call(ctx=…) 走同一份判据", denied)
        check("出了这一轮又能调", t.blocked_reason() is None)

        # 进度按本轮报给对应回调
        got2 = []
        with treg.bind(TurnContext.make("sp", progress=lambda n, d, tot, x: got2.append((n, d)))):
            treg.report(probe, 3, 10, "跑着")
        check("进度报给本轮回调", got2 == [(probe, 3)], str(got2))
        treg.PROGRESS = None              # 恢复全局默认，免得影响后面的脚本
    finally:
        treg.REGISTRY.pop(probe, None)

    # ---------- 6. 静态护栏：内核不再写这几个模块全局 ----------
    banned = {"ASK_HANDLER", "PROGRESS", "ACTIVE_GROUPS", "DENY_GROUPS", "DISABLED"}
    hits = []
    for p in (ROOT / "core").rglob("*.py"):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            for tgt in node.targets:
                if (isinstance(tgt, ast.Attribute) and tgt.attr in banned
                        and isinstance(tgt.value, ast.Name)
                        and tgt.value.id in ("treg", "registry")):
                    hits.append(f"{p.relative_to(ROOT).as_posix()}:{node.lineno}")
    check("内核没有写 registry 轮级全局的代码", hits == [], str(hits[:5]))

    ok = all(checks)
    print(f"\n本轮上下文测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
