"""能力页护栏：清单算得对、页面按数据铺、搜索跨域、出错不炸。

为什么钉这个：能力页最容易「看着挺像」，其实数不对——域里的工具数按 `group`
数、总数把 mcp 插件算丢、搜索只在当前域里找（于是人记得有个工具但你搜不到）。
这三件事在界面上都不明显，只有对着 `REGISTRY` 点一遍才露馅。

跑法：venv\\Scripts\\python.exe tests\\test_capability.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtTest import QTest                                # noqa: E402
from PySide6.QtWidgets import QApplication                      # noqa: E402

from core import tools                                          # noqa: E402
from core.tools._framework import domains                       # noqa: E402
from core.tools._framework.loader import domain_of              # noqa: E402
from core.tools._framework.registry import REGISTRY             # noqa: E402

PASS = FAIL = 0


def ok(cond, what, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  !!   {what}   {extra}")


FAKE = {
    "domains": [
        {"name": "fs", "label": "文件", "desc": "盘上的东西", "caps": ["read", "write"],
         "count": 2, "tools": [
             {"name": "list_dir", "mode": "read", "danger": False, "group": "fs",
              "desc": "列目录"},
             {"name": "write_file", "mode": "write", "danger": False, "group": "fs",
              "desc": "写文件"},
         ]},
        {"name": "dev", "label": "开发", "desc": "跑代码", "caps": ["read", "exec"],
         "count": 1, "tools": [
             {"name": "run_python", "mode": "exec", "danger": True, "group": "shell",
              "desc": "跑一段 Python"},
         ]},
    ],
    "errors": [], "unfiled": [], "total": 3,
    "by_mode": {"read": 1, "write": 1, "exec": 1}, "plugins": 0,
    "perm": {"label": "标准", "access": "standard"}, "shell": False,
}


def main() -> int:
    print("— 清单（对着 REGISTRY 点一遍）—")
    tools.load_builtin()
    c = domains.catalog()
    ok(len(c["domains"]) == 9, "九个能力域", len(c["domains"]))
    ok(c["errors"] == [], "域声明没有报错", str(c["errors"])[:120])
    ok(c["unfiled"] == [], "没有落在域外的工具", str([x["name"] for x in c["unfiled"]])[:120])
    ok(c["total"] == len(REGISTRY) - len(c["unfiled"]),
       f"总数等于注册表里的工具数（{c['total']} / {len(REGISTRY)}）")
    ok(sum(d["count"] for d in c["domains"]) == c["total"], "各域工具数加起来等于总数")
    ok(all(d["count"] == len(d["tools"]) for d in c["domains"]), "每域 count 与列出的条数一致")
    ok(sum(c["by_mode"].values()) == c["total"], "读/写/执行三档加起来等于总数")
    ok(all({"name", "mode", "desc"} <= set(t) for d in c["domains"] for t in d["tools"]),
       "每条工具都带名字、权限、说明")

    # 域是目录，不是 group：分组细标签不能拿来算域
    sample = next(t for t in REGISTRY.values() if t.group != domain_of(t))
    dm = next(d for d in c["domains"] if d["name"] == domain_of(sample))
    ok(any(t["name"] == sample.name for t in dm["tools"]),
       f"group 与目录不同的工具（{sample.name}）仍算在目录那个域里")

    print("— 说明压成一行 —")
    ok(domains._one_line("列目录。顺便说很多很多话" + "拖" * 80).endswith("列目录"),
       "断在第一个句号")
    long_one = domains._one_line("没有句号的一句话" + "字" * 120)
    ok(len(long_one) <= 56 and long_one.endswith("…"), "没有句号就硬截并加省略号", long_one[-6:])

    print("— 页面按数据铺 —")
    app = QApplication.instance() or QApplication([])
    from ui.views.capability import CapabilityPage

    page = CapabilityPage(load=lambda: dict(FAKE))
    page.resize(1000, 700)
    page.show()
    page.reload()
    QTest.qWait(120)
    ok(page._stats["tools"].num.text() == "3", "工具总数上卡", page._stats["tools"].num.text())
    ok(page._stats["domains"].num.text() == "2", "能力域数上卡")
    ok(page._stats["exec"].num.text() == "1", "执行类数上卡")
    ok(page.nav.count() == 2, "左栏两行域", page.nav.count())
    ok(page.head_name.text() == "文件", "进来默认选中第一个域", page.head_name.text())
    ok(len(page._matches()) == 2, "中栏铺出该域的两条工具", len(page._matches()))
    ok("read · write" in page.caps_line.text(), "右下写这个域的权限点", page.caps_line.text())
    ok(page._why["by_mode"].val.text() == "1 / 1 / 1", "接入状态写读/写/执行",
       page._why["by_mode"].val.text())
    ok("未放行" in page._why["shell"].val.text(), "危险开关写未放行")

    page.nav.setCurrentRow(1)
    QTest.qWait(80)
    ok(page.head_name.text() == "开发", "换域后域头跟着换", page.head_name.text())
    ok(len(page._matches()) == 1, "中栏换成该域的工具", len(page._matches()))

    print("— 搜索跨域 —")
    page.search.setText("write")
    QTest.qWait(80)
    ok(len(page._matches()) == 1 and page.head_note.text().startswith("全域搜索"),
       "在全域里找，不困在当前域", page.head_note.text())
    page.search.setText("没有这个词")
    QTest.qWait(80)
    ok(len(page._matches()) == 0, "找不到就是空")
    page.search.setText("")
    QTest.qWait(80)
    ok(page.head_name.text() == "开发", "清空搜索回到原域", page.head_name.text())

    print("— 出错不炸 —")
    def boom():
        raise RuntimeError("清单读不出来")
    bad = CapabilityPage(load=boom)
    bad.reload()
    ok(bad.warn.isVisibleTo(bad) and "读不出来" in bad.warn.text(),
       "数据源抛异常 → 顶上红字说明", bad.warn.text()[:60])
    ok(bad.nav.count() == 0, "这时候左栏是空的，不是一堆 0")

    print("— 注册表与门面 —")
    from ui.shell import panels as P
    from ui.shell.adapter import KERNELS
    spec = P.REGISTRY.get("capability") if P.REGISTRY.get("capability") else P.builtin().get("capability")
    ok(spec is not None and spec.status == P.READY, "能力页在注册表里是 ready")
    ok(spec.where == "window", "它是一扇窗，不在右栏里挤着", spec.where)
    page2 = P.REGISTRY.make("capability")
    ok(page2.__class__.__name__ == "CapabilityPage", "注册表能造出能力页", page2.__class__.__name__)
    ok(page2.nav.count() == 9, "造出来就带数据", page2.nav.count())
    cat = KERNELS.capability_catalog()
    ok({"perm", "shell", "domains"} <= set(cat), "门面给的是整份表", str(list(cat))[:80])
    ok(cat["perm"]["label"] == KERNELS.capability_catalog()["perm"]["label"],
       "权限档读的是进程里那份快照")

    print(f"\n能力页测试：{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
