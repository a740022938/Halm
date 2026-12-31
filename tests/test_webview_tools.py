"""内置浏览器工具的形状测试（S9-7c）。

这一片要解决的是「浏览器自动化那颗开关只通向外部 Edge」：壳自带的浏览器
（engines/webview 的 QtWebEngine）本来就有开页/读正文/点/填/跑 JS/截图这些指令，
但一条都没注册成工具，模型看不见，只有人能在浏览页上手点。

这里不真起浏览器（起一次要 25 秒，还会弹窗），只验形状：
工具在不在、组对不对、权限口径对不对、能力开关有没有把这一组并进来、
场景会不会顺手带上它、界面中文名有没有。
"""
import sys

sys.path.insert(0, r"D:\Halm")

from core import abilities, presets, toolnames, tools
from core.infra import config

PASS = FAIL = 0


def ok(cond, name, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {extra}")


WANT = {
    "webview_open": "read",
    "webview_read": "read",
    "webview_shot": "read",
    "webview_state": "read",
    "webview_click": "write",
    "webview_fill": "write",
    "webview_nav": "write",
    "webview_show": "write",
    "webview_js": "exec",
}


def main():
    print("— 装载 —")
    cfg = config.load()
    tools.configure(cfg)
    errs = tools.load_builtin()
    ok(not errs, "内置工具装得起来", str(errs[:2]))
    reg = tools.REGISTRY
    for name, mode in WANT.items():
        t = reg.get(name)
        ok(t is not None, f"{name} 注册上了")
        if t is None:
            continue
        ok(getattr(t, "mode", "read") == mode, f"{name} 的权限档是 {mode}",
           getattr(t, "mode", "?"))
        ok(t.group == "webview", f"{name} 归在 webview 组", t.group)

    print("— 「优先内置」这句话得在说明里 —")
    for name in WANT:
        t = reg.get(name)
        desc = (t.description if t else "") or ""
        ok("内置浏览器" in desc, f"{name} 的说明点明是内置浏览器")
    ok("优先用它" in (reg["webview_open"].description or ""), "开页那条明说优先用内置")
    ok("browser:*" in (reg["webview_open"].description or ""), "也说清了什么时候才用外部那套")

    print("— 能力开关把这一组并进来 —")
    caps = abilities.by_key("browser")
    ok("webview" in caps["groups"], "浏览器那颗开关包含 webview", str(caps["groups"]))
    ok("mcp:browser" in caps["groups"], "也仍然包含外部浏览器")
    ok({"webview", "mcp:browser"} <= abilities.opened(["browser"]),
       "点亮它 → 两组都算开着", str(sorted(abilities.opened(["browser"]))))
    ok("webview" not in abilities.opened(["docs"]), "文档助手不会顺手带上浏览器")
    # 注意：这里没连 MCP 插头，`mcp:browser` 那组自然不会在注册表里（运行时会）。
    # 只验 webview 这组不是空的——它要是空的，那颗开关就白点了。
    ok("webview" not in (abilities.dead_groups(["browser"]).get("browser") or []),
       "webview 有工具，不算空组", str(abilities.dead_groups(["browser"])))

    print("— 场景猜 —")
    sc = [s for s in presets.SCENES if s["key"] == "browser"]
    ok(len(sc) == 1, "browser 场景还在")
    ok("webview" in sc[0]["groups"], "场景里也带内置浏览", str(sc[0]["groups"]))

    print("— 界面中文名 —")
    for name in WANT:
        ok(name in toolnames.ZH and toolnames.ZH[name], f"{name} 有中文名")
    ok(toolnames.GROUPS.get("webview") == "内置浏览", "组名有中文")
    ok("内置浏览" in toolnames.group("webview"), "group() 拼得出「内置浏览」")

    print("— 没有桌面会话时说人话 —")
    from core import browser_client
    from core.tools.webview import webview as wv
    real = browser_client.ui_available
    browser_client.ui_available = lambda: False
    try:
        wv.webview_state()
        ok(False, "没界面时应该报错而不是假成功")
    except RuntimeError as e:
        ok("图形界面" in str(e), "没界面时给一句人话", str(e))
    finally:
        browser_client.ui_available = real

    print(f"\n内置浏览器工具测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
