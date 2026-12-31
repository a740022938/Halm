"""手机接入层的形状护栏：`core/phone/` 必须是 server / remote / static 三块。

为什么钉这个：这一层同时牵着三件不相关的事——HTTP 路由、独立 Agent 会话、
一张两千行的网页。混在一起时，改样式的人要读服务端代码，改路由的人怕碰坏会话。
拆开之后各自的落点固定，这个测试负责「不许长回去」。

钉五件事：

1. `core/phone/` 只许六个名字：`__init__ / netutil / remote / server / tokens` + `static/`
   （`tokens.py` 是 S7b-4 的产物文件 token 表 + 会话票，单独成文件才守得住上限/过期/哈希三条）；
2. `static/` 只许 `__init__.py` + `page.py` + `v2/`（v2 里再只许 `index.html` + `css/` + `js/`
   —— S9-1 起新页走真静态资源，但**目录层级也是白名单**，不许长出第四样）；
3. 门面 `core.phone` 导出 `PhoneServer / RemoteAgent / PAGE / page`（外部只认这四个）；
4. 页面真的还在（PAGE 以 DOCTYPE 开头、含 SSE 与几个接口路径），防止搬包搬丢；
5. 手机层不许 import `ui` / PySide6——它是 L4 的另一半，和界面没有依赖关系。
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

fails = []


def ok(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


PHONE = ROOT / "core" / "phone"

print("core/phone/ 的成员")
names = sorted(p.name for p in PHONE.iterdir() if not p.name.startswith("__pycache__"))
ok(names == ["__init__.py", "netutil.py", "remote.py", "server.py", "static", "tokens.py"],
   f"正好六个成员（实际 {names}）")

print("static/ 的成员")
STATIC = PHONE / "static"
ok(STATIC.is_dir(), "static/ 存在")
snames = sorted(p.name for p in STATIC.iterdir() if not p.name.startswith("__pycache__"))
ok(snames == ["__init__.py", "page.py", "v2"], f"正好三个成员（实际 {snames}）")

print("v2/ 的成员")
V2 = STATIC / "v2"
ok(V2.is_dir(), "v2/ 存在")
v2names = sorted(p.name for p in V2.iterdir() if not p.name.startswith("__pycache__"))
ok(v2names == ["css", "index.html", "js"], f"正好三样（实际 {v2names}）")

print("门面导出")
import core.phone as ph

ok(set(ph.__all__) == {"PhoneServer", "RemoteAgent", "PAGE", "page"}, f"__all__ 是那四个名字（实际 {ph.__all__}）")
ok(ph.page.__name__ == "core.phone.static.page", f"page 指向 static/page.py（实际 {ph.page.__name__}）")

print("页面还在")
PAGE = ph.PAGE
ok(PAGE.lstrip().startswith("<!DOCTYPE"), "PAGE 以 <!DOCTYPE 开头")
for mark in ("EventSource", "/events", "/api/chat", "/api/approval", "/api/answer"):
    ok(mark in PAGE, f"PAGE 含 {mark}")

print("不许碰界面")
bad = []
for f in list(PHONE.glob("*.py")) + list(STATIC.glob("*.py")):
    for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
        mods = []
        if isinstance(n, ast.ImportFrom):
            mods = [n.module or ""]
        elif isinstance(n, ast.Import):
            mods = [a.name for a in n.names]
        for mod in mods:
            head = mod.split(".")[0]
            if head in ("ui", "PySide6"):
                bad.append(f"{f.name}:{mod}")
ok(not bad, "手机层不 import ui / PySide6" + (f"（{bad}）" if bad else ""))

print()
if fails:
    print(f"手机层形状测试：{len(fails)} 项失败")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("手机层形状测试：全过")
