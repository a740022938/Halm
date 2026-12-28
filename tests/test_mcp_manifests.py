"""侧车 manifest 护栏：`mcp/manifests/<name>.json` 是壳自带插头的身份证明。

为什么钉这个：壳带哪几台插头、怎么拉起它们，以前只写在 `core/mcpcfg.py` 的
`BUILTIN` 表里——加一台要回内核改表，改错了只有运行时才发现。现在权威来源
挪到代码旁边：**一个 server 一份 manifest**，内核读它，读不到才退回 FALLBACK 快照。

钉七件事：

1. `MANIFEST_ERRORS` 必须为空（有坏 JSON 就是红灯，不是靠兜底悄悄活着）；
2. 五台壳自带 server 各有一份 manifest，目录里没有多余文件；
3. 每份 manifest 的必填字段齐、`owner`/`mode` 取值合法、`transport` 是 stdio；
4. `file` 指向真实存在的代码，`args[0]` 渲染后正好是那个文件（不许指向别处）；
5. 参数里不许出现盘符绝对路径（仓库是公开的，机器路径不进库）；
6. manifest 与 FALLBACK 在「重置为出厂」的字段上逐条一致（两份真相不许漂移）；
7. 加一台 server 的口子还在：往 manifest 目录放一份新 json，`builtin_specs()` 就认得。
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import mcpcfg  # noqa: E402

fails = []


def ok(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


MDIR = ROOT / "mcp" / "manifests"
SHELL_SERVERS = {"browser", "disk", "beer", "demo", "freedl"}
# 不是壳自带的：media 跑在工具箱自己的 venv（机器事实，不进仓库）；
# sites.py 不是 server，是浏览器那条链用的站点笔记库。
EXEMPT = {"media_server.py": "跑在工具箱自己的 venv，机器路径不进仓库（见 mcp_manage.PRESETS）",
          "sites.py": "库文件，不是 server"}

print("manifest 目录")
rows = mcpcfg.manifests()
ok(not mcpcfg.MANIFEST_ERRORS, "读坏 0 份" + (f"（{mcpcfg.MANIFEST_ERRORS}）" if mcpcfg.MANIFEST_ERRORS else ""))
ok(set(rows) == SHELL_SERVERS, f"正好五台壳自带（实际 {sorted(rows)}）")
files = sorted(p.name for p in MDIR.glob("*"))
ok(files == sorted(f"{n}.json" for n in SHELL_SERVERS), f"目录里只有那五份（实际 {files}）")

print("每份 manifest 的字段")
for name, m in sorted(rows.items()):
    for key in ("name", "label", "desc", "file", "command", "args", "owner", "transport", "mode"):
        ok(key in m, f"{name}: 有 {key}")
    ok(m.get("owner") in mcpcfg.OWNERS, f"{name}: owner={m.get('owner')} 合法")
    ok(m.get("mode") in mcpcfg.MODES, f"{name}: mode={m.get('mode')} 合法")
    ok(m.get("transport") == "stdio", f"{name}: transport=stdio")
    ok(isinstance(m.get("args"), list) and m["args"], f"{name}: args 是非空列表")
    target = ROOT / str(m.get("file") or "")
    ok(target.is_file(), f"{name}: file 指向真实文件（{m.get('file')}）")

print("参数必须用占位符、指向自己那份代码")
for name, m in sorted(rows.items()):
    for a in m.get("args") or []:
        ok(not re.match(r"^[A-Za-z]:[\\/]", str(a)), f"{name}: 参数不带盘符（{a}）")
    first = str((m.get("args") or [""])[0])
    ok(first.startswith("{shell}/"), f"{name}: 首个参数用 {{shell}} 占位（{first}）")
    got = Path(os.path.normcase(os.path.abspath(first.replace("{shell}", str(ROOT)))))
    want = Path(os.path.normcase(os.path.abspath(ROOT / str(m.get("file") or ""))))
    ok(got == want, f"{name}: args[0] 渲染后就是 file")

print("与 FALLBACK 快照不许漂移")
for name in sorted(SHELL_SERVERS):
    want = {k: mcpcfg.FALLBACK[name][k] for k in mcpcfg.FALLBACK[name]}
    got = {k: rows[name][k] for k in mcpcfg.RESET_KEYS if k in rows[name]}
    ok(want == got, f"{name}: 重置字段一致" + ("" if want == got else f"（manifest={got} fallback={want}）"))

print("出厂表与判定")
specs = mcpcfg.builtin_specs()
ok(set(specs) == SHELL_SERVERS, f"builtin_specs 给出五台（实际 {sorted(specs)}）")
ok(specs["browser"]["args"][0] == "{shell}/mcp/browser_server.py", "factory 仍给占位符路径")
ok(mcpcfg.looks_builtin("browser", dict(specs["browser"])) is True, "想成壳自带的形状仍认得出")
ok(mcpcfg.looks_builtin("media", dict(specs["browser"])) is False, "不在表里的名字不算")

print("每个 server 代码都有归属")
for py in sorted((ROOT / "mcp").glob("*_server.py")):
    stem = py.name[:-3]                     # browser_server.py -> browser_server
    name = stem[:-len("_server")] if stem.endswith("_server") else stem
    has = name in rows or py.name in EXEMPT
    ok(has, f"{py.name} 有 manifest 或已豁免" + ("" if has else "（两者都没有）"))

print("加一台 server 的口子还在")
with tempfile.TemporaryDirectory() as tmp:
    extra = Path(tmp) / "zzz.json"
    extra.write_text(json.dumps({"name": "zzz", "command": "{py}",
                                 "args": ["{shell}/mcp/zzz_server.py"], "owner": "shell",
                                 "transport": "stdio", "mode": "read",
                                 "file": "mcp/zzz_server.py", "label": "试", "desc": "试"}),
                     encoding="utf-8")
    keep = mcpcfg.MANIFEST_DIR
    mcpcfg.MANIFEST_DIR = Path(tmp)
    try:
        got = mcpcfg.builtin_specs()
    finally:
        mcpcfg.MANIFEST_DIR = keep
ok("zzz" in got and got["zzz"]["args"] == ["{shell}/mcp/zzz_server.py"], "新 manifest 自动进出厂表")
ok(set(got) >= SHELL_SERVERS, "没写 manifest 的老 server 仍靠 FALLBACK 兜住")

print()
if fails:
    print(f"manifest 测试：{len(fails)} 项失败")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("manifest 测试：全过")
