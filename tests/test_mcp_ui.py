"""MCP 管理界面测试（无头）：载入 / 编辑 / 增删 / 改名 / 保存校验 / 权限表。"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QComboBox, QMessageBox, QPushButton  # noqa: E402

app = QApplication([])

from core import mcpcfg  # noqa: E402
from ui.dialogs.mcp_manage import McpDialog  # noqa: E402

ok = fail = 0
fails = []


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        fails.append(name)
        print("  FAIL " + name + (f"  {extra}" if extra else ""))


# 弹窗一律当成「点了确定」，不然测试会挂在那儿
_warned = []
QMessageBox.warning = classmethod(lambda cls, *a, **k: _warned.append(a[2] if len(a) > 2 else ""))
QMessageBox.question = classmethod(lambda cls, *a, **k: QMessageBox.Yes)

cfg = {"mcp": {"servers": {
    "demo": {"command": "python.exe", "args": ["demo_server.py"], "enabled": True,
             "mode": "read", "timeout": 60, "desc": "样例"},
    "browser": {"command": "python.exe", "args": ["b.py", "--port", "9222"],
                "mode": "read", "timeout": 150,
                "tool_modes": {"click": "write", "js": "exec"}},
}}}

print("— 载入 —")
dlg = McpDialog(cfg)
chk("清单里就这两台（分组标题不算台数）", sorted(dlg.names()) == ["browser", "demo"],
    dlg.names())
chk("按名字排序", dlg.names() == ["browser", "demo"], dlg.names())
chk("分组标题也占一行", dlg.list.count() == len(dlg.names()) + 1, dlg.list.count())
chk("第一行是组标题、点到它不算选台", not dlg.list.item(0).data(0x0100),
    dlg.list.item(0).text())
dlg.list.setCurrentRow(dlg._row_of("browser"))
chk("选中后载入名字", dlg._cur == "browser", dlg._cur)
chk("载入命令", dlg.cmd.text() == "python.exe", dlg.cmd.text())
chk("载入参数（一行一个）", dlg.args.toPlainText() == "b.py\n--port\n9222",
    dlg.args.toPlainText())
chk("载入默认权限", dlg.mode.currentData() == "read")
chk("载入超时", dlg.timeout.value() == 150, dlg.timeout.value())
chk("权限表只列配过的", dlg.table.rowCount() == 2, dlg.table.rowCount())
modes = {}
for r in range(dlg.table.rowCount()):
    modes[dlg.table.item(r, 0).text()] = dlg.table.cellWidget(r, 1).property("mode")
chk("权限表带着单独提权", modes == {"click": "write", "js": "exec"}, modes)

print("— 编辑 —")
dlg.timeout.setValue(99)
dlg.desc.setText("改过的说明")
spec = dlg._edit_spec()
chk("改动进 spec", spec["timeout"] == 99 and spec["desc"] == "改过的说明", spec)
chk("参数原样带回去", spec["args"] == ["b.py", "--port", "9222"], spec["args"])
chk("权限表原样带回去", spec["tool_modes"] == {"click": "write", "js": "exec"},
    spec.get("tool_modes"))

# 权限表改一行 → 和默认档一样就该从 tool_modes 里消失
btn = dlg.table.cellWidget(0, 1)
chk("权限格是按钮且带档位", btn.property("mode") == "write", btn.property("mode"))
btn.click()                                   # write → exec
chk("点一下换一档", btn.property("mode") == "exec", btn.property("mode"))
btn.click()                                   # exec → read
chk("点回只读", btn.property("mode") == "read", btn.property("mode"))
chk("按钮文字跟着档位",
    btn.text() == mcpcfg.MODE_LABELS["read"], btn.text())
spec2 = dlg._edit_spec()
chk("改回默认档就不单独记", spec2["tool_modes"] == {"js": "exec"}, spec2.get("tool_modes"))

print("— 切换保住改动 —")
dlg._stash()
dlg.list.setCurrentRow(dlg._row_of("demo"))
chk("切到 demo", dlg._cur == "demo", dlg._cur)
chk("demo 的说明没被 browser 的冲掉", dlg.desc.text() == "样例", dlg.desc.text())
chk("离开前那台的改动已存进内存",
    dlg.servers["browser"]["timeout"] == 99, dlg.servers["browser"]["timeout"])

print("— 添加 / 删除 —")
n0 = len(dlg.names())
dlg._add()
chk("清单多一台", len(dlg.names()) == n0 + 1, dlg.names())
chk("新名字不撞车", dlg._cur not in ("demo", "browser"), dlg._cur)
chk("新的一台是空命令", dlg.cmd.text() == "", dlg.cmd.text())
chk("加了就标记改动过", dlg.mcp_changed is True)
new_name = dlg._cur
dlg.list.setCurrentRow(dlg._row_of("demo"))
dlg._del()
chk("删掉 demo", "demo" not in dlg.servers, list(dlg.servers))
chk("删完清单也少一个", len(dlg.names()) == n0, dlg.names())

print("— 保存校验 —")
dlg.list.setCurrentRow(dlg._row_of(new_name))
dlg.cmd.setText("")                            # 命令空 → 不该保存成功
_warned.clear()
dlg._save()
chk("命令空的保存被拦", dlg.result() != 1 and _warned, (_warned, dlg.result()))
dlg.cmd.setText("py.exe")
dlg.name.setText("bad name")                   # 名字带空格 → 也拦
_warned.clear()
dlg._save()
chk("名字不合法的保存被拦", _warned, _warned)

print("— 保存 —")
dlg.name.setText("newsrv")
dlg.args.setPlainText("a.py\n\n  b.py  ")
dlg._save()
chk("保存后写回 cfg", "newsrv" in cfg["mcp"]["servers"], list(cfg["mcp"]["servers"]))
chk("改名后旧键没了", new_name not in cfg["mcp"]["servers"], list(cfg["mcp"]["servers"]))
chk("参数去空行去空白",
    cfg["mcp"]["servers"]["newsrv"]["args"] == ["a.py", "b.py"],
    cfg["mcp"]["servers"]["newsrv"].get("args"))
chk("保存标记了改动", dlg.mcp_changed is True)
chk("对话框是 Accepted", dlg.result() == 1, dlg.result())

print("— 没改就不重连 —")
cfg2 = {"mcp": {"servers": {"a": {"command": "x", "mode": "read", "timeout": 120}}}}
d2 = McpDialog(cfg2)
d2.list.setCurrentRow(0)
d2._save()
chk("原样保存不算改动", d2.mcp_changed is False, d2.mcp_changed)

print("— 探测 —")
cfg3 = {"mcp": {"servers": {"demo": {
    "command": sys.executable,
    "args": [str(ROOT / "mcp" / "demo_server.py")],
    "mode": "read", "timeout": 30, "tool_modes": {}}}}}
d3 = McpDialog(cfg3)
d3.list.setCurrentRow(d3._row_of("demo"))
tools, err = mcpcfg.discover("demo", cfg3["mcp"]["servers"]["demo"], ROOT / "data" / "logs")
chk("探测拿得到工具", not err and tools, (err, tools))
d3._on_probe("demo", tools, err)
chk("探测后表里真有这些工具",
    d3.table.rowCount() == len(tools) and d3.table.item(0, 0).text() == tools[0]["name"],
    (d3.table.rowCount(), len(tools)))
d3._on_probe("demo", [], "连不上")
chk("探测失败只提示不崩", "连不上" in d3.probe_hint.text(), d3.probe_hint.text())

print("— 依赖灯 —")
d3._set_deps([("工具箱Pro", True, ""), ("下载器", False, "没起")])
chk("依赖灯一条条写出来",
    "工具箱Pro 在线" in d3.deps_hint.text() and "下载器 没起" in d3.deps_hint.text(),
    d3.deps_hint.text())
chk("有依赖没起的时候是灭的", d3.deps_hint.objectName() == "healthOff",
    d3.deps_hint.objectName())
d3._set_deps([("工具箱Pro", True, "")])
chk("全在线是亮的", d3.deps_hint.objectName() == "healthOn", d3.deps_hint.objectName())
d3._set_deps([])
chk("没配依赖就空着", d3.deps_hint.text() == "", d3.deps_hint.text())

print("— 壳自带那台 —")
cfg4 = {"mcp": {"servers": {
    "browser": {"command": "{py}",
                "args": ["{shell}/mcp/browser_server.py", "--port", "9222"],
                "owner": "shell", "mode": "read", "timeout": 150,
                "tool_modes": {"click": "write"}},
    "media": {"command": r"E:\AI\工具箱Pro\venv\Scripts\python.exe",
              "args": ["{shell}/mcp/media_server.py"], "owner": "user",
              "mode": "write", "timeout": 3600},
    "demo": {"command": "{py}", "args": ["{shell}/mcp/demo_server.py"],
             "owner": "shell", "sample": True, "mode": "read", "timeout": 60},
}}}
d4 = McpDialog(cfg4)
heads = [d4.list.item(r).text() for r in range(d4.list.count())
         if not d4.list.item(r).data(0x0100)]
chk("三堆分组齐了", heads == ["内置能力　1 台", "我装的　1 台", "示例　1 台"], heads)
chk("示例排最后", d4.names()[-1] == "demo", d4.names())
d4.list.setCurrentRow(d4._row_of("browser"))
chk("壳自带的说明写着能停不能拔", "停用" in d4.owner_hint.text(), d4.owner_hint.text())
chk("名字锁着", d4.name.isReadOnly())
chk("命令/参数/工作目录都锁着",
    d4.cmd.isReadOnly() and d4.args.isReadOnly() and d4.cwd.isReadOnly())
chk("浏览按钮收起来了（留着能点等于骗人点）",
    not d4.cmd_btn.isVisibleTo(d4) and not d4.cwd_btn.isVisibleTo(d4))
chk("有重置为出厂", d4.factory_btn.isVisibleTo(d4))
chk("按钮是停用不是拔", d4.rm.text() == "停用这台", d4.rm.text())

print("— 壳自带：写回不落真路径 —")
spec4 = d4._edit_spec()
chk("命令留占位符", spec4["command"] == "{py}", spec4["command"])
chk("参数留占位符", spec4["args"] == ["{shell}/mcp/browser_server.py", "--port", "9222"],
    spec4["args"])
chk("权限照旧能改", spec4["tool_modes"] == {"click": "write"}, spec4.get("tool_modes"))

print("— 壳自带：停用 / 启用 —")
d4._del()
chk("点了是停用、没删", "browser" in d4.servers and d4.servers["browser"]["enabled"] is False,
    d4.servers["browser"].get("enabled"))
chk("按钮文字换成启用", d4.rm.text() == "启用这台", d4.rm.text())
d4._del()
chk("再点一次又启用", d4.servers["browser"]["enabled"] is True,
    d4.servers["browser"].get("enabled"))

print("— 壳自带：重置为出厂 —")
d4.servers["browser"]["args"] = ["{shell}/mcp/old.py"]
d4._load("browser")
chk("先真的改坏了", d4.servers["browser"]["args"] == ["{shell}/mcp/old.py"])
d4._reset_factory()
chk("重置回出厂参数", d4.servers["browser"]["args"] == ["{shell}/mcp/browser_server.py",
                                                    "--port", "9222"],
    d4.servers["browser"]["args"])
chk("重置不动超时和权限",
    d4.servers["browser"]["timeout"] == 150
    and d4.servers["browser"]["tool_modes"] == {"click": "write"},
    d4.servers["browser"])

print("— 壳自带：改名不改键 —")
d4.name.setText("hacked")
d4.flush()
chk("键还是 browser", "browser" in cfg4["mcp"]["servers"] and "hacked" not in cfg4["mcp"]["servers"],
    list(cfg4["mcp"]["servers"]))

print("— 我装的还是能拔 —")
d4.list.setCurrentRow(d4._row_of("media"))
chk("我装的能改名", not d4.name.isReadOnly())
chk("我装的按钮是卸载", d4.rm.text() == "－ 卸载", d4.rm.text())
d4._del()
chk("拔掉后清单里没了", "media" not in d4.servers, list(d4.servers))

print("— 分页：内置能力 / 第三方插件应用 —")
d5 = McpDialog(cfg4, scope="third")
chk("第三方那页不列内置那台", sorted(d5.names()) == ["demo", "media"], d5.names())
heads5 = [d5.list.item(r).text() for r in range(d5.list.count())
          if not d5.list.item(r).data(0x0100)]
chk("第三方那页只有我装的/示例两堆", heads5 == ["我装的　1 台", "示例　1 台"], heads5)
chk("第三方那页给引擎入口（启动器搬去引擎中心了）",
    d5.engine_btn.isVisibleTo(d5) and d5._engine is None)
d6 = McpDialog(cfg4, scope="builtin")
chk("内置那页只列内置那台", d6.names() == ["browser"], d6.names())
chk("内置那页不给引擎入口（那是外部进程的事）", not d6.engine_btn.isVisibleTo(d6))
adds = [b for b in d6.findChildren(QPushButton) if b.text().startswith("＋ 添加 MCP")]
chk("内置那页不给添加入口", not adds and d6.add_btn is None, [b.text() for b in adds])
chk("内置那页照样能停用", d6.rm.text() in ("－ 卸载", "停用这台"), d6.rm.text())
d6.list.setCurrentRow(d6._row_of("browser"))
chk("选中内置那台，按钮变停用", d6.rm.text() == "停用这台", d6.rm.text())
d6.flush()
chk("内置那页 flush 不动别人的配置（media 还在）", "media" in cfg4["mcp"]["servers"],
    list(cfg4["mcp"]["servers"]))

print("— 合并成一页（MCP）：三堆并列 —")
# S9-2：设置里那页改名 MCP，内置能力也搬进来——同一个配置只留一个入口。
d8 = McpDialog(cfg4, scope="all")
heads8 = [d8.list.item(r).text() for r in range(d8.list.count())
          if not d8.list.item(r).data(0x0100)]
chk("合并页三堆都摆出来", heads8 == ["内置能力　1 台", "我装的　1 台", "示例　1 台"], heads8)
chk("合并页标题就叫 MCP", d8.windowTitle() == "MCP", d8.windowTitle())
chk("合并页给「＋ 添加 MCP」",
    d8.add_btn is not None and d8.add_btn.text() == "＋ 添加 MCP",
    getattr(d8.add_btn, "text", lambda: None)())
d8.list.setCurrentRow(d8._row_of("browser"))
chk("合并页里壳自带那台照样只能停用", d8.rm.text() == "停用这台", d8.rm.text())
chk("合并页里壳自带的字段照样锁着", d8.name.isReadOnly() and d8.factory_btn.isVisibleTo(d8))
d8.list.setCurrentRow(d8._row_of("media"))
chk("合并页里「我装的」照样能改能卸", not d8.name.isReadOnly() and d8.rm.text() == "－ 卸载",
    d8.rm.text())

print("— 空态 —")
d7 = McpDialog({"mcp": {"servers": {}}}, scope="third")
chk("一台都没有时摆提示卡，不摆空表单",
    d7.empty_host.isVisibleTo(d7) and not d7.right_host.isVisibleTo(d7))
chk("空态里给的是「添加 MCP」", d7.empty_add is not None and d7.empty_add.text() == "＋ 添加 MCP",
    getattr(d7.empty_add, "text", lambda: None)())
d7._add()
chk("点添加之后表单回来了",
    d7.right_host.isVisibleTo(d7) and not d7.empty_host.isVisibleTo(d7))
chk("右边两卡是「这台怎么跑 / 工具权限」",
    (d7.run_card.title.text(), d7.tool_card.title.text()) == ("这台怎么跑", "工具权限"),
    (d7.run_card.title.text(), d7.tool_card.title.text()))

print("— 常备插头的路径 —")
from ui.dialogs.mcp_manage import PRESETS  # noqa: E402

flat = " ".join(str(v["spec"]) for v in PRESETS.values()).replace("\\\\", "\\")
chk("常备插头里没有写死的仓库路径",
    "halm\\mcp" not in flat and "halm/mcp" not in flat, flat[:200])
for k, pre in PRESETS.items():
    spec = mcpcfg.render(pre["spec"])
    chk(f"{k} 渲染出来的脚本真在", Path(spec["args"][0]).exists(), spec["args"][0])
    chk(f"{k} 干净能过校验", not mcpcfg.validate(pre["name"], spec), 
        mcpcfg.validate(pre["name"], spec))

print()
print(f"MCP 界面测试 {ok}/{ok + fail}" + ("" if not fail else f"，失败：{fails}"))
sys.exit(0 if not fail else 1)
