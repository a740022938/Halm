"""性能监视的入口：顶栏那颗按钮真能把窗口叫出来，而且只叫出来一个。

数据与画法在 `tests/test_metrics.py` 里钉；这一份只管装配：
  1. 顶栏右端有「性能」，点了窗口出现，再点同一颗不会多开一间；
  2. 主窗收起来时的落点也在屏幕内（不许飘到屏幕外看不见）；
  3. 挪过之后位置记进 config 的 `ui.monitor_pos`，重开壳能回到原地。
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core import config  # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix="agent-mon-"))
config.CONFIG_FILE = _tmp / "config.json"
config.DATA_DIR = _tmp / "data"

from ui.main_window import MainWindow  # noqa: E402

PASS = 0
FAIL = 0


def chk(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}" + (f"：{extra}" if extra else ""))


def main() -> int:
    app = QApplication.instance() or QApplication([])
    w = MainWindow()
    w.show()
    app.processEvents()

    print("— 顶栏入口 —")
    chk("顶栏有「性能」按钮", hasattr(w.topbar, "perf"))
    chk("字就是「性能」", w.topbar.perf.text() == "性能", w.topbar.perf.text())
    chk("它在「停止」左边（主操作仍在最右）",
        w.topbar.layout().indexOf(w.topbar.perf) < w.topbar.layout().indexOf(w.topbar.stop))

    print("— 点开是同一间 —")
    w.topbar.perf.click()
    app.processEvents()
    win = getattr(w, "_monitor", None)
    chk("点了之后窗口有了", win is not None)
    chk("而且真的显示出来", bool(win and win.isVisible()))
    w.topbar.perf.click()
    app.processEvents()
    chk("再点一次还是那一间（不重复开）", getattr(w, "_monitor", None) is win)

    print("— 落点在屏内 —")
    avail = QGuiApplication.primaryScreen().availableGeometry()
    p = win.pos()
    chk("x 在可用区域内", avail.left() <= p.x() <= avail.right(), f"{p.x()} in {avail}")
    chk("y 在可用区域内", avail.top() <= p.y() <= avail.bottom(), f"{p.y()} in {avail}")

    print("— 位置记忆 —")
    win.move(120, 96)
    app.processEvents()
    w._remember_monitor_pos()
    saved = (w.cfg.get("ui") or {}).get("monitor_pos")
    chk("挪完写进 config", saved == [120, 96], str(saved))
    chk("也真进了 config.json", config.load().get("ui", {}).get("monitor_pos") == [120, 96],
        str(config.load().get("ui")))

    win.hide()
    chk("收起后不再采样", not win._timer.isActive())

    print("— 壳进托盘时监视窗一起收 —")
    win.show()
    app.processEvents()
    chk("先摆出来", win.isVisible())
    w._hide_monitor()
    app.processEvents()
    chk("壳收起时监视窗跟着藏", not win.isVisible())
    chk("藏起来也停采", not win._timer.isActive())

    w.close()
    print()
    print(f"{PASS} 通过 / {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
