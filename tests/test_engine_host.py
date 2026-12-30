"""引擎宿主测试（S7m-2c-5）：句柄归进程，不归页面。

验四件事：
    1. 清单里每台都挂成 Service，order 按 registry 的依赖拓扑（没依赖就名字序）；
    2. 起 / 停 / 计时 / 活着 四件事在 host 上说得清（起不来给 Booted 回执，不抛）；
    3. 单例：`instance()` 两次拿到同一台，`reset()` 之后换新的；
    4. **页面关了引擎还在**——这是这一刀真正要证明的东西（2c-3 时关页=关模型）。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_engine_host.py
"""
import json
import os
import socket
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine.host import EngineHost  # noqa: E402
from core.infra.engine.manager import EngineManager  # noqa: E402
from core.infra.engine.registry import Registry  # noqa: E402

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


tmp = Path(tempfile.mkdtemp(prefix="enghost-"))
(tmp / "manifests").mkdir(parents=True, exist_ok=True)
port = free_port()

script = tmp / "fake_server.py"
script.write_text(
    "import sys\n"
    "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
    "print('fake server up', flush=True)\n"
    "class H(BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n"
    "        if self.path == '/health':\n"
    "            self.send_response(200); self.end_headers(); self.wfile.write(b'ok')\n"
    "        else:\n"
    "            self.send_response(404); self.end_headers()\n"
    "    def log_message(self, *a): pass\n"
    f"HTTPServer(('127.0.0.1', {port}), H).serve_forever()\n",
    encoding="utf-8")

# 两台：一台起得来（真 python 假引擎），一台 exe 根本不在（起不来）
(tmp / "manifests" / "fake-llm.json").write_text(json.dumps({
    "name": "fake-llm", "label": "假大模型", "kind": "llm",
    "exe": sys.executable,
    "args": [str(script), str(port)],
    "port": port, "health": "/health",
}), encoding="utf-8")
(tmp / "manifests" / "ghost.json").write_text(json.dumps({
    "name": "ghost", "label": "没装的引擎", "kind": "image",
    "exe": str(tmp / "nope" / "ghost.exe"),
    "port": free_port(), "health": "/health",
}), encoding="utf-8")

mgr = EngineManager(root=tmp / "engines")
reg = Registry(tmp / "manifests").load(root=tmp, models=tmp / "models")
host = EngineHost(manager=mgr, registry=reg)
host.process("fake-llm").log_dir = tmp / "logs"

print("\n— 登记 —")
chk("两台都挂进宿主", host.names() == ["fake-llm", "ghost"], host.names())
chk("has() 认得自管引擎", host.has("fake-llm") and not host.has("没有这台"))
chk("刚开始没有一台在跑", host.running() == [], host.running())
chk("没起过就没有计时", host.uptime("fake-llm") == 0 and host.started_at("fake-llm") is None)

print("\n— 起不来的那台给回执，不抛 —")
r = host.start("ghost")
chk("起不来：回执是失败", r.ok is False, str(r))
chk("起不来：原因写了人话", "没有可用" in r.error or "server_path" in r.error, r.error)
chk("起不来：不进运行名单", host.running() == [])

print("\n— 起 / 探活 / 停 —")
r = host.start("fake-llm")
chk("起得来：回执成功", r.ok is True, str(r))
chk("起得来：进程活着", host.alive("fake-llm"))
chk("起得来：计时开始走", host.uptime("fake-llm") > 0)
chk("起得来：进运行名单", host.running() == ["fake-llm"], host.running())
ready = False
for _ in range(30):
    if host.sup.get("fake-llm").healthy():
        ready = True
        break
    time.sleep(0.2)
chk("端口探活到就绪", ready, f"port={port}")

print("\n— 输出落盘：起不来那天得有人话（2c-7）—")
lines = []
for _ in range(20):
    lines = host.tail("fake-llm")
    if any("fake server up" in ln for ln in lines):
        break
    time.sleep(0.2)
chk("引擎输出落进日志文件", any("fake server up" in ln for ln in lines), lines)
chk("日志里也记了起它的那条命令", any("fake_server.py" in ln for ln in lines), lines)

print("\n— 模型目录只认一个来源（真装 llama.cpp 时踩的坑）—")
from core.infra import config                                   # noqa: E402
mine = tmp / "my-models"
h2 = EngineHost(manager=EngineManager(root=tmp / "engines2"), models=str(mine))
e2 = h2.reg.get("llama-server") if h2.reg is not None else None
chk("host 给的 models 成了唯一模型根",
    [str(r) for r in h2.roots] == [str(mine)], h2.roots)
chk("清单里的模型改成可选参数（2c-9，不再硬写 -m）",
    e2 is not None and any(p.type == "model" and p.arg == "-m" for p in e2.manifest.params),
    e2.manifest.args if e2 is not None else None)
want = config.load().get("models_dir") or config.DEFAULTS["models_dir"]
h3 = EngineHost(manager=EngineManager(root=tmp / "engines3"))
chk("不传 models 时跟配置里的一致", h3.models == str(want), h3.models)

print("\n— 页面关掉，引擎还在（这一刀的正题）—")
from PySide6.QtWidgets import QApplication                     # noqa: E402
from ui.dialogs.engine_center import EngineCenter              # noqa: E402

app = QApplication([])
ec = EngineCenter({"models_dir": str(tmp / "models"), "launchers": []}, None,
                  on_switch=None, manager=mgr, host=host)
chk("页面认得出这台在跑", host.alive("fake-llm"))
ec.shutdown()
chk("关页之后进程还活着", host.alive("fake-llm"))
chk("关页之后计时还在走", host.uptime("fake-llm") > 0)
ec.close()

EngineHost.reset()
ec2 = EngineCenter({"models_dir": str(mine), "launchers": []}, None, on_switch=None)
e3 = ec2.host.reg.get("llama-server") if ec2.host.reg is not None else None
chk("页面不传 manager 时，页面给的 models_dir 也一路到宿主",
    ec2.host is not None and [str(r) for r in ec2.host.roots] == [str(mine)],
    getattr(ec2.host, "roots", None))
ec2.shutdown()
ec2.close()
EngineHost.reset()

print("\n— 停与散伙 —")
host.stop("fake-llm")
time.sleep(0.3)
chk("stop 之后进程退了", not host.alive("fake-llm"))
chk("stop 之后计时清零", host.uptime("fake-llm") == 0)
chk("stop 之后不在运行名单", host.running() == [])

host.start("fake-llm")
names = host.shutdown()
chk("shutdown 把登记过的都收走", sorted(names) == ["fake-llm", "ghost"], names)
chk("shutdown 逆序关（后登记的先走）", names[0] == "ghost", names)
chk("shutdown 之后句柄清空", host._procs == {})
chk("shutdown 之后进程退了", host.running() == [])

print("\n— 单例 —")
a = EngineHost.instance()
b = EngineHost.instance()
chk("instance() 两次是同一台", a is b)
EngineHost.reset()
c = EngineHost.instance()
chk("reset() 之后换新的", c is not a)

print()
ok = all(checks)
print(f"引擎宿主测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
sys.exit(0 if ok else 1)
