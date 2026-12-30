"""网络探测的回归：解析 / 端口通 / 端口拒 / 域名坏。

全部在本机闭环，不联网、不依赖外网通不通：
  * 「通」用一个自己 bind 的监听端口证明
  * 「拒」用一个刚关掉的端口证明（关掉就没人监听，连它必然被拒）
  * 「解析失败」用一个 .invalid 域名证明（RFC 2606 保证它永远不存在）

跑法：venv\\Scripts\\python.exe tests\\test_netdiag.py
"""
from __future__ import annotations

import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.tools._framework import registry                       # noqa: E402
from core.tools._framework.loader import load_builtin           # noqa: E402

PASS = FAIL = 0
OLD_WORK = None


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


def main() -> int:
    global OLD_WORK
    load_builtin()
    OLD_WORK = registry.WORK_DIR
    registry.configure({"work_dir": str(Path.cwd())})

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    live = srv.getsockname()[1]

    # 得有东西把连接收走：只 listen 不 accept 的话，连接堆在队列里，
    # 第二、三次探测就会被拒——那是测试架子的问题，不是工具的问题。
    import threading

    def _accept_loop():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            c.close()

    threading.Thread(target=_accept_loop, daemon=True).start()

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    dead = probe.getsockname()[1]
    probe.close()

    try:
        out = registry.call("net_check", {"host": "127.0.0.1", "ports": str(live), "timeout": 2})
        ok("端口 %d：通" % live in out, "有服务在听的端口报「通」")

        out = registry.call("net_check", {"host": "127.0.0.1", "ports": str(dead), "timeout": 2})
        ok(("拒绝" in out) or ("超时" in out), "刚关掉的端口报「拒绝」（或被挡时的超时）")

        out = registry.call("net_check", {"host": "http://127.0.0.1:%d/health" % live,
                                          "timeout": 2})
        ok("端口 %d：通" % live in out, "带 http:// 和路径的写法也认，端口自动带出来")

        out = registry.call("net_check", {"host": "no-such-host.invalid", "timeout": 2})
        ok("解析失败" in out, "不存在的域名说解析失败，并给排查方向")

        out = registry.call("net_check", {"host": "127.0.0.1"})
        ok("只验了域名解析" in out, "不给端口时明说只验了解析")

        out = registry.call("net_check", {"host": "", "ports": "80"})
        ok("没给地址" in out, "空地址不硬跑")

        out = registry.call("net_check", {"host": "127.0.0.1", "ports": "abc,99999"})
        ok("只验了域名解析" in out, "非法端口全部过滤掉，退化成只解析")
    finally:
        srv.close()
        registry.configure({"work_dir": str(OLD_WORK)})

    print("\n" + "=" * 46)
    print(f"  PASS {PASS}   FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())


