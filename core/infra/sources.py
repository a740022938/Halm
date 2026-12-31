# -*- coding: utf-8 -*-
"""本机引擎来源：一张清单说清「这台电脑上跑模型的，一共有谁」（S7m-2c-10）。

以前引擎中心是两套口径：卡片区读 manifest（自管引擎），下面的启动器条读
`config.launchers`（别人的进程），「其它本机端点」又只在别处露过一面。三处各数
各的，用户想知道「我这台机器上到底有几个引擎、几个在跑」得自己拼。

这一层只做合并，不碰界面：三类来源各给一份规整的行，再给一套合计。谁要展示
就去读它——统计卡、清单、以后的手机端都读同一份，别再各算一遍。

    engines   manifest 里声明的引擎（含 exe 为空的「只能手工放包」那种）
    launchers config.launchers 里那些启动器（.lnk/.bat/.ps1…，壳只替你点一下）
    providers config.providers 里地址在本机、但不归 local 那一家管的端点（Strata 之类）

**边界**：这里不探活、不起进程，纯读。探活仍在 `overview`/`launchers` 各自那套里。
"""
from __future__ import annotations

from core import launchers
from core.infra.engine import _endpoint
from core.infra.engine import overview as ov

KINDS = ("engines", "launchers", "providers")


def _launcher_rows(cfg: dict) -> list:
    out = []
    for it in launchers.entries(cfg or {}):
        url = it.get("probe") or ""
        port = launchers.probe_port(url) if url else 0
        out.append({
            "source": "launcher",
            "name": it["label"],
            "label": it["label"],
            "path": it["path"],
            "url": url,
            "port": port,
            "expect": it.get("expect") or "",
            "provider": it.get("provider") or "",
            "note": f"探活 {url}" if url else "没配探活地址，起没起看不出来",
        })
    return out


def _provider_rows(cfg: dict) -> list:
    provs = (cfg or {}).get("providers") or {}
    out = []
    for n in _endpoint.external_names(cfg or {}):
        e = provs.get(n) or {}
        url = str(e.get("base_url") or "")
        out.append({
            "source": "provider",
            "name": str(n),
            "label": str(e.get("label") or n),
            "path": "",
            "url": url,
            "port": _endpoint_port(url),
            "expect": "",
            "provider": str(n),
            "note": "配置里的另一个本机端点，壳只连不管",
        })
    return out


def _endpoint_port(url: str) -> int:
    try:
        s = url.split("//", 1)[1]
        host = s.split("/", 1)[0]
        return int(host.rsplit(":", 1)[1]) if ":" in host else 0
    except (IndexError, ValueError):
        return 0            # silent-ok: 地址写得不像 URL 就当没端口，界面显示「—」


def collect(reg, mgr, cfg: dict, cache=None, scan=True) -> dict:
    """三类来源合成一份。`reg`/`mgr` 就是引擎中心手里那两个，不用另建。

    `cache` / `scan` 原样透给 `describe_all`：引擎中心那页要把它自己那份目录
    大小缓存（`var/cache/dirsize.json`）和「这趟不许扫盘」一起带进来。不带的话
    这一句就会真 walk 整个引擎目录——一版 CUDA 包几万个小文件，开页白等 2.5 s
    （S8-1 性能复查量出来的 #9，`_rebuild` 全仓 12 处调用都走这里）。
    """
    engines = ov.describe_all(reg, mgr, cache, scan)
    for d in engines:
        d["source"] = "engine"
    ls = _launcher_rows(cfg)
    ps = _provider_rows(cfg)
    return {
        "engines": engines,
        "launchers": ls,
        "providers": ps,
        "totals": {"engines": len(engines), "launchers": len(ls),
                   "providers": len(ps),
                   "sources": len(engines) + len(ls) + len(ps),
                   "installed": sum(1 for d in engines if d.get("installed"))},
    }


def rows(got: dict) -> list:
    """三类摊平成一串（要给手机端/命令行一份平表时用）。"""
    out = []
    for k in KINDS:
        out.extend((got or {}).get(k) or [])
    return out


__all__ = ["KINDS", "collect", "rows"]
