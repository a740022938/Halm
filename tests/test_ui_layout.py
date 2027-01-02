"""界面层的形状护栏：`ui/` 必须是 shell / views / widgets / dialogs / theme 五件套。

为什么钉这个：界面目录最容易变成垃圾场——临时控件扔根下、页面直接抓主窗口、
主题反过来 import 控件。这些都能跑，但会让「加一个页面」变成「翻遍整个 ui」。

钉住六件事：

1. `ui/` 根下只剩 `__init__.py`（不许再有散的模块）；
2. 五个包都在，各有 `__init__.py`，模块数对得上（shell 27 / views 11 / widgets 16 / dialogs 14 / theme 2）；
3. 关键成员在位（主窗口、16 个窗口簇、6 个视图页、主题）；
4. `theme` 是叶子层：不 import 任何其它 ui 子包；
5. 页面与控件不反向 import 外壳主窗口（避免绕回成环）；
6. `theme` 的 `_ASSETS` 真的落在仓库根的 `assets/` 上（搬包时 `__file__` 深度改错过一次）。
"""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

fails = []


def ok(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


UI = ROOT / "ui"
PKGS = {"shell": 27, "views": 12, "widgets": 16, "dialogs": 18, "theme": 2}
# S7o-14：views +1（capability —— 能力页：8 个域 / 85 个工具的只读清点页）。
# 2027-01-02：#57 体检页：dialogs +1（health_page —— 设置里「体检」那一页，判据与
#             regress.ps1 共用 core/health.py）。
# 2027-01-01：#54 自动更新：dialogs +1（update_page —— 设置最后一页「更新」）。
# S7o-15：dialogs +1（auto_new —— 新建自治任务：示例 + 三步说明 + 边界提示）。
# S7o-16：dialogs +2（auto_pick —— 未完成任务选择 + 恢复核对；confirm —— 通用确认框）。
# S7o-17：dialogs +1（auto_accept —— 确认验收标准：计划 + 三类判据可加减）。
# S7o-18：views +1（observe —— 观测页：数卡 + 最近几轮 + 错误码翻全链路）。
# S7l-1：shell +2（adapter 门面、panels 注册表）、widgets +1（placeholder 占位卡）。
# 之后：widgets +1（flash —— 复制成功的字闪）、theme +1（motion 动效基座）；
# S7o-2：widgets +1（kit —— 卡片/表单行/开关/数字框/空态/胶囊/统计卡/按钮变体）。
# S7o-5：dialogs +1（engine_center —— 启动器从插件页搬出去，独立成「引擎与启动器」）。
# S7m-2c-3：widgets +1（engine_card —— 一台引擎一张卡）、dialogs +1（engine_params ——
#           照清单的 params 段长出来的参数页）。
# S7n-1：shell +1（layout —— 主窗的摆件代码从 main_window 搬出来，只剩转调）。
# S7n-2：shell +2（layout_center —— 中栏：对话/输入/下拉行；layout_right —— 右栏：
#            进度/预览/运行信息）；layout 只留骨架与左栏，并把这两份再导出，
#            main_window 那六个 _build_* 转调一个字都不用改。
# S7n-3：dialogs +1（phone —— 手机连接二维码那屏从 main_window 搬出来）。
# S7m-2c-13l：views +1（browser —— 浏览页：地址栏/前进后退/截图预览/日志）、
#             dialogs +1（browser_page —— 设置页第五个 tab「浏览器」：装/卸/状态/日志）。
# S7m-2c-13o：views +1（videogen —— 出视频页：参数表单 + 进度条 + 停 + 首帧预览）。
# S7m-2c-13m：views +1（imagegen —— 出图页：参数表单 + 后台线程出图 + 预览；同一把锁与 AI 共用）。
# S10：views +1（downloads —— 下载页：聚合 FreeDL 的队列/进度/历史/统一入口，底层仍外挂）。
# S10-1：#55 dialogs +1（model_pull —— 没有模型时手填 HF 仓库、列权重、挑一份下）。
# 数字只许「因为明确加了一页/一层」才动，并在提交说明里写清加了哪一个——
# 它挡的是「模块凭空消失」，不是挡新增。

print("ui/ 根下只剩 __init__.py")
loose = sorted(p.name for p in UI.iterdir()
               if p.is_file() and p.suffix == ".py" and p.name != "__init__.py")
ok(not loose, "没有散落在根下的模块" + (f"（{loose}）" if loose else ""))

print("五个包与模块数")
for pkg, want in PKGS.items():
    d = UI / pkg
    ok(d.is_dir(), f"ui/{pkg}/ 存在")
    ok((d / "__init__.py").is_file(), f"ui/{pkg}/__init__.py 存在")
    mods = [f for f in d.glob("*.py") if f.name != "__init__.py"]
    ok(len(mods) == want, f"ui/{pkg}/ 有 {want} 个模块（实际 {len(mods)}）")

print("旧目录不许复活")
for dead in ("window", "panels"):
    ok(not (UI / dead).exists(), f"ui/{dead}/ 已不存在")

print("关键成员在位")
SHELL_MUST = ["main_window", "sidebar", "controller", "i18n", "worker", "autonomous_worker",
              "runner", "sessions", "tray", "controls", "settings", "status", "rightpane"]
missing = [n for n in SHELL_MUST if not (UI / "shell" / f"{n}.py").is_file()]
ok(not missing, "外壳关键模块齐" + (f"，缺 {missing}" if missing else ""))
VIEWS_MUST = ["plan", "jobs", "storage", "tool_settings", "autonomous", "info"]
missing = [n for n in VIEWS_MUST if not (UI / "views" / f"{n}.py").is_file()]
ok(not missing, "6 个视图页齐" + (f"，缺 {missing}" if missing else ""))
ok((UI / "theme" / "theme.py").is_file(), "主题在 ui/theme/theme.py")

print("依赖方向")
theme_src = (UI / "theme" / "theme.py").read_text(encoding="utf-8")
bad = [n.module for n in ast.walk(ast.parse(theme_src))
       if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("ui.")]
ok(not bad, "theme 不 import 其它 ui 子包（主题是叶子）" + (f"（{bad}）" if bad else ""))

back = []
for sub in ("views", "widgets"):
    for f in sorted((UI / sub).glob("*.py")):
        if f.name == "__init__.py":
            continue
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mod = getattr(n, "module", None) or ""
            if mod.startswith("ui.shell.main_window"):
                back.append(f"{sub}/{f.name}")
ok(not back, "页面与控件不反向 import 外壳主窗口" + (f"（{back}）" if back else ""))

print("主题资源锚点（搬包踩过坑）")
code = ("import os,sys;os.environ.setdefault('QT_QPA_PLATFORM','offscreen');sys.path.insert(0,r'%s');"
        "import ui.theme.theme as t;print('OK' if t._ASSETS.is_dir() and (t._ASSETS/'icons').is_dir() else 'BAD:'+str(t._ASSETS))" % ROOT)
r = subprocess.run([sys.executable, "-X", "utf8", "-c", code],
                   cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
ok("OK" in (r.stdout or ""),
   "theme._ASSETS 指向仓库 assets/（含 icons/）" + ("" if "OK" in (r.stdout or "") else f"：{r.stdout}{r.stderr[-300:]}"))

print()
if fails:
    print(f"界面形状测试：{len(fails)} 项失败")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("界面形状测试：全过")
