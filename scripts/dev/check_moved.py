"""拆分校验：证明「只搬了家，没改逻辑」。

拆 `core/agent.py` 这类大文件时，最怕的不是跑不通，是**悄悄改了内容**——
少一个 `if`、顺手「优化」一行提示词，回归照样绿（那些断言覆盖不到），
三个月后没人知道这行当初是谁写的、为什么长这样。

所以拆分每刀都要过三道机器判据：

1. **方法体逐字节相同**：按「类.方法」/「函数」的全名配对，取原文（去掉行尾空白、
   去掉空行）逐字比较；对不上就列出来，一个都不许「差不多」。
2. **定义总数守恒**：老文件里所有 def 的个数 = 新文件群里的总数。少一个就是漏搬，
   多一个就是顺手加了东西。
3. **对外名字还在**（`--reexport`）：拆分后仍有代码 `from core.agent import wire_message`，
   导入后 `getattr` 试一遍。

用法：

    # 老样子长这样：把 HEAD~1 的 agent.py 拆成「新 agent.py + agent_prompt.py」
    venv\\Scripts\\python.exe scripts\\dev\\check_moved.py --rev HEAD~1 `
        --old core/agent.py --new core/agent.py --new core/agent_prompt.py `
        --reexport core/agent.py:Agent,jobs_brief,wire_message,images_text,_groups_for,_ui_args

一条命令三件事全做，任何一条不过就退 1。
"""
import argparse
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read_ref(rev: str, path: str) -> str:
    r = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.exit(f"读不到 {rev}:{path}\n{r.stderr.strip()}")
    return r.stdout


def _norm(lines: list[str]) -> str:
    """去掉行尾空白和纯空行——搬动时的缩进差异不算改逻辑，内容差异才算。"""
    return "\n".join(ln.rstrip() for ln in lines if ln.strip())


def _defs(src: str) -> dict:
    """{全名: 方法体源码}。类方法记成 `类.方法`，嵌套函数记成 `外层.<locals>.名字`。"""
    lines = src.splitlines()

    class _Collect(ast.NodeVisitor):
        def __init__(self):
            self.out: dict = {}
            self.stack: list[str] = []

        def _take(self, node) -> None:
            start = min([node.lineno]
                        + [d.lineno for d in getattr(node, "decorator_list", [])])
            end = node.end_lineno
            self.out["".join(self.stack) + node.name] = _norm(lines[start - 1:end])

        def visit_FunctionDef(self, node) -> None:
            self._take(node)
            self.stack.append(node.name + ".<locals>.")
            self.generic_visit(node)
            self.stack.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_ClassDef(self, node) -> None:
            self.stack.append(node.name + ".")
            self.generic_visit(node)
            self.stack.pop()

    c = _Collect()
    c.visit(ast.parse(src))
    return c.out


def _check_pair(old: dict, new: dict, cross_class: bool = False) -> list[str]:
    """老文件里每个 def 都要在新文件群里找到同名同体的那一份。

    `cross_class=True` 时允许「同一个方法换了宿主类」——mixin 拆分就是这形状：
    `Agent._ask` 搬去 `DialogsMixin._ask`，全名变了但方法名与体都不能变。
    """
    bad = []
    by_short: dict = {}
    for name, body in new.items():
        by_short.setdefault(name.split(".")[-1], []).append((name, body))
    for name, body in old.items():
        if name in new:
            if new[name] != body:
                bad.append(f"改了：{name}")
            continue
        if cross_class:
            cand = by_short.get(name.split(".")[-1], [])
            if len(cand) == 1 and cand[0][1] == body:
                continue
            if len(cand) == 1:
                bad.append(f"改了：{name} → {cand[0][0]}")
                continue
        bad.append(f"少了：{name}")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rev", required=True, help="参照版本，如 HEAD~1")
    ap.add_argument("--old", required=True, help="老文件（相对仓库根）")
    ap.add_argument("--new", action="append", required=True,
                    help="新文件群（可重复）")
    ap.add_argument("--reexport", action="append", default=[],
                    help="模块:名字1,名字2 —— 拆完必须还能从这里导到")
    ap.add_argument("--cross-class", action="store_true",
                    help="允许方法换宿主类（mixin 拆分）")
    a = ap.parse_args()

    old_src = _read_ref(a.rev, a.old)
    old = _defs(old_src)
    new: dict = {}
    dup = []
    for p in a.new:
        f = ROOT / p
        if not f.is_file():
            sys.exit(f"没有这个文件：{p}")
        for name, body in _defs(f.read_text(encoding="utf-8")).items():
            if name in new and new[name] != body:
                dup.append(f"{name}（{p} 与别处同名但内容不同）")
            new[name] = body

    print(f"参照 {a.rev}:{a.old} —— {len(old)} 个定义")
    print(f"新文件群 {len(a.new)} 个 —— {len(new)} 个定义")

    bad = _check_pair(old, new, a.cross_class)
    if dup:
        bad += [f"重复定义：{d}" for d in dup]

    # mixin 拆分的红线：新文件不许回头 import 老模块（成环）。
    # 看 AST 而不是看正文——docstring 里写着「不得 import core.agent」是说明，不是代码。
    for p in a.new:
        if p == a.old:
            continue
        stem = Path(a.old).stem
        for node in ast.walk(ast.parse((ROOT / p).read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.level >= 1 \
                    and (node.module or "") == stem:
                bad.append(f"{p}:{node.lineno} 从 .{stem} 导入——会成环")
            elif isinstance(node, ast.ImportFrom) and node.module == f"core.{stem}":
                bad.append(f"{p}:{node.lineno} 从 core.{stem} 导入——会成环")
            elif isinstance(node, ast.Import) and any(
                    al.name == f"core.{stem}" for al in node.names):
                bad.append(f"{p}:{node.lineno} import core.{stem}——会成环")

    if len(old) != len(new):
        extra = [n for n in new if n not in old]
        print(f"\n数量不守恒：{len(old)} → {len(new)}")
        for n in extra[:10]:
            print(f"  多出来：{n}")
        bad.append(f"数量不守恒（{len(old)} → {len(new)}）")

    if not bad:
        print("  方法体：逐字节一致")
        print("  总数：守恒")

    for spec in a.reexport:
        mod, _, names = spec.partition(":")
        # 允许写文件路径（core/agent.py）或模块名（core.agent）
        dotted = mod.replace("\\", ".").replace("/", ".")
        if dotted.endswith(".py"):
            dotted = dotted[:-3]
        dotted = dotted.removesuffix(".__init__")
        code = ("import sys;sys.path.insert(0,r'%s');"
                "import importlib;m=importlib.import_module('%s');"
                "miss=[n for n in %r if not hasattr(m,n)];"
                "print('MISS', miss)" % (ROOT, dotted, [x.strip() for x in names.split(",") if x.strip()]))
        r = subprocess.run([sys.executable, "-X", "utf8", "-c", code],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        if r.returncode != 0:
            bad.append(f"{mod} 导不进来：{r.stderr.strip()[-300:]}")
        elif "MISS []" not in (r.stdout or ""):
            bad.append(f"{mod} 少了名字：{(r.stdout or '').strip()}")
        else:
            print(f"  {mod} 对外名字齐：{names}")

    if bad:
        print("\n不合格：")
        for b in bad:
            print("  -", b)
        return 1
    print("\n这一刀成立。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
