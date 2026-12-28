"""源码字面路径的活性护栏：代码里写死的 `.py` 路径必须真的存在。

为什么要有这条：搬目录时「改 import」的脚本只认 `import` 语句，读不到
`(ROOT / "core" / "phone" / "page.py").read_text()` 这种把源码当数据读的写法。
S7c-4 和 S7c-5 各被同一个坑绊了一次（`ui/theme.py`、`core/phone/page.py`），
两次都是**全量回归才抓到**——一个脚本要跑六分钟，代价太高，所以在这里提前钉住。

判据只认 `.py`：日志、截图、产物这类路径本来就在运行时才生成，检查它们只会
误报；而对源码文件的字面引用在仓库里必须是活的。`ROOT` 只认常见的几个别名
（ROOT / root / REPO / PROJ / BASE / HERE），且链条每一节都得是字符串常量，
动态拼出来的路径自动跳过（宁可漏，不可误报）。
"""
import ast
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SKIP = {"venv", ".venv", ".git", "__pycache__", "data", "var", "work", "engines", "runtime", "node_modules"}
ANCHORS = {"ROOT", "root", "REPO", "PROJ", "BASE", "HERE"}

fails = []


def ok(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def chain(node):
    """把 `ROOT / "a" / "b.py"` 还原成 "a/b"；不是这种形态返回 None。"""
    parts = []
    cur = node
    while isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.Div):
        if not (isinstance(cur.right, ast.Constant) and isinstance(cur.right.value, str)):
            return None
        parts.append(cur.right.value)
        cur = cur.left
    if isinstance(cur, ast.Name) and cur.id in ANCHORS:
        return "/".join(reversed(parts))
    return None


print("扫描全仓字面源码路径")
found = []
for p in ROOT.rglob("*.py"):
    if any(x in p.parts for x in SKIP):
        continue
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")      # 别让别的文件的转义警告污染输出
            tree = ast.parse(p.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        continue
    for n in ast.walk(tree):
        rel = chain(n)
        if rel and rel.endswith(".py"):
            found.append((p.relative_to(ROOT).as_posix(), n.lineno, rel))

ok(len(found) >= 20, f"扫到 {len(found)} 条指向 .py 的字面路径（太少说明扫描器坏了）")
missing = [(f, ln, rel) for f, ln, rel in found if not (ROOT / rel).exists()]
for f, ln, rel in missing:
    print(f"         缺 {f}:{ln} -> {rel}")
ok(not missing, "全部指向真实存在的源码文件" + (f"（缺 {len(missing)} 条）" if missing else ""))

print()
if fails:
    print(f"源码路径活性测试：{len(fails)} 项失败")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("源码路径活性测试：全过")
