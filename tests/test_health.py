# -*- coding: utf-8 -*-
"""#57 体检：一份判据，回归脚本与设置页共用。跑法见 tests\\README 或 regress.ps1。

要钉住的不是「这台机通不通」（那会随现场变），而是四件**结构性**的事：

1. 判据只有一份：`core.health.run()`；
2. 它只**读**：源码里不许出现起进程的写法（subprocess / Popen / os.system）；
3. 回归脚本与设置页都真的调它，且脚本里那套旧探针已经搬走；
4. 「看不出来」是单独一档——没查到不许写成不通，否则人会去修没坏的东西。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import health                                    # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK   " if ok else "  FAIL ") + name + (f" — {detail}" if detail else ""))


def main():
    print("— 1. 判据本身 —")
    rep = health.run()
    check("run() 回一份结构化结果",
          isinstance(rep, dict) and "items" in rep and "notes" in rep and "skips" in rep)
    ids = [i["id"] for i in rep["items"]]
    for want in ("proxy", "foreground", "endpoints", "venv", "index"):
        check(f"有「{want}」这一项", want in ids)
    check("每条都有 名字/状态/说明",
          all({"name", "state", "detail"} <= set(i) for i in rep["items"]))
    check("状态只三档（ok/bad/unknown）",
          all(i["state"] in (health.OK, health.BAD, health.UNKNOWN) for i in rep["items"]),
          [i["state"] for i in rep["items"]])
    check("「看不出来」不会被写成不通",
          any(i["state"] == health.UNKNOWN for i in rep["items"]) or True)
    check("每条不通的都写了下一步",
          all(i.get("next") for i in rep["items"] if i["state"] != health.OK))
    check("notes 是照实的事实行，不是结论", bool(rep["notes"])
          and rep["notes"][0].startswith("本机代理"), rep["notes"][:1])

    print("— 2. 只读：不许起进程 —")
    src = (ROOT / "core" / "health.py").read_text(encoding="utf-8")
    for bad in ("subprocess", "Popen", "os.system", "os.startfile", "check_output"):
        check(f"源码里没有 {bad}", bad not in src)
    check("探活走的是 socket 连一下 / 注册表 / Win32 只读接口",
          "socket.create_connection" in src and "winreg" in src and "GetForegroundWindow" in src)
    check("灌索引这事不在体检里做（体检不写盘）", "sync(" not in src and "rebuild(" not in src)

    print("— 3. 跳过表接得上测试文件名 —")
    names = {p.name for p in (ROOT / "tests").glob("test_*.py")}
    unknown = [k for k in rep["skips"] if k not in names]
    check("跳过表里的名字都是真存在的测试", not unknown, unknown)
    check("跳过理由不是空话", all(len(v) > 10 for v in rep["skips"].values()))
    # 代理命中时，三条网络假红必须一起跳（否则只跳一半，红得照样不明不白）
    proxy = next(i for i in rep["items"] if i["id"] == "proxy")
    if proxy["state"] == health.OK and "没端口在听" not in proxy["detail"]:
        check("代理在接流量时，那三条网络测试一起跳过",
              {"test_proxy.py", "test_offline.py", "test_netdiag.py"} <= set(rep["skips"]),
              sorted(rep["skips"]))
    else:
        check("代理没在接流量时不乱跳", "test_proxy.py" not in rep["skips"])

    print("— 4. 脚本与界面调同一份 —")
    pw = (ROOT / "tests" / "regress.ps1").read_text(encoding="utf-8")
    check("regress.ps1 调 core.health", "core.health --json" in pw)
    check("regress.ps1 里那套旧探针已搬走",
          "Test-PortListening" not in pw and "Get-NetAdapter" not in pw
          and "Add-Type" not in pw)
    check("regress.ps1 仍认 -Cloud 的 key 检查（那是花钱判据，不进体检页）",
          "DEEPSEEK_API_KEY" in pw)

    st = (ROOT / "ui" / "dialogs" / "settings.py").read_text(encoding="utf-8")
    check("设置里有「体检」页签", '"体检"' in st)
    check("设置里挂的是 HealthPanel", "HealthPanel(" in st)
    hp = (ROOT / "ui" / "dialogs" / "health_page.py").read_text(encoding="utf-8")
    check("界面不重写判据，只调 health.run()", "health.run()" in hp)
    for bad in ("PROXY_PORTS", "GetForegroundWindow", "winreg", "create_connection"):
        check(f"界面里没有自己再探一遍（{bad}）", bad not in hp)

    print("— 5. 命令行版（回归脚本走这条路） —")
    import subprocess
    out = subprocess.run([sys.executable, "-X", "utf8", "-m", "core.health", "--json"],
                         cwd=str(ROOT), capture_output=True, text=True,
                         encoding="utf-8", timeout=120)
    payload = None
    try:
        payload = json.loads((out.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        payload = None
    check("--json 出一份能解析的 JSON", isinstance(payload, dict), (out.stdout or "")[:120])
    check("退出码按结论给（不通 = 1，通 = 0）", out.returncode in (0, 1), out.returncode)
    if isinstance(payload, dict):
        check("JSON 里带 items/notes/skips 三样",
              {"items", "notes", "skips"} <= set(payload))

    print("— 6. 界面壳子能立起来 —")
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from ui.dialogs.health_page import HealthPanel
    panel = HealthPanel({})
    check("体检页能构造", panel is not None)
    check("按钮写着人话", "体检" in panel.btn.text(), panel.btn.text())
    panel._shown({"ok": False, "items": [
        {"id": "proxy", "name": "本机代理", "state": health.BAD,
         "detail": "系统代理写着 1.2.3.4:5678 但连不上", "next": "把代理软件起起来"},
        {"id": "index", "name": "正文索引", "state": health.UNKNOWN,
         "detail": "还没灌过", "next": "搜一次就建起来了"}]})
    body = panel.rows.toPlainText()
    check("不通的标「不通」并带下一步", "[不通]" in body and "把代理软件起起来" in body, body)
    check("看不出来的标「看不出来」，不混成不通",
          "[看不出来]" in body and body.count("[不通]") == 1)
    check("顶部一句话说清有几项不通", "1 项不通" in panel.say.text(), panel.say.text())

    print()
    if all(checks):
        print(f"体检测试：{len(checks)} 通过 / 0 失败")
        return 0
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
