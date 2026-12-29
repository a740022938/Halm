"""拼装件（ui/widgets/kit.py）的形状与脾气。

用户那张页面点评说「外壳像 QLineEdit 拖出来的表单」。这一套件是把表单这件事
先做对：卡片内距、标签定宽、开关会滑、数字框有自己的步进键、按钮四种语义。
所以测的不是「能不能 new 出来」，而是这些定死的口径没人偷偷改：

1. 尺寸来自 token（卡片内距 16、标签宽 132、行高 32），不是随手写的数；
2. 开关**程序设值不播动画、用户拨动才播**，且 `MOTION.off()` 时直接到终态；
3. 数字框的步进键真的改值、真的夹在范围里、真的发信号；
4. 胶囊只认四个风险色，写错话自动退回灰（不许出现「第五种语义」）；
5. 每个控件在 QSS 里都有对应规则——建了控件却没样式，等于它还是原生长相；
6. `kit.py` 里不许对单个控件 `setStyleSheet`（那会把它切出全局样式体系）。

跑法：venv\\Scripts\\python.exe tests\\test_kit.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt                                    # noqa: E402
from PySide6.QtTest import QTest                                 # noqa: E402
from PySide6.QtWidgets import (QApplication, QFrame, QLabel,      # noqa: E402
                               QPushButton, QVBoxLayout, QWidget)

from core import tokens                                          # noqa: E402
from ui.theme import motion, theme                               # noqa: E402
from ui.widgets import kit                                       # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def main() -> int:
    app = QApplication.instance() or QApplication([])
    theme.force("dark")
    theme.apply(app)
    c = theme.colors()

    print("卡片：内距与三段式")
    card = kit.Card("模型服务", note="这一页只改这一件事")
    ok(card.objectName() == "kitCard", "卡片 objectName 是 kitCard")
    m = card.layout().contentsMargins()
    ok((m.left(), m.top(), m.right(), m.bottom())
       == (tokens.SPACE["lg"], tokens.SPACE["md"], tokens.SPACE["lg"], tokens.SPACE["md"]),
       f"卡片内距 = 16/12（实际 {m.left()}/{m.top()}）")
    ok(card.layout().spacing() == tokens.SPACE["md"], "卡片行距 = 12")
    ok(card.title.text() == "模型服务" and card.title.isVisibleTo(card), "标题在位")
    ok(card.note.text() == "这一页只改这一件事", "说明语句在位")
    empty = kit.Card()
    ok(not empty.title.isVisibleTo(empty), "没给标题时标题不占位")
    ok(not empty.note.isVisibleTo(empty), "没给说明时说明不占位")

    print("表单行：标签定宽 132")
    row = card.add_row("上下文长度", kit.NumberField(32768, 1024, 262144, 1024))
    ok(isinstance(row, kit.FormRow), "add_row 返回 FormRow")
    ok(row.label.width() == 132 == kit.LABEL_W, f"标签定宽 132（实际 {row.label.width()}）")
    ok(row.label.objectName() == "kitRowLabel", "标签 objectName 是 kitRowLabel")
    row.set_hint("超过窗口时会被截断")
    ok(row.hint.isVisibleTo(row) and "截断" in row.hint.text(), "说明行能就地补上")
    row.set_hint("")
    ok(not row.hint.isVisibleTo(row), "清空说明后不占位")

    print("分隔线")
    div = card.add_divider()
    ok(div.height() == 1 and div.objectName() == "kitDivider", "1px 分隔线")

    print("开关：设值不播、拨动才播、关掉动画直接到终态")
    sw = kit.Switch()
    ok(sw.size().width() == 36 and sw.size().height() == 20, "36×20")
    ok(sw.pace() == 0.0, "默认停在关的位置")
    sw.setChecked(True)
    ok(sw.pace() == 1.0, "程序设值直接到终态（不播动画）")

    motion.MOTION.off()
    sw2 = kit.Switch()
    sw2.click()
    ok(sw2.isChecked() and sw2.pace() == 1.0, "MOTION.off() 时点击直接到终态")
    ok(motion.MOTION.ms("switch") == 0, "关掉后 ms() 返 0")

    motion.MOTION.on()
    sw3 = kit.Switch()
    sw3.click()
    QTest.qWait(60)                      # 动画的首帧要等事件循环转一下才落地
    mid = sw3.pace()
    ok(0.0 < mid < 1.0, f"开着动画时点击先落在中间（实际 {mid:.2f}）")
    QTest.qWait(motion.MOTION.ms("switch") + 80)
    ok(sw3.pace() == 1.0, "动画到点停在开")
    sw3.click()
    QTest.qWait(motion.MOTION.ms("switch") + 80)
    ok(sw3.pace() == 0.0, "再点一次滑回关")

    print("数字框：步进键真的改值、真的夹范围")
    got = []
    nf = kit.NumberField(16, 4, 64, 4, suffix="K")
    nf.valueChanged.connect(got.append)
    ok(nf.height() == kit.ROW_H, f"行高 {kit.ROW_H}")
    ok(nf.value() == 16, "初值 16")
    nf.plus.click()
    ok(nf.value() == 20, f"＋ 一步 4（实际 {nf.value()}）")
    nf.minus.click()
    nf.minus.click()
    ok(nf.value() == 12, f"－ 两步回到 12（实际 {nf.value()}）")
    nf.setValue(999)
    ok(nf.value() == 64, "上限夹住")
    nf.setValue(-5)
    ok(nf.value() == 4, "下限夹住")
    ok(got and got[-1] == 4, "valueChanged 真的发出来")
    ok(nf.spin.buttonSymbols() == nf.spin.ButtonSymbols.NoButtons,
       "原生上下箭头关掉了（QSS 那两个方块看不见）")
    ok(nf.spin.text().endswith("K"), "单位附在数字后面")

    print("空态")
    es = kit.EmptyState("还没有引擎", "装一台后这里会列出它的健康与端口", glyph="＋")
    ok(es.objectName() == "kitEmpty" and "引擎" in es.title.text(), "标题在位")
    ok(es.note.isVisibleTo(es), "说明在位")
    ok(es.glyph.text() == "＋", "默认符号是加号")

    print("胶囊：只认四个风险色")
    chip = kit.Chip("执行", "exec")
    ok(chip.property("tone") == "exec", "tone 属性落地")
    chip.set_tone("write")
    ok(chip.property("tone") == "write", "改色走 set_tone")
    chip.set_tone("rainbow")
    ok(chip.property("tone") == "muted", "写错话退回灰，不长出第五种语义")

    print("统计卡")
    st = kit.StatCard("1,009", "今日调用总量")
    ok(st.num.text() == "1,009" and st.cap.text() == "今日调用总量", "数字与说明在位")
    st.set_value("0.31s")
    ok(st.num.text() == "0.31s", "数字能改")
    st.set_spark([0.1, 0.4, 0.3, 0.8, 0.6])
    ok(len(st._spark) == 5, "折线数据落地")
    st.resize(220, 110)
    pm = st.grab()                       # 真画一遍，走 paintEvent
    ok(not pm.isNull() and pm.width() > 0, "统计卡能画出来（paintEvent 不炸）")

    print("按钮四种语义")
    for v in ("primary", "ghost", "quiet", "danger"):
        b = kit.button("保存", v)
        ok(isinstance(b, QPushButton) and b.property("kitVariant") == v,
           f"variant={v}")
    bad = kit.button("什么", "rainbow")
    ok(bad.property("kitVariant") == "ghost", "写错的 variant 退回 ghost")
    ok(kit.button("保存").minimumHeight() == kit.ROW_H, "按钮最小高 = 32")

    print("横排容器：卡片里不许刷出页面底色")
    band = kit.Band()
    ok(band.objectName() == "kitBand", "容器 objectName 是 kitBand")
    ok(band.row.contentsMargins().left() == 0 and band.row.spacing() == tokens.SPACE["sm"],
       "容器自己不带边距、间距 8")
    band.add(kit.Chip("读", "read"))
    band.stretch()
    ok(band.row.count() == 2, "add + stretch 各自占一项")
    q = theme.qss()
    seg = q.split("QWidget#kitBand", 1)[-1][:80] if "QWidget#kitBand" in q else ""
    ok("transparent" in seg, "QSS 声明了 kitBand 透明（否则裸 QWidget 会在卡片中间刷出一条页面底色）")

    print("QSS：每个件都有规则（建了没样式等于还是原生长相）")
    qss = theme.qss()
    for sel in ("QFrame#kitCard", "QLabel#kitCardTitle", "QLabel#kitRowLabel",
                "QLabel#kitRowHint", "QFrame#kitDivider", "QFrame#kitEmpty",
                "QLabel#kitEmptyTitle", "QLabel#kitChip", "QFrame#kitStat",
                "QLabel#kitStatNum", "QFrame#kitNum", "QSpinBox#kitSpin",
                "QToolButton#kitStep", "QToolButton#kitIconBtn",
                'QPushButton[kitVariant="primary"]', 'QPushButton[kitVariant="ghost"]',
                'QPushButton[kitVariant="quiet"]', 'QPushButton[kitVariant="danger"]'):
        ok(sel in qss, f"QSS 有 {sel}")
    ok('QPushButton[kitVariant="primary"]:hover' in qss
       and 'QPushButton[kitVariant="primary"]:disabled' in qss, "主按钮有 hover 与 disabled")
    ok("accent_disabled" not in qss, "没有把键名当值写进 QSS（都走 token）")

    print("颜色与样式纪律")
    src = (ROOT / "ui" / "widgets" / "kit.py").read_text(encoding="utf-8")
    import ast
    tree = ast.parse(src)
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute) and n.func.attr == "setStyleSheet"]
    ok(not calls, "kit.py 里没有一处真的调 setStyleSheet（文档里提到不算）")
    ok("setStyleSheet" in src, "文档写明了这条规矩（注释里那句）")
    import re
    ok(not re.search(r"#[0-9a-fA-F]{3,8}\b", src), "kit.py 里没有十六进制颜色（全走 token）")
    ok("rgba(" not in src, "没有 rgba()（QColor 不认 CSS 的那套）")
    ok(all(v in c for v in ("on_accent", "accent_disabled", "ghost_hover", "dot_idle")),
       "用到的色键都在 token 里")

    print("拼起来不炸（真摆一页再画一遍）")
    host = QWidget()
    v = QVBoxLayout(host)
    v.setContentsMargins(16, 16, 16, 16)
    v.setSpacing(12)
    v.addWidget(card)
    hrow = QWidget()
    from PySide6.QtWidgets import QHBoxLayout
    hh = QHBoxLayout(hrow)
    hh.setContentsMargins(0, 0, 0, 0)
    hh.addWidget(kit.button("保存", "primary"))
    hh.addWidget(kit.button("取消"))
    hh.addWidget(kit.Switch(True))
    hh.addStretch(1)
    v.addWidget(hrow)
    v.addWidget(es)
    host.resize(560, 420)
    host.show()
    app.processEvents()
    pm = host.grab()
    ok(not pm.isNull() and pm.width() == 560, "整页摆出来能画（560 宽）")

    print()
    if FAIL:
        print(f"拼装件测试 {PASS}/{PASS + FAIL}，失败 {FAIL}")
        return 1
    print(f"拼装件测试 {PASS}/{PASS}，通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
