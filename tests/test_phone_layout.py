"""手机接入层的形状护栏：`core/phone/` 必须是 server / remote / static 三块。

为什么钉这个：这一层同时牵着三件不相关的事——HTTP 路由、独立 Agent 会话、
一张两千行的网页。混在一起时，改样式的人要读服务端代码，改路由的人怕碰坏会话。
拆开之后各自的落点固定，这个测试负责「不许长回去」。

钉五件事：

1. `core/phone/` 只许六个名字：`__init__ / netutil / remote / server / tokens` + `static/`
   （`tokens.py` 是 S7b-4 的产物文件 token 表 + 会话票，单独成文件才守得住上限/过期/哈希三条）；
2. `static/` 只许 `__init__.py` + `v2/`（S9-8c 老内联页 `page.py` 已删，两份并存期结束），
   v2 里再只许 `index.html` + `css/` + `js/`——**目录层级也是白名单**，不许长出第四样；
3. 门面 `core.phone` 导出 `PhoneServer / RemoteAgent / v2_page / v2_asset`（外部只认这四个）；
4. 页面真的还在（v2 整份 HTML 以 DOCTYPE 开头、含 SSE 与几个接口路径），防止搬包搬丢；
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
ok(snames == ["__init__.py", "v2"], f"正好两个成员（实际 {snames}）")
ok(not (STATIC / "page.py").exists(), "老内联页 page.py 已经不在了")

print("v2/ 的成员")
V2 = STATIC / "v2"
ok(V2.is_dir(), "v2/ 存在")
v2names = sorted(p.name for p in V2.iterdir() if not p.name.startswith("__pycache__"))
ok(v2names == ["css", "index.html", "js"], f"正好三样（实际 {v2names}）")

print("门面导出")
import core.phone as ph

ok(set(ph.__all__) == {"PhoneServer", "RemoteAgent", "v2_page", "v2_asset"},
   f"__all__ 是那四个名字（实际 {ph.__all__}）")
ok(not hasattr(ph, "PAGE"), "门面不再导出老页 PAGE")
ok(ph.v2_page().lstrip().startswith("<!DOCTYPE"), "v2_page() 读到整份 HTML")

print("页面还在")
PAGE = ph.v2_page()
ok(PAGE.lstrip().startswith("<!DOCTYPE"), "页面以 <!DOCTYPE 开头")
ok('id="feed"' in PAGE and 'id="input"' in PAGE, "骨架里有气泡流与输入框")
# v2 是「骨架 + js 三件」，接口路径全在 js 里，所以这里把整页当一个整体读
APPJS = (V2 / "js" / "app.js").read_text(encoding="utf-8")
APIJS = (V2 / "js" / "api.js").read_text(encoding="utf-8")
for mark in ("/events", "/api/chat", "/api/approval", "/api/answer"):
    ok(mark in APPJS, f"app.js 含 {mark}")
ok("new EventSource(" in APIJS, "SSE 在请求层里开（api.js）")
ok("/api/state" in APIJS or "/api/state" in APPJS, "状态接口接上了")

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
