# -*- coding: utf-8 -*-
"""出厂清零（命令行版）：清的是同一套东西，走的是同一份代码。

    python -X utf8 scripts/ops/factory_reset.py            # 只看会动什么（默认）
    python -X utf8 scripts/ops/factory_reset.py --apply    # 备份 + 当场清

**为什么不另写一套规则**：清什么、留什么，只能有一处定义（`core/factory.py`）。
这里要是自己再列一遍，迟早和设置里那颗「恢复出厂」按钮走岔——一边清了
`config/archive`，另一边忘了，打包前的树和用户点出来的树就不是同一棵。

**两条路的差别只在「什么时候删」**：
- 这个脚本**当场就清**。它是给「打包之前」用的：那时没有壳在跑，
  也没有「下次启动」这回事。
- 设置里那颗必须先备份 + 挂号，等下次启动才删——壳正占着 data/，
  Windows 上删不掉自己开着的会话库和日志。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]      # scripts/ops/ 往上三层 = 仓库根（test_scripts_layout 护栏）
sys.path.insert(0, str(ROOT))

from core import factory                    # noqa: E402


def shell_running() -> list:
    """跑着的壳必须停掉再清——它手里有 WAL、有正在写的日志和会话。"""
    try:
        r = subprocess.run(["wmic", "process", "where",
                            "name='pythonw.exe' or name='python.exe'",
                            "get", "ProcessId,CommandLine"],
                           capture_output=True, text=True, timeout=20,
                           encoding="utf-8", errors="replace",
                           creationflags=0x08000000)
        out = []
        for line in (r.stdout or "").splitlines():
            if "app.py" in line and str(ROOT).lower() in line.lower():
                out.append(line.strip())
        return out
    except Exception:                       # silent-ok: 查不到进程不等于在跑，靠后面清时的报错兜
        return []


def main() -> int:
    do = "--apply" in sys.argv
    p = factory.plan("all")

    print("壳根：%s" % p["root"])
    print("要清：%d 项 / %d 个文件 / %.1f MB"
          % (len(p["items"]), p["files"], p["bytes"] / 1048576))
    for it in p["items"]:
        print("  %-4s %-24s %5d 文件 %8.1f MB"
              % ("目录" if it["kind"] == "dir" else "文件", it["rel"],
                 it["files"], it["bytes"] / 1048576))
    print("保留：%s" % " / ".join(factory.KEEP))
    print("备份会写到：%s" % factory.backup_dir())

    if not do:
        print("\n（只看不动。真清加 --apply）")
        return 0
    if not p["items"]:
        print("\n已经是出厂态，没什么可清。")
        return 0

    running = shell_running()
    if running:
        print("\n!! Halm 还在跑，先关掉它再清（它有 WAL、有正在写的会话）：")
        for line in running:
            print("   " + line)
        return 2

    print("\n备份中……", end="", flush=True)
    zp = factory.backup(p["items"], "cli")
    print(" → %s（%.1f MB）" % (zp, zp.stat().st_size / 1048576))

    r = factory.apply_now(log=lambda s: print("  " + s))
    if r["failed"]:
        for f in r["failed"]:
            print("  !! " + f)
    if not r["ok"]:
        print("\n该留的没了，从备份里捞：%s" % zp)
        return 3
    print("\n完成。现在这棵树就是「刚拿到手」的状态；"
          "config.json 会在下次启动时用 defaults.json 重建。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
