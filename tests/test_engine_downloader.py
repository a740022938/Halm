# -*- coding: utf-8 -*-
"""引擎下载器（S7m-2c-1）：下载 / 校验 / 镜像回退 / 续传 / 解压。"""
import hashlib
import http.server
import os
import re
import shutil
import sys
import threading
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine import downloader  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


DATA = b"0123456789abcdef" * 262144      # 4 MiB
SHA = hashlib.sha256(DATA).hexdigest()


class _H(http.server.BaseHTTPRequestHandler):
    """本地 Range 服务：按 Range 回 206，也记录命中的 Range 头（测续传）。"""
    hits = []

    def do_GET(self):                        # noqa: N802
        data = self.server.data
        rng = self.headers.get("Range") or ""
        if rng:
            self.hits.append(rng)
            m = re.match(r"bytes=(\d+)-(\d+)?", rng)
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else len(data) - 1
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, len(data)))
            body = data[start:end + 1]
        else:
            self.send_response(200)
            body = data
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):               # 测试里别刷屏
        pass


def _serve(data, port):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), _H)
    srv.data = data
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    work = ROOT / "data" / "engine-dl-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    # ── 1. 下载 + sha256 校验（多连接 Range） ──────────────
    srv = _serve(DATA, 8795)
    try:
        _H.hits.clear()
        dest = work / "a.bin"
        ok, detail = downloader.download_engine(
            ["http://127.0.0.1:8795/a.bin"], str(dest), sha256=SHA, threads=4)
        check("下载并校验通过", ok and dest.exists(), detail)
        check("内容一致", dest.read_bytes() == DATA)
        check("确实走了分段", any("bytes=" in h for h in _H.hits))
        check("不留 .part/.state", not os.path.exists(str(dest) + ".part")
              and not os.path.exists(str(dest) + downloader.STATE_SUFFIX))

        # ── 2. sha256 不匹配 → 失败且清掉脏文件 ──────────────
        dest2 = work / "b.bin"
        ok, detail = downloader.download_engine(
            ["http://127.0.0.1:8795/a.bin"], str(dest2), sha256="0" * 64, threads=4)
        check("sha256 不匹配判失败", not ok and "sha256" in detail, detail)
        check("脏文件被清掉", not dest2.exists())
    finally:
        srv.shutdown()

    # ── 3. 镜像回退：第一个源 404，自动换第二个 ──────────────
    srv2 = _serve(DATA, 8796)
    try:
        dest3 = work / "c.bin"
        ok, detail = downloader.download_engine(
            ["http://127.0.0.1:8799/none", "http://127.0.0.1:8796/c.bin"],
            str(dest3), sha256=SHA, threads=4)
        check("镜像回退成功", ok and dest3.exists(), detail)
    finally:
        srv2.shutdown()

    # ── 4. 续传：预先写好「第 0 块已完成」，验证不再请求第 0 块 ──
    srv3 = _serve(DATA, 8797)
    try:
        _H.hits.clear()
        dest4 = work / "d.bin"
        part = str(dest4) + ".part"
        state = str(dest4) + downloader.STATE_SUFFIX
        # 第 0 块（前 2MB）是真实数据，第 1 块是预分配的零——正是 FreeDL 踩过的
        # 「.part 预分配全尺寸」现场，state 说 0 块已完成就必须信任它、只补第 1 块。
        with open(part, "wb") as f:
            f.write(DATA[:2 * 1024 * 1024])
            f.write(b"\x00" * (len(DATA) - 2 * 1024 * 1024))
        with open(state, "w", encoding="utf-8") as f:
            f.write('{"size": %d, "chunk": %d, "done": [0]}'
                    % (len(DATA), 2 * 1024 * 1024))
        fd = downloader.FileDownloader("http://127.0.0.1:8797/d.bin", str(dest4), threads=2)
        check("续传完成", fd.run() is True)
        check("续传后内容完整", dest4.read_bytes() == DATA)
        # probe 会发一次 bytes=0-0 探大小，那不是「重下第 0 块」；真下第 0 块必然是
        # bytes=0-N（N>0）。所以把 end>0 的第 0 块请求挑出来判。
        chunk0_fetch = [h for h in _H.hits
                        if (m := re.match(r"bytes=0-(\d+)", h)) and int(m.group(1)) > 0]
        check("第 0 块没被重下", not chunk0_fetch, chunk0_fetch[:3])
        check("第 1 块有被下", any(h.startswith("bytes=%d-" % (2 * 1024 * 1024))
                                   for h in _H.hits))
    finally:
        srv3.shutdown()

    # ── 5. state 的 size/chunk 对不上 → 整段重下（不信任脏状态） ──
    check("size 对不上就不续", downloader._load_state("", 100, 10) == set())

    # ── 6. 解压：先 tmp 再改名，覆盖旧目录 ──────────────────
    zpath = work / "pkg.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("sub/hello.txt", "hi")
    out = work / "unpacked"
    out.mkdir()
    (out / "old.txt").write_text("旧文件")
    downloader.extract_zip(str(zpath), str(out))
    check("解压成功", (out / "sub" / "hello.txt").read_text() == "hi")
    check("旧目录被原子替换", not (out / "old.txt").exists())
    check("临时目录不残留", not os.path.exists(str(out) + ".tmp"))

    shutil.rmtree(work, ignore_errors=True)
    ok = all(checks)
    print(f"\n{'全绿' if ok else '有红'}：{sum(checks)}/{len(checks)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
