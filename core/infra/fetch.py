# -*- coding: utf-8 -*-
"""统一下载门面（S7m-2c-12）：Halm 里所有「把文件从网上拿下来」都过这里。

**为什么要门面**
    2c-1 起，引擎包由 `engine/downloader.py` 下——那份是 FreeDL `dlfile.py` 的
    同源精简版（多线程 Range + 续传 + sha256，见那边的模块注释）。但它当初只为
    「装引擎 release」写：服务器不认 Range 就一律 Unsupported，直接判死。
    GitHub 资产认 Range，镜像站 / 部分 CDN / HuggingFace 的 redirect 链不一定认。
    以后还要下别的：模型权重、Python 分发包、ComfyUI 源码 zip。每处各写一份
    重试与兜底，迟早长出三套半吊子。

**四级腿，逐级降级**（前一级全试失败才走下一级）
    1) ranges   多线程 Range（`engine.downloader`）——快、能续传、带 sha256
    2) mirrors  同一级循环里的后续地址（调用方给的顺序，`release.urls_for` 那套）
    3) simple   单连接 urllib 流式落盘——服务器不认 Range 时唯一能走的路
    4) curl     系统 curl.exe -L——urllib 被 TLS / 代理 / 403 卡死时的最后一条

    1、2 是同一个循环；3、4 才是真降级。每一级成功都要过 sha256，不过就当失败
    继续降级（脏文件先删掉，绝不让它带着错误内容留在盘上）。

**对 FreeDL 的关系**
    FreeDL 已经整个内置在壳里（代码 `mcp/freedl/app/`、数据 `data/freedl/`、
    内核 `engines/freedl/tools/`），它自己那套 HTTP 队列服务给「用户可见的下载」
    用（视频、模型、网盘）。这个门面是给「壳内部动作」用的（装引擎、装环境、
    拉权重）：不进用户的下载列表、不排 FreeDL 的队列、但要 sha256 与原子落盘。
    两边的传输内核同源，不存在第三套下载器。

**落盘规矩**（沿用 FreeDL，别手滑）
    数据只进 `dest + .part`，校验通过才 `os.replace` 到 `dest`；任何失败路径都不
    产出半零文件当成品。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import urllib.parse
import urllib.request

from core.infra.engine import downloader as _dl

UA = _dl.UA
_NO_WINDOW = 0
if os.name == "nt":
    _NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class LegError(Exception):
    """某一级腿失败（换下一级）。"""


def _tick(on_tick, done, total, speed, segs=None):
    if not on_tick:
        return
    try:
        on_tick(done, total, speed, segs)
    except Exception:                    # silent-ok: 进度回调抛异常不该把下载带崩
        pass


def _drop(path):
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:                      # silent-ok: 清脏文件失败，下次覆盖写，不影响正确性
        pass


def _ok_sha(dest, sha256):
    """校验；返回 (ok, detail)。没给 sha256 就当通过。"""
    if not sha256:
        return True, ""
    v = _dl.verify_sha256(dest, sha256)
    if v is None:
        return True, "sha256 读不出来，跳过校验"
    return bool(v), ("sha256 不匹配" if v is False else "")


def _simple(url, dest, on_tick=None, stop_event=None, timeout=30, proxy=None) -> str:
    """单连接流式下载（服务器不认 Range 时走这条）。返回最终地址。"""
    part = dest + ".simple.part"
    _drop(part)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        from core.infra import tls
        with tls.opener(proxy).open(req, timeout=timeout) as r:
            final = r.geturl() or url
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            last_t, last_d = time.time(), 0
            with open(part, "wb") as f:
                while True:
                    if stop_event is not None and stop_event.is_set():
                        raise LegError("已停止")
                    b = r.read(256 * 1024)
                    if not b:
                        break
                    f.write(b)
                    done += len(b)
                    now = time.time()
                    if now - last_t >= 0.35:
                        _tick(on_tick, done, total, (done - last_d) / max(1e-6, now - last_t))
                        last_t, last_d = now, done
    except LegError:
        _drop(part)
        raise
    except Exception as e:
        _drop(part)
        raise LegError("单连接下载失败: %s" % e)
    if total and done != total:
        _drop(part)
        raise LegError("单连接没下完: %d/%d" % (done, total))
    _tick(on_tick, done, total or done, 0)
    os.replace(part, dest)
    return final


def _curl(url, dest, stop_event=None, timeout=30, proxy=None) -> str:
    """系统 curl 兜底。返回最终地址（curl 会跟跳，地址就不细追了）。"""
    exe = shutil.which("curl") or os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
    if not os.path.isfile(exe):
        raise LegError("这台机器上没有 curl")
    part = dest + ".curl.part"
    _drop(part)
    cmd = [exe, "-L", "--fail", "--silent", "--show-error",
           "--retry", "2", "--max-time", str(max(60, int(timeout) * 10)),
           "-A", UA]
    if proxy:
        cmd += ["-x", str(proxy)]
    cmd += ["-o", part, url]
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             creationflags=_NO_WINDOW)
    except OSError as e:
        raise LegError("起不来 curl: %s" % e)
    while p.poll() is None:
        if stop_event is not None and stop_event.is_set():
            try:
                p.kill()
            except OSError:              # silent-ok: 已经退出就没什么可杀
                pass
            _drop(part)
            raise LegError("已停止")
        time.sleep(0.2)
    err = (p.stderr.read() or b"").decode("utf-8", "replace").strip()
    if p.returncode != 0 or not os.path.isfile(part):
        _drop(part)
        raise LegError("curl 退出码 %s%s" % (p.returncode, ("：" + err[:160]) if err else ""))
    os.replace(part, dest)
    return url


def get(urls, dest, sha256=None, threads=8, on_tick=None, stop_event=None,
        timeout=30, allow_simple=True, allow_curl=True, expect_size=None,
        proxy=None):
    """按序列把文件下到 dest。返回 (ok, detail)。

    ok=True 表示 dest 已就位，且（给了 sha256 / expect_size 时）校验通过。
    detail 在成功时是命中的那条地址或腿名，失败时是人话原因串。
    `proxy` 给 `http://host:port` 时四条腿都强制走它（引擎下载接自备代理用）。
    """
    urls = [u for u in (urls or []) if u]
    if not urls:
        return False, "没有可用的下载源"
    if os.path.isfile(dest):
        if sha256 and _ok_sha(dest, sha256)[0]:
            return True, "已有且校验通过"
        if not sha256 and expect_size and os.path.getsize(dest) == int(expect_size):
            return True, "已有且大小相符"
        _drop(dest)                     # 现有这份不合格（或没校验依据）：删了重下

    notes = []
    bad = set()          # 内容确定是错的地址：换腿重下同一份字节没意义，跳过
    # #42：把「这次拿哪套证书在验」写进 notes 的第一条。排障时最想知道的就是这个数：
    # 精简 Windows 只有 17 张，壳内 ca 包 113 张——同一个镜像在不同机器上表现完全不同。
    try:
        from core.infra import tls as _tls
        notes.append("证书池：%s" % _tls.why())
    except Exception:                    # silent-ok: 拿不到证书池信息不影响下载
        pass

    def _note_fail(url, err) -> None:
        """失败原因归类入 notes：证书链、停滞、其它，三种在界面上要说不同的话。"""
        name = urllib.parse.urlsplit(url).hostname or url
        if isinstance(err, _dl.CertUntrusted):
            notes.append("%s 证书链不可用，已跳过（%s）" % (name, err))
        elif isinstance(err, _dl.Stalled):
            notes.append("%s %s" % (name, err))
        else:
            notes.append("%s: %s" % (url, err))

    # ── 一级 + 二级：多线程 Range，按 urls 顺序换地址 ──────────────
    for url in urls:
        try:
            fd = _dl.FileDownloader(url, dest, threads=threads, on_tick=on_tick,
                                    stop_event=stop_event, timeout=timeout,
                                    proxy=proxy)
            if not fd.run():
                return False, "已停止"
            ok, why = _ok_sha(dest, sha256)
            if not ok:
                _drop(dest)
                bad.add(url)                 # 字节已完整，只是内容不对：别换腿重来了
                notes.append("%s %s" % (url, why))
                continue
            if expect_size and os.path.getsize(dest) != int(expect_size):
                got = os.path.getsize(dest)
                _drop(dest)
                notes.append("%s 大小不符 %d/%s" % (url, got, expect_size))
                continue
            return True, url
        except _dl.Unsupported as e:
            _note_fail(url, e)
        except Exception as e:
            _note_fail(url, e)

    # ── 三级：单连接（不认 Range 的服务器） ────────────────────────
    if allow_simple and not (stop_event is not None and stop_event.is_set()):
        for url in urls:
            if url in bad:
                continue
            try:
                _name = _simple(url, dest, on_tick=on_tick, stop_event=stop_event,
                                timeout=timeout, proxy=proxy)
                ok, why = _ok_sha(dest, sha256)
                if not ok:
                    _drop(dest)
                    bad.add(url)
                    notes.append("%s 单连接 %s" % (url, why))
                    continue
                if expect_size and os.path.getsize(dest) != int(expect_size):
                    _drop(dest)
                    notes.append("%s 单连接大小不符" % url)
                    continue
                return True, "%s（单连接）" % _name
            except LegError as e:
                notes.append("%s 单连接: %s" % (url, e))

    # ── 四级：curl（urllib 被 TLS/代理/403 卡死时） ────────────────
    if allow_curl and not (stop_event is not None and stop_event.is_set()):
        for url in urls:
            if url in bad:
                continue
            try:
                _curl(url, dest, stop_event=stop_event, timeout=timeout, proxy=proxy)
                ok, why = _ok_sha(dest, sha256)
                if not ok:
                    _drop(dest)
                    notes.append("%s curl %s" % (url, why))
                    continue
                if expect_size and os.path.getsize(dest) != int(expect_size):
                    _drop(dest)
                    notes.append("%s curl 大小不符" % url)
                    continue
                return True, "%s（curl 兜底）" % url
            except LegError as e:
                notes.append("%s curl: %s" % (url, e))

    if stop_event is not None and stop_event.is_set():
        return False, "已停止"
    return False, ("；".join(notes[-4:]) or "全部下载方式都没成功")


def get_many(items, threads=8, on_progress=None, stop_event=None, timeout=30):
    """一串 {urls,dest,sha256,size} 依次下。返回 [(ok, dest, detail)]。

    总进度按 size 加权（release.install 里那套 tick 就是自己算的；这里给不想
    自己算的调用方一份现成的）。
    """
    items = list(items or [])
    total = sum(int(it.get("size") or 0) for it in items)
    base = 0
    out = []
    for it in items:
        size = int(it.get("size") or 0)

        def tick(done, _tot, speed, segs, _b=base):
            if on_progress:
                try:
                    on_progress(_b + int(done or 0), total, float(speed or 0), segs)
                except Exception:        # silent-ok: 进度回调异常不打断整批
                    pass

        tick(0, size, 0)
        ok, detail = get(it.get("urls"), it["dest"], sha256=it.get("sha256"),
                         threads=threads, on_tick=tick, stop_event=stop_event,
                         timeout=timeout, expect_size=it.get("size"))
        out.append((ok, it["dest"], detail))
        if not ok:
            return out
        base += size
        tick(size, size, 0)
    return out
