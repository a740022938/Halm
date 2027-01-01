"""#39 长任务的「活着」证明：走动秒表。

用户原话：「只要能感知它在活着就行，假的也无所谓」。所以这里刻意不做字节百分比，
只做**时间**——时间在走就是真话，不依赖服务器给 Content-Length，也不会卡住不动。

两处落点（本轮接的）：
- `ui/dialogs/env_install.py`：ComfyUI 那 4 条 pip，阶段文字能几分钟不变；
- `ui/dialogs/settings.py` 的「一键接管」：连着探窗口、实测工具调用，中间几十秒没字。

这组测试钉 `kit.Clock` 的行为，再钉「这两处确实接上了」——免得以后被谁改回去
（症状很隐性：功能全好，只是又变成面对一个不动的字）。
"""
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication   # noqa: E402

from ui.widgets import kit                   # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
n = 0


def ok(cond, what):
    global n
    assert cond, what
    n += 1


def src(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def case_initial():
    c = kit.Clock()
    ok(c.text() == "已用时 00:00", f"初值该是 00:00，实际 {c.text()}")
    ok(not c.running(), "刚造出来不该自己走")


def case_start_stop():
    c = kit.Clock()
    c.start()
    ok(c.running(), "start 之后该在走")
    c.stop()
    ok(not c.running(), "stop 之后得停")


def case_stamp_format():
    c = kit.Clock()
    c._paint(0)
    ok(c.stamp() == "00:00", "0 秒")
    c._paint(9)
    ok(c.stamp() == "00:09", "个位数补零，别长成 0:9")
    c._paint(90)
    ok(c.stamp() == "01:30", "一分半")
    c._paint(3599)
    ok(c.stamp() == "59:59", "差一秒一小时")
    c._paint(3600)
    ok(c.stamp() == "1:00:00", "过一小时换 h:mm:ss，别让分钟数一直涨")


def case_text_follows():
    c = kit.Clock(prefix="装环境 ")
    c._paint(65)
    ok(c.text() == "装环境 01:05", f"前缀要跟着走，实际 {c.text()}")


def case_stop_keeps_value():
    """停住后最后那格得留住——收尾那句「用时 02:31」要靠它。"""
    c = kit.Clock()
    c.start()
    c._paint(151)
    c.stop()
    ok(c.elapsed() == 151, "elapsed 要留住最后的秒数")
    ok(c.stamp() == "02:31", "停住后 stamp 不变")


def case_tick_uses_wall_clock():
    """走的时候按真实时钟算，不是每次 +1（拖慢/挂起后不会少算）。"""
    c = kit.Clock()
    c.start()
    c._t0 -= 5.5          # 假装已经过了 5.5 秒
    c._tick()
    ok(c.elapsed() == 5, f"该按墙钟算出 5 秒，实际 {c.elapsed()}")


def case_wired_env_install():
    t = src("ui/dialogs/env_install.py")
    ok("kit.Clock(" in t, "EnvInstallDialog 得挂一格走动秒表")
    ok("self.clock.start()" in t, "开跑就得开始数")
    ok("self.clock.stop()" in t, "装完/关窗都得停")
    ok("用时 {self.clock.stamp()}" in t, "收尾那句话要带用时，不然人只知道「装好了」不知道花了多久")


def case_wired_takeover():
    t = src("ui/dialogs/settings.py")
    ok("已用 {tick['n']}s" in t, "一键接管的进度框要一直带着已用秒数")
    ok("walker.stop()" in t, "接管结束得把走动计时停掉（不然窗关了计时器还在跳）")


CASES = [
    ("初值 00:00 且不自己走", case_initial),
    ("start / stop", case_start_stop),
    ("mm:ss 与 h:mm:ss", case_stamp_format),
    ("前缀跟着走", case_text_follows),
    ("停住留住最后一格", case_stop_keeps_value),
    ("按墙钟算，不是自增", case_tick_uses_wall_clock),
    ("接线：环境安装窗", case_wired_env_install),
    ("接线：一键接管", case_wired_takeover),
]


def main():
    global n
    failed = 0
    for name, fn in CASES:
        try:
            before = n
            fn()
            print(f"  ok  {name} ({n - before})")
        except AssertionError as e:
            failed += 1
            print(f"  FAIL {name}: {e}")
        except Exception:
            failed += 1
            print(f"  ERR  {name}")
            traceback.print_exc()
    print(f"{n}/{n + failed} 项通过")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
