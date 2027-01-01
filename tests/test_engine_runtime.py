"""引擎运行时测试（S7m-2c-2）：真实 server_path 推导 + supervisor 起停三钩子。

验三件事：
    1. `command()` 优先级：激活指针的 server_path > manifest.exe 回退 > None（起不了）；
    2. `make_service` 把起 / 停 / 健康三钩子接进 supervisor.Service；
    3. 真起真停：用一个临时 HTTP 服务当假引擎，start → healthy → stop 全走通，
       stop 后端口空、进程退干净（这是 S7m-2c-2 要求的那次「真起真停冒烟」）。
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import engine as eng  # noqa: E402
from core.infra.engine import manifest as mf  # noqa: E402
from core.infra.engine.manager import EngineManager  # noqa: E402
from core.infra.engine.registry import Engine  # noqa: E402
from core.infra.engine.runtime import EngineProcess, attach, make_service  # noqa: E402
from core.infra.supervisor import Supervisor  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


tmp = Path(tempfile.mkdtemp(prefix="engrun-"))
mgr = EngineManager(root=tmp)
NAME = "llama"
BIN = "llama-server.exe"

# 造一个「激活指针指向真实文件」的场景：engines/llama/b13735-cuda-12.4/llama-server.exe
sp = tmp / "llama" / "b13735-cuda-12.4" / BIN
sp.parent.mkdir(parents=True, exist_ok=True)
sp.write_text("fake exe", encoding="utf-8")
mgr.activate(NAME, "b13735", "cuda-12.4", BIN)

base_manifest = {
    "name": NAME, "kind": "llm",
    "exe": str(tmp / "legacy" / "llama-server.exe"),   # 回退用的旧路径（不存在时测 None）
    "binary": BIN,
    "args": ["--port", "8686"],
    "port": 8686, "health": "/health", "stop": "kill",
}
m = mf.Manifest.loads(base_manifest, path="llama.json", root=tmp, models=tmp / "models")
eng_obj = Engine(m)

# ---------- 1. command() 优先级 ----------
proc = EngineProcess(eng_obj, manager=mgr)
cmd = proc.command()
chk("激活指针的 server_path 优先", cmd and cmd[0] == str(sp), str(cmd))
chk("args 跟在 server_path 后面", cmd and cmd[1:] == ["--port", "8686"], str(cmd))

# 没指针 → 回退 manifest.exe（造一个真实文件）
legacy = tmp / "legacy" / "llama-server.exe"
legacy.parent.mkdir(parents=True, exist_ok=True)
legacy.write_text("legacy exe", encoding="utf-8")
m2 = mf.Manifest.loads(base_manifest, path="llama2.json", root=tmp, models=tmp / "models")
proc2 = EngineProcess(Engine(m2), manager=EngineManager(root=tmp / "empty"))  # 空目录，没指针
chk("没指针回退 manifest.exe", proc2.command() and proc2.command()[0] == str(legacy),
    str(proc2.command()))

# 指针和 exe 都没有 → None
m3 = mf.Manifest.loads({**base_manifest, "exe": str(tmp / "nope.exe"), "binary": ""},
                       path="llama3.json", root=tmp, models=tmp / "models")
proc3 = EngineProcess(Engine(m3), manager=mgr)
chk("都没有就起不了（None）", proc3.command() is None)

# ---------- 2. make_service 三钩子 ----------
svc = make_service(eng_obj, manager=mgr)
chk("三钩子都接上了", callable(svc._start) and callable(svc._stop) and callable(svc._healthy))

# ---------- 3. 真起真停冒烟 ----------
port = free_port()
script = tmp / "fake_server.py"
script.write_text(
    "import sys\n"
    "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
    "class H(BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n"
    "        if self.path == '/health':\n"
    "            self.send_response(200); self.end_headers(); self.wfile.write(b'ok')\n"
    "        else:\n"
    "            self.send_response(404); self.end_headers()\n"
    "    def log_message(self, *a): pass\n"
    f"HTTPServer(('127.0.0.1', {port}), H).serve_forever()\n",
    encoding="utf-8")

fake_manifest = {
    "name": "fake-llm", "kind": "llm",
    "exe": sys.executable,
    "args": [str(script), str(port)],
    "port": port, "health": "/health", "stop": "kill",
}
fm = mf.Manifest.loads(fake_manifest, path="fake.json", root=tmp, models=tmp / "models")
fproc = EngineProcess(Engine(fm), manager=None)

fproc.start()
chk("start 之后进程活着", fproc.alive())
ready = False
for _ in range(30):
    if fproc.healthy():
        ready = True
        break
    time.sleep(0.2)
chk("healthy 探活到就绪", ready, f"port={port}")
chk("端口上真有人应答", eng.health(fm.url(), timeout=1.5).get("state") == "ok")

fproc.stop()
time.sleep(0.3)
chk("stop 之后进程退了", not fproc.alive())
chk("端口已空（探不到）", eng.health(fm.url(), timeout=1.5).get("state") != "ok")

# ---------- 4. 只认自己那条探活路径的后端（ComfyUI 那种）----------
#    真起 ComfyUI 时踩过：它既没有 /health 也没有 /v1/models，就绪标志是
#    /system_stats。拿 llama.cpp 的口径去问，服务明明起来了也判成没起。
port2 = free_port()
script2 = tmp / "comfy_like.py"
script2.write_text(
    "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
    "class H(BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n"
    "        if self.path == '/system_stats':\n"
    "            self.send_response(200); self.end_headers(); self.wfile.write(b'{}')\n"
    "        else:\n"
    "            self.send_response(404); self.end_headers()\n"
    "    def log_message(self, *a): pass\n"
    f"HTTPServer(('127.0.0.1', {port2}), H).serve_forever()\n",
    encoding="utf-8")
m_c = mf.Manifest.loads({
    "name": "comfy-like", "kind": "image", "exe": sys.executable,
    "args": [str(script2)], "port": port2, "health": "/system_stats", "stop": "kill",
}, path="comfy.json", root=tmp, models=tmp / "models")
cproc = EngineProcess(Engine(m_c), manager=None)
cproc.start()
ready2 = False
for _ in range(40):
    if cproc.healthy():
        ready2 = True
        break
    time.sleep(0.2)
chk("点名 /system_stats 的后端能被认出来", ready2, f"port={port2}")
chk("同一台换成 /health 就认不出来（证明起作用的是 path 而不是运气）",
    eng.health(m_c.url(), timeout=1.5, path="/health").get("state") != "ok")
chk("不传 path 的老口径行为不变",
    eng.health(m_c.url(), timeout=1.5).get("state") != "ok")
cproc.stop()

# ---------- 5. 要模型、可模型目录是空的（#55）----------
#    #52 之后壳不再预设权重：新机器上「装完引擎 → 点启动」会起一台不带 `-m` 的
#    llama-server——进程活着、端口应着、发一句就报错，日志里一句解释都没有。
#    这里要的是**起之前就说清楚**：缺的是模型，去哪儿拿、放哪儿。
m_nm = mf.Manifest.loads({
    "name": "no-model-llm", "kind": "llm", "exe": sys.executable,
    "args": [str(script)], "port": free_port(), "health": "/health", "stop": "kill",
    "params": [{"key": "model", "label": "模型", "type": "model", "arg": "-m",
                "default": ""}],
}, path="nm.json", root=tmp, models=tmp / "empty-models")
(tmp / "empty-models").mkdir(parents=True, exist_ok=True)
nproc = EngineProcess(Engine(m_nm), manager=None, roots=[tmp / "empty-models"])
chk("空目录：命令行里没有 -m", "-m" not in nproc.command(), nproc.command())
try:
    nproc.start()
    raised = ""
except RuntimeError as e:
    raised = str(e)
chk("空目录点启动：当场说「没有模型可跑」", "没有模型可跑" in raised, raised)
chk("并且告诉人怎么补（点卡片上的那个按钮）", "下模型" in raised or "填仓库" in raised, raised)
chk("并且说了找过哪些目录", "empty-models" in raised or "模型目录" in raised, raised)
chk("空目录这次没有真起进程", nproc.alive() is False)

# 放一份进去，命令行就该带上 -m 了（只拼命令行，不起进程）
(tmp / "empty-models" / "toy.gguf").write_bytes(b"x")
nproc2 = EngineProcess(Engine(m_nm), manager=None, roots=[tmp / "empty-models"])
cmd2 = nproc2.command()
chk("有 gguf 之后：命令行带上 -m 与那条路径",
    "-m" in cmd2 and any("toy.gguf" in a for a in cmd2), cmd2)

# 不需要模型的引擎（没有 type=model 的参数）不受这条检查影响
m_nomodel = mf.Manifest.loads({
    "name": "env-only", "kind": "image", "exe": sys.executable,
    "args": [str(script)], "port": free_port(), "health": "/health", "stop": "kill",
}, path="nom.json", root=tmp, models=tmp / "empty-models")
oproc = EngineProcess(Engine(m_nomodel), manager=None, roots=[tmp / "empty-models"])
chk("不要模型的引擎：不报「没有模型可跑」",
    oproc._missing_model(oproc.command()) == "", oproc._missing_model(oproc.command()))

ok = all(checks)
print(f"\n引擎运行时测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
sys.exit(0 if ok else 1)
