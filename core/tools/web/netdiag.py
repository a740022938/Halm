"""网络排障：这个地址通不通、这个端口开没开。

「本地模型连不上」「下载器起没起来」这类问题，十次里有八次是三层里的一层坏了：
域名没解析、端口没监听、或者被防火墙挡了。这个工具就按这三层各问一句，
把结论摆出来，省得靠猜。

只做**探测**：解析域名、建一次 TCP 连接再马上断开。不发业务请求、不改远端状态。
"""
from __future__ import annotations

import socket
import time
from urllib.parse import urlsplit

from core.tools._framework.registry import tool

MAX_PORTS = 8


def _target(text: str) -> tuple:
    """从一串东西里抠出 (host, port)：认 http://host:port/xx，也认 host:port。"""
    s = str(text or "").strip()
    if not s:
        return "", None
    if "://" in s:
        u = urlsplit(s)
        try:
            port = u.port
        except ValueError:
            port = None
        return (u.hostname or "", port)
    if s.count(":") == 1 and s.rsplit(":", 1)[-1].strip().isdigit():
        host, p = s.rsplit(":", 1)
        return host.strip(), int(p)
    return s, None


def _ports(text: str, fallback: int | None) -> list:
    raw = [p.strip() for p in str(text or "").replace("，", ",").split(",") if p.strip()]
    out = []
    for p in raw:
        try:
            n = int(p)
        except ValueError:  # silent-ok：非法端口直接跳过；全被过滤掉就退化成只解析域名
            continue
        if 0 < n < 65536 and n not in out:
            out.append(n)
    if not out and fallback:
        out = [fallback]
    return out[:MAX_PORTS]


@tool(
    "net_check",
    "探一个地址通不通：先解析域名（拿到 IP 没有），再试连端口（开没开、多久回应）。"
    "排「本地模型/下载器/网站为什么连不上」先跑这个，一眼看出坏在哪一层。"
    "host 可以写 IP、域名或 http://host:port；ports 用逗号给多个，不给就只解析不试端口。",
    {
        "type": "object",
        "properties": {
            "host": {"type": "string", "description": "域名 / IP / http://host:port"},
            "ports": {"type": "string", "description": "要试的端口，逗号分隔，如 8080,8686"},
            "timeout": {"type": "number", "description": "单个端口等几秒，默认 3"},
        },
        "required": ["host"],
    },
    group="web",
    par=True,
    timeout=120,
)
def net_check(host: str, ports: str = "", timeout: float = 3.0) -> str:
    h, inline_port = _target(host)
    if not h:
        return "没给地址。"
    wait = max(0.5, min(float(timeout or 3), 10.0))
    want = _ports(ports, inline_port)

    lines = [f"[net_check] {h}"]
    t0 = time.perf_counter()
    try:
        infos = socket.getaddrinfo(h, None)
    except socket.gaierror as e:
        return (f"[net_check] {h}\n解析失败：{e}\n"
                "可能的原因：域名写错了 / 这台机器没网 / DNS 不通。"
                "先确认写的是不是对的域名，再试 ping 一下同网段能通的东西。")
    ips = []
    for info in infos:
        ip = info[4][0]
        if ip not in ips:
            ips.append(ip)
    lines.append(f"解析 OK：{', '.join(ips[:4])}"
                 + (f"（共 {len(ips)} 个地址，只显示前 4 个）" if len(ips) > 4 else "")
                 + f"  {int((time.perf_counter() - t0) * 1000)}ms")

    if not want:
        lines.append("没给端口，只验了域名解析。要试端口就加 ports，如 80,443 或 8080。")
        return "\n".join(lines)

    for port in want:
        start = time.perf_counter()
        try:
            # 传主机名而不是先挑一个 IP：create_connection 会把解析出来的地址挨个试，
            # 有的机器 localhost 先给 ::1（IPv6 没开就白等），先挑 IP 会误报超时。
            with socket.create_connection((h, port), timeout=wait):
                ms = int((time.perf_counter() - start) * 1000)
                lines.append(f"端口 {port}：通（{h} 连上了，{ms}ms）")
        except socket.timeout:
            lines.append(f"端口 {port}：超时（等了 {wait:g} 秒没回应——被防火墙挡了，或对端没在处理）")
        except ConnectionRefusedError:
            lines.append(f"端口 {port}：拒绝（这台机器在，但没人监听这个端口——服务没起？）")
        except OSError as e:
            lines.append(f"端口 {port}：连不上（{type(e).__name__}: {e}）")
    return "\n".join(lines)
