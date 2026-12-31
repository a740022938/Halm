# -*- coding: utf-8 -*-
"""安装器勾选 → 应用侧「哪些组件还没就位」。

**这一层只做翻译，不做下载。** 安装器（`packaging/installer.nsi`）只干三件事：
让人勾选、把选择写进 `config/components.selected.ini`、记版本号。它一个字节都不下
——下载归核心引擎中心（`core/infra/engine/`）和浏览器包（`core/browser_pack.py`），
那两处已经有 release 清单、镜像回退、断点续传、合并解压，再造一套只会两处漂。

所以这里只回答一个问题：**安装器勾了谁，而机器上真没有谁**。纯读，不联网、
不下载、不起进程，因此可以直接测。

字典在 `config/components.manifest.json`：勾选 id → 归谁管。
五类归属见 `status_of()` 的分派，加一类组件只需要往字典里加一行。

## 为什么自己读 ini 而不直接用 configparser

NSIS 的 `WriteINIStr` 在 `Unicode true` 下写的是 **UTF-16LE**（带 BOM），
`configparser.read()` 直接喂它会当成乱码，一个键都读不出来——症状是「安装器明明
勾了，应用说没勾」。`_slurp()` 先看前两个字节定编码，再交给 configparser。
"""
from __future__ import annotations

import configparser
import json
from pathlib import Path

from core.infra import home

ROOT = Path(home.ROOT)
INI = ROOT / "config" / "components.selected.ini"
DICT = ROOT / "config" / "components.manifest.json"


def _slurp(path) -> str:
    """按 BOM 定编码读文本；读不到就是空串。

    NSIS 写的 ini 是 UTF-16LE；人手工改的可能是 UTF-8（带不带 BOM 都可能）。
    先看 BOM，再看能不能按 utf-8 解，最后退 gbk——顺序不能反：
    gbk 几乎能吃下任何字节序列，放前面会把 utf-8 的中文解成乱码而不报错。
    """
    try:
        raw = Path(path).read_bytes()
    except OSError:                  # silent-ok: 读不到 = 这台机器上还没装过/没勾过，空串就是正确答案
        return ""
    if not raw:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    for enc in ("utf-8-sig", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:   # silent-ok: 这个编码解不开就换下一个，循环末尾还有 utf-8 replace 兜底
            continue
    return raw.decode("utf-8", "replace")


def dictionary(path=None) -> dict:
    """组件字典（id → {label, size_mb, handled_by, engine}）。坏文件当空表。

    坏了不给异常：这张表只用于「提示哪几个还没装」，读不出来最多少提一句，
    不该让程序起不来。
    """
    try:
        raw = json.loads(_slurp(path or DICT) or "{}")
    except ValueError:               # silent-ok: 字典坏了当空表，只是少列一行缺件提示，不该让界面起不来
        return {}
    comps = raw.get("components") if isinstance(raw, dict) else None
    return comps if isinstance(comps, dict) else {}


def selected(path=None) -> list:
    """安装器勾了哪些 id，**按字典里的顺序**排（界面列出来的次序要稳定）。

    字典里没登记的 id 排在最后——不丢，因为那多半是字典还没跟上安装器的新选项，
    丢了就成了「装了这个却什么都不显示」。
    """
    text = _slurp(path or INI)
    if not text.strip():
        return []
    cp = configparser.ConfigParser()
    try:
        cp.read_string(text)
    except configparser.Error:       # silent-ok: ini 被手工改崩了就当没勾选，安装器重装会整份覆盖它
        return []
    if not cp.has_section("selected"):
        return []
    got = [k for k, v in cp.items("selected")
           if str(v).strip().lower() not in ("", "0", "false", "no", "off")]
    order = list(dictionary())
    return [c for c in order if c in got] + [c for c in got if c not in order]


def _engine_status(name: str, scan: bool = False) -> dict:
    """一台引擎装没装——**只判存在性，不算体积**。

    这里坚决不调 `overview.describe()`：它的 `dir_size` 在不带缓存时会真扫整个版本
    目录，ComfyUI 一版 5.4 GB / 5 万文件，开一次引擎中心就要几分钟（实测踩过）。
    这层只要「装没装」一个布尔值，`manager.versions()` 一次 listdir 就够；
    ComfyUI 那种环境型引擎没有版本目录，改看 `runtime_env.state()` 的 installed。

    `scan` 参数保留是为了不让调用方改签名，这一层永远不扫盘。
    """
    from core.infra.engine import registry
    from core.infra.engine.manager import EngineManager

    eng = registry.load().get(name)
    if eng is None:
        return {"installed": False, "why": f"引擎清单里没有 {name}", "used_text": ""}
    mf = eng.manifest
    mgr = EngineManager()
    try:
        if getattr(mf, "runtime", None):
            from core.infra.engine import runtime_env
            st = runtime_env.state(mgr, mf.name) or {}
            ok = bool(st.get("installed"))
            return {"installed": ok,
                    "why": "" if ok else "运行环境还没装好", "used_text": ""}
        rows = mgr.versions(mf.name) or []
        return {"installed": bool(rows), "why": "" if rows else "还没装任何一版",
                "used_text": ""}
    except Exception as e:          # noqa: BLE001 silent-ok: 判不出来就当没装，提示不准但不炸
        return {"installed": False,
                "why": f"读引擎目录失败：{type(e).__name__}", "used_text": ""}


def status_of(cid: str, entry: dict = None, scan: bool = False) -> dict:
    """一个组件现在什么状态：{id, label, size_mb, installed, why, where}。

    `why` 只在「没就位」时非空，且要是人话（界面直接把这一行显示出来）。
    """
    ent = entry if entry is not None else (dictionary().get(cid) or {})
    out = {"id": cid, "label": str(ent.get("label") or cid),
           "size_mb": ent.get("size_mb") or 0,
           "installed": False, "why": "", "where": ""}
    kind = str(ent.get("handled_by") or "").strip()

    # 1) 浏览器包：独立 venv，装没装看「版本戳 + 入口脚本 + 解释器」三件在不在。
    #    这里**故意不调 browser_pack.state()**：它会 `_size_mb()` 真扫一遍（4539 个
    #    文件，几百毫秒），而这层只用于「提示哪几个还没装」，不该为一句提示卡住开窗。
    #    精确状态（含 broken 的原因、体积）仍以 state() 为准，界面要显示它时再调。
    if kind == "browser_pack" or (not kind and cid == "webview"):
        from core import browser_pack
        d = browser_pack.dirs()
        out["where"] = str(d["root"])
        try:
            ready = (d["meta"].is_file() and d["host"].is_file()
                     and browser_pack.python().is_file())
        except Exception:              # noqa: BLE001 silent-ok: 判定失败就当没装，提示不会错得离谱
            ready = False
        out["installed"] = bool(ready)
        if not out["installed"]:
            out["why"] = ("浏览器包目录在、但东西不全（缺版本戳或入口）"
                          if d["root"].exists() else "还没装这个浏览器包")
        return out

    # 2) 侧车引擎（含 ComfyUI 那种环境型：overview 已把「环境装好」折算成 installed）
    if kind == "engine" or ent.get("engine"):
        got = _engine_status(str(ent.get("engine") or cid), scan=scan)
        out["installed"] = got["installed"]
        out["where"] = got["used_text"]
        if not out["installed"]:
            out["why"] = got["why"] or "引擎还没装（去引擎中心装一版）"
        return out

    # 3) 壳内自带（freedl 后端）：安装包里就有，正常不该缺
    if kind == "inner" or (not kind and cid == "freedl"):
        for cand in (ROOT / "freedl" / "freedl-server.exe",
                     ROOT / "mcp" / "freedl" / "app" / "server.py"):
            if cand.exists():
                out.update(installed=True, where=str(cand))
                return out
        out["why"] = "壳内下载器后端不在（安装包可能不完整，重装一次）"
        return out

    out["why"] = "字典里没写这个组件归谁管"
    return out


def missing(scan: bool = False) -> list:
    """勾了但没就位的。界面据此列「待装」，空表就是都齐了。"""
    dic = dictionary()
    return [s for s in (status_of(c, dic.get(c), scan=scan) for c in selected())
            if not s["installed"]]


def summary(scan: bool = False) -> dict:
    """一次给全：勾了哪些、各自状态、还缺哪些、缺的加起来多大。"""
    dic = dictionary()
    picked = selected()
    rows = [status_of(c, dic.get(c), scan=scan) for c in picked]
    lack = [r for r in rows if not r["installed"]]
    return {"selected": picked, "rows": rows, "missing": lack,
            "size_mb": sum(int(r.get("size_mb") or 0) for r in lack)}


# ---------------------------------------------------------------- 提醒记账
#
# 装完第一次启动要提示一次「安装时勾了、但还没就位」，但只能提示一次：
# 同一批反复重装、每次开壳都弹一遍，就变成骚扰了。账记在 data/ 下的一个小 json，
# 只记「已经提示过哪些 id」，不清旧的——出现新 id 才会再响。

NOTIFIED = ROOT / "data" / ".components-notified.json"


def _notified() -> set:
    """已经提醒过的 id 集合（读不到就是空集，不是错误）。"""
    try:
        raw = json.loads(Path(NOTIFIED).read_text(encoding="utf-8"))
        ids = raw.get("ids") if isinstance(raw, dict) else None
        return set(str(i) for i in (ids or []))
    except (OSError, ValueError):    # silent-ok: 账本读不到等于没提醒过，最坏结果就是多提醒一次
        return set()


def should_notify() -> list:
    """缺件里「还没提醒过」的那些。

    同一批只响一次：所以「装了 webview、后来又勾了 comfyui」会再响一次
    （comfyui 是新 id），而重复安装同一版不会每次都弹。
    """
    seen = _notified()
    return [m for m in missing() if m["id"] not in seen]


def mark_notified(ids) -> None:
    """把提醒过的 id 记下来（并与旧账合并）。写不进去就算了，最多下次再提一次。"""
    want = set(str(i) for i in (ids or []))
    if not want:
        return
    seen = _notified() | want
    p = Path(NOTIFIED)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"ids": sorted(seen)}, ensure_ascii=False),
                     encoding="utf-8")
    except OSError:
        pass        # silent-ok: 记账失败只是下次多提醒一次，不影响任何功能


__all__ = ["ROOT", "INI", "DICT", "dictionary", "selected",
           "status_of", "missing", "summary", "should_notify", "mark_notified"]
