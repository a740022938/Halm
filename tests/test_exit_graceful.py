"""退出优雅性（S8-1 待修 #8）：页开着关主窗，不许把它手里的线程带走。

S8-1 性能复查量到的原样：引擎中心开着、直接关主窗，`w.close()` 只用 345 ms
就退，进程以 `0xC0000409` 收场（`QThread: Destroyed while thread is still
running`）。真机看不到这个退出码——`app.py` 末尾有 `os._exit` 兜着——但代价是
装引擎/下载/扫盘那些线程被砍在半截。这四组断言守的就是「先让子窗自己收工」：

    1. 挑拣规矩：带 `shutdown()` 的叫一次、没有的跳过、一个炸了不许挡住后面的、
       主窗自己不算子窗；
    2. 找得到「parent 是面板」的框（`topLevelWidgets` 看不到它，得走 `findChildren`）；
    3. 还在跑的 QThread 会被 interruption + wait 收住；
    4. 真子进程：页开着关主窗，退出码必须是 0（这条原来就是红的）。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_exit_graceful.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QThread                              # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget             # noqa: E402

from core import tools                                          # noqa: E402
from core.infra import config                                   # noqa: E402

CFG = config.load()
tools.configure(CFG)
tools.load_all()

app = QApplication([])

from ui.shell.main_window import MainWindow                     # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str, detail=None) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}" + (f" — {detail}" if detail is not None else ""))


print("— 1. 挑拣规矩：谁能被叫、谁不能被叫 —")
calls: list = []


class _HasStop(QWidget):
    def shutdown(self) -> None:
        calls.append("has")


class _Boom(QWidget):
    def shutdown(self) -> None:
        calls.append("boom")
        raise RuntimeError("故意炸的")


class _After(QWidget):
    def shutdown(self) -> None:
        calls.append("after")


w = MainWindow()
a, b, c = _HasStop(), _Boom(), _After()
w.observe_win = a
w.browse_win = b
w.gen_win = c
w._close_children()

ok(calls.count("has") == 1, "带 shutdown 的被叫了一次", calls)
ok("boom" in calls, "抛异常的那个也叫到了", calls)
ok("after" in calls, "前面一个炸了，后面照样叫", calls)
ok(not hasattr(w, "shutdown"), "主窗自己没有 shutdown（不许自己叫自己）")

print("— 2. parent 是面板的框也得找得到 —")


class _Panel(QWidget):
    pass


class _ChildWin(QWidget):
    """像一个以面板为 parent 的对话框：不是顶层窗，`topLevelWidgets` 看不到。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hit = 0

    def shutdown(self) -> None:
        self.hit += 1


panel = _Panel(w)
child = _ChildWin(panel)
w._close_children()
ok(child.hit == 1, "挂在面板下的子窗被叫到（走 findChildren 那一路）", child.hit)

print("— 3. 还在跑的线程会被收住 —")


class _Spin(QThread):
    def run(self) -> None:
        while not self.isInterruptionRequested():
            time.sleep(0.01)


t = _Spin(w)
t.start()
time.sleep(0.1)
ok(t.isRunning(), "线程先跑起来了")
w._close_children()
ok(not t.isRunning(), "被 interruption + wait 收住")

print("— 4. 真子进程：页开着关主窗，退出码 0 —")
CHILD = '''
import os, sys
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, r"{root}")
from core.infra import config
from core import tools
cfg = config.load(); tools.configure(cfg); tools.load_all()
from PySide6.QtWidgets import QApplication
app = QApplication([])
import ui.shell.main_window as MW
from ui.dialogs.engine_center import EngineCenter
w = MW.MainWindow()
d = EngineCenter(cfg, w)          # parent 是主窗（真机里是面板，走 findChildren 一样）
w._quitting = True
w.close()
print("child closed")
sys.exit(0)
'''.format(root=str(ROOT))

with tempfile.TemporaryDirectory() as td:
    p = Path(td) / "exit_child.py"
    p.write_text(CHILD, encoding="utf-8")
    t0 = time.perf_counter()
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", str(p)],
                           capture_output=True, text=True, timeout=180)
        code, out = r.returncode, (r.stdout or "")
    except subprocess.TimeoutExpired:
        code, out = -999, "超时"
    spent = (time.perf_counter() - t0) * 1000

ok(code == 0, "子进程退出码 0（原来是 0xC0000409）", f"code={code} / {out.strip()[-120:]}")
ok("child closed" in out, "子进程真跑完了关窗那一句", out.strip()[-120:])
ok(spent < 20000, "关窗没被卡死（< 20 s）", f"{spent:.0f} ms")

w._quitting = True
w.close()

print()
if FAIL:
    print(f"有失败（{FAIL} 个）")
    raise SystemExit(1)
print(f"全绿：{PASS} 项")
