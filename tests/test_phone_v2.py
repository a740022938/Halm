"""手机端 v2 的形状护栏：颜色只有一个来源、资源只有一份清单、旧页不许被偷换。

为什么钉这些：

* **颜色**——`page.py` 里手写的那 33 处十六进制色（待修 #19）就是没人拦着长出来的。
  v2 起颜色只能来自 `core/tokens.py` 生成的 `css/tokens.css`，页面里手写一个 `#xxxxxx`
  这里就红。
* **三档**——设置里的「跟随系统 / 暗色 / 浅色」是三条 CSS 分支，少一条就有一档点不动。
* **离线**——手机和电脑在同一个局域网，页面不许引任何 CDN，否则断网就白屏。
* **清单**——`v2_asset` 只吐白名单里的后缀、不许穿越目录；这条是安全闸，不是洁癖。
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.phone.static import MIME, V2, v2_asset, v2_page     # noqa: E402

PASS = FAIL = 0


def ok(cond, what, detail=None):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}" + (f"  [{detail}]" if detail else ""))


# 只认「像颜色的 #」：6/8/3 位十六进制。#input / #toast 这类 id 选择器不会命中
# （i、t、o、s 不是十六进制字符），所以不用为它们写例外。
HEX = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
RGB = re.compile(r"\b(?:rgba?|hsla?)\s*\(", re.I)
URL = re.compile(r"https?://", re.I)


def read(rel: str) -> str:
    return (V2 / rel).read_text(encoding="utf-8")


print("v2 页面在")
page = v2_page()
ok(page.lstrip().startswith("<!DOCTYPE"), "以 <!DOCTYPE 开头")
for mark in ("/v2/css/tokens.css", "/v2/css/app.css", "/v2/js/api.js", "/v2/js/app.js"):
    ok(mark in page, f"引了 {mark}")
for tab in ("对话", "任务", "产物", "我的"):
    ok(f">{tab}<" in page, f"底部 Tab 有「{tab}」")
ok('data-theme="auto"' in page, "html 上默认 data-theme=auto（跟随系统）")
for pref in ("auto", "dark", "light"):
    ok(f'data-pref="{pref}"' in page, f"外观三档有「{pref}」按钮")

print("颜色只有一个来源")
ok("#" in read("css/tokens.css"), "tokens.css 里确实有颜色（生成成功）")
gen_path = ROOT / "scripts" / "dev" / "gen_phone_tokens.py"
ok(gen_path.is_file(), "生成脚本在 scripts/dev/gen_phone_tokens.py")

sys.path.insert(0, str(gen_path.parent))
import importlib.util                                        # noqa: E402

spec = importlib.util.spec_from_file_location("gen_phone_tokens", gen_path)
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)
want = gen.render()
got = read("css/tokens.css")
ok(want == got, "tokens.css 与 core/tokens.py 生成结果逐字一致",
   "重跑 scripts/dev/gen_phone_tokens.py" if want != got else None)

print("三档配色都在 tokens.css 里")
tok = got
ok(":root {" in tok, "有 :root（浅色兜底）")
ok("@media (prefers-color-scheme: dark)" in tok, "有 prefers-color-scheme（跟随系统）")
ok('html[data-theme="auto"]' in tok, "auto 档真的接在媒体查询里")
ok('html[data-theme="dark"]' in tok, "dark 档能定死")
ok("--c-bg:" in tok and "--c-accent:" in tok, "关键颜色变量都在")

print("页面里不许手写颜色")
# 先剥掉块注释：注释里提到「不许写 #xxx」这种话本身不该算违规。
# （JS 里的行注释没剥——那里面要是写了颜色，也值得看一眼。）
BLOCK = re.compile(r"/\*.*?\*/", re.S)
for rel in ("index.html", "css/app.css", "js/app.js", "js/api.js"):
    text = BLOCK.sub("", read(rel))
    hits = HEX.findall(text)
    ok(not hits, f"{rel} 无十六进制色" + (f"（{hits[:3]}）" if hits else ""))
    hits = RGB.findall(text)
    ok(not hits, f"{rel} 无 rgb()/hsl()" + (f"（{hits[:3]}）" if hits else ""))

print("不许引 CDN（断网也要能开）")
for rel in ("index.html", "css/app.css", "js/app.js", "js/api.js"):
    text = read(rel)
    hits = URL.findall(text)
    ok(not hits, f"{rel} 无外链" + (f"（{hits[:2]}）" if hits else ""))

print("静态资源闸门")
got_css = v2_asset("css/app.css")
ok(bool(got_css) and got_css[1].startswith("text/css"), "能读 css/app.css 且 mime 对")
got_js = v2_asset("js/app.js")
ok(bool(got_js) and got_js[1].startswith("text/javascript"), "能读 js/app.js 且 mime 对")
ok(v2_asset("../page.py") is None, "挡住 ../ 穿越")
ok(v2_asset("js/../../page.py") is None, "挡住深层穿越")
ok(v2_asset("/etc/passwd") is None, "挡住绝对路径")
ok(v2_asset("js") is None, "目录不算资源")
ok(v2_asset("js/nope.js") is None, "不存在的文件给 None")
ok(v2_asset("") is None, "空路径给 None")
(Path(V2) / "x.py").write_text("boom", encoding="utf-8")
ok(v2_asset("x.py") is None, ".py 不在 MIME 白名单里，吐不出去")
(Path(V2) / "x.py").unlink()
ok(".py" not in MIME and ".pem" not in MIME, "白名单里没有 .py / .pem")

print("态势带的两个数")
from core.phone import remote as remote_mod                    # noqa: E402

RA = remote_mod.RemoteAgent
ok(all(hasattr(RA, n) for n in ("pending_count", "running_count")), "RemoteAgent 有这两个属性")
ok(isinstance(RA.pending_count, property), "pending_count 是属性")
ok(isinstance(RA.running_count, property), "running_count 是属性")
ok("question" in RA._WAITING and "approval" in RA._WAITING and "grant" in RA._WAITING,
   "待批三类都记账")
ok("done" in RA._TURN_END and "error" in RA._TURN_END, "一轮结束会清账")

srv = (ROOT / "core" / "phone" / "server.py").read_text(encoding="utf-8")
ok('"pending_count"' in srv and '"running_count"' in srv, "/api/state 带这两个数")
ok('"/v2"' in srv or "path in (\"/v2\", \"/v2/\")" in srv, "有 /v2 路由")
ok("_v2_file" in srv, "有 v2 静态文件处理")
ok("If-None-Match" in srv and "ETag" in srv, "带 ETag 与 304 回源校验")

print()
print(f"手机端 v2 形状测试：{PASS} 通过 / {FAIL} 失败")
if FAIL:
    sys.exit(1)
