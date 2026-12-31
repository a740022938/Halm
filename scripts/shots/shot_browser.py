"""截「浏览页」和「设置·浏览器」两屏，看排版和状态文案（13l）。

用法：python scripts/shots/shot_browser.py [--no-live]
不带 --no-live 时会真起浏览器进程，打开 example.com 再截预览。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHOTS = ROOT / "docs" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core.infra import config  # noqa: E402
from ui.theme import theme  # noqa: E402


def main():
    live = "--no-live" not in sys.argv
    app = QApplication(sys.argv)
    theme.apply(app)

    from ui.dialogs.settings import SettingsDialog
    dlg = SettingsDialog(config.load())
    dlg.tabs.setCurrentIndex(3)                 # 浏览器
    dlg.show()
    app.processEvents()
    out1 = SHOTS / "shot-settings-browser.png"
    dlg.grab().save(str(out1))
    print("saved", out1, dlg.width(), "x", dlg.height())
    dlg.close()

    from ui.views.browser import open_browser
    win = open_browser(None)
    win.show()
    page = win._page
    app.processEvents()
    if live:
        page.addr.setText("https://example.com")
        try:
            from core import browser_client
            r = browser_client.CLIENT.call("goto", url="https://example.com", timeout=60)
            print("goto:", r.get("title"), r.get("url"))
            page.addr.setText(r.get("url") or "")
            page._shot_now()
        except Exception as e:                  # noqa: BLE001
            print("live 打开失败：", e)
    app.processEvents()
    out2 = SHOTS / "shot-browse-page.png"
    win.grab().save(str(out2))
    print("saved", out2, win.width(), "x", win.height())
    try:
        from core import browser_client
        browser_client.CLIENT.call("quit", timeout=10)
    except Exception:                           # noqa: BLE001
        browser_client.CLIENT.stop()
    return 0


if __name__ == "__main__":
    # **硬退**：这脚本收尾时（Qt 关窗 + 浏览器子进程 + QWebEngine 的 GPU/网络进程
    # 一起拆）有概率 fastfail（0xC0000409），截图明明都存好了却报个崩溃退出码，
    # 看起来像脚本坏了。图已落盘，直接走。
    _rc = main()
    sys.stdout.flush()
    os._exit(_rc)
