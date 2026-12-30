# -*- coding: utf-8 -*-
"""统一下载门面（S7m-2c-12）：四级腿 / 降级 / sha 不吃重复流量 / 大小校验。"""
import hashlib
import http.server
import os
import re
import shutil
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import fetch  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


DATA = b"0123456789abcdef" * 65536      # 1 MiB
SHA = hashlib.sha256(DATA).hexdigest()


class _RangeOK(http.server.BaseHTTPRequestHandler):
    """认 Range 的服务（回 206）。"""
    guard = None

    def do_GET(self):                        # noqa: N802
        rng = self.headers.get("Range") or ""
        if self.server.guard is not None:
            self.server.guard.append(rng or "full")
        if rng:
            m = re.match(r"bytes=(\d+)-(\d+)?", rng)
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else len(DATA) - 1
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, len(DATA)))
            body = DATA[start:end + 1]
        else:
            self.send_response(200)
            body = DATA
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class _NoRange(_RangeOK):
    """不认 Range：有 Range 头也回整份 200（很多静态站/老 CDN 就这样）。"""

    def do_GET(self):                        # noqa: N802
        if self.server.guard is not None:
            self.server.guard.append(self.headers.get("Range") or "full")
        self.send_response(200)
        self.send_header("Content-Length", str(len(DATA)))
        self.end_headers()
        self.wfile.write(DATA)


class _Liars(_RangeOK):
    """内容错的站：Range 认，但字节全反了。"""
    BAD = b"\xff" * len(DATA)

    def do_GET(self):                        # noqa: N802
        rng = self.headers.get("Range") or ""
        if self.server.guard is not None:
            self.server.guard.append(rng or "full")
        if rng:
            m = re.match(r"bytes=(\d+)-(\d+)?", rng)
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else len(self.BAD) - 1
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, len(self.BAD)))
            body = self.BAD[start:end + 1]
        else:
            self.send_response(200)
            body = self.BAD
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _serve(handler, port, guard):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    srv.guard = guard
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    work = ROOT / "data" / "fetch-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    guard = []

    # ── 1. 认 Range：一级腿直接成 ─────────────────────────
    s1 = _serve(_RangeOK, 8811, guard)
    try:
        guard.clear()
        d = work / "a.bin"
        ok, detail = fetch.get(["http://127.0.0.1:8811/a.bin"], str(d),
                               sha256=SHA, threads=4)
        check("Range 站直接下成", ok and d.exists(), detail)
        check("内容一致", d.read_bytes() == DATA)
        check("走了分段", any(h != "full" for h in guard))
        check("不留 .part", not list(work.glob("*.part*")))
    finally:
        s1.shutdown()

    # ── 2. 不认 Range：降级单连接（这是本轮的核心新能力） ──
    s2 = _serve(_NoRange, 8812, None)
    try:
        d = work / "b.bin"
        ok, detail = fetch.get(["http://127.0.0.1:8812/b.bin"], str(d),
                               sha256=SHA, threads=4)
        check("不认 Range 也能下成", ok and d.exists(), detail)
        check("确实降级到单连接", "单连接" in detail, detail)
        check("降级后内容一致", d.read_bytes() == DATA)
        check("降级后不留 .part", not list(work.glob("*.part*")))
    finally:
        s2.shutdown()

    # ── 3. sha 不对：判失败，且不拿单连接/curl 把同一份字节重下来 ──
    s3 = _serve(_Liars, 8813, None)
    try:
        d = work / "c.bin"
        ok, detail = fetch.get(["http://127.0.0.1:8813/c.bin"], str(d),
                               sha256=SHA, threads=2)
        check("sha 不对判失败", not ok, detail)
        check("没有拿单连接重下错字节", "单连接" not in detail, detail)
        check("没有拿 curl 重下错字节", "curl" not in detail, detail)
        check("错文件没留在盘上", not d.exists())
    finally:
        s3.shutdown()

    # ── 4. 多源：第一个下不来就换第二个 ────────────────────
    s4a = _serve(_RangeOK, 8814, None)
    s4b = _serve(_RangeOK, 8815, None)
    try:
        d = work / "e.bin"
        ok, detail = fetch.get(["http://127.0.0.1:1/dead.bin",
                                "http://127.0.0.1:8815/e.bin"], str(d),
                               sha256=SHA, threads=2, timeout=5)
        check("死链换活链下成", ok, detail)
        check("命中第二个源", "8815" in detail, detail)
    finally:
        s4a.shutdown()
        s4b.shutdown()

    # ── 5. expect_size：给错大小要判失败并清掉 ──────────────
    s5 = _serve(_RangeOK, 8816, None)
    try:
        d = work / "f.bin"
        ok, detail = fetch.get(["http://127.0.0.1:8816/f.bin"], str(d),
                               expect_size=len(DATA) + 1, threads=2, allow_curl=False)
        check("大小不符判失败", not ok, detail)
        check("大小不符的脏文件清掉", not d.exists())
    finally:
        s5.shutdown()

    # ── 6. 已有且校验通过：直接复用，不重下 ─────────────────
    s6 = _serve(_RangeOK, 8817, guard)
    try:
        guard.clear()
        d = work / "g.bin"
        d.write_bytes(DATA)
        ok, detail = fetch.get(["http://127.0.0.1:8817/g.bin"], str(d), sha256=SHA)
        check("已有合格文件直接复用", ok and detail == "已有且校验通过", detail)
        check("复用没发请求", len(guard) == 0, "请求数 %d" % len(guard))
    finally:
        s6.shutdown()

    # ── 7. stop：下载中能停，不留成品 ───────────────────────
    s7 = _serve(_RangeOK, 8818, None)
    try:
        stop = threading.Event()
        stop.set()
        d = work / "h.bin"
        ok, detail = fetch.get(["http://127.0.0.1:8818/h.bin"], str(d),
                               stop_event=stop, threads=2)
        check("已停止不产出成品", (not ok) and (not d.exists()), detail)
    finally:
        s7.shutdown()

    # ── 8. 空源 ────────────────────────────────────────────
    ok, detail = fetch.get([], str(work / "i.bin"))
    check("没有源时给人话", (not ok) and ("没有可用的下载源" in detail), detail)

    total, ok_n = len(checks), sum(1 for c in checks if c)
    print(f"\n全绿：{ok_n}/{total}" if ok_n == total else f"\n有红：{total - ok_n}/{total} 失败")
    return 0 if ok_n == total else 1


if __name__ == "__main__":
    sys.exit(main())
