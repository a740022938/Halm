"""无名小窗（标题栏写着 pythonw）——#49 之后剩下的第二条瞬闪根因。

用户现场：点「设置」时右上角闪出一个小窗，标题栏是 `pythonw`，里面空空的。

根因不在窗写错了，而在**顺序**：`QLabel(文字)` 先建出来（这时它没有爹 = 是个顶层窗口），
紧接一句 `setVisible(True)`，Qt 就真把它当窗口显示一次；下一句 `addWidget` 才把它收进布局，
窗口跟着消失。那一两帧就是用户看到的小窗。标题栏没有标题，Windows 只能回退到进程名——
源码态是 `pythonw.exe` 起的，所以写着 `pythonw`。

这组测试钉三件事：

1. **运行时**：建 Card / FormRow / Empty 的过程中，任何「无父、无标题的顶层窗口」被显示都算红。
2. **结构**：标题、说明这些 QLabel 建完就得有爹（parent 不是 None），别等 addWidget 才认亲。
3. **护栏**：全仓不许再出现「先 setVisible/show、后 addWidget」的写法（AST 扫）。

跑法：venv\\Scripts\\python.exe tests\\test_stray_window.py
"""
import ast
import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject                          # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QWidget        # noqa: E402

from ui.widgets import kit                                          # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
n = 0


def ok(cond, what):
    global n
    assert cond, what
    n += 1


class Spy(QObject):
    """拦全 App 的 Show 事件：无父 + 无标题的顶层窗口 = 用户看见的那个小窗。"""

    def __init__(self):
        super().__init__()
        self.hits = []

    def eventFilter(self, obj, ev):                 # noqa: N802  Qt 命名
        if ev.type() == QEvent.Type.Show:
            try:
                if obj.isWidgetType() and obj.isWindow() and obj.parent() is None \
                        and obj.windowTitle() == "":
                    where = ""
                    for f in traceback.extract_stack():
                        base = os.path.basename(f.filename)
                        if base.endswith(".py") and ("ui" in f.filename or "core" in f.filename):
                            where = f"{base}:{f.lineno} {f.name}"
                            break
                    self.hits.append(f"{type(obj).__name__} {obj.width()}x{obj.height()} @ {where}")
            except RuntimeError:                    # 控件已在 C++ 侧销毁
                pass
        return False


SPY = Spy()
app.installEventFilter(SPY)


def case_card_no_stray():
    SPY.hits = []
    c = kit.Card("标题", "一句说明")
    ok(not SPY.hits, f"建 Card 不许闪无名小窗：{SPY.hits}")
    ok(c.title.parent() is c, "卡片的标题建出来就得有爹")
    ok(c.note.parent() is c, "卡片的说明建出来就得有爹")


def case_form_row_no_stray():
    SPY.hits = []
    row = kit.FormRow("标签", QLabel("值"), hint="一行提示")
    ok(not SPY.hits, f"建 FormRow 不许闪无名小窗：{SPY.hits}")
    ok(row.hint.parent() is row, "那行提示建出来就得有爹")


def case_empty_no_stray():
    SPY.hits = []
    e = kit.EmptyState("◇", "还没东西", "去别处建一个")
    ok(not SPY.hits, f"建 Empty 不许闪无名小窗：{SPY.hits}")
    ok(e.note.parent() is e, "空态的说明建出来就得有爹")


def case_whole_settings_no_stray():
    """整张设置页（六个 tab 一次建全）跑一遍：一个无名小窗都不许有。

    这一条是用户那条现场的正身——他是点「设置」时看见的。
    """
    SPY.hits = []
    from core.infra import config
    from ui.dialogs.settings import SettingsDialog
    dlg = SettingsDialog(config.load(), None,
                         on_tool_toggle=lambda *a, **k: None,
                         on_tool_bulk=lambda *a, **k: None)
    try:
        ok(not SPY.hits, f"建设置对话框不许闪无名小窗：{SPY.hits[:6]}")
    finally:
        dlg.deleteLater()


# ---------------------------------------------------------------- 护栏
PARENT_POS = {
    "QLabel": 1, "QPushButton": 1, "QCheckBox": 1, "QRadioButton": 1,
    "QGroupBox": 1, "QSlider": 1, "QSplitter": 1, "QTableWidget": 2,
    "QWidget": 0, "QFrame": 0, "QScrollArea": 0, "QStackedWidget": 0,
    "QTabWidget": 0, "QSpinBox": 0, "QDoubleSpinBox": 0, "QProgressBar": 0,
    "QLineEdit": 0, "QTextEdit": 0, "QPlainTextEdit": 0, "QListWidget": 0,
    "QTreeWidget": 0, "QComboBox": 0, "QToolButton": 0, "QDialog": 0,
}
ADOPTERS = {"addWidget", "addLayout", "insertWidget", "addTab", "addDockWidget",
            "setWidget", "setCentralWidget", "addSpacerItem"}


def _name_of(call):
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def _key_of(node):
    if isinstance(node, ast.Attribute):
        base = _key_of(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Subscript):
        return _key_of(node.value)
    return ""


def _has_parent(call, cls):
    for kw in call.keywords:
        if kw.arg == "parent":
            return True
    return len([a for a in call.args if not isinstance(a, ast.Starred)]) > PARENT_POS.get(cls, 0)


def _scan(path):
    rel = os.path.relpath(path, ROOT).replace("\\", "/")
    try:
        tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
    except SyntaxError:
        return []
    bad = []
    for fn in [x for x in ast.walk(tree)
               if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        events = []
        for st in ast.walk(fn):
            if isinstance(st, (ast.Assign, ast.AnnAssign)):
                events.append((st.lineno, 0, "assign", st))
            elif isinstance(st, ast.Call):
                events.append((st.lineno, 1, "call", st))
        events.sort(key=lambda e: (e[0], e[1]))
        orphan = {}
        for _ln, _ord, kind, node in events:
            if kind == "assign":
                tgt = node.targets[0] if isinstance(node, ast.Assign) else node.target
                val = node.value
                k = _key_of(tgt)
                if not k:
                    continue
                cls = _name_of(val) if isinstance(val, ast.Call) else ""
                if cls in PARENT_POS and not _has_parent(val, cls):
                    orphan[k] = (node.lineno, cls)
                else:
                    orphan.pop(k, None)
                continue
            fname = _name_of(node)
            if fname in ADOPTERS:
                for a in node.args:
                    orphan.pop(_key_of(a), None)
                for kw in node.keywords:
                    orphan.pop(_key_of(kw.value), None)
            elif fname in ("setVisible", "show") and isinstance(node.func, ast.Attribute):
                k = _key_of(node.func.value)
                if k not in orphan:
                    continue
                if fname == "setVisible" and node.args \
                        and isinstance(node.args[0], ast.Constant) \
                        and node.args[0].value is False:
                    orphan.pop(k, None)          # 先藏起来不算弹窗
                    continue
                ln, cls = orphan.pop(k)
                bad.append(f"{rel}:{node.lineno} {k}={cls}()（{ln} 行建）{fname} 时还没爹")
    return bad


def case_guard_no_orphan_show():
    bad = []
    for base in ("ui", "core"):
        for dirpath, dirs, files in os.walk(os.path.join(ROOT, base)):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", "assets")]
            for fn in files:
                if fn.endswith(".py"):
                    bad.extend(_scan(os.path.join(dirpath, fn)))
    ok(not bad, "还有「没爹就显示」的控件，会闪无名小窗：\n" + "\n".join(bad))


CASES = [
    ("建 Card 不闪小窗", case_card_no_stray),
    ("建 FormRow 不闪小窗", case_form_row_no_stray),
    ("建 EmptyState 不闪小窗", case_empty_no_stray),
    ("整张设置页不闪小窗", case_whole_settings_no_stray),
    ("护栏：全仓没有「没爹就显示」", case_guard_no_orphan_show),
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
