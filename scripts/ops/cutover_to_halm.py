r"""S6 切主收尾：把「母项目 → legacy」这一步做成可干跑、可回滚的一刀。

**默认只打印计划，不动任何东西；加 `--apply` 才真做。**

为什么要有这个脚本：切主那一步的动作全是「改别人已经用惯的东西」——
桌面快捷方式、启动器条目、母项目目录名、四个运行态数据目录。手敲一遍容易漏、
更难回滚。写成脚本之后：干跑先让人看清单，真做时每一步都有日志与回退路径。

口径（与 `docs/ops/迁移方案-Halm.md` §5 一致）：

| 复制（继承运行态） | 不复制 |
|---|---|
| `data\sessions`（会话历史） | `data\backups`（14 个脏 py） |
| `data\autonomous`（自治账） | `data\browser-profile`（440MB，可选） |
| `data\jobs.json` | `var\tmp` |
| `data\attachments`（会话图片） | |
| `config\config.json`（母项目的明文 key 会在这条路上被新树加密） | |

跑法：

    .\venv\Scripts\python.exe -X utf8 scripts/ops/cutover_to_halm.py            # 干跑
    .\venv\Scripts\python.exe -X utf8 scripts/ops/cutover_to_halm.py --apply    # 真做

回滚：

    # 1) 母项目改名回来
    Rename-Item <legacy> <mother>
    # 2) 桌面快捷方式指回去（旧那份仍在：桌面\Agent Shell（旧·母项目）.lnk）
    # 3) 新树不需要清：拷进去的只是母项目的副本，删掉不影响的仍是新树自己的会话
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

# 母项目与 legacy 名都不写死盘符：Halm 与母项目在同一个盘上并排（S1 就是这么建的），
# 所以从本文件位置推上去的父目录里找，`--mother` 可以覆盖。
MOTHER_NAME = "agent-shell"
LEGACY_NAME = "agent-shell-legacy"
DESKTOP = Path.home() / "Desktop"

MOTHER = ROOT.parent / MOTHER_NAME
LEGACY = ROOT.parent / LEGACY_NAME

COPY_DIRS = ["data/sessions", "data/autonomous", "data/attachments"]
COPY_FILES = ["data/jobs.json"]

stamp = time.strftime("%Y-%m-%d-%H%M")
done = []


def say(msg: str) -> None:
    print(msg, flush=True)


def plan() -> list:
    steps = []
    steps.append(("检查", f"母项目存在：{MOTHER} → {MOTHER.is_dir()}"))
    steps.append(("检查", f"新树入口存在：{ROOT / 'app.py'} → {(ROOT / 'app.py').is_file()}"))
    steps.append(("检查", f"legacy 名是否已被占：{LEGACY} → {LEGACY.exists()}"))
    for d in COPY_DIRS:
        src, dst = MOTHER / d, ROOT / d
        n = len(list(src.rglob("*"))) if src.is_dir() else 0
        steps.append(("复制目录", f"{src} → {dst}（{n} 项，只补缺不覆盖）"))
    for f in COPY_FILES:
        steps.append(("复制文件", f"{MOTHER / f} → {ROOT / f}（只补缺）"))
    steps.append(("快捷方式", f"{DESKTOP}\\Halm.lnk → 指向 {ROOT}（幂等）"))
    steps.append(("改名", f"{MOTHER} → {LEGACY}"))
    return steps


def do_copy_dir(src: Path, dst: Path) -> None:
    """只在目标缺失时补；同名不覆盖（新树自己的更新优先）。"""
    if not src.is_dir():
        say(f"    · 跳过（源不存在）：{src}")
        return
    dst.mkdir(parents=True, exist_ok=True)
    added = 0
    for p in src.rglob("*"):
        rel = p.relative_to(src)
        tgt = dst / rel
        if p.is_dir():
            tgt.mkdir(parents=True, exist_ok=True)
            continue
        if tgt.exists():
            continue
        tgt.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, tgt)
        added += 1
    say(f"    · 补了 {added} 个文件")


def do_copy_file(src: Path, dst: Path) -> None:
    if not src.is_file():
        say(f"    · 跳过（源不存在）：{src}")
        return
    if dst.exists():
        say(f"    · 已存在，不覆盖：{dst}")
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    say(f"    · 已复制：{dst}")


def do_lnk() -> bool:
    """建成返回 True。没有 pywin32 时返回 False——**不能记成做完了**。"""
    try:
        from win32com.client import Dispatch  # type: ignore
    except Exception:      # noqa: BLE001
        say("    · 没有 pywin32，跳过快捷方式（可手工建，或用 启动.bat）")
        return False
    shell = Dispatch("WScript.Shell")
    lnk = DESKTOP / "Halm.lnk"
    s = shell.CreateShortCut(str(lnk))
    s.Targetpath = str(ROOT / "venv" / "Scripts" / "pythonw.exe")
    s.Arguments = f'"{ROOT / "app.py"}"'
    s.WorkingDirectory = str(ROOT)
    s.IconLocation = str(ROOT / "assets" / "icons" / "app.ico") + ",0"
    s.Save()
    say(f"    · {lnk} 已指向 {ROOT}")
    return True


def lnk_points_here() -> bool:
    """只读核对：桌面 Halm.lnk 是不是已经指着本树。

    两级：有 pywin32 就读快捷方式里的目标/工作目录；没有就退一步，直接在 `.lnk` 的
    字节里找本树路径（lnk 把工作目录、相对路径以 UTF-16 记着）。两级都判不出来时
    返回 False——**不知道就不说好话**，宁可报「未验证」也别打勾。
    """
    lnk = DESKTOP / "Halm.lnk"
    me = str(ROOT).lower()
    try:
        from win32com.client import Dispatch  # type: ignore
        s = Dispatch("WScript.Shell").CreateShortCut(str(lnk))
        tgt, wd = str(s.Targetpath or "").lower(), str(s.WorkingDirectory or "").lower()
        return bool(tgt or wd) and (me in tgt or me in wd)
    except Exception:      # noqa: BLE001  silent-ok: 只读探测，COM 读不出来就往下走字节法子
        pass
    try:
        raw = lnk.read_bytes()
    except OSError:        # silent-ok: 只读探测，读不到 .lnk ＝ 按「不是本树」处理
        return False
    for enc in ("utf-16-le", "mbcs"):
        try:
            if str(ROOT).encode(enc) in raw:
                return True
        except (LookupError, UnicodeEncodeError):   # silent-ok: 换个编码再试，本身不是失败
            continue
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    global MOTHER, LEGACY
    ap.add_argument("--apply", action="store_true", help="真做（默认只干跑）")
    ap.add_argument("--mother", default=str(MOTHER), help=f"母项目位置（默认 {MOTHER}）")
    ap.add_argument("--legacy", default=str(LEGACY), help=f"改名目标（默认 {LEGACY}）")
    args = ap.parse_args()
    MOTHER = Path(args.mother).resolve()
    LEGACY = Path(args.legacy).resolve()

    steps = plan()
    say("=" * 78)
    say(f"S6 切主收尾 —— {'真做' if args.apply else '干跑（没动任何东西）'}　{stamp}")
    say("=" * 78)
    for kind, text in steps:
        say(f"  [{kind}] {text}")

    # 前置硬条件：新树入口在、母项目在、legacy 名没被占
    hard = [
        (MOTHER.is_dir(), f"母项目不存在：{MOTHER}"),
        ((ROOT / "app.py").is_file(), f"新树入口不存在：{ROOT / 'app.py'}"),
        (not LEGACY.exists(), f"legacy 名已被占：{LEGACY}（先处理掉，别覆盖）"),
    ]
    bad = [msg for ok, msg in hard if not ok]
    if bad:
        say("")
        say("前置条件不满足，什么都不做：")
        for b in bad:
            say("  ✗ " + b)
        return 1

    if not args.apply:
        say("")
        say("干跑结束。确认无误后加 --apply。")
        return 0

    say("")
    say("— 开始真做 —")
    say(f"[{stamp}] 复制运行态（只补缺）")
    for d in COPY_DIRS:
        say(f"  {d}")
        do_copy_dir(MOTHER / d, ROOT / d)
    for f in COPY_FILES:
        say(f"  {f}")
        do_copy_file(MOTHER / f, ROOT / f)
    done.append("运行态已继承")

    say(f"[{stamp}] 会话格式对齐（S7e：母项目带来的是单文件 JSON，顺手转成会话目录）")
    try:
        from core.infra import store
        moved = store.migrate_all(archive=True)
        say(f"    · 转了 {len(moved)} 条旧格式会话" + (f" → {store.archive_dir()}" if moved else ""))
        done.append("会话格式已对齐（旧档冷备）")
    except Exception as e:                       # noqa: BLE001
        # 迁移失败不挡切主：懒迁移会在下次打开会话时接手，这里只把情况说出来
        say(f"    · 没迁成（{e}）；打开会话时会懒迁，或手工跑 scripts/ops/migrate_sessions.py")
        say("    · 这一项**没做**，别在清单里打勾")

    say(f"[{stamp}] 快捷方式")
    # 先做后记：没 pywin32 时 do_lnk() 什么都不做，那就不能记成做完了。
    # 但桌面那份以前可能就建好了（S6-2 阶段），所以建不成时再只读核一次，
    # 真的指着本树才记 ✓，否则明确写「未验证」而不是打勾。
    if do_lnk():
        done.append("快捷方式指向新树")
    elif lnk_points_here():
        say("    · 建不了（没 pywin32），但桌面那份已经指着本树，沿用")
        done.append("快捷方式指向新树（沿用既有）")
    else:
        say("    · 快捷方式没建、也没核实到指向本树——桌面双击进不去 Halm，需手工建或修 启动.bat")


    say(f"[{stamp}] 母项目改名 legacy")
    MOTHER.rename(LEGACY)
    done.append(f"{MOTHER.name} → {LEGACY.name}")

    say("")
    say("— 完成 —")
    for d in done:
        say("  ✓ " + d)
    say("")
    say("回滚：")
    say(f"  Rename-Item {LEGACY} {MOTHER.name}")
    say("  桌面\\Agent Shell（旧·母项目）.lnk 仍指旧树，改回来即可")
    return 0


if __name__ == "__main__":
    sys.exit(main())
