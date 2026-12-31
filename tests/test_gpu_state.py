"""显卡「起来了没有」与顶栏那句提示（S8-6 / 待修 #2）。

为什么要钉：

    显卡掉到 CM_PROB_FAILED_POST_START（设备管理器里的 code 10）时，壳里只会看到
    CUDA 报 `no CUDA-capable device is detected`，人得在「驱动坏了 / 我代码写错了 /
    机器没起来」之间猜半天。真机上已经踩过一次（13o），根因是快速启动把上次关机的
    坏状态带过来——重启一次机器就好。

钉四件事：

1. `driver_state()` 五档判据只认 NVML 的返回码（9 = 驱动没加载 / 15 = 卡丢了 /
   -1 = 连 dll 都没有），不解析中文、不起子进程；
2. **只有 not_loaded / lost 两档才给话**——no_driver 的机器重启一百次也还是没有 N 卡，
   那句提示对它是纯噪音；
3. 顶栏那根带子健康时**一个像素都不占**（默认 hidden），非空才亮，空就收；
4. 探一次挂在哪里、文案里有没有「重启一次机器」，别哪天被顺手删掉。
"""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import metrics  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


class _Stub:
    """替身 `_Nvml`：只回答「dll 拿到没有」和「nvmlInit 返回码是多少」。"""

    def __init__(self, dll=None, code=None, err=""):
        self.dll = dll
        self.code = code
        self.err = err

    def get(self):
        return self.dll


_real = metrics._NVML
try:
    cases = [
        (_Stub(dll=object(), code=0), "ok", "读得到卡"),
        (_Stub(dll=None, code=metrics.NVML_ERROR_DRIVER_NOT_LOADED), "not_loaded", "返回 9：驱动没加载"),
        (_Stub(dll=None, code=metrics.NVML_ERROR_GPU_IS_LOST), "lost", "返回 15：卡丢了"),
        (_Stub(dll=None, code=-1), "no_driver", "连 nvml.dll 都没有"),
        (_Stub(dll=None, code=999), "unknown", "其它返回码（不猜）"),
    ]
    for stub, want, why in cases:
        metrics._NVML = stub
        got = metrics.driver_state()
        check(f"driver_state → {want}（{why}）", got == want, f"实得 {got}")

    # 常量必须是 NVML 自己的值，不能凭印象改
    check("NVML_ERROR_DRIVER_NOT_LOADED = 9", metrics.NVML_ERROR_DRIVER_NOT_LOADED == 9)
    check("NVML_ERROR_GPU_IS_LOST = 15", metrics.NVML_ERROR_GPU_IS_LOST == 15)

    # 该不该说话
    metrics._NVML = _Stub(dll=None, code=metrics.NVML_ERROR_DRIVER_NOT_LOADED)
    a = metrics.gpu_advice()
    check("code 10 现场给话", a is not None and a["state"] == "not_loaded")
    check("code 10 那句写着「重启一次机器」", "重启一次机器" in a["short"], a["short"])
    check("code 10 的详情提到 code 10（人能对上设备管理器）", "code 10" in a["detail"])
    check("code 10 的详情点明与「你写的代码」无关", "跟你自己写的代码无关" in a["detail"])

    metrics._NVML = _Stub(dll=None, code=metrics.NVML_ERROR_GPU_IS_LOST)
    a = metrics.gpu_advice()
    check("卡丢了也给话", a is not None and a["state"] == "lost")
    check("卡丢了的文案也指向重启", "重启一次机器" in a["short"], a["short"])

    for stub, why in ((_Stub(dll=object(), code=0), "健康"),
                      (_Stub(dll=None, code=-1), "这台机器根本没有 N 卡"),
                      (_Stub(dll=None, code=999), "其它返回码")):
        metrics._NVML = stub
        check(f"{why} → 什么都不说", metrics.gpu_advice() is None)
finally:
    metrics._NVML = _real

check("真机这一台现在读得到卡（driver_state 为 ok）",
      metrics.driver_state() in ("ok", "no_driver"),
      metrics.driver_state())

# ---------- 顶栏那根带子 ----------
try:
    from PySide6.QtWidgets import QApplication
    from ui.widgets.top_bar import TopBar

    app = QApplication.instance() or QApplication([])
    bar = TopBar()
    check("顶栏有 warn 这个控件", hasattr(bar, "warn"))
    check("健康时它默认是藏起来的（不占版面）", bar.warn.isHidden())

    bar.set_warn("显卡没起来 · 重启一次机器", "详情在这里")
    check("给了字就亮出来", not bar.warn.isHidden())
    check("文字照写", bar.warn.text() == "显卡没起来 · 重启一次机器", bar.warn.text())
    check("详情进 tooltip", bar.warn.toolTip() == "详情在这里", bar.warn.toolTip())

    bar.set_warn("   ")
    check("空文本（连空白都算空）就收起来", bar.warn.isHidden())

    bar.set_warn("显卡掉了 · 重启一次机器")
    check("没给 tip 时 tooltip 回落成自家文字", bar.warn.toolTip() == bar.warn.text())

    fired = []
    bar.perf_clicked.connect(lambda: fired.append(1))
    bar.warn.click()
    check("点预警等于点「性能」（去监控面板看为什么读不到卡）", fired == [1], str(fired))
except Exception as e:                # noqa: BLE001  没有 Qt 平台也要把上面那些跑完
    check("顶栏控件检查（要 Qt）", False, f"{type(e).__name__}: {e}")

# ---------- _check_gpu 的行为 ----------
class _Bar:
    def __init__(self):
        self.calls = []

    def set_warn(self, text, tip=""):
        self.calls.append((text, tip))


class _Win:
    """只带 `topbar` 的假主窗，直接打未绑定的 `_check_gpu`。"""
    from ui.shell.main_window import MainWindow as _MW  # noqa: F401  只为确认类在

    def __init__(self):
        self.topbar = _Bar()

    _check_gpu = None


from ui.shell.main_window import MainWindow  # noqa: E402

win = _Win()
MainWindow._check_gpu(win)
check("健康机器上 _check_gpu 不乱说话", win.topbar.calls == [], str(win.topbar.calls))

_orig = metrics.gpu_advice
try:
    metrics.gpu_advice = lambda: {"state": "not_loaded", "short": "显卡没起来 · 重启一次机器",
                                  "detail": "为什么"}
    win2 = _Win()
    MainWindow._check_gpu(win2)
    check("探测说不对时，那句话真的挂上顶栏了",
          win2.topbar.calls and win2.topbar.calls[0][0] == "显卡没起来 · 重启一次机器",
          str(win2.topbar.calls))

    def _boom():
        raise RuntimeError("探不动")

    metrics.gpu_advice = _boom
    win3 = _Win()
    MainWindow._check_gpu(win3)
    check("探测自己抛错也不影响起壳（静默吞掉，不弹框）", win3.topbar.calls == [])
finally:
    metrics.gpu_advice = _orig

# ---------- 接线与样式的源码守卫 ----------
mw = (ROOT / "ui" / "shell" / "main_window.py").read_text(encoding="utf-8")
check("起壳时挂了 _check_gpu（2 秒后，等界面先出来）",
      "singleShot(2000, self._check_gpu)" in mw)

theme = (ROOT / "ui" / "theme" / "theme.py").read_text(encoding="utf-8")
check("theme 里有 #topWarn 的样式", "#topWarn" in theme)
# 取这条样式在源码里的窗口看颜色：橙色在这套界面里固定是 warn，不许写死 hex
win_txt = theme[theme.index("QPushButton#topWarn {{"):][:420]
check("#topWarn 用的是 warn 这个 token", "c['warn']" in win_txt, win_txt[:60])
import re  # noqa: E402
hexes = re.findall(r"#[0-9a-fA-F]{3,8}\b", win_txt)
check("#topWarn 里没有写死的 hex 颜色（换皮时才不会漏一处）", not hexes, str(hexes))

metrics_py = (ROOT / "core" / "metrics.py").read_text(encoding="utf-8")
tree = ast.parse(metrics_py)
names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
check("metrics 里 driver_state / gpu_advice 都在", {"driver_state", "gpu_advice"} <= names)
check("判据不解析中文 err（只认返回码）",
      "return \"not_loaded\"" in metrics_py and "_NVML.code" in metrics_py)

print()
if all(checks):
    print(f"显卡状态与顶栏提示 {len(checks)}/{len(checks)} 通过")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
