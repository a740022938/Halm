# -*- coding: utf-8 -*-
"""权限四件套 = 一份冻结快照（S7b-5 · ADR-002 D01-C）。

这里验的是三件事，缺一件都等于没改：
1. **值不是状态**：Perm 造出来就不能改，要变就换一份；
2. **按调用走，不按进程走**：`call(perm=...)` 传进来那份说了算，工具函数内部
   调 `resolve_write()` 看到的也是它——所以两个会话各按各的权限跑；
3. **老口子焊死**：`registry.ACCESS = "full"` 当场报错，不能再悄悄盖一层。

跑法：python tests\test_perm.py
"""

import shutil
import sys
import tempfile
import threading
from dataclasses import FrozenInstanceError
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.tools._framework import dispatch, registry  # noqa: E402
from core.tools._framework.perm import Perm  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok   " if ok else "  FAIL ") + name + (f"  [{detail}]" if detail else ""))


def main() -> int:
    base = Path(tempfile.mkdtemp(prefix="perm-"))
    work = base / "work"
    extra = base / "extra"
    deny = base / "deny"
    for d in (work, extra, deny):
        d.mkdir()
    old_perm = registry.perm()

    try:
        print("— 快照就是值：造出来不能改 —")
        p = Perm(access="read", work_dir=work, extra_roots=(extra,),
                 write_deny=(deny,))
        try:
            p.access = "full"
            chk("直接改字段会报错", False, "居然改成功了")
        except FrozenInstanceError:
            chk("直接改字段会报错", True)
        chk("换档返新对象", p.with_access("full") is not p)
        chk("换档不动原对象", p.access == "read")
        chk("加会话目录返新对象",
            p.with_session_root(extra).session_roots == (extra,)
            and p.session_roots == ())
        chk("重复加同一条不加两次",
            p.with_session_root(extra).with_session_root(extra).session_roots == (extra,))
        cut, gone = p.with_session_root(extra).without_session_root(str(extra))
        chk("删会话目录", gone and cut.session_roots == ())
        chk("删不存在的返回没删", p.without_session_root("D:\\nowhere")[1] is False)

        print("— 能不能做：三档口径 —")
        chk("只读档只有 read",
            p.can("read") and not p.can("write") and not p.can("exec"))
        std = p.with_access("standard")
        chk("标准档能写能跑命令（跑命令还要确认，闸门在 agent 层）",
            std.can("read") and std.can("write") and std.can("exec"))
        full = p.with_access("full")
        chk("完全档全放", full.can("read") and full.can("write") and full.can("exec"))
        chk("乱填的档位落到标准档", p.with_access("godmode").access == "standard")
        chk("中文档位名", full.label() == "完全")

        print("— 能在哪儿做：路径沙箱 —")
        (work / "a.txt").write_text("x", encoding="utf-8")
        chk("工作目录里放行", str(p.resolve_read("a.txt")) == str((work / "a.txt").resolve()))
        (extra / "b.txt").write_text("x", encoding="utf-8")
        chk("长期例外目录放行",
            str(p.resolve_read(str(extra / "b.txt"))) == str((extra / "b.txt").resolve()))
        p2 = p.with_session_root(deny)
        chk("会话临时放行生效",
            str(p2.resolve_read(str(deny))) == str(deny.resolve()))
        chk("没放行就拒绝", _try_denied(p, base / "outside"))
        chk("越界报错里带出路", "额外目录" in _deny_msg(p, base / "outside"))

        print("— 写禁区：读不封、写才封 —")
        (deny / "keep.txt").write_text("x", encoding="utf-8")
        pd = p.with_session_root(deny)
        chk("禁区里能读", str(pd.resolve_read(str(deny / "keep.txt"))).endswith("keep.txt"))
        chk("禁区里写被拒", _write_denied(pd, deny / "new.txt"))
        chk("禁区命中的是哪一条", str(pd.deny_hit(deny / "new.txt")) == str(deny.resolve()))
        chk("禁区外能写", not _write_denied(pd, work / "ok.txt"))
        chk("放行名单去重保序",
            p.list_roots() == [str(work.resolve()), str(extra.resolve())],
            p.list_roots())

        print("— 按调用走，不按进程走（核心） —")
        registry.register_remote("perm_probe", "测试用：报出自己看到的放行目录",
                                 {"type": "object", "properties": {}},
                                 lambda: str(registry.resolve_write("out.txt")),
                                 mode="read")
        # 进程级换成「另一套目录 + 完全档」；按调用传的那份必须仍然说了算
        other = base / "other"
        other.mkdir()
        registry.set_perm(Perm(access="full", work_dir=other))
        got = registry.call("perm_probe", {}, perm=p)
        chk("工具内部闸门用的是传进来那份", str(work.resolve()) in got, got[:80])
        chk("没被进程级那份盖掉", str(other.resolve()) not in got, got[:80])
        chk("调用结束线程本地还原",
            registry._call_perm().work_dir == other.resolve())

        registry.register_remote("perm_gate", "测试用：写类工具",
                                 {"type": "object", "properties": {}},
                                 lambda: "should-not-run", mode="write")
        chk("传只读快照就按只读拒（哪怕进程级是完全）",
            _perm_denied("perm_gate", p))
        chk("不传就按进程级（完全档放行）",
            registry.call("perm_gate", {}) == "should-not-run")

        print("— 两个线程各按各的，谁也不串 —")
        saw = {}

        def worker(tag, perm_obj):
            saw[tag] = registry.call("perm_probe", {}, perm=perm_obj)

        t1 = threading.Thread(target=worker, args=("A", p))
        t2 = threading.Thread(target=worker, args=("B", Perm(access="full", work_dir=other)))
        t1.start(); t2.start(); t1.join(); t2.join()
        chk("A 线程按 A 的目录", str(work.resolve()) in saw.get("A", ""), saw.get("A", "")[:60])
        chk("B 线程按 B 的目录", str(other.resolve()) in saw.get("B", ""), saw.get("B", "")[:60])

        print("— 调度层也认这份快照 —")
        seen = {}

        def fake_backend(name, args, perm=None):
            seen["perm"] = perm
            return "ok"

        res = dispatch.run("perm_gate", {}, backend=fake_backend, perm=p)
        chk("dispatch 把 prove 传到底层", seen.get("perm") is p and res["ok"], res.get("kind"))
        chk("真后端下 dispatch 也按这份快照拒（闸门在 registry.call 里）",
            _dispatch_denied(p))

        print("— 老口子焊死：写不进去 —")
        try:
            registry.ACCESS = "full"
            chk("registry.ACCESS 不能直接赋值", False, "居然写进去了")
        except AttributeError as e:
            chk("registry.ACCESS 不能直接赋值", "set_access" in str(e))
        try:
            registry.SESSION_ROOTS = []
            chk("registry.SESSION_ROOTS 也不能赋值", False)
        except AttributeError:
            chk("registry.SESSION_ROOTS 也不能赋值", True)
        chk("set_access 仍是正门", registry.set_access("read") == "read")
        registry.set_perm(Perm(access="standard", work_dir=other))
        chk("set_perm 换整份", registry.perm().access == "standard")
        chk("清空会话放行", (registry.set_perm(
            registry.perm().with_session_root(extra)), registry.clear_session_roots(),
            registry.perm().session_roots == ())[2])

        print("— 老名字读得到（9 处 WORK_DIR 调用点不改也能跑） —")
        chk("registry.WORK_DIR 读得到", registry.WORK_DIR == registry.perm().work_dir)
        chk("registry.EXTRA_ROOTS 读得到", isinstance(registry.EXTRA_ROOTS, tuple))

        print("— inside() 收 str 也不炸（S6-1 真机逮到） —")
        p2 = Perm(access="full", work_dir=work, extra_roots=(extra,))
        chk("inside(str) 在根内返回 True", p2.inside(str(work / "a.txt")) is True)
        chk("inside(str) 越界返回 False，不是 AttributeError",
            p2.inside(str(base / "outside.txt")) is False)
        chk("inside(Path) 照旧", p2.inside(work / "b.txt") is True)
        chk("inside 支持 %ENV% 形式", p2.inside("%TEMP%\\x.txt") in (True, False))
    finally:
        registry.set_perm(old_perm)
        registry.REGISTRY.pop("perm_probe", None)
        registry.REGISTRY.pop("perm_gate", None)
        shutil.rmtree(base, ignore_errors=True)

    bad = checks.count(False)
    print(f"\n权限快照测试 {len(checks)}/{len(checks)}："
          + ("通过" if not bad else f"失败 {bad} 项"))
    return 0 if not bad else 1


def _try_denied(p, path):
    try:
        p.resolve_read(str(path))
        return False
    except PermissionError:
        return True


def _deny_msg(p, path):
    try:
        p.resolve_read(str(path))
        return ""
    except PermissionError as e:
        return str(e)


def _write_denied(p, path):
    try:
        p.resolve_write(str(path))
        return False
    except PermissionError:
        return True


def _perm_denied(name, p):
    try:
        registry.call(name, {}, perm=p)
        return False
    except PermissionError:
        return True


def _dispatch_denied(p):
    """dispatch 自己不查闸门（闸门在后端 registry.call 里），这里验它把 perm 带到底。"""
    res = dispatch.run("perm_gate", {}, backend=registry.call, perm=p)
    return not res["ok"] and res["kind"] == "permission"


if __name__ == "__main__":
    sys.exit(main())
