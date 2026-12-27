"""截插头详情里的「内核」一行：初始态 + 点过检测之后。

内核检测会真的连网查最新版，所以这里等它跑完再截第二张——
截图要能证明按钮真的从「检测升级」变成了该有的样子。
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import config  # noqa: E402
from ui import theme  # noqa: E402
from ui.dialogs.mcp_manage import McpDialog  # noqa: E402


def pump(app, sec):
    end = time.time() + sec
    while time.time() < end:
        app.processEvents()
        time.sleep(0.05)


def main():
    app = QApplication(sys.argv)
    theme.apply(app)
    tag = "live"
    if "--old" in sys.argv:
        # 本机内核已是最新，想看一眼「有新版」的按钮长什么样就骗一下版本号。
        # 只改读版本这一步，绝不点升级——那会真的换掉内核文件。
        from core import dlengine
        dlengine.local_version = lambda timeout=30: "2025.01.01"
        tag = "old"
    dlg = McpDialog(config.load())
    dlg.resize(980, 780)
    dlg.show()
    app.processEvents()
    dlg._refresh_list("freedl")
    pump(app, 0.4)
    out = ROOT / "work" / ("mcp-kernel-1-idle-%s.png" % tag)
    dlg.grab().save(str(out))
    print("saved", out, "| 提示:", dlg.kernel_hint.text(), "| 按钮:", dlg.kernel_btn.text())

    dlg.kernel_btn.click()
    t0 = time.time()
    while time.time() - t0 < 40:
        pump(app, 0.2)
        w = getattr(dlg, "_kernel_worker", None)
        if w is not None and not w.isRunning():
            break
    pump(app, 0.3)
    out2 = ROOT / "work" / ("mcp-kernel-2-checked-%s.png" % tag)
    dlg.grab().save(str(out2))
    print("saved", out2, "| 提示:", dlg.kernel_hint.text(), "| 按钮:", dlg.kernel_btn.text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
