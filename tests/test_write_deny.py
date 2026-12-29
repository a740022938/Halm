"""写禁区：config/、data/sessions/、源码目录，连「完全」权限也不许工具写。

为什么单独立一条：这三处被写就等于模型能给自己提权（改 access/密钥）、
悄悄改聊天历史、或者把自己的闸门拆了。读不封，只封写——读配置、读会话
记录是正常工作，模型要能解释配额、能查历史。

顺带钉两条语义：
  1) 只封写：resolve() 照样能读 config/config.json；
  2) 「额外目录」里不许出现项目根或写禁区，否则等于给禁区开后门。
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import tools
from core.infra import config
from core.tools._framework import registry as treg  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  NG  ") + name + (f"   [{detail}]" if detail else ""))


def cfg_for(work, extra=(), access="full", guard=None):
    cfg = dict(config.DEFAULTS)
    cfg["work_dir"] = str(work)
    cfg["extra_roots"] = [str(x) for x in extra]
    cfg["access"] = access
    cfg["enable_shell"] = True
    cfg["guard"] = guard if guard is not None else {"protect_source": True, "deny": []}
    return cfg


def denied(fn, *a, **kw):
    """跑一下，期待被写禁区拦住；返回拦下的那句话。"""
    try:
        fn(*a, **kw)
    except PermissionError as e:
        return str(e)
    except Exception as e:                   # noqa: BLE001
        return f"__别的错__{type(e).__name__}: {e}"
    return ""


def main():
    tools.load_builtin()
    tmp = Path(tempfile.mkdtemp(prefix="wdeny-"))
    work = tmp / "work"
    (work / "config").mkdir(parents=True)
    (work / "core").mkdir(parents=True)
    (work / "data" / "sessions").mkdir(parents=True)
    (work / "data" / "downloads").mkdir(parents=True)
    (work / "core" / "demo.py").write_text("x = 1\n", encoding="utf-8")
    (work / "config" / "config.json").write_text('{"access": "full"}', encoding="utf-8")

    # 拿临时目录冒充项目根：写禁前缀按「根」算，别真拿 D:\Halm 当实验台
    treg._guard_root = lambda: work
    treg.configure(cfg_for(work))
    # 测试里不动真实工作目录：S7b-5 之后 WORK_DIR 属于冻结快照，换整份而不是赋值
    treg.set_perm(treg.perm().with_work_dir(work.resolve()))

    print("\n-- 文件工具：禁区一律拒 --")
    msg = denied(treg.resolve_write, str(work / "config" / "config.json"))
    chk("write 配置被拒", "写禁区" in msg, msg.splitlines()[0] if msg else "没被拒")
    msg = denied(treg.resolve_write, "core/demo.py")
    chk("write 源码被拒（相对路径也认）", "写禁区" in msg, msg.splitlines()[0] if msg else "没被拒")
    msg = denied(treg.resolve_write, str(work / "data" / "sessions" / "s1.json"))
    chk("write 会话记录被拒", "写禁区" in msg, msg.splitlines()[0] if msg else "没被拒")

    print("\n-- 只封写：读照旧 --")
    try:
        p = treg.resolve("config/config.json")
        chk("读配置仍然放行", p.is_file())
    except Exception as e:                   # noqa: BLE001
        chk("读配置仍然放行", False, f"{type(e).__name__}: {e}")

    print("\n-- 正常写不误杀 --")
    try:
        f = treg.resolve_write("data/downloads/a.txt")
        f.write_text("ok", encoding="utf-8")
        chk("下载夹可写", f.is_file())
    except Exception as e:                   # noqa: BLE001
        chk("下载夹可写", False, f"{type(e).__name__}: {e}")

    print("\n-- 命令兜底：明摆着要写就挡 --")
    for cmd, who in [
        ('Set-Content -LiteralPath "' + str(work) + '\\config\\config.json" -Value "{}"',
         "绝对路径写配置"),
        ('echo {} > config\\config.json', "相对路径重定向写配置"),
        ('Remove-Item -Recurse data/sessions', "删会话记录"),
        ('echo "x" >> core/demo.py', "追加写源码"),
    ]:
        msg = denied(treg.guard_command, cmd)
        chk(f"命令被拒：{who}", "写禁区" in msg, msg.splitlines()[0] if msg else "没被拒")

    for cmd, who in [
        ("Get-Content core\\demo.py", "读源码"),
        ("python core\\demo.py", "跑源码"),
        ("echo hello", "普通命令"),
        ("Get-ChildItem data\\downloads", "列下载夹"),
    ]:
        msg = denied(treg.guard_command, cmd)
        chk(f"命令放行：{who}", msg == "", msg[:60])

    print("\n-- 额外目录不许给禁区开后门 --")
    treg.configure(cfg_for(work, extra=[work, work / "config", work / "data" / "downloads"]))
    roots = [str(r).lower() for r in treg.EXTRA_ROOTS]
    chk("项目根被摘掉", str(work).lower() not in roots, str(treg.EXTRA_ROOTS))
    chk("配置目录被摘掉", not any(r.endswith("config") for r in roots), str(treg.EXTRA_ROOTS))
    chk("下载夹留着", any(r.endswith("downloads") for r in roots), str(treg.EXTRA_ROOTS))

    print("\n-- guard 可关：protect_source=False 时源码可写（给开发留的口子）--")
    treg.configure(cfg_for(work, guard={"protect_source": False, "deny": []}))
    try:
        treg.resolve_write("core/demo.py")
        chk("源码放开后能写", True)
    except Exception as e:                   # noqa: BLE001
        chk("源码放开后能写", False, f"{type(e).__name__}: {e}")
    msg = denied(treg.resolve_write, "config/config.json")
    chk("配置仍然封死（不受开关影响）", "写禁区" in msg, msg.splitlines()[0] if msg else "没被拒")

    print(f"\n{sum(checks)}/{len(checks)} 通过")
    return 0 if all(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
