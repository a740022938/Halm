"""界面层会话切换测试：列表项、切换后对话内容、删除当前会话。

不真启动窗口，只构造 MainWindow 点方法。
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox  # noqa: E402

from core.infra import config, store
from core.session import Session  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def main():
    tmp = ROOT / "data" / "test-sessions-ui"
    shutil.rmtree(tmp, ignore_errors=True)
    config.DATA_DIR = tmp

    a = Session()
    a.add_user("会话甲的问题")
    a.add_assistant("甲的回答")
    store.save(a)
    b = Session()
    b.add_user("会话乙的问题")
    b.add_assistant("乙的回答")
    store.save(b)

    app = QApplication.instance() or QApplication([])
    from ui.shell.main_window import MainWindow

    w = MainWindow()

    check("侧栏列出两个会话", w.sidebar.list.count() == 2,
          [w.sidebar.list.item(i).text() for i in range(2)])
    check("启动载入最近那个", w.agent.session.id == b.id, w.agent.session.title)
    check("对话已铺回界面", "会话乙的问题" in w.chat._md)

    # 伪造一张没发出去的附件、半截草稿、一句常驻提示，看换场会不会带走
    w._atts = ["att-fake"]
    w._render_atts()
    w.input.setPlainText("半截草稿")
    w._note("上一场的常驻提醒", hold=0)

    w._switch_session(a.id)
    check("切换后换成甲的内容",
          "会话甲的问题" in w.chat._md and "会话乙的问题" not in w.chat._md)
    check("切换后侧栏选中跟得上", w.sidebar.current_id() == a.id)
    check("待发附件不跨会话带走", not w._atts and w._att_row.count() == 0,
          f"{w._atts} / 格数 {w._att_row.count()}")
    check("输入草稿不跨会话保留", w.input.toPlainText() == "",
          repr(w.input.toPlainText()))
    check("常驻提示换场后清掉", "常驻提醒" not in w.composer_hint.text(),
          repr(w.composer_hint.text()))

    # 上一轮报错收尾没发结束事件，错误标记会留着；新一轮开工得忘掉它
    w._last_error = "上一轮报错"
    w.ctl.send = lambda *a, **k: None
    w._spawn_worker = lambda: None
    w._send_text("新一轮问话", [])
    check("新一轮开工清掉上一轮错误标记", w._last_error == "", repr(w._last_error))

    # 右键「导出为 .md」：信号接上了、文件真落了、界面给了回执
    print("\n[导出] 侧栏右键 → 一份 .md")
    from core.tools._framework import registry as tools
    from ui.widgets import chat_view as CV

    real_work = tools.WORK_DIR
    tools.set_perm(tools.perm().with_work_dir(tmp / "work"))   # S7b-5：WORK_DIR 在冻结快照里
    try:
        w._switch_session(b.id)
        before = len(w.chat.findChildren(CV.ArtifactCard))
        w.sidebar.session_export.emit(b.id)          # 走真信号：验的是接线，不是方法本身
        app.processEvents()
        made = list((tmp / "work").glob("对话-*.md"))
        check("信号接到主窗口并落了文件", len(made) == 1, [p.name for p in made])
        check("落在工作目录", made and made[0].parent == (tmp / "work").resolve(),
              str(made[0].parent) if made else "")
        check("内容含这场的话", made and "会话乙的问题" in made[0].read_text(encoding="utf-8"),
              made[0].name if made else "")
        check("界面多了一张产物卡", len(w.chat.findChildren(CV.ArtifactCard)) == before + 1,
              f"{before} → {len(w.chat.findChildren(CV.ArtifactCard))}")
        check("界面给了回执", any("对话已导出" in lb.text()
                                  for lb in w.chat.findChildren(QLabel)),
              "")
        check("导出的是当前这场（先落盘再导）",
              made and "会话乙的问题" in made[0].read_text(encoding="utf-8"))
    finally:
        tools.set_perm(tools.perm().with_work_dir(real_work))
    w._switch_session(a.id)                  # 回到甲：下面那段「删当前会话」的前提

    # 侧栏搜历史：输入即搜（220ms 停手才真查），清空即还原
    print("\n[搜索] 侧栏搜历史")
    w.sidebar.search.setText("乙的回答")
    QTest.qWait(320)
    check("搜到就只剩那一场",
          w.sidebar.list.count() == 1 and "乙" in w.sidebar.list.item(0).text(),
          [w.sidebar.list.item(i).text() for i in range(w.sidebar.list.count())])
    check("悬停能看见命中的原话", "乙的回答" in w.sidebar.list.item(0).toolTip(),
          w.sidebar.list.item(0).toolTip()[:60])
    row0 = w.sidebar.list.itemWidget(w.sidebar.list.item(0))
    check("条目是两行：第二行写着时间 · 条数",
          row0 is not None and "条" in row0.sub.text(), row0.sub.text() if row0 else None)
    w.sidebar.search.setText("海底捞")
    QTest.qWait(320)
    check("搜不到就说搜不到",
          w.sidebar.list.count() == 0 and "没找到" in w.sidebar.hint.text(),
          w.sidebar.hint.text())
    check("没结果时列表收起来，只留居中的一句说明",
          w.sidebar.list.isHidden() and not w.sidebar.empty.isHidden(),
          f"list={w.sidebar.list.isHidden()} empty={w.sidebar.empty.isHidden()}")
    w.sidebar.search.clear()
    QTest.qWait(320)
    check("清空即还原全量", w.sidebar.list.count() == 2,
          [w.sidebar.list.item(i).text() for i in range(w.sidebar.list.count())])
    on = [i for i in range(w.sidebar.list.count())
          if w.sidebar.list.itemWidget(w.sidebar.list.item(i)).title.property("sel") == "on"]
    check("全量列表里恰好一场画成选中态", len(on) == 1 and
          w.sidebar.list.itemWidget(w.sidebar.list.item(on[0])).title.property("sel") == "on",
          on)

    w.sidebar.search.setText("甲的回答")
    QTest.qWait(320)
    w.sidebar.list.setCurrentRow(0)
    app.processEvents()
    check("点搜索结果就切过去",
          w.agent.session.id == a.id and "会话甲的问题" in w.chat._md,
          w.agent.session.title)
    check("跳过去后搜索框还留着、列表仍过滤",
          w.sidebar.search_text() == "甲的回答" and w.sidebar.list.count() == 1,
          f"{w.sidebar.search_text()!r} / {w.sidebar.list.count()}")
    w.sidebar.search.clear()
    QTest.qWait(320)


    print("\n[删除] 删掉当前会话")
    QMessageBox.question = staticmethod(lambda *args, **kwargs: QMessageBox.Yes)
    w._delete_session(a.id)
    check("删除后只剩乙 + 一个新的空会话",
          w.sidebar.list.count() == 2
          and w.sidebar.list.item(0).text() == "新会话",
          [w.sidebar.list.item(i).text() for i in range(w.sidebar.list.count())])
    check("删完自动开新会话", w.agent.session.is_empty and w.agent.session.id != a.id)
    check("文件已删", not store.path_of(a.id).exists())
    check("界面已清空", "会话甲的问题" not in w.chat._md)

    ok = all(checks)
    print(f"\n界面会话测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    w.close()
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())



