"""思考框流式节流：不能一片一次整段重排，超长的要掐头留尾。

真机踩过的案子：模型在思考里吐了几万字，`append` 每片都
`setPlainText(全文) + 量高度`，O(n²) 把 UI 线程顶到 100%，
观察窗三分钟「未响应」。这组断言钉的就是那个修复。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QEventLoop, QTimer                     # noqa: E402
from PySide6.QtWidgets import QApplication                        # noqa: E402

from ui.widgets.chat_view import ReasoningBox                      # noqa: E402

PASS = FAIL = 0


def ok(cond, what):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    _ = app

    # 1. 片流不即时重排：append 后浏览器里还是空的（等合并点）
    b = ReasoningBox()
    b.show()
    for i in range(200):
        b.append(f"第{i}段 ")
    ok(b.body.toPlainText() == "", "append 后不马上整段重排（攒着等合并点）")
    ok(len(b._text) > 800, "文本照收不误（攒在 _text 里）")
    wait(150)
    ok(b.body.toPlainText() == b._text, "合并点到了，全量落进浏览器")
    ok(b.body.verticalScrollBar().value()
       == b.body.verticalScrollBar().maximum(), "合并后仍跟到底部")

    # 2. 超长掐头留尾：_text 有上限，_total 记真实字数
    b2 = ReasoningBox()
    b2.show()
    for i in range(2000):
        b2.append("x" * 20)          # 40000 字
    ok(len(b2._text) <= ReasoningBox._MAX_CHARS + 40,
       f"超长思考有上限（{len(b2._text)} ≤ {ReasoningBox._MAX_CHARS}+40）")
    ok(b2._text.endswith("xxxx"), "截断留的是尾部（最新内容不丢）")
    ok(b2._total == 40000, f"标题字数按真实字数记（{b2._total}）")
    b2.finish()
    ok(f"{b2._total} 字" in b2.head.text(), "标题写的是真实字数，不是截断后的")

    # 3. 收笔立即落地：不靠事件循环，finish 后尾巴不能丢
    b3 = ReasoningBox()
    b3.show()
    b3.append("尾巴")
    ok(b3._dirty, "还没到合并点（脏标记在）")
    b3.finish()
    ok(not b3._dirty and b3.body.toPlainText() == "尾巴", "finish 立刻把最后一批落下去")

    # 4. 短思考留开着，长的收起来（原来的体验不能坏）
    b4 = ReasoningBox()
    b4.append("短")
    b4.finish()
    ok(b4._open, "短思考写完后仍摊开")
    b5 = ReasoningBox()
    b5.append("长" * 300)
    b5.finish()
    ok(not b5._open, "长思考写完后自动收起")

    # 5. 展开/收起不丢字：set_open 会先补一次同步
    b6 = ReasoningBox()
    b6.append("a" * 500)
    b6.set_open(False)
    ok(b6.body.toPlainText() == "a" * 500, "收起前先把字补齐（展开时不空白）")
    b6.set_open(True)
    ok(b6.body.isVisible(), "再展开可见")

    print(f"\n思考框节流测试 {PASS + FAIL}/{PASS + FAIL}，"
          f"通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
