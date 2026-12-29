"""左栏导航（S7o-7）：两行条目、点选穿透、空态、条数徽标。

**为什么要单独一个文件。** 会话条目的第二行是「item widget」画上去的，
它天然会挡住列表的鼠标事件——这类东西不点一下是测不出来的，
而 test_sessions_ui 那个脚本连窗口都不 show，点不着。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt                          # noqa: E402
from PySide6.QtTest import QTest                       # noqa: E402
from PySide6.QtWidgets import QApplication             # noqa: E402

from ui.shell.sidebar import Sidebar                   # noqa: E402
from ui.theme import theme                             # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


METAS = [
    {"id": "a", "title": "总结落地完毕", "updated": 1767000000, "count": 12},
    {"id": "b", "title": "你会干什么？？", "updated": 1766996400, "count": 4},
    {"id": "c", "title": "复制文字高亮那一刀，顺手把整条复制也接上闪一下", "updated": 1766800000,
     "count": 21},
]


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    theme.apply(app, "dark")

    sb = Sidebar()
    sb.setAttribute(Qt.WA_DontShowOnScreen, True)
    sb.show()
    sb.resize(240, 640)
    sb.set_sessions(METAS, current_id="b")
    app.processEvents()

    print("\n[条目] 两行 + 省略 + 选中")
    rows = [sb.list.itemWidget(sb.list.item(i)) for i in range(sb.list.count())]
    check("每一条都挂了两行的行部件", all(r is not None for r in rows), rows)
    check("第二行是时间 · 条数", "条" in rows[0].sub.text(), rows[0].sub.text())
    check("超长标题截成省略号", rows[2].title.text().endswith("…"), rows[2].title.text())
    check("点得着的标题只有一行字", "\n" not in rows[2].title.text())
    on = [r for r in rows if r.title.property("sel") == "on"]
    check("恰好一场是选中态", len(on) == 1 and on[0] is rows[1],
          [r.title.property("sel") for r in rows])

    print("\n[点选] 行部件不挡鼠标")
    got = []
    sb.session_selected.connect(got.append)
    rect = sb.list.visualItemRect(sb.list.item(0))
    QTest.mouseClick(sb.list.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
    app.processEvents()
    check("点条目中间就能切过去", got == ["a"], got)
    check("选中态跟着搬过去", sb.list.itemWidget(sb.list.item(0)).title.property("sel") == "on"
          and sb.list.itemWidget(sb.list.item(1)).title.property("sel") == "off",
          [sb.list.itemWidget(sb.list.item(i)).title.property("sel")
           for i in range(sb.list.count())])

    print("\n[空态] 列表收起来，换一句说明")
    check("条数徽标写着 3", sb.count.text() == "3", sb.count.text())
    sb.set_sessions([], current_id="")
    app.processEvents()
    check("没会话时列表收起、空态露出来",
          sb.list.isHidden() and not sb.empty.isHidden(),
          f"list={sb.list.isHidden()} empty={sb.empty.isHidden()}")
    check("空态文案是「还没有历史会话」", sb.hint.text() == "还没有历史会话", sb.hint.text())
    check("条数没了就不写 0", sb.count.text() == "", sb.count.text())

    sb.set_sessions(METAS, current_id="a")
    app.processEvents()
    check("回填后列表重新出现", not sb.list.isHidden() and sb.empty.isHidden(),
          f"list={sb.list.isHidden()} empty={sb.empty.isHidden()}")

    sb.set_search_results([], query="海底捞")
    app.processEvents()
    check("搜空说的是没找到", sb.hint.text() == "没找到「海底捞」" and sb.list.isHidden(),
          sb.hint.text())

    print("\n[入口] 底部五颗都还连着")
    fired = []
    sb.new_session.connect(lambda: fired.append("new"))
    sb.autonomous_new.connect(lambda: fired.append("auto"))
    sb.settings.connect(lambda: fired.append("set"))
    QTest.mouseClick(sb.add_btn, Qt.LeftButton)
    QTest.mouseClick(sb.auto_btn, Qt.LeftButton)
    QTest.mouseClick(sb.set_btn, Qt.LeftButton)
    app.processEvents()
    check("新会话 / 自治 / 设置都发得出信号", fired == ["new", "auto", "set"], fired)

    ok = all(checks)
    print(f"\n左栏导航测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
