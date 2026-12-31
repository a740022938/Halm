"""手机服务端生命周期与「写不出去就闭嘴」（S8-5，待修 #20 / #21）。

两条都是一句话能说清、但没有测试就一定会回潮的事：

    #20  `stop()` 以前只 shutdown + server_close：对象上还挂着 `_httpd` / `_thread`，
         看着像「还开着」，重复 stop 会对已关的 server 再来一次，想在界面上显示
         「运行中 / 已停」只能靠猜。现在收口成「先摘引用、再关、线程 join 一秒」，
         另给一个 `running()` 说实话。
    #21  客户端先走（关页 / 切网 / 锁屏）会让 `wfile.write` 抛
         ConnectionAbortedError(10053)，socketserver 把整段栈打到控制台。这不是故障，
         是「对方已经不在那儿了」——整段兜住，只记一句。

**这里不靠造网络故障**：#21 用一个「一写就抛」的假 wfile 直接打 `_send`，
既确定又不吃端口时序；#20 真起真停一个服务（端口取 0 让系统分配，不占 8765）。
"""
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import config  # noqa: E402
from core.phone.server import PhoneServer, _Handler  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _cfg(port: int) -> dict:
    cfg = config.load()
    cfg = dict(cfg)
    cfg["phone"] = dict(cfg.get("phone") or {})
    cfg["phone"]["host"] = "127.0.0.1"
    cfg["phone"]["port"] = port
    return cfg


def _free_port() -> int:
    """让系统给一个空闲口。

    别用 0：`PhoneServer.__init__` 里是 `int(port or 8765)`，0 会被当成「没填」，
    于是落到真机的 8765 —— 用户正开着手机服务时这条测试就 bind 失败（偶发红最烦人）。
    """
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ---------- #20 生命周期 ----------

srv = PhoneServer(_cfg(_free_port()))      # 不跟真机的 8765 抢电话线
check("起之前 running() 为假（不靠 _httpd 猜）", srv.running() is False)
srv.start()
port = srv._httpd.server_address[1] if srv._httpd else 0
check("起之后 running() 为真", srv.running() is True, f"port={port}")
check("起之后 _httpd / _thread 都在", srv._httpd is not None and srv._thread is not None)
check("HTTP 线程名字叫 phone-http（排障时一眼认出来）",
      srv._thread.name == "phone-http", srv._thread.name)

srv.stop()
check("停之后 _httpd 被摘掉（不是留个关了的对象在旁边）", srv._httpd is None)
check("停之后 _thread 被摘掉", srv._thread is None)
check("停之后 running() 为假", srv.running() is False)

srv.stop()
check("重复 stop 不炸（以前会对已关的 server 二次 server_close）", True)
check("重复 stop 之后状态仍然干净", srv._httpd is None and srv._thread is None
      and srv.running() is False)

# 端口真放开了：关掉之后同一个口能再被 bind 上，才是真收工
import socket  # noqa: E402
try:
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", port))
    s.close()
    check("停完之后端口真放开了（能重新 bind）", True, f"port={port}")
except OSError as e:
    check("停完之后端口真放开了（能重新 bind）", False, f"{type(e).__name__}: {e}")

# ---------- #21 写不出去就闭嘴 ----------

class _DeadWfile:
    """客户端已经走了的 wfile：一写就 10053。"""

    def __init__(self):
        self.tried = 0

    def write(self, _b):
        self.tried += 1
        raise ConnectionAbortedError(10053, "远程主机强迫关闭了一个现有的连接。")


def _bare_handler():
    """绕过 BaseHTTPRequestHandler.__init__（它要真 socket），只测 _send 本身。"""
    h = object.__new__(_Handler)
    h.wfile = _DeadWfile()
    calls = []
    h.send_response = lambda *a, **k: calls.append(("status", a))
    h.send_header = lambda *a, **k: calls.append(("header", a))
    h.end_headers = lambda: calls.append(("end", ()))
    h._safe_headers = lambda: calls.append(("safe", ()))
    return h, calls


h, calls = _bare_handler()
try:
    h._send(200, b'{"ok":true}', "application/json; charset=utf-8")
    crashed = False
except BaseException as e:            # noqa: BLE001
    crashed = True
    why = f"{type(e).__name__}: {e}"
check("#21 写不出去时不往上传（不再把整段栈打穿到控制台）", not crashed, "" if not crashed else why)
check("#21 头其实已经发了（先发头再写体，顺序没变）",
      [c[0] for c in calls] == ["status", "header", "header", "header", "safe", "end"],
      str([c[0] for c in calls]))
check("#21 真的试写过（不是整段跳过）", h.wfile.tried == 1, str(h.wfile.tried))

h2, _ = _bare_handler()
class _GoodWfile:
    def __init__(self):
        self.got = b""

    def write(self, b):
        self.got += b


h2.wfile = _GoodWfile()
h2._send(200, b"hello", "text/plain; charset=utf-8")
check("#21 正常路径没被吞掉（正文照写）", h2.wfile.got == b"hello", str(h2.wfile.got))

print()
if all(checks):
    print(f"手机服务端生命周期 {len(checks)}/{len(checks)} 通过")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
