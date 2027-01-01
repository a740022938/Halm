"""壳自己的 CA 池与 TLS 上下文（#42）。

**为什么壳要自带一份 `cacert.pem`。** 壳内置的 Python（venv 里那份）在 Windows 上
只认**系统证书库**。作者本机 126 张，一切正常；但精简/离线 Windows（虚拟机那份
Win10 22H2 就是）只有 **17 张**——`gh-proxy.com` 的链是 Google Trust Services 签的，
严格校验当场 `unable to get local issuer certificate`。#41 的真根因就是这个：
镜像明明 206 零延迟可用，却被判成「连不上」，退到 `github.com` 直连（1 字节要
18~28 秒）磨了半小时。

**为什么不干脆关校验。** 那是把安全换速度。下载的是**将来要执行的 exe**，链不可信
就跳过它换下一个镜像，别默认裸奔；真要关，也得是人在诊断页上手动点、并记进日志。

三个出口：
- `cacert()`：壳内 ca 包在哪（先壳根 `assets/cacert.pem`，再 `_MEIPASS`，最后 certifi）；
- `context()`：给下载层用的 SSLContext（带 cafile；没有 ca 包就退回系统默认）；
- `opener()`：urllib 用的 opener（`_simple` 腿与探针都走它，别各写一份）。
"""
from __future__ import annotations

import os
import ssl
import sys
import urllib.request

_CACHE = {}


def _roots() -> list:
    """壳根 / 打包态的候选位置，按优先级。"""
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    out = [os.path.join(here, "assets")]
    mp = getattr(sys, "_MEIPASS", "")
    if mp:
        out.append(os.path.join(mp, "assets"))
    exe_dir = os.path.dirname(os.path.abspath(sys.executable or ""))
    if exe_dir:
        out += [os.path.join(exe_dir, "_internal", "assets"),
                os.path.join(exe_dir, "assets")]
    uniq = []
    for p in out:
        if p and p not in uniq:
            uniq.append(p)
    return uniq


def cacert() -> str:
    """壳内 ca 包的绝对路径；一个都找不到返回空串（那台机器只能靠系统库）。"""
    if "pem" in _CACHE:
        return _CACHE["pem"]
    found = ""
    for d in _roots():
        p = os.path.join(d, "cacert.pem")
        if os.path.isfile(p):
            found = p
            break
    if not found:
        try:
            import certifi                      # 源码态 venv 里本来就有
            p = certifi.where()
            if os.path.isfile(p):
                found = p
        except Exception:      # silent-ok: 没有 certifi 不是错误，退回系统库
            found = ""
    _CACHE["pem"] = found
    return found


def count_of(ctx) -> int:
    """这个上下文里有几张 CA 证书（排障时最直观的那个数）。"""
    try:
        return len(ctx.get_ca_certs())
    except Exception:          # silent-ok: 老 OpenSSL 可能不支持，返回 0 表示问不出来
        return 0


def context():
    """下载层共用的 SSLContext（带 cafile）。加载失败退回系统默认，并把原因留痕。"""
    if "ctx" in _CACHE:
        return _CACHE["ctx"]
    pem = cacert()
    ctx = None
    if pem:
        try:
            ctx = ssl.create_default_context(cafile=pem)
            _CACHE["why"] = f"用壳内 ca 包（{count_of(ctx)} 张）：{pem}"
        except (OSError, ssl.SSLError) as e:
            _CACHE["why"] = f"壳内 ca 包读不了（{e}），退回系统证书库"
            ctx = None
    if ctx is None:
        ctx = ssl.create_default_context()
        _CACHE.setdefault("why", f"没有 ca 包，用系统证书库（{count_of(ctx)} 张）")
    _CACHE["ctx"] = ctx
    return ctx


def why() -> str:
    """给日志与卡片用的一句话：这次到底拿哪套证书在验。"""
    context()
    return str(_CACHE.get("why") or "")


def opener(proxy: str = None):
    """urllib 的 opener：HTTPS 走上面那个上下文，别各写一份 `urlopen(url)`。

    `proxy` 给 `http://host:port` 时强制所有请求走它（引擎下载接用户自备代理用，
    比如 Shadowrocket 的局域网共享）；不给就保持原样，由 urllib 自动读系统代理。
    """
    key = ("opener", str(proxy or ""))
    if key in _CACHE:
        return _CACHE[key]
    handlers = [urllib.request.HTTPSHandler(context=context())]
    if proxy:
        handlers.insert(0, urllib.request.ProxyHandler(
            {"http": str(proxy), "https": str(proxy)}))
    _CACHE[key] = urllib.request.build_opener(*handlers)
    return _CACHE[key]


def is_cert_error(ex) -> bool:
    """是不是「这张证书这台机器不认」——这类失败换 CA 还能救，换超时救不了。"""
    if isinstance(ex, ssl.SSLCertVerificationError):
        return True
    seen = str(ex).lower()
    return ("local issuer certificate" in seen
            or "certificate verify failed" in seen
            or "unknown ca" in seen)


def reset() -> None:
    """清缓存（测试与「换 ca 包后重试」用）。"""
    _CACHE.clear()


__all__ = ["cacert", "context", "opener", "why", "count_of", "is_cert_error", "reset"]
