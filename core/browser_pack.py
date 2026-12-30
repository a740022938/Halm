"""浏览器包：按需安装 / 卸载的一套独立浏览器（S7m-2c-13l）。

**为什么是独立进程，不是壳里塞一个 QtWebEngine。**

QtWebEngine 的 `QtWebEngineCore.pyd` 和壳里的 `PySide6 / shiboken6 / Qt6Core`
是一个包里的兄弟模块，互相认的是同一个 ABI。想把那 200MB 从壳里摘出去，
只有两条路：

1. 硬塞进壳的 `site-packages` —— 卸载卸不干净，装要覆盖安装目录，
   壳一升级就得跟着重来；用户明确要求「按需装、不用就卸」，这条不成立；
2. **给它自己一套 venv，跑成独立窗口** —— 版本自己钉、目录自己一块、
   卸载就是删目录。选这条。

代价照实说：它是个独立窗口，不是嵌在壳里的一块面板。壳这边给控制台
（地址栏 / 前进后退 / 截图预览），AI 与人都操作同一个窗口。

**装在哪**：`<壳根>/engines/webview/`
- `runtime/`   它自己的 venv（Python 侧整套，不跟壳共用依赖）
- `host.py`    浏览器进程的入口脚本（从壳里拷一份进来，装了就不再依赖壳）
- `pack.json`  版本戳 + 装好时刻 + 体积，`state()` 只认这个文件

**用户数据放哪**：`<壳根>/data/browser/`（profile：cookie、登录态、收藏）。
卸载**不碰**它 —— 重装回来还是你原来的浏览器。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from core.infra import home
from core.infra.engine import runtime_env as rtenv

# 钉死一个版本：不是「壳用什么就用什么」，而是「这一个版本我们验过」。
# 壳以后升级 PySide6 不会连带把它弄坏，因为它在自己的 venv 里。
PIN = "6.12.1"

NOTICE = (
    "浏览器包是独立的一套运行环境（实测 662 MB，主要就是 WebEngine 内核），"
    "装在 engines/webview，卸载只删它自己，不碰壳、不碰你的浏览数据。"
)

FALLBACK_INDEX = [
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple",
    "https://pypi.org/simple",
]


def dirs() -> dict:
    # 这个变量**故意不叫 root**：`host` / `meta` 是运行时才生成的产物名，
    # 但 tests/test_source_paths.py 会把 `root / "host.py"` 认成「仓库根的源码路径」
    # （root 是它的锚点别名之一），于是误报「指向不存在的源码文件」。
    # 叫 pack_dir 既躲开误报，也正好说清它是这套包自己的根。
    pack_dir = Path(home.ROOT) / "engines" / "webview"
    # `host` 必须是 `_HOST_FILES` 里的真名：install 是按原名拷进去的，state() 也按
    # 这个名字查。2026-12-31 在 dist 里点「安装浏览器」撞过——install 拷的是
    # `browser_host.py`，检查点却写着 `host.py`，于是**装好也永远报「装坏了」**：
    # 日志说「✓ 装好了」，状态行同时说「入口脚本不见了」，浏览器也起不来
    # （core/browser_client.py 拿 d["host"] 当脚本跑）。
    return {
        "root": pack_dir,
        "runtime": pack_dir / "runtime",
        "host": pack_dir / "browser_host.py",
        "meta": pack_dir / "pack.json",
        "profile": Path(home.ROOT) / "data" / "browser",
    }


def python() -> Path:
    d = dirs()
    return d["runtime"] / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _size_mb(p: Path) -> float:
    if not p.exists():
        return 0.0
    total = 0
    for cur, _dirs, files in os.walk(p):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(cur, f))
            except OSError:                    # silent-ok: 单个文件读了没用就跳过，不拖垮体积统计
                continue
    return round(total / 1024 / 1024, 1)


def state() -> dict:
    """三态：absent（没装）/ installed（装了）/ broken（目录在、东西不全）。

    「broken」必须能从外面看出来：装到一半断电、或者人手动删了 runtime 里的东西，
    界面不该还显示「已装好」，点开才发现起不来。
    """
    d = dirs()
    out = {"status": "absent", "version": "", "dir": str(d["root"]),
           "size_mb": 0.0, "profile": str(d["profile"]), "why": "", "pin": PIN}
    if not d["root"].exists():
        return out
    out["size_mb"] = _size_mb(d["root"])
    if not d["meta"].is_file():
        out["status"] = "broken"
        out["why"] = "目录在，但没有版本戳（上次可能装到一半断了）"
        return out
    try:
        meta = json.loads(d["meta"].read_text("utf-8"))
    except Exception as e:                     # noqa: BLE001
        out["status"] = "broken"
        out["why"] = f"版本戳读不出来：{type(e).__name__}: {e}"
        return out
    out["version"] = str(meta.get("version") or "")
    if not python().is_file():
        out["status"] = "broken"
        out["why"] = "运行环境不在了（runtime 里没有 python）"
        return out
    if not d["host"].is_file():
        out["status"] = "broken"
        out["why"] = "浏览器入口脚本不见了（browser_host.py）"
        return out
    if not (d["root"] / "browser_url.py").is_file():
        out["status"] = "broken"
        out["why"] = "地址栏脚本不见了（browser_url.py），入口 import 不到它"
        return out
    out["status"] = "installed"
    out["installed_at"] = meta.get("installed_at") or ""
    return out


def installed() -> bool:
    return state()["status"] == "installed"


def probe(timeout: float = 90.0) -> tuple[bool, str]:
    """装完/开之前的一次真检查：让**它自己的** python 把 WebEngine 导进来。

    只查文件在不在是不够的 —— wheel 解压一半、缺了 dll，文件也是「在」的。
    导入成功才算这套环境真能用。
    """
    py = python()
    if not py.is_file():
        return False, "没有运行环境（还没装）"
    code = ("import sys;"
            "from PySide6.QtWebEngineWidgets import QWebEngineView;"
            "from PySide6.QtCore import qVersion;"
            "print('ok', qVersion())")
    try:
        r = subprocess.run([str(py), "-c", code], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return False, f"导入检查超时（{int(timeout)} 秒没回话）"
    except OSError as e:
        return False, f"起不来：{type(e).__name__}: {e}"
    if r.returncode == 0 and "ok" in (r.stdout or ""):
        return True, (r.stdout or "").strip()
    tail = ((r.stderr or "") + (r.stdout or "")).strip().splitlines()
    return False, "导入失败：" + (" | ".join(tail[-4:]) if tail else f"退出码 {r.returncode}")


def _host_source() -> Path:
    return Path(__file__).resolve().parent / "browser_host.py"


# host.py 还 import 了同目录的 browser_url.py（地址栏归一），所以这两个文件
# 必须**一起**进包。漏掉后者，host 一启动就 ImportError，界面显示「装了」但打不开。
_HOST_FILES = ("browser_host.py", "browser_url.py")


def install(log=None, stop_event=None, on_stage=None) -> dict:
    """建 venv → 装 PySide6（带 WebEngine）→ 拷 host.py → 写版本戳 → 真检查。"""
    log = log or (lambda s: None)
    on_stage = on_stage or (lambda step, total, label: None)
    d = dirs()
    root, rt = d["root"], d["runtime"]

    src = _host_source()
    if not src.is_file():
        raise RuntimeError(f"壳里缺浏览器入口脚本：{src}（打包时漏了 datas）")

    root.mkdir(parents=True, exist_ok=True)
    if rt.exists():
        shutil.rmtree(rt, ignore_errors=True)
    (root / "pack.json").unlink(missing_ok=True)

    base = rtenv._base_python("")            # 建 venv 用壳自己的解释器（同版本）
    on_stage(1, 4, "建环境")
    log(f"基础解释器：{base}")
    rc = rtenv._run([base, "-m", "venv", str(rt)], log, stop_event, timeout=900)
    py = python()
    if rc != 0 or not py.is_file():
        raise RuntimeError(f"建 venv 失败（退出码 {rc}）")

    on_stage(2, 4, "升级 pip")
    rtenv._run([str(py), "-m", "pip", "install", "--upgrade", "pip",
                "--disable-pip-version-check"], log, stop_event, timeout=900)

    on_stage(3, 4, f"装 PySide6 {PIN}")
    ok = False
    last = ""
    for idx in FALLBACK_INDEX:
        args = [str(py), "-m", "pip", "install", "--disable-pip-version-check",
                "--index-url", idx, f"PySide6=={PIN}"]
        log(f"pip 源：{idx}")
        rc = rtenv._run(args, log, stop_event, timeout=3600)
        if rc == 0:
            ok = True
            break
        last = f"pip 退出码 {rc}（源 {idx}）"
        if stop_event is not None and stop_event.is_set():
            break
        log("这个源没成，换下一个")
    if not ok:
        raise RuntimeError(last or "pip 装不上")

    on_stage(4, 4, "收尾检查")
    for name in _HOST_FILES:
        s = src.parent / name
        if not s.is_file():
            raise RuntimeError(f"壳里缺浏览器脚本：{s}（打包时漏了 datas）")
        shutil.copy2(s, d["root"] / name)
    d["meta"].write_text(json.dumps({
        "version": PIN,
        "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "python": str(py),
        "size_mb": _size_mb(root),
    }, ensure_ascii=False, indent=1), "utf-8")

    good, why = probe()
    if not good:
        d["meta"].unlink(missing_ok=True)
        raise RuntimeError(f"装完了但跑不起来：{why}（已标记为没装好，可以重装）")
    log(f"浏览器包就位：{root}（{_size_mb(root)} MB）")
    return state()


def uninstall(keep_profile: bool = True) -> dict:
    """删掉包本身。**默认保留 profile** —— 那是你的登录态，不是程序。

    只删 `engines/webview`；`data/browser` 要清得单独说（keep_profile=False）。
    """
    d = dirs()
    if d["root"].exists():
        shutil.rmtree(d["root"], ignore_errors=True)
    if not keep_profile and d["profile"].exists():
        shutil.rmtree(d["profile"], ignore_errors=True)
    return state()


def where() -> str:
    d = dirs()
    return (f"程序：{d['root']}\n"
            f"运行环境：{d['runtime']}\n"
            f"浏览数据：{d['profile']}（卸载不删）")


if __name__ == "__main__":                    # 手工排查用：python -m core.browser_pack
    act = sys.argv[1] if len(sys.argv) > 1 else "state"
    if act == "install":
        print(json.dumps(install(log=print), ensure_ascii=False, indent=1))
    elif act == "uninstall":
        print(json.dumps(uninstall(), ensure_ascii=False, indent=1))
    elif act == "probe":
        print(probe())
    else:
        print(json.dumps(state(), ensure_ascii=False, indent=1))
        print(where())
