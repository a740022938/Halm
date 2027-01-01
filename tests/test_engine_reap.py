"""关壳收工：引擎的 pid 账与孤儿清扫（#53）。

用户口径（2027-01-01）：「关闭 Halm 程序后，模型推理引擎，或者其他服务，也要一起关闭，
不过要选择优雅，温柔的方式」。

内存句柄（`EngineHost._procs`）只管「这一次运行」；壳崩过、被任务管理器结束过，或者
上一次退出某台引擎 15 秒没理 CTRL_BREAK，账就断了——引擎还活、显存还占、端口还听。
这里的账落在 `data/run/<name>.pid`，脚本重启后也读得出来。

验这些：
    1. 账是对的：记一笔、读回、列全、销号；没有/写坏的记录不炸；
    2. 名字不许拼出目录（清单里的名字进文件名之前要过滤）；
    3. `alive()` 对活进程说活、对不存在的 pid 说死；
    4. 进程已经没了 → 只把这条账作废，**不动手**；
    5. 进程还在 → 温柔停（先 CTRL_BREAK，做不做得到都要收干净），账随之销掉；
    6. pid 被复用（记录里的 exe 与现在这个 pid 的映像不是同一支）→ **不杀**，只作废；
    7. 账上没有的端口/进程一律不碰（Halm 无权关别人起的东西）。
"""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine import reap, runtime as rt                 # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="halm-reap-"))
reap.DATA_DIR = TMP / "data"        # 别往真 data/run 里写测试账

print("— 账：记 / 读 / 列 / 销 —")
reap.record("llama-server", 4321, exe=r"C:\engines\llama-server\llama-server.exe", port=8686)
one = reap.read("llama-server")
chk("记一笔能原样读回", one.get("pid") == 4321 and one.get("port") == 8686, str(one))
chk("账落在 data/run 下", reap.pid_path("llama-server").parent == TMP / "data" / "run",
    str(reap.pid_path("llama-server")))
chk("列得出这一笔", [d["name"] for d in reap.ledger()] == ["llama-server"],
    str([d["name"] for d in reap.ledger()]))
reap.forget("llama-server")
chk("销号之后读不到", reap.read("llama-server") == {}, str(reap.read("llama-server")))
chk("销不存在的号不炸", reap.forget("没这台") is None)

print("\n— 名字不许拼路径 —")
p = reap.pid_path("../../坏名字")
chk("名字里的路径分隔与点点被滤掉", p.parent == TMP / "data" / "run"
    and "/" not in p.name and ".." not in p.name, str(p))
chk("空格与路径分隔滤掉，字母数字留着", reap.pid_path("a b/中文").name == "ab中文.pid",
    reap.pid_path("a b/中文").name)

print("\n— 坏记录不许炸 —")
(TMP / "data" / "run").mkdir(parents=True, exist_ok=True)
(TMP / "data" / "run" / "坏的.pid").write_text("不是数字\n", encoding="utf-8")
chk("写坏的账读成空", reap.read("坏的") == {}, str(reap.read("坏的")))
(TMP / "data" / "run" / "空的.pid").write_text("", encoding="utf-8")
chk("空账读成空", reap.read("空的") == {}, str(reap.read("空的")))
chk("坏账不会把 ledger 带崩", isinstance(reap.ledger(), list))
for f in (TMP / "data" / "run").glob("*.pid"):
    f.unlink()

print("\n— 问进程 —")
import os                                                          # noqa: E402
chk("自己的 pid 是活的", reap.alive(os.getpid()))
chk("不存在的 pid 是死的", not reap.alive(999999))
chk("pid=0 是死的（不拿 0 去瞎试）", not reap.alive(0))

print("\n— 已经没了：只作废，不动手 —")
reap.record("ghost", 999999, exe="ghost.exe")
done = reap.sweep(timeout=1.0)
chk("死进程不出现在「带走了」名单里", done == [], str(done))
chk("死进程的账被作废", reap.read("ghost") == {}, str(reap.read("ghost")))

print("\n— 还在：温柔带走 —")
# 只验 terminate 这条路：CTRL_BREAK 的送进/送不进已在 test_engine_stop 里试过，
# 且在这里真发一次会把整个 console 的进程组卷进来，测试不该冒这个险。
_orig_break = rt.ctrl_break
rt.ctrl_break = lambda pid: False
kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
time.sleep(0.4)
reap.record("sd-server", kid.pid, exe=sys.executable)
t0 = time.time()
done = reap.sweep(timeout=2.0)
rt.ctrl_break = _orig_break
chk("活着的那台被带走了", [d["name"] for d in done] == ["sd-server"], str(done))
chk("走的是「先请退、退不掉再硬停」里的后一级", done and done[0]["how"] in ("term", "break"), str(done))
kid.poll()
chk("进程真的没了", kid.returncode is not None, str(kid.returncode))
chk("账跟着销掉", reap.read("sd-server") == {}, str(reap.read("sd-server")))
chk("没磨太久（2 秒的 grace 不该变成 30 秒）", time.time() - t0 < 20, f"{time.time() - t0:.1f}s")

print("\n— pid 被复用：不杀，只作废 —")
kid2 = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
time.sleep(0.4)
reap.record("llama-server", kid2.pid, exe=r"C:\别的地方\别的引擎.exe")
done = reap.sweep(timeout=1.0)
chk("映像对不上时不当成自己的进程", done == [], str(done))
chk("那台进程没被碰", kid2.poll() is None)
chk("账照样作废（否则下次还得再判一遍）", reap.read("llama-server") == {})
kid2.kill()
kid2.wait(timeout=10)

print("\n— 真身主流程：EngineHost 关完，剩下的由 sweep 兜 —")
tt = TMP / "eng"
tt.mkdir(parents=True, exist_ok=True)
(src := tt / "src.py").write_text("import time\nwhile True: time.sleep(0.3)\n", encoding="utf-8")
dead = subprocess.Popen([sys.executable, str(src)])
time.sleep(0.4)
reap.record("坐着的", dead.pid, exe=sys.executable)
rt.ctrl_break = lambda pid: False
done = reap.sweep(timeout=2.0)
rt.ctrl_break = _orig_break
chk("壳外还活着的引擎也被收走", [d["name"] for d in done] == ["坐着的"], str(done))
dead.poll()
chk("它确实退出了", dead.returncode is not None, str(dead.returncode))

print("\n— 只带自己人 —")
for f in (TMP / "data" / "run").glob("*.pid"):
    f.unlink()
stranger = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
time.sleep(0.4)
done = reap.sweep(timeout=1.0)
chk("账上一片空时不乱杀（别人的进程与我无关）", done == [] and stranger.poll() is None, str(done))
stranger.kill()
stranger.wait(timeout=10)

fails = checks.count(False)
print(f"\n{len(checks) - fails}/{len(checks)} 通过")
sys.exit(1 if fails else 0)
