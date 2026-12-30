# -*- coding: utf-8 -*-
"""模型权重按需装（S7m-2c-13r）：引擎装好了、模型却缺件的那道墙。

13q 把「引擎包」变成了点一下就装；可装完引擎还是可能开不了工——sd-server 要
`-m` / `--vae` / `--llm` 三个文件，llama-server 要两片主模型加一个 mmproj。
一个 18G 的文本编码器没有，人只能自己去资源站翻仓库名、对文件名、拼地址，
下回来发现是另一个量化版本（本机就踩过：`unsloth` 那份 Q4_K_M 是 12.7G，
真正对的是 `Hearthscale` 的 11.4G）。这层就是把那份「哪一份才是对的」写死成清单。

三件事：

    `state(item)`   这一条在这台机器上到底在不在位（大小对不上也算不在）
    `status(app)`   某台引擎要的几条、缺几条、共多少 G
    `task(item)`    喂给下载队列的那一行（地址 / 存哪 / sha256）

**边界**：这一件不联网、不跑线程、不碰界面。真下的时候界面起 QThread 调
`downloader.download_engine`（它就是 `fetch.get` 的门面），进度写回 `tasks` 账本。
这样清单和判断全都能在测试里跑，不必等一张 12G 的文件下来。

**为什么 size 和 sha256 都写死。** 仓库里同一个量化名可能被不同人重做一遍
（这就是本机那份 11.4G 与 `unsloth` 12.7G 的由来）。只认文件名的话，下错一版要等
半小时、跑起来报一句「读不了」；带上 size 与 sha256，`fetch.get` 下完当场校验，
不对就删掉重来，不给「看着下完了、其实用不了」留缝。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from core.infra import config
from core.infra.engine import models

HERE = Path(__file__).resolve().parent
PACK = HERE / "model_packs.json"

# 拼地址用的模板：镜像在前（国内直连 huggingface.co 常常卡在握手），官方留作兜底
MIRROR_TEMPLATES = ("https://hf-mirror.com/{repo}/resolve/main/{file}",
                    "https://huggingface.co/{repo}/resolve/main/{file}")

_KEYS = ("name", "repo", "file", "path", "size", "sha256", "label", "app")


def _clean(it: dict) -> dict:
    """一条清单：缺的补空、大小转 int，认不出的字段原样留着（`with` / `part` 用）。"""
    out = {k: it.get(k) for k in _KEYS}
    out["name"] = str(out.get("name") or "").strip()
    out["repo"] = str(out.get("repo") or "").strip()
    out["file"] = str(out.get("file") or out["name"]).strip()
    out["path"] = str(out.get("path") or "").strip().strip("/\\")
    out["label"] = str(out.get("label") or out["name"])
    out["sha256"] = str(out.get("sha256") or "").strip()
    try:
        out["size"] = int(out.get("size") or 0)
    except (TypeError, ValueError):
        out["size"] = 0
    app = out.get("app") or []
    out["app"] = [str(a) for a in app] if isinstance(app, (list, tuple)) else [str(app)]
    for k in ("with",):
        v = it.get(k) or []
        out[k] = [str(x) for x in v] if isinstance(v, (list, tuple)) else []
    out["part"] = bool(it.get("part"))
    return out


def load(path=None) -> dict:
    """整份清单；读不出来就是空清单（界面显示「没有登记模型」，不炸）。"""
    p = Path(path) if path else PACK
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"mirrors": list(MIRROR_TEMPLATES), "files": []}
    raw = raw if isinstance(raw, dict) else {}
    files = [_clean(it) for it in (raw.get("files") or []) if isinstance(it, dict)]
    return {"mirrors": list(raw.get("mirrors") or MIRROR_TEMPLATES),
            "files": [f for f in files if f["name"] and f["repo"]]}


def items(path=None) -> list:
    return load(path)["files"]


def by_name(name: str, path=None) -> dict:
    """按落盘文件名找一条（大小写不敏感：Windows 上人都随手写）。"""
    low = str(name or "").strip().lower()
    for it in items(path):
        if it["name"].lower() == low:
            return it
    return {}


def templates(path=None) -> list:
    """清单自带的那几条地址模板；清单没写才回落到模块默认（镜像在前、官方兜底）。

    这一条是「以后换源」的开关：魔搭、Civitai、自家对象存储都只要在清单里加一行模板，
    不用改代码。所以 `urls()` 必须**先问清单**——先写成硬编码默认值那版，清单里的
    `mirrors` 白写了，换源时人才发现改了没生效（13r 自测后补的）。
    """
    got = [str(t) for t in (load(path).get("mirrors") or []) if str(t).strip()]
    return got or list(MIRROR_TEMPLATES)


def urls(item: dict, mirrors=None, path=None) -> list:
    """这一条的所有地址：清单里的模板顺序就是尝试顺序（镜像在前，官方在后）。

    不写成 `str.format`：模板是人手写的，写错一个花括号就是 `KeyError`/`IndexError`，
    为一个坏模板把整条清单的地址全废掉不值。这里只认 `{repo}` / `{file}`，别的一律跳过。
    """
    out = []
    for t in list(mirrors if mirrors is not None else templates(path)):
        t = str(t)
        if "{repo}" not in t or "{file}" not in t:
            continue
        u = (t.replace("{repo}", item.get("repo") or "")
              .replace("{file}", item.get("file") or ""))
        if u and u not in out:
            out.append(u)
    return out


def models_dir(cfg=None) -> Path:
    """模型第一根（`models_dir`）：壳自己下的东西永远往这里放，不往 `model_roots` 里塞。"""
    cfg = cfg if isinstance(cfg, dict) else (config.load() or {})
    return Path(str(cfg.get("models_dir") or config.DEFAULTS["models_dir"]))


def dest(item: dict, cfg=None) -> Path:
    """这一条该落在哪：`<models_dir>/<path>/<name>`。"""
    base = models_dir(cfg)
    sub = str(item.get("path") or "").strip().strip("/\\")
    return (base / sub / item["name"]) if sub else (base / item["name"])


def bundle(item: dict, path=None) -> list:
    """这条连带要下几份：本体 + `with` 里点名的分片/附属件（顺序不变、去重）。"""
    out = [item]
    for nm in item.get("with") or []:
        sib = by_name(nm, path)
        if sib and sib["name"] != item["name"]:
            out.append(sib)
    return out


def _size_of(p: Path) -> int:
    try:
        return p.stat().st_size if p.is_file() else 0
    except OSError:                     # silent-ok: 路径读不了就当不在，界面另有话说
        return 0


def state(item: dict, cfg=None, scanned=None) -> dict:
    """这一条在位吗。

    先看它**该在**的位置（壳自己下的落点）；不在，再按文件名在模型根里找一遍——
    有人习惯把权重统一放一个盘、参数里写文件名，那种情况不该被判成「缺」。
    大小对不上也算不在：半截文件、下错的量化版本都长这样。

    `scanned` 可以塞一份已经算好的模型根（`models.roots(cfg)`），省得每条重读配置；
    注意它**不是** `models.scan()` 的结果——`resolve` 自己会扫。
    """
    want = int(item.get("size") or 0)
    p = dest(item, cfg)
    got = _size_of(p)
    if got and (not want or got == want):
        return {"ok": True, "path": str(p), "size": got, "where": "壳的目录"}
    roots_ = scanned if scanned is not None else models.roots(cfg)
    q = Path(str(models.resolve(item["name"], roots_) or ""))
    got2 = _size_of(q)
    if got2 and (not want or got2 == want):
        return {"ok": True, "path": str(q), "size": got2, "where": "模型根里"}
    return {"ok": False, "path": "", "size": 0,
            "where": f"该放 {p.parent}" if not got else f"{p} 大小不对（{got} ≠ {want}）"}


def status(app: str = "", cfg=None, path=None) -> dict:
    """一台引擎（或全部）的模型清单：`{items, need, size, size_text, ok_all}`。

    `items` 里每一条都带上 `ok/size_now/where`，界面照它画；`need` 只装缺的
    （连带 `with` 里那几份也补进来，不然一片下完另一片还缺，找人现场看不出来）。
    """
    all_ = items(path)
    picked = [it for it in all_ if not app or app in (it.get("app") or [])]
    rows, need, got_names, total = [], [], set(), 0
    roots_ = models.roots(cfg)              # 只读一次配置，六条共用
    for it in picked:
        st = state(it, cfg, roots_)
        rows.append({**it, "ok": st["ok"], "size_now": st["size"], "where": st["where"]})
        total += int(it.get("size") or 0)
        if not st["ok"]:
            # 连带分片一起补：只补第一片的话，llama 起来照样报「读不了第二片」
            for sub in bundle(it, path):
                if sub["name"] not in got_names:
                    got_names.add(sub["name"])
                    need.append(sub)
    from core.infra.engine import tasks as tk
    return {"items": rows, "need": need, "size": total,
            "size_text": tk.fmt_size(total),
            "need_size": sum(int(i.get("size") or 0) for i in need),
            "need_size_text": tk.fmt_size(sum(int(i.get("size") or 0) for i in need)),
            "ok_all": bool(rows) and all(r["ok"] for r in rows)}


def task(item: dict, cfg=None, mirrors=None) -> dict:
    """喂给下载队列/`fetch.get` 的那一行：名字、地址（多镜像）、落点、sha256。"""
    us = urls(item, mirrors)
    return {"name": item.get("label") or item["name"],
            "url": us[0] if us else "",
            "urls": us,
            "dest": str(dest(item, cfg)),
            "sha256": item.get("sha256") or "",
            "size": int(item.get("size") or 0)}


def install(item: dict, cfg=None, on_tick=None, stop_event=None, mirrors=None,
            timeout=30, force: bool = False) -> tuple:
    """下一条。返回 `(ok, detail)`，和 `fetch.get` 一个口径。

    **比 `fetch.get` 多一层保守**：落点上已经有文件、但大小与清单不符时，
    `fetch.get` 的默认动作是把那份删掉重下——那是用户盘上几十 G 的权重，
    我们不能因为「清单里的 size 写错了」就替人清盘。这里改成挪到旁边
    （`<名字>.bad-<时间戳>`），留个名字给人自己认，再下新的。

    已经在位（大小相符）就不下也不校验哈希：`sha256` 对十几 G 的文件要跑几分钟，
    每次开页都算一遍是不合理的；「下完那次」已经校验过了。
    `force=True` 才是「这份我信不过，重下」。
    """
    from core.infra import fetch
    t = task(item, cfg, mirrors)
    d = Path(t["dest"])
    want = int(t["size"] or 0)
    if d.is_file() and not force:
        got = _size_of(d)
        if got and (not want or got == want):
            return True, "已有且大小相符"
        side = d.with_name(d.name + ".bad-%d" % int(time.time()))
        try:
            os.replace(d, side)
        except OSError as e:            # noqa: BLE001 挪不动就别硬下：覆盖会丢用户的东西
            return False, f"已有文件大小不符（{got} ≠ {want}），也挪不开：{e}"
        ok, why = fetch.get(t["urls"], str(d), sha256=(t["sha256"] or None),
                            expect_size=(want or None), on_tick=on_tick,
                            stop_event=stop_event, timeout=timeout)
        return bool(ok), (why if ok else f"{why}（旧的那份已挪到 {side.name}）")
    return fetch.get(t["urls"], str(d), sha256=(t["sha256"] or None),
                     expect_size=(want or None), on_tick=on_tick,
                     stop_event=stop_event, timeout=timeout)


def install_many(items, cfg=None, on_progress=None, stop_event=None, mirrors=None,
                 timeout=30, force: bool = False) -> list:
    """一串依次下（一次一条：磁盘和带宽都只有一份）。返回 `[(ok, name, detail)]`。

    进度按清单里登记的 size 加权，所以几条一起下的时候那条进度条不会「跳回去」。
    """
    items = list(items or [])
    total = sum(int(it.get("size") or 0) for it in items)
    base, out = 0, []

    def _wrap(start):
        def on_tick(done, tot, speed, segs=None):
            if callable(on_progress):
                on_progress(int(start) + int(done or 0), total,
                            float(speed or 0.0), "")
        return on_tick

    for it in items:
        if stop_event is not None and stop_event.is_set():
            out.append((False, it.get("name") or "", "已停止"))
            break
        ok, detail = install(it, cfg, on_tick=_wrap(base), stop_event=stop_event,
                             mirrors=mirrors, timeout=timeout, force=force)
        out.append((bool(ok), it.get("name") or "", str(detail or "")))
        base += int(it.get("size") or 0)
        if callable(on_progress):
            on_progress(base, total, 0.0, "")
    return out


def apps(path=None) -> list:
    """清单里点到过哪几台引擎（引擎中心据此决定有没有「模型」段）。"""
    out = []
    for it in items(path):
        for a in it.get("app") or []:
            if a not in out:
                out.append(a)
    return out


__all__ = ["PACK", "MIRROR_TEMPLATES", "load", "items", "by_name", "templates", "urls",
           "models_dir", "dest", "bundle", "state", "status", "task", "apps"]
