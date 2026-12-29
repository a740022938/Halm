"""静默失败审计：扫全仓 except 块，把「吞了异常又不说话」的地方列出来。

判据（只认这几种「静默」形状，别把所有 except 都算进来）：
  pass                          → 彻底无声
  return False / None / "" / [] → 无声地失败（#218 就是这种）
  continue / break              → 循环里悄悄跳过

带日志、带 print、带 raise、带给调用方塞错误信息的，一律不算静默——那是正常兜底。

为什么要按「风险」再分一层：261 处里大部分是收尾清理（关窗口、删临时文件、
关连接）——那条路失败本来也没有可做的事，硬让它出声只会刷屏。真正危险的是
**函数语义就是「办成了没有」**的地方：`save_*` / `stop_*` / `send_*` / `kill_*`
这类，它静默返回 False，上层当成「没事」继续走，事后无人知晓。

用法：
    venv\\Scripts\\python.exe scripts\\ops\\audit_silent.py            # 清单 + 风险分组
    venv\\Scripts\\python.exe scripts\\ops\\audit_silent.py --risk     # 只看高风险那条
    venv\\Scripts\\python.exe scripts\\ops\\audit_silent.py --md       # 出 Markdown 清单

**已判定为合理静默**的写法：在那行 `except` 后面加 `# silent-ok: 理由`。
理由是必填的——审计认的是「有人想过这件事」，不是「悄悄免检」。带标记的不进
风险计数，只在末尾报一句「另有 N 处已判定」。
"""
import ast
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = ["core", "ui", "mcp", "scripts"]
SKIP_NAMES = {"__init__.py"}

# 整块免审：搬进仓库的母本原样，不是壳自己写的代码。
# 只放 `mcp/freedl/app`——FreeDL 自己的实现，它有自己的一套兜底风格，
# 295 处逐条标 silent-ok 没意义（也不是这轮引入的）。代价是这里可能藏新代码，
# 所以 `tests/test_silent_audit.py` 钉死了它的文件清单：多一个文件就红，
# 逼着下次改这块时先把清单更新、把新增的静默逐个处理。
EXEMPT_DIRS = ["mcp/freedl/app"]

# 函数名里带这些动词，说明它对外承诺的是「办成了没有」——它静默失败最危险
RISKY_VERBS = (
    "save", "write", "send", "stop", "kill", "start", "spawn", "install",
    "restore", "delete", "remove", "export", "import", "upload", "download",
    "connect", "open", "close", "run", "exec", "call", "apply", "patch", "move",
    "copy", "rename", "set", "update", "commit", "push", "clear", "reset",
)
# 纯收尾/探测类的动词：静默是合理的（没东西可关、没装就是没装）
BENIGN_VERBS = (
    "cleanup", "dispose", "release", "drain", "probe", "guess", "detect",
    "try_", "maybe", "_is_", "is_", "has_", "get_", "read_", "find", "scan",
    "collect", "best_effort", "close_", "_close", "shutdown", "teardown",
)


def is_silent_body(body: list) -> str:
    if len(body) != 1:
        return ""
    st = body[0]
    if isinstance(st, (ast.Pass, ast.Continue, ast.Break)):
        return type(st).__name__.lower()
    if isinstance(st, ast.Return):
        v = st.value
        if v is None:
            return "return None"
        if isinstance(v, ast.Constant):
            if isinstance(v.value, bool):
                return f"return {v.value}"
            if v.value in ("", 0, 0.0):
                return f"return {v.value!r}"
            return ""
        if isinstance(v, (ast.List, ast.Dict, ast.Set, ast.Tuple)) and not (
            getattr(v, "elts", None) or getattr(v, "keys", None)
        ):
            return "return 空容器"
    return ""


def risk_of(func: str, kind: str) -> str:
    """high：语义是「办成了没有」却静默；low：探测/收尾，静默合理。"""
    low = func.lower()
    if any(b in low for b in BENIGN_VERBS):
        return "low"
    name = low.split()[-1] if low.startswith("def ") else low
    if any(v in name for v in RISKY_VERBS):
        return "high" if kind.startswith("return") else "mid"
    return "low" if kind in ("pass", "continue", "break") else "mid"


MARK = "silent-ok"          # 已判定合理静默的标记，见模块说明

class V(ast.NodeVisitor):
    def __init__(self, path: Path):
        self.path = path
        self.stack = []
        self.hits = []
        self.lines = path.read_text(encoding="utf-8").splitlines()

    def _scope(self, node, kind):
        name = getattr(node, "name", "") or ""
        self.stack.append(f"{kind} {name}" if name else kind)
        self.generic_visit(node)
        self.stack.pop()

    visit_FunctionDef = lambda self, n: self._scope(n, "def")
    visit_AsyncFunctionDef = lambda self, n: self._scope(n, "def")
    visit_ClassDef = lambda self, n: self._scope(n, "class")

    def _marked(self, node) -> str:
        """这处 except 的「已判定」理由（没有标记返回空串）。

        标记写在 except 行或它的 body 行上都认——一行 return 挤不下理由时，
        理由往往写在下面那句 pass 后面。
        """
        for ln in [node.lineno] + [st.lineno for st in node.body]:
            if 1 <= ln <= len(self.lines) and MARK in self.lines[ln - 1]:
                return self.lines[ln - 1].split(MARK, 1)[1].strip(" :：-—#")
        return ""

    def visit_ExceptHandler(self, node):
        kind = is_silent_body(node.body)
        if kind:
            if node.type is None:
                exc = "except:"
            elif isinstance(node.type, ast.Name):
                exc = f"except {node.type.id}"
            elif isinstance(node.type, ast.Tuple):
                exc = "except (" + ", ".join(
                    getattr(e, "id", "?") for e in node.type.elts) + ")"
            else:
                exc = "except ?"
            func = self.stack[-1] if self.stack else "<module>"
            try:
                where = str(self.path.relative_to(ROOT))
            except ValueError:               # 扫描临时目录里的样本时没有相对路径可说
                where = str(self.path)
            reason = self._marked(node)
            self.hits.append({
                "file": where.replace("\\", "/"),
                "line": node.lineno,
                "func": func,
                "exc": exc,
                "kind": kind,
                "risk": risk_of(func, kind),
                "marked": bool(reason),
                "reason": reason,
            })
        self.generic_visit(node)


def scan() -> list:
    exempt = [ROOT / d for d in EXEMPT_DIRS]
    hits = []
    for d in SCAN_DIRS:
        base = ROOT / d
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            if p.name in SKIP_NAMES:
                continue
            if any(e == p or e in p.parents for e in exempt):
                continue
            try:
                tree = ast.parse(p.read_text(encoding="utf-8"))
            except SyntaxError as e:
                print(f"[跳过，语法解析失败] {p}: {e}")
                continue
            v = V(p)
            v.visit(tree)
            hits += v.hits
    return hits


def active(hits: list) -> list:
    """去掉「已判定合理静默」的，剩下的是真要看的。"""
    return [h for h in hits if not h["marked"]]


def md_table(hits: list) -> str:
    out = ["| 风险 | 位置 | 形状 | 所在函数 | 捕获 |", "|---|---|---|---|---|"]
    order = {"high": 0, "mid": 1, "low": 2}
    for h in sorted(hits, key=lambda h: (order[h["risk"]], h["file"], h["line"])):
        out.append(f"| {h['risk']} | `{h['file']}:{h['line']}` | {h['kind']} | `{h['func']}` | `{h['exc']}` |")
    return "\n".join(out)


def main() -> int:
    hits = scan()
    todo = active(hits)
    marked_n = len(hits) - len(todo)
    per_risk = Counter(h["risk"] for h in todo)

    if "--md" in sys.argv:
        print(md_table(todo))
        return 0

    print(f"静默失败候选：{len(todo)} 处，分布在 {len({h['file'] for h in todo})} 个文件")
    print(f"  高风险 {per_risk['high']} · 中 {per_risk['mid']} · 低（收尾/探测）{per_risk['low']}"
          + (f"　（另有 {marked_n} 处已判定合理静默）" if marked_n else ""))

    show = [h for h in todo if h["risk"] == "high"] if "--risk" in sys.argv else todo
    print("形状分布：")
    for k, n in Counter(h["kind"] for h in show).most_common():
        print(f"  {n:4d}  {k}")

    if "--risk" in sys.argv:
        print("\n高风险清单（语义是「办成了没有」却静默）：")
        for h in sorted(show, key=lambda h: (h["file"], h["line"])):
            print(f"  {h['file']}:{h['line']:<5} [{h['kind']:<12}] {h['func']}  ({h['exc']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
