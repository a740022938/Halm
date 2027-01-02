"""回归脚本的跑前环境自检：自检段一定打印、-NoSkip 一定生效、已知噪声有明确理由。

为什么值得单独测：这层是「让红灯可信」的护栏，它自己坏了不会有人发现——
它只会在某天悄悄把该跑的脚本跳掉，而输出看起来依然「全绿」。
所以验三件事：
1. 每次跑都打印「环境自检」段，并逐条说看到了什么；
2. `-NoSkip` 时明知是噪声也照跑（否则真出问题时永远测不到那条分支）；
3. 被跳过的脚本要写清理由、并且不算进「跑了几个」，还会在结论行里点名。
"""
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PS1 = ROOT / "tests" / "regress.ps1"

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def run_regress(extra):
    """跑一次 regress.ps1，返回 (退出码, 全文)。只挑一个不起眼的脚本，别真跑全量。"""
    shell = shutil.which("pwsh") or shutil.which("powershell")
    cmd = [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
           "-File", str(PS1), "-Only", "test_theme"] + extra
    p = subprocess.run(cmd, capture_output=True, timeout=300)
    out = (p.stdout or b"").decode("utf-8", "replace") + (p.stderr or b"").decode("utf-8", "replace")
    return p.returncode, out


def main():
    check("脚本里 -NoSkip 是真参数（不是注释里说说）",
          re.search(r"\[switch\]\$NoSkip", PS1.read_text(encoding="utf-8")) is not None,
          "")
    src = PS1.read_text(encoding="utf-8")
    # 2027-01-02（#57）：判据从脚本搬进 core\health.py，脚本改问它要「事实行 + 跳过表」。
    # 于是「有没有跳过判据」这件事要查规则所在的那份文件，查脚本本身是查不到的——
    # 但「脚本真用了它」这一条仍要在脚本里查，否则哪天有人把这段删了，界面那份也照样绿。
    health_src = (ROOT / "core" / "health.py").read_text(encoding="utf-8")
    check("脚本问的是 core.health（不是自己另算一遍）",
          "-m core.health --json" in src and "ConvertFrom-Json" in src, "")
    for name in ("test_proxy.py", "test_offline.py", "test_see.py", "test_approval.py",
                 "test_desk.py"):
        check(f"{name} 有跳过判据", f'"{name}"' in health_src, "")
    check("理由要能被念出来（不是空字符串占位）",
          health_src.count('skips[f] =') >= 4 and "在接流量" in health_src
          and "播放器" in health_src, "")
    check("脚本不再自己探端口 / 灌 Win32 接口（一份判据，不留第二份）",
          "Test-PortListening" not in src and "Add-Type" not in src, "")

    print("\n[实跑] 默认：自检段打印、未命中就照常跑")
    code, out = run_regress([])
    check("退出码 0", code == 0, f"code={code}")
    check("打了「环境自检」段", "环境自检" in out, "")
    check("逐条说了看到了什么（代理 / 前台）",
          "本机代理：" in out and "前台：" in out, "")
    check("真跑了那个脚本", "ok    test_theme.py" in out, "")
    skipped = re.search(r"环境噪声跳过 (\d+) 个", out)
    check("结论行只在真跳过时才点跳过的名",
          (skipped is not None) == ("SKIP  " in out),
          f"跳过 {skipped.group(1) if skipped else '无'}")

    print("\n[实跑] -NoSkip：明知是噪声也照跑")
    code2, out2 = run_regress(["-NoSkip"])
    check("-NoSkip 也退 0", code2 == 0, f"code={code2}")
    had_skip = "SKIP  " in out          # 这一趟是否真的命中了噪声（看有没有 SKIP 行）
    if had_skip:
        check("-NoSkip 时不跳过、并说清「红了先看环境自检」",
              "SKIP  " not in out2 and "-NoSkip 已开" in out2, "")
    else:
        # 这台机当下没有代理/播放器，两条路本来就不该跳；至少验参数被接住、不误报
        check("这台机没有噪声可跳，-NoSkip 不误报", "SKIP  " not in out2, "")

    print("\n[实跑] -Cloud：云端 key 与模型端点都要先探一遍")
    code3, out3 = run_regress(["-Cloud"])
    check("-Cloud 也退 0（只挑了一个本地脚本，不真烧钱）", code3 == 0, f"code={code3}")
    check("说了云端 key 在不在", "云端：" in out3, "")
    check("说了当前模型端点通不通", "模型端点：" in out3, "")
    check("端点连不上时能点名 test_restore_live（判据在 core/health.py 里）",
          '"test_restore_live.py"' in health_src and "连不上" in health_src, "")

    print("\n[守则] 失败后的两条兜底分支不许被删（它们只在出事时才走，平时看不见）")
    # 名单里必须有这三条：它们都点真窗口，前台被抢就会误红（desk 是 2026-12-27 加的，
    # 它点自己建的窗口、靠置顶保命，管不住两秒之后被别的窗口抢走）
    check("要点真窗口的脚本被登记了", all(
        f'"{n}"' in src for n in ("test_see.py", "test_approval.py", "test_desk.py"))
        and "$foregroundSensitive" in src, "")
    check("有一条「重跑一次」", "RETRY" in src and "重跑仍红" in src, "")
    check("锁屏时记环境、不记红", "LockApp" in src and "SUSP" in src and "锁屏" in src, "")
    check("结论行会把重跑/锁屏说出来", "第一次红重跑绿" in src and "锁屏中跳过" in src, "")

    ok = all(checks)
    print(f"\n回归自检护栏 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
