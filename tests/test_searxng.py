"""searxng.stop() 在中文 Windows 上别静默失败（第二轮待办 2.4）。

真实现象：`wmic` 的输出是控制台代码页（中文系统 = GBK），而 `subprocess.run(text=True)`
默认按 utf-8 **严格**解。命令行里只要出现一个中文（这台机用户目录就叫「卷王」），
读线程就抛 `UnicodeDecodeError`，`run()` 不抛异常、而是把 `stdout` 留成 `None`；
接着 `out.splitlines()` 抛 `AttributeError`，被 `stop()` 的 `except Exception: return False`
吞掉——表现就是 searxng 停不掉，一条日志都没有。

跑法：venv\\Scripts\\python.exe tests\\test_searxng.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import searxng                                            # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


REAL_RUN = searxng.subprocess.run

# 一条「中文路径 + pid」的 wmic 输出，按 GBK 编码——中文 Windows 上真实长这样
LINE_GBK = ('"D:\\Users\\卷王\\searxng\\run.py"  12345\r\n'
            '"C:\\Windows\\system32\\cmd.exe"  999\r\n').encode("gbk")


def fake_run_factory(lines_gbk: bytes, calls: list):
    """仿 subprocess.run 的真行为：解码炸了不抛异常，stdout 给 None（读线程死了）。"""
    def fake_run(cmd, **kw):
        calls.append((tuple(cmd), kw))
        if str(cmd[0]).lower().endswith("wmic"):
            enc = kw.get("encoding") or "utf-8"
            err = kw.get("errors") or "strict"
            try:
                out = lines_gbk.decode(enc, err)
            except UnicodeDecodeError:
                return SimpleNamespace(stdout=None)      # 真实现就是这样收场的
            return SimpleNamespace(stdout=out)
        return SimpleNamespace(stdout="", returncode=0)
    return fake_run


if sys.platform != "win32":
    print("不是 Windows，stop() 走的是另一条分支，跳过")
    print("\n通过 0 / 失败 0\n")
    sys.exit(0)

print("\n[1] 中文命令行：不许炸、不许静默失败")
calls: list = []
searxng.subprocess.run = fake_run_factory(LINE_GBK, calls)
try:
    killed = searxng.stop({"web": {"searxng_url": "http://127.0.0.1:1"}})
finally:
    searxng.subprocess.run = REAL_RUN

ok(killed is True, f"认出了 searxng 进程并杀掉（返回 {killed}）")
wmic_kw = next((kw for cmd, kw in calls if str(cmd[0]).lower().endswith("wmic")), {})
ok(wmic_kw.get("encoding") == "utf-8", f"wmic 明写 encoding=utf-8（{wmic_kw.get('encoding')}）")
ok(wmic_kw.get("errors") == "replace", f"wmic 明写 errors=replace（{wmic_kw.get('errors')}）")
tk = [cmd for cmd, kw in calls if str(cmd[0]).lower().endswith("taskkill")]
ok(tk == [("taskkill", "/PID", "12345", "/F")], f"只杀 pid 12345，不碰别的（{tk}）")

print("\n[2] 没有 searxng 在跑：返回 False，不乱杀")
calls.clear()
searxng.subprocess.run = fake_run_factory(
    '"C:\\Windows\\system32\\cmd.exe"  999\r\n'.encode("gbk"), calls)
try:
    killed = searxng.stop()
finally:
    searxng.subprocess.run = REAL_RUN
ok(killed is False, "没命中就返回 False")
ok(not [c for c, _ in calls if str(c[0]).lower().endswith("taskkill")], "一次 taskkill 都没发")

print("\n[3] 真空转：拿真实字节自己解一遍，确认 utf-8 严格解确实会炸")
raw = LINE_GBK
try:
    raw.decode("utf-8")
    ok(False, "GBK 字节用 utf-8 严格解居然没炸（测试前提不成立）")
except UnicodeDecodeError:
    ok(True, "GBK 字节 + utf-8 严格解 = UnicodeDecodeError（这就是那个 bug）")
ok("\ufffd" in raw.decode("utf-8", "replace"), "errors=replace 下中文变 �，但整行还在")
ok(raw.decode("utf-8", "replace").splitlines()[0].strip().split()[-1] == "12345",
   "pid 照样取得出来")

print("\n[4] 子进程真跑一遍：这条命令在这台机上确实会吐非 ASCII 字节吗")
import subprocess as _sp                                              # noqa: E402

try:
    out = _sp.run(["wmic", "process", "where", "name='python.exe'",
                   "get", "ProcessId,CommandLine"],
                  capture_output=True, timeout=20,
                  encoding="utf-8", errors="replace").stdout
    ok(isinstance(out, str), f"带 encoding/errors 之后 stdout 是 str（拿到 {type(out).__name__}）")
    ok(out is not None, "不是 None——不会再有 AttributeError")
except Exception as e:                                                # noqa: BLE001
    ok(False, f"真跑 wmic 失败：{type(e).__name__}: {e}")

print("\n[5] wmic 被系统裁掉时，退 PowerShell CIM 也得停得掉")
calls.clear()


def fake_run_cim(cmd, **kw):
    """wmic 一句都答不出（Win11 24H2 起它默认不在），CIM 那条答得出来。"""
    calls.append((tuple(cmd), kw))
    name = str(cmd[0]).lower()
    if name.endswith("wmic"):
        return SimpleNamespace(stdout="")                     # 被裁掉：空输出
    if name.endswith("powershell"):
        return SimpleNamespace(stdout='23456\tD:\\tools\\searxng\\run.py --port 8888\r\n')
    return SimpleNamespace(stdout="", returncode=0)


searxng.subprocess.run = fake_run_cim
try:
    killed = searxng.stop()
finally:
    searxng.subprocess.run = REAL_RUN

ok(killed is True, f"wmic 空手而归时 CIM 补上，照样杀掉（返回 {killed}）")
tk = [cmd for cmd, kw in calls if str(cmd[0]).lower().endswith("taskkill")]
ok(tk == [("taskkill", "/PID", "23456", "/F")], f"CIM 报的 pid 被用上（{tk}）")
cim_kw = next((kw for cmd, kw in calls if str(cmd[0]).lower().endswith("powershell")), {})
ok(cim_kw.get("encoding") == "utf-8" and cim_kw.get("errors") == "replace",
   f"CIM 那条也带编码兜底（{cim_kw.get('encoding')}/{cim_kw.get('errors')}）")

print("\n[6] 两条都空手（没在跑）：返回 False，不乱杀")
calls.clear()


def fake_run_empty(cmd, **kw):
    calls.append((tuple(cmd), kw))
    return SimpleNamespace(stdout="", returncode=0)


searxng.subprocess.run = fake_run_empty
try:
    killed = searxng.stop()
finally:
    searxng.subprocess.run = REAL_RUN
ok(killed is False, "两条路都没命中就返回 False")
ok(not [c for c, _ in calls if str(c[0]).lower().endswith("taskkill")], "一次 taskkill 都没发")

print("\n[7] 真机：这台机的 _py_procs() 能列出真进程（含 pid）")
real = searxng._py_procs()
ok(isinstance(real, dict), f"_py_procs 返回 dict（{type(real).__name__}）")
ok(all(p.isdigit() for p in real), "键都是数字 pid")
ok(any("python" in v.lower() for v in real.values()) or not real,
   f"至少认出了 python 命令行（共 {len(real)} 个进程）")
print("     认出：", list(real.items())[:2])

print(f"\n{'=' * 46}\n通过 {PASS} / 失败 {FAIL}\n{'=' * 46}")
sys.exit(1 if FAIL else 0)

