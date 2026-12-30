"""盘上查检三件套的回归：算指纹 / 看谁吃盘 / 找重复文件。

重点不在「数对不对」，而在**边界**：
  1. 越界的路径要拒（这个工具只看不改，但也不该被拿去扫全盘）
  2. 目录求和不能跟着 junction 走（否则挂载过去的引擎包会被算两遍）
  3. 扫不完必须说出来，不许把「到上限」装成「就这么多」

所有测试在自己的临时目录里跑（不碰 D:\\agent-work），跑完清掉。

跑法：venv\\Scripts\\python.exe tests\\test_inspect.py
"""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.tools._framework import registry                       # noqa: E402
from core.tools.fs import inspect as insp                        # noqa: E402

PASS = FAIL = 0
OLD_WORK = None


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


def main() -> int:
    global OLD_WORK
    OLD_WORK = registry.WORK_DIR
    tmp = Path(tempfile.mkdtemp(prefix="halm_inspect_"))
    try:
        (tmp / "a.txt").write_text("第一行\n第二行\n", encoding="utf-8")
        (tmp / "b.txt").write_text("第一行\n第二行\n", encoding="utf-8")   # 与 a 同内容
        big = b"x" * (1024 * 1024 + 7)
        (tmp / "dup1.bin").write_bytes(big)
        (tmp / "dup2.bin").write_bytes(big)                              # 与 dup1 同内容
        (tmp / "solo.bin").write_bytes(b"y" * (1024 * 1024))             # 独一份
        sub = tmp / "sub"
        sub.mkdir()
        (sub / "nested.bin").write_bytes(b"z" * (2 * 1024 * 1024))
        registry.configure({"work_dir": str(tmp)})

        # ── file_hash ────────────────────────────────────────────────
        want = hashlib.sha256((tmp / "a.txt").read_bytes()).hexdigest()
        out = registry.call("file_hash", {"path": "a.txt"})
        ok(want in out, "sha256 算得对（与 hashlib 对得上）")

        out = registry.call("file_hash", {"path": "a.txt", "expect": want.upper()})
        ok("✔" in out, "expect 大小写不敏感，一致时打对勾")

        out = registry.call("file_hash", {"path": "a.txt", "expect": "0" * 64})
        ok("✘" in out, "expect 给错时打叉")

        out = registry.call("file_hash", {"path": "a.txt,b.txt"})
        ok("指纹相同" in out, "两份同内容会点出「指纹相同」")

        out = registry.call("file_hash", {"path": "sub"})
        ok("是目录" in out, "给目录不硬算，提示改用 find_duplicates")

        try:
            registry.call("file_hash", {"path": "a.txt", "algo": "sha512"})
            ok(False, "算法不在白名单直接拒")
        except ValueError as e:
            ok("取值须是" in str(e), "算法不在白名单，校验层当场拒（函数都没进）")

        out = registry.call("file_hash", {"path": r"C:\Windows\System32\notepad.exe"})
        ok("没法算" in out, "越界路径被闸门挡住，不进函数")

        # ── dir_usage ────────────────────────────────────────────────
        out = registry.call("dir_usage", {})
        ok("合计" in out and "sub/" in out, "目录排行有合计、有子目录")
        ok(out.count("MB") >= 3, "三个 MB 级子项都列出来了")

        out = registry.call("dir_usage", {"min_mb": 1})
        ok("[大文件]" in out and "nested.bin" in out, "min_mb 模式找得到嵌套的大文件")
        ok("solo.bin" in out, "刚过门限的也算")

        out = registry.call("dir_usage", {"min_mb": 100})
        ok("没找到" in out, "门限高到没有时不瞎报")

        # ── find_duplicates ─────────────────────────────────────────
        out = registry.call("find_duplicates", {"min_mb": 1})
        ok("1 组重复" in out, "只报真重复的那一组（a/b 太小不算）")
        ok("dup1.bin" in out and "dup2.bin" in out, "重复组里两份路径都在")
        ok("solo.bin" not in out, "独一份的不进重复组")
        ok("能省 1.0MB" in out, "给出了删掉能省多少")

        out = registry.call("find_duplicates", {"min_mb": 50})
        ok("没有内容重复" in out, "门限之下没有重复就明说没有")

        # 上限要说出来，不能装成扫全了
        out = insp.dir_usage(str(tmp), 5, 0, 1000)
        ok("到上限就停了" in out or "扫了" in out, "扫描上限这件事有交代")

    finally:
        registry.configure({"work_dir": str(OLD_WORK)})
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 46)
    print(f"  PASS {PASS}   FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

