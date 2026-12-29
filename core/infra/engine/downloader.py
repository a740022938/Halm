# -*- coding: utf-8 -*-
"""引擎运行时下载器（S7m-2c-1）。

下载引擎 release 包（llama.cpp / sd-server 等），带多连接 Range 加速、
断点续传、sha256 校验与镜像回退，最后解压到 engines/<name>/<tag>-<variant>/。

下载原语照搬自 FreeDL（github a740022938/freedl）的 dlfile.FileDownloader 与
hf.sha256_of/verify_file —— 那是用户自己写的、实测吃满带宽的下载器；本模块只
保留引擎下载需要的那一部分（单文件直链 + 校验 + 解压），去掉 HF/ModelScope
仓库解析、迅雷、yt-dlp、hf_token 等无关面。若将来 FreeDL 反过来改用这份共享
原语，可反向去重。

安全设计（沿用 FreeDL 的规矩，注释里写明「踩过坑」的地方别手滑）：
  - 数据始终写进 dest.part，成功后原子改名成 dest，绝不产出半零文件；
  - 断点续传只认 state 文件（size + chunk 都一致才续），不拿文件大小当进度
    （预分配会让 .part 先变成全尺寸，把全零文件误判成已下完）；
  - sha256 不匹配算下载失败，由调用方决定换镜像重下。
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import ssl
import threading
import time
import urllib.parse
import urllib.request
import zipfile

STATE_SUFFIX = ".engine-state.json"
READ_SIZE = 1024 * 1024          # 单次 Range 请求 1MB，减少重连/握手
MAX_READ_SIZE = 2 * 1024 * 1024
MIN_READ_SIZE = 128 * 1024
RETRIES = 6

UA = "Halm/1.0 (engine-manager)"


class Unsupported(Exception):
    """服务器不支持 Range / 拿不到大小，调用方应换镜像或放弃。"""


def _headers(extra=None):
    h = {"User-Agent": UA}
    if extra:
        h.update(extra)
    return h


def _proxy_active(url):
    """有系统/环境代理时继续走 urllib，保持原来的代理行为。"""
    try:
        proxies = urllib.request.getproxies()
        scheme = urllib.parse.urlsplit(url).scheme.lower()
        if not proxies.get(scheme):
            return False
        host = urllib.parse.urlsplit(url).hostname or ""
        return not urllib.request.proxy_bypass(host)
    except Exception:                    # silent-ok: 代理探测失败按无代理处理
        return False


class _RangeClient(object):
    """单个工作线程内复用的 HTTP(S) 连接。

    支持重定向缓存（只跟一次）和断线重连；遇到 403/404/410 会丢掉缓存的
    最终地址，重新从原始链接走一次（应对签名链接过期）。
    """

    def __init__(self, url, headers, timeout):
        self.url = url
        self.headers = headers
        self.timeout = timeout
        self.conn = None
        self.conn_url = ""
        self.path = ""
        self.final_url = ""

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:            # silent-ok: 连接关闭失败无可补救
                pass
        self.conn = None
        self.conn_url = ""

    def _connect(self, url):
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("不支持的地址: %s" % url)
        port = u.port or (443 if u.scheme == "https" else 80)
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        if u.scheme == "https":
            ctx = ssl.create_default_context()
            self.conn = http.client.HTTPSConnection(u.hostname, port,
                                                    timeout=self.timeout, context=ctx)
        else:
            self.conn = http.client.HTTPConnection(u.hostname, port, timeout=self.timeout)
        self.conn_url = url
        self.path = path

    def get(self, pos, end):
        """返回状态为 206 的响应；连接坏了由调用方重试。"""
        url = self.final_url or self.url
        retried = False
        for _ in range(6):
            if self.conn is None or self.conn_url != url:
                self.close()
                self._connect(url)
            h = _headers(self.headers)
            h["Range"] = "bytes=%d-%d" % (pos, end)
            try:
                self.conn.request("GET", self.path, headers=h)
                r = self.conn.getresponse()
            except Exception:
                self.close()
                raise

            if r.status in (301, 302, 303, 307, 308):
                loc = r.getheader("Location") or ""
                try:
                    r.read()
                except Exception:        # silent-ok: 丢弃重定向响应体失败不影响跟跳
                    pass
                if r.will_close:
                    self.close()
                if not loc:
                    raise Exception("重定向缺少 Location")
                url = urllib.parse.urljoin(url, loc)
                self.final_url = url
                continue

            if r.status != 206:
                try:
                    r.read()
                except Exception:        # silent-ok: 丢弃非 206 响应体失败不影响判定
                    pass
                if r.will_close:
                    self.close()
                if r.status in (403, 404, 410) and self.final_url and not retried:
                    # 签名地址过期：回到原始链接重新拿一次跳转
                    self.final_url = ""
                    url = self.url
                    retried = True
                    continue
                raise Exception("HTTP %d（未按 Range 返回）" % r.status)
            return r
        raise Exception("重定向过多")


def probe(url, headers=None, timeout=25):
    """返回 (size, ranges_ok)。

    优先用 bytes=0-0 的 Range GET：很多 CDN 在 HEAD 响应里不写 Accept-Ranges，
    只看那个头会误判成「不支持分段」，白白回退到单连接。真正发一次 0-0 最可靠。
    """
    hdr = _headers(headers)
    h2 = dict(hdr)
    h2["Range"] = "bytes=0-0"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=h2), timeout=timeout) as r:
            cr = r.headers.get("Content-Range") or ""
            m = re.search(r"/(\d+)", cr)
            total = int(m.group(1)) if m else 0
            if getattr(r, "status", 200) == 206 and total > 1:
                return total, True
            cl = int(r.headers.get("Content-Length") or 0)
            if cl > 1 and not total:
                size = _probe_head(url, hdr, timeout)
                return (size or cl), False
            return (total or cl), False
    except Unsupported:
        raise
    except Exception:                    # silent-ok: 探测失败回退 HEAD，最坏拿不到大小
        pass
    size = _probe_head(url, hdr, timeout)
    if size > 0:
        return size, False
    raise Unsupported("探测失败：拿不到文件大小")


def _probe_head(url, hdr, timeout):
    try:
        req = urllib.request.Request(url, method="HEAD", headers=dict(hdr))
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return int(r.headers.get("Content-Length") or 0)
    except Exception:                    # silent-ok: HEAD 探测失败按 0，调用方放弃
        return 0


def _load_state(path, size, chunk):
    try:
        with open(path, "r", encoding="utf-8") as f:
            st = json.load(f)
        if int(st.get("size") or 0) == size and int(st.get("chunk") or 0) == chunk:
            return set(int(x) for x in (st.get("done") or []))
    except Exception:                    # silent-ok: 状态损坏/缺失时从零重下，不影响正确性
        pass
    return set()


def _save_state(path, size, done, chunk):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"size": size, "chunk": chunk, "done": sorted(done)}, f)
        os.replace(tmp, path)
    except Exception:                    # silent-ok: 状态保存失败只失去续传机会，文件仍正确
        pass


class FileDownloader(object):
    def __init__(self, url, dest, threads=8, headers=None, on_tick=None,
                 stop_event=None, timeout=30, chunk_override=None,
                 read_size=None, max_read_size=None):
        self.url = url
        self.dest = dest
        self.threads = max(1, min(32, int(threads or 8)))
        self.headers = headers or {}
        self.on_tick = on_tick or (lambda done, total, speed, segs=None: None)
        self.stop = stop_event or threading.Event()
        self.timeout = timeout
        self.chunk_override = chunk_override
        self.read_size = int(read_size or READ_SIZE)
        self.max_read_size = max(self.read_size, int(max_read_size or MAX_READ_SIZE))
        self.total = 0
        self.chunk = 0
        self.done = 0
        self.part_path = dest + ".part"
        self._last_done = 0
        self._last_t = 0.0
        self._lock = threading.Lock()
        self._errors = []
        self.chunk_progress = {}
        self.state_path = dest + STATE_SUFFIX

    def _add(self, n):
        with self._lock:
            self.done += n

    def segment_fractions(self, done_set, nchunks):
        n = max(1, min(8, self.threads))
        acc = [0.0] * n
        cnt = [0] * n
        with self._lock:
            for i in range(nchunks):
                if i in done_set:
                    f = 1.0
                else:
                    clen = min(self.chunk, self.total - i * self.chunk)
                    f = min(1.0, self.chunk_progress.get(i, 0) / clen) if clen else 1.0
                s = min(n - 1, int(i * n / nchunks))
                acc[s] += f
                cnt[s] += 1
        return [acc[k] / max(1, cnt[k]) for k in range(n)]

    def _fetch(self, client, pos, end):
        if client is None:
            h = _headers(self.headers)
            h["Range"] = "bytes=%d-%d" % (pos, end)
            with urllib.request.urlopen(
                    urllib.request.Request(self.url, headers=h),
                    timeout=self.timeout) as r:
                if getattr(r, "status", 200) != 206:
                    raise Exception("HTTP %d（未按 Range 返回）" % r.status)
                return r.read()
        r = client.get(pos, end)
        try:
            return r.read()
        finally:
            if r.will_close:
                client.close()

    def _chunk_worker(self, idx, start, end, done_set, client=None):
        pos = start
        f = None
        read_size = self.read_size
        good = 0
        try:
            f = open(self.part_path, "r+b")
            while pos <= end:
                if self.stop.is_set():
                    return
                e = min(pos + read_size - 1, end)
                data = None
                last = None
                for attempt in range(RETRIES):
                    if self.stop.is_set():
                        return
                    try:
                        data = self._fetch(client, pos, e)
                        break
                    except Exception as ex:
                        last = ex
                        if self.stop.is_set():
                            return
                        time.sleep(min(5.0, 0.6 * (attempt + 1)))
                        read_size = max(MIN_READ_SIZE, read_size // 2)
                        e = min(pos + read_size - 1, end)
                if data is None:
                    raise last or Exception("请求失败")
                data = data[:e - pos + 1]
                if not data:
                    raise Exception("连接提前结束")
                f.seek(pos)
                f.write(data)
                self._add(len(data))
                pos += len(data)
                with self._lock:
                    self.chunk_progress[idx] = pos - start
                good += 1
                if good >= 4 and read_size < self.max_read_size:
                    read_size = min(self.max_read_size, read_size * 2)
                    good = 0
        except Exception as ex:
            with self._lock:
                self._errors.append("chunk %d: %s" % (idx, ex))
            return
        finally:
            if f:
                try:
                    f.close()
                except Exception:        # silent-ok: 文件关闭失败无可补救
                    pass
        with self._lock:
            done_set.add(idx)
            _save_state(self.state_path, self.total, done_set, self.chunk)

    def run(self):
        """阻塞执行；返回 True 完成 / False 被停止。失败抛 Unsupported。"""
        size, ranges = probe(self.url, self.headers, self.timeout)
        if not ranges or size <= 0:
            raise Unsupported("服务器不支持 Range 或没有文件大小")
        self.total = size
        os.makedirs(os.path.dirname(os.path.abspath(self.dest)), exist_ok=True)

        part = self.dest + ".part"
        self.part_path = part
        if (os.path.exists(self.dest) and not os.path.exists(self.state_path)
                and os.path.getsize(self.dest) == size):
            return True

        if self.chunk_override:
            chunk = int(self.chunk_override)
            chunk = min(chunk, max(2 * 1024 * 1024, size // max(1, self.threads)))
        else:
            chunk = size // (self.threads * 4) or size
        chunk = max(2 * 1024 * 1024, min(64 * 1024 * 1024, chunk))
        self.chunk = chunk
        nchunks = (size + chunk - 1) // chunk

        def chunk_len(i):
            return min(chunk, size - i * chunk)

        done_set = _load_state(self.state_path, size, chunk)

        if not os.path.exists(part) or os.path.getsize(part) != size:
            with open(part, "r+b" if os.path.exists(part) else "w+b") as f:
                f.truncate(size)

        with self._lock:
            self.done = sum(chunk_len(i) for i in done_set if i < nchunks)
        self._last_done = self.done
        self._last_t = time.time()

        def run_round(missing):
            queue = list(missing)
            qlock = threading.Lock()

            def take():
                with qlock:
                    return queue.pop() if queue else None

            def worker():
                client = None if _proxy_active(self.url) else _RangeClient(
                    self.url, self.headers, self.timeout)
                try:
                    while not self.stop.is_set():
                        idx = take()
                        if idx is None:
                            return
                        start = idx * chunk
                        end = min(start + chunk, size) - 1
                        self._chunk_worker(idx, start, end, done_set, client)
                finally:
                    if client:
                        client.close()

            nworkers = max(1, min(self.threads, len(queue)))
            threads = [threading.Thread(target=worker, daemon=True)
                       for _ in range(nworkers)]
            for t in threads:
                t.start()
            while any(t.is_alive() for t in threads):
                time.sleep(0.35)
                now = time.time()
                with self._lock:
                    d = self.done
                dt = now - self._last_t
                speed = (d - self._last_done) / dt if dt > 0.15 else 0
                if dt > 0.3:
                    self._last_done, self._last_t = d, now
                try:
                    segs = self.segment_fractions(done_set, nchunks)
                    self.on_tick(d, size, speed, segs)
                except Exception:        # silent-ok: 进度回调异常不打断下载
                    pass
                if self.stop.is_set():
                    for t2 in threads:
                        t2.join(timeout=2)
                    break
            for t in threads:
                t.join(timeout=5)

        for round_ in range(3):
            missing = [i for i in range(nchunks) if i not in done_set]
            if not missing or self.stop.is_set():
                break
            if round_ > 0:
                with self._lock:
                    del self._errors[:]
                time.sleep(1.5)
            run_round(missing)

        _save_state(self.state_path, size, done_set, chunk)
        if self.stop.is_set():
            return False
        with self._lock:
            d = self.done
            errs = list(self._errors)
        if errs:
            raise Unsupported("分块下载失败: %s" % errs[0])
        if d < size:
            raise Unsupported("未下完: %d/%d" % (d, size))
        try:
            if os.path.getsize(part) != size:
                raise Unsupported("文件大小校验失败")
            os.replace(part, self.dest)
            os.remove(self.state_path)
        except OSError as e:
            raise Unsupported("收尾失败: %s" % e)
        return True


def sha256_of(path, chunk=4 * 1024 * 1024, progress=None):
    h = hashlib.sha256()
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
            done += len(b)
            if progress:
                try:
                    progress(done, total)
                except Exception:        # silent-ok: 进度回调异常不影响校验
                    pass
    return h.hexdigest()


def verify_sha256(path, expect, progress=None):
    """比对 sha256；expect 为空或文件不存在返回 None（无法校验）。"""
    if not expect or not os.path.isfile(path):
        return None
    try:
        return sha256_of(path, progress=progress) == str(expect).lower()
    except Exception:
        return None


def download_engine(urls, dest, sha256=None, threads=8, on_tick=None,
                    stop_event=None, timeout=30):
    """按顺序试 urls（镜像回退），下载到 dest 并校验 sha256。

    返回 (ok, detail)。ok=True 表示 dest 已就位且（给了 sha256 时）校验通过。
    """
    errors = []
    for url in urls or []:
        try:
            fd = FileDownloader(url, dest, threads=threads, on_tick=on_tick,
                                stop_event=stop_event, timeout=timeout)
            if not fd.run():
                return False, "已停止"
            if sha256:
                v = verify_sha256(dest, sha256)
                if v is False:
                    try:
                        os.remove(dest)
                    except OSError:      # silent-ok: 清脏文件失败，下次覆盖，不影响正确性
                        pass
                    errors.append("%s sha256 不匹配" % url)
                    continue
            return True, url
        except Unsupported as e:
            errors.append("%s: %s" % (url, e))
            continue
        except Exception as e:
            errors.append("%s: %s" % (url, e))
            continue
    return False, ("；".join(errors) or "没有可用的下载源")


def extract_zip(zip_path, dest_dir):
    """解压 zip 到 dest_dir（先解到临时名再原子改名，避免半截目录）。"""
    os.makedirs(os.path.dirname(os.path.abspath(dest_dir)), exist_ok=True)
    tmp = dest_dir + ".tmp"
    if os.path.exists(tmp):
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp)
    if os.path.exists(dest_dir):
        shutil.rmtree(dest_dir, ignore_errors=True)
    os.replace(tmp, dest_dir)
