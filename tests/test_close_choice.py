"""点 X 关闭的三选确认：退出程序 / 系统托盘 / 取消。

只考能断言的分支：
1. 窗口没对用户可见（回归测试构造后不 show）不弹确认，直接走收口；
2. 可见且有托盘时，按桩掉的选择分流：取消 → 忽略事件、不退出；
   托盘 → 藏窗口；退出 → 置 _quitting 走收口。
模态框本身不在这里真弹（offscreen + 桩掉 _ask_close_choice）。
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# 这一支测的就是「真人点 X 会弹框」，所以把回归脚本设的那道闸摘掉——
# 否则 `_close_confirmable()` 恒 False，前几条断言必红（那是在测开关，不是测行为）。
os.environ.pop("HALM_NO_CLOSE_ASK", None)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QCloseEvent                      # noqa: E402
from PySide6.QtWidgets import QApplication                 # noqa: E402

from core import searxng
from core.infra import config
searxng.stop = lambda cfg=None: None                          # 桩掉，收口别真扫进程杀 searxng

_tmp = Path(tempfile.mkdtemp(prefix="agent-close-"))
config.CONFIG_FILE = _tmp / "config.json"
config.DATA_DIR = _tmp / "data"

from ui.shell.main_window import MainWindow                       # noqa: E402

PASS = FAIL = 0


class _FakeTray:
    def __init__(self):
        self.hidden = False
        self.msgs = []

    def hide(self):
        self.hidden = True

    def showMessage(self, title, body, icon=None, msec=0):
        self.msgs.append((title, body))


def ok(cond, what):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def _bare_window():
    """建窗并把收口依赖桩空，避免真停线程 / 存盘。"""
    w = MainWindow()
    w.scheduler = None
    w.mcp = None
    w.phone_server = None
    w.worker = None
    w.auto_worker = None
    w._width_timer = None
    w._remember_width = lambda: None
    w._save_session = lambda: None
    return w


def main() -> int:
    app = QApplication.instance() or QApplication([])          # noqa: F841

    print("— 未可见：不弹确认 —")
    w = _bare_window()
    ok(w._close_confirmable() is False, "没 show 且无托盘，不弹三选")
    w.tray = _FakeTray()
    ok(w._close_confirmable() is False, "有托盘但窗口不可见，仍不弹")

    print("— 可见但无托盘：也得弹确认（1.1.4 现场） —")
    w.tray = None
    w.show()
    ok(w._close_confirmable() is True, "可见 + 无托盘，也得弹确认")
    w.hide()
    w.tray = _FakeTray()

    print("— 取消：忽略事件、不退出 —")
    w.show()
    ok(w._close_confirmable() is True, "可见 + 有托盘，弹三选")
    w._ask_close_choice = lambda: "cancel"
    ev = QCloseEvent()
    w.closeEvent(ev)
    ok(not ev.isAccepted(), "取消 → 事件被忽略")
    ok(not getattr(w, "_quitting", False), "取消 → 不置退出标记")
    ok(not w.isHidden(), "取消 → 窗口还在")

    print("— 系统托盘：藏窗口、不退出 —")
    w._ask_close_choice = lambda: "tray"
    ev = QCloseEvent()
    w.closeEvent(ev)
    ok(not ev.isAccepted(), "托盘 → 事件被忽略")
    ok(not getattr(w, "_quitting", False), "托盘 → 不置退出标记")
    ok(w.isHidden(), "托盘 → 窗口藏起来")
    # S10-11：「Halm 关了、下载器还在跑」十有八九就是走了这一格——得有一条话说清
    ok(bool(w.tray.msgs), "托起时给一条气泡说明（（不然用户以为关了）")
    _body = w.tray.msgs[-1][1] if w.tray.msgs else ""
    ok("下载器" in _body and "退出" in _body, f"气泡说清「下载器还在、要全关去托盘退出」（{_body}）")

    print("— 退出程序：置 _quitting 走收口 —")
    w.show()                                       # 上一分支藏了窗，恢复可见
    w._ask_close_choice = lambda: "quit"
    ev = QCloseEvent()
    w.closeEvent(ev)
    ok(getattr(w, "_quitting", False) is True, "退出 → 置退出标记")
    ok(ev.isAccepted(), "退出 → 事件被接受（窗口真正关）")

    print("— 真的走到弹框那一步：模块里得真有 kit（5e1e3cf 漏了这条路） —")
    # 1.1.5 这一刀自己就埋了个 NameError：`_ask_close_choice` 里调 `kit.exec_modal`，
    # 可 main_window.py 从头到尾没 import 过 kit。上面三个分支都把这个方法桩掉了，
    # 于是「桩掉的那一半」一直是绿的，真机上点 X 才会炸——全量里的 test_abilitybar
    # 因为 show 过窗、真走 closeEvent 才把它照出来。这里补一条最小的现场。
    from ui.shell import main_window as _mw
    ok(hasattr(_mw, "kit") and hasattr(_mw.kit, "exec_modal"),
       "main_window 里 kit 是能用的（不是只在别处 import 过）")

    w2 = _bare_window()
    w2.tray = None
    boxed = []
    _orig = _mw.kit.exec_modal

    def _fake_modal(dlg, size=None):
        boxed.append(type(dlg).__name__)
        return 0                                   # 不点任何按钮 = 取消

    _mw.kit.exec_modal = _fake_modal
    try:
        got = ""
        try:
            got = w2._ask_close_choice()
            ok(True, "`_ask_close_choice` 不抛（此前这里 NameError）")
        except Exception as e:                     # noqa: BLE001
            ok(False, "`_ask_close_choice` 不抛（此前这里 NameError）", repr(e))
        ok(boxed == ["QMessageBox"], f"真弹了一次确认框（{boxed}）")
        ok(got == "cancel", f"没点按钮 → 当取消，不退出（{got}）")
    finally:
        _mw.kit.exec_modal = _orig

    print(f"\n关闭三选测试 {PASS}/{PASS + FAIL}" + ("" if not FAIL else f"，失败 {FAIL}"))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
