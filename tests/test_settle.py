"""#49 弹窗「瞬闪小窗」：显示前先把布局量完，超时/尺寸不许比 minim 还小。

用户的现场描述：「点击这些文字后会，弹窗前，会有瞬闪小窗口」「关闭程序，也会有」。
根因不在某个窗写错了，而在于**所有** QDialog 都直接 exec()：Qt 在显示那一刻才补布局，
于是先摆一个创建时 sizeHint 那么大的空壳，再跳到最终尺寸——那一两帧就是「瞬闪小窗」。

这组测试钉四件事：

1. `kit.settle()` 是离屏测量：进的时候挂 `WA_DontShowOnScreen`，出来后**恢复原值**，
   别把属性留在窗上（留下的窗以后永远不显示）。
2. 给了 `size` 就按 `size`；没给就至少不小于 minimSize（内容多、写着 minim 的窗不能算出窄条）。
3. `kit.exec_modal()` 的行为与裸 exec 一致（返回值就是 exec 的返回值），只是多走一步 settle。
4. **护栏**：全仓的 `.exec()` 只许剩 `app.exec()`（QApplication 的主循环）与
   `kit.exec_modal` 内部的 `dlg.exec()`。新写的窗再裸 exec 就红。
"""
import os
import re
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer                                    # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QVBoxLayout  # noqa: E402

from ui.widgets import kit                                               # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
n = 0


def ok(cond, what):
    global n
    assert cond, what
    n += 1


def near(a, b, tol, what):
    assert abs(a - b) <= tol, f"{what}：{a} 与 {b} 差得太多"


def make_dialog(text="", min_w=0, min_h=0):
    d = QDialog()
    lay = QVBoxLayout(d)
    lab = QLabel(text or "短")
    lab.setWordWrap(True)
    lay.addWidget(lab)
    if min_w or min_h:
        d.setMinimumSize(min_w, min_h)
    return d


def case_settle_restores_attribute():
    d = make_dialog("一段话")
    d.setAttribute(Qt.WA_DontShowOnScreen, False)
    out = kit.settle(d)
    ok(out is d, "settle 要返回同一个对象，别 dot-chain 出个副本")
    ok(not d.testAttribute(Qt.WA_DontShowOnScreen), "settle 出来必须把离屏属性清掉")


def case_settle_keeps_original_true():
    """本来就是离屏的窗（测试里造的那种）别被改成可见。"""
    d = make_dialog()
    d.setAttribute(Qt.WA_DontShowOnScreen, True)
    kit.settle(d)
    ok(d.testAttribute(Qt.WA_DontShowOnScreen), "原本 True 的得还原成 True")


def case_settle_with_size():
    d = make_dialog("一小段")
    kit.settle(d, size=(900, 700))
    ok(d.width() == 900 and d.height() == 700, "给了 size 就按 size 摆")


def case_settle_respects_minimum():
    d = make_dialog("短", min_w=820, min_h=620)
    kit.settle(d)
    ok(d.width() >= 820, f"宽度不能小于最小宽，现在是 {d.width()}")
    ok(d.height() >= 620, f"高度不能小于最小高，现在是 {d.height()}")


def case_settle_wraps_long_text():
    """长文本 + 自动换行：量出来的应该是个高一点的窗，而不是一条横线。"""
    long_text = "很长的一句话。" * 60
    d = make_dialog(long_text, min_w=420)
    kit.settle(d)
    ok(d.width() >= 420, "长文本窗也得守住最小宽")
    ok(d.height() > 60, f"长文本折行后高度该涨，现在只有 {d.height()}")


def case_settle_none():
    ok(kit.settle(None) is None, "None 进来原样出去，别抛")


def case_exec_modal_returns_value():
    d = make_dialog("点确定")
    QTimer.singleShot(0, d.accept)
    r = kit.exec_modal(d)
    ok(r == QDialog.Accepted, "exec_modal 的返回值就是 exec 的返回值")

    d2 = make_dialog("点取消")
    QTimer.singleShot(0, d2.reject)
    r2 = kit.exec_modal(d2)
    ok(r2 == QDialog.Rejected, "取消要回 Rejected")


def case_exec_modal_with_size():
    d = make_dialog("带尺寸")
    QTimer.singleShot(0, lambda: (ok(d.width() == 640 and d.height() == 480,
                                      "exec_modal 也要吃 size"), d.accept()))
    kit.exec_modal(d, size=(640, 480))


# app.exec() 是 QApplication 主循环；loop.exec() 是 QEventLoop 的局部循环（等浏览器出帧），
# 两个都不是弹窗，不归 #49 管
BARE = re.compile(r"(?<![\w.])(?!app)(?!loop)(?!dlg)\w+\.exec\(\)")


def case_guard_no_bare_exec():
    """护栏：除了 app.exec() 和 kit 内部那一处，不许再有裸 exec。"""
    bad = []
    for base in ("ui", "core"):
        for dirpath, _dirs, files in os.walk(os.path.join(ROOT, base)):
            for fn in files:
                if not fn.endswith(".py"):
                    continue
                p = os.path.join(dirpath, fn)
                txt = open(p, encoding="utf-8").read()
                for m in BARE.finditer(txt):
                    rel = os.path.relpath(p, ROOT).replace("\\", "/")
                    if rel == "ui/widgets/kit.py":
                        continue        # exec_modal 里面那一处是正统
                    line = txt[:m.start()].count("\n") + 1
                    bad.append(f"{rel}:{line}: {m.group(0)}")
    ok(not bad, "还有裸 exec，会闪小窗：\n" + "\n".join(bad))


def case_kit_has_helpers():
    ok(callable(getattr(kit, "settle", None)), "kit.settle 得在")
    ok(callable(getattr(kit, "exec_modal", None)), "kit.exec_modal 得在")


CASES = [
    ("settle 清掉离屏属性", case_settle_restores_attribute),
    ("settle 尊重原本的离屏态", case_settle_keeps_original_true),
    ("settle 吃 size", case_settle_with_size),
    ("settle 不小于最小尺寸", case_settle_respects_minimum),
    ("settle 长文本会变高", case_settle_wraps_long_text),
    ("settle(None)", case_settle_none),
    ("exec_modal 返回值", case_exec_modal_returns_value),
    ("exec_modal 吃 size", case_exec_modal_with_size),
    ("护栏：全仓无裸 exec", case_guard_no_bare_exec),
    ("kit 两个入口都在", case_kit_has_helpers),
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
