"""壳自己的更新检查与安装（#54）。

用户口径（2027-01-01）：「增加一个 Halm 自动检测更新功能，比如开启自动更新/手动更新，
新版要去哪里检测你来搞定」。

**检测源定 GitHub Releases**（`a740022938/Halm`）。理由：exe 本来就发在那儿，Release 的
tag 与资产文件名是现成的版本号与安装包，不必再自己架一套清单。

三条实操约束：

1. **国内直连 api.github.com 十次九挂**。所以按「直连 → gh-proxy → gitmirror」的顺序试，
   记下哪一路通的、其余为什么不通——不通的原因要能看见，否则用户只会看到「检查失败」。
2. **没有摘要就不敢静默装**。GitHub 新版 API 会给资产一个 `digest`（`sha256:…`）；给了就逐字节
   核，没给就只核体积并在界面上说清「上游没给摘要」。绝不「下完就直接跑」。
3. **静默安装要用户点头**。`/S` 一跑就没回头路，所以只有用户点了「下载并安装」才动手；
   自动更新只负责「检查 + 气泡告诉你有新版」。

版本比的是 `major.minor.patch` 数值，不是字符串——`v1.1.10` 比 `v1.1.9` 新。
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from core import httpopener
from core.infra import config, logging

REPO = "a740022938/Halm"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"

# 前缀直接拼在 API/资产地址前面（gh-proxy 支持这条路；gitmirror 只代 release 资产，
# 拼 API 一般会 404，所以它排在最后，只当资产下载的备胎）。
MIRRORS = ("", "https://gh-proxy.com/", "https://hub.gitmirror.com/")
UA = f"Halm-Updater/1.0 (+https://github.com/{REPO})"
EVERY_HOURS = 24          # 自动查的间隔（一天一次，别拿它烦人）


def ver_of(text) -> tuple:
    """`v1.1.10` / `1.1.10-beta` / `release-2.0` → `(1, 1, 10)`。取不到回空元组。"""
    got = re.findall(r"\d+", str(text or ""))
    if not got:
        return ()
    return tuple(int(x) for x in got[:3])


def newer(latest, current) -> bool:
    """latest 比 current 新吗（缺位补 0，长度不一也稳）。"""
    a, b = ver_of(latest), ver_of(current)
    if not a:
        return False
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return a > b


def _get(url: str, timeout: float = 8.0):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "application/vnd.github+json"})
    op = httpopener.open(url, req, timeout) if not httpopener.is_local_url(url) \
        else httpopener.direct_opener().open(req, timeout=timeout)
    return op


def pick(assets) -> dict:
    """从资产里挑安装包：`Halm-Setup-<ver>.exe` 优先，其次任何 `*setup*.exe`。"""
    exes = [a for a in (assets or [])
            if str(a.get("name") or "").lower().endswith(".exe")]
    liked = [a for a in exes if "setup" in str(a.get("name") or "").lower()]
    for a in liked + exes:
        name = str(a.get("name") or "")
        return {"name": name,
                "url": str(a.get("browser_download_url") or ""),
                "size": int(a.get("size") or 0),
                "digest": str(a.get("digest") or "")}
    return {}


def latest(timeout: float = 8.0) -> dict:
    """问一次上游。返回 `{ok, tag, version, notes, assets, source, error}`。"""
    errs = []
    for pre in MIRRORS:
        url = pre + API
        try:
            with _get(url, timeout=timeout) as r:
                body = json.loads(r.read().decode("utf-8", "replace"))
            tag = str(body.get("tag_name") or body.get("name") or "")
            if not ver_of(tag):
                errs.append(f"{pre or '直连'}：拿到回应但没有版本号（{tag or '空'}）")
                continue
            return {"ok": True, "tag": tag, "version": ".".join(map(str, ver_of(tag))),
                    "notes": str(body.get("body") or "")[:4000],
                    "assets": body.get("assets") or [],
                    "page": str(body.get("html_url") or PAGE),
                    "source": url, "error": ""}
        except Exception as e:                 # noqa: BLE001  换下一个镜像，原因留着给人看
            errs.append(f"{pre or '直连'}：{type(e).__name__}: {e}")
    return {"ok": False, "tag": "", "version": "", "notes": "", "assets": [],
            "page": PAGE, "source": "", "error": "；".join(errs)[:400]}


def check(current: str = "", timeout: float = 8.0) -> dict:
    """查有没有新版。`current` 缺省读壳自己的 APP_VERSION。"""
    cur = str(current or config.APP_VERSION)
    got = latest(timeout=timeout)
    if not got.get("ok"):
        return {"ok": False, "current": cur, "latest": "", "newer": False,
                "asset": {}, "notes": "", "page": PAGE, "source": "",
                "error": got.get("error") or "查不到"}
    asset = pick(got.get("assets"))
    return {"ok": True, "current": cur, "latest": got["version"],
            "newer": newer(got["version"], cur), "asset": asset,
            "notes": got.get("notes") or "", "page": got.get("page") or PAGE,
            "source": got.get("source") or "", "tag": got.get("tag") or "",
            "error": "" if asset or not newer(got["version"], cur)
                     else "新版有了，但上游这次没挂安装包"}


def due(cfg: dict, now: float = 0, every_hours: float = EVERY_HOURS) -> bool:
    """自动更新开着、且距上次查过够久，就该查一次。"""
    up = (cfg or {}).get("update") or {}
    if not up.get("auto", True):
        return False
    last = float(up.get("last_check") or 0)
    now = float(now or time.time())
    return (now - last) >= max(float(every_hours), 0) * 3600


def _sha256(path: Path, stop=None, log=None) -> str:
    h = hashlib.sha256()
    done = 0
    with open(path, "rb") as f:
        while True:
            buf = f.read(1 << 20)
            if not buf:
                break
            if stop is not None and stop.is_set():
                raise RuntimeError("下载被取消")
            h.update(buf)
            done += len(buf)
            if log and done % (8 << 20) < (1 << 20):
                log(f"校验中 {done >> 20} MB")
    return h.hexdigest()


def download(asset: dict, dest_dir=None, log=None, stop=None,
             timeout: float = 60.0) -> dict:
    """下安装包到 `data/tmp/`，边下边核体积、下完核摘要。返回 `{ok, path, error, sha256}`。"""
    name = str((asset or {}).get("name") or "") or "Halm-Setup.exe"
    url = str((asset or {}).get("url") or "")
    if not url:
        return {"ok": False, "path": "", "error": "没有下载地址", "sha256": ""}
    dest = Path(dest_dir) if dest_dir else (Path(config.DATA_DIR) / "tmp")
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return {"ok": False, "path": "", "error": f"落不了盘：{e}", "sha256": ""}
    out = dest / re.sub(r"[^\w.\-]", "_", name)
    tmp = out.with_suffix(out.suffix + ".part")
    want = int((asset or {}).get("size") or 0)
    got = 0
    errs = []
    for pre in MIRRORS:
        try:
            if log:
                log(f"下载 {name}（{want >> 20} MB）← {pre or '直连'}")
            with _get(pre + url, timeout=timeout) as r, open(tmp, "wb") as f:
                while True:
                    buf = r.read(1 << 20)
                    if not buf:
                        break
                    if stop is not None and stop.is_set():
                        raise RuntimeError("下载被取消")
                    f.write(buf)
                    got += len(buf)
                    if log and want and got % (16 << 20) < (1 << 20):
                        log(f"{got * 100 // want}% · {got >> 20}/{want >> 20} MB")
            if want and got != want:
                raise RuntimeError(f"体积不对：拿到 {got}，上游写的是 {want}")
            tmp.replace(out)
            break
        except Exception as e:             # noqa: BLE001  换下一个通道，原因留给人看
            errs.append(f"{pre or '直连'}：{type(e).__name__}: {e}")
            try:
                tmp.unlink()
            except OSError:                # silent-ok: 半截文件本来就该消失
                pass
    else:
        return {"ok": False, "path": "", "error": "；".join(errs)[:400], "sha256": ""}

    want_sha = str((asset or {}).get("digest") or "")
    if want_sha.startswith("sha256:"):
        want_sha = want_sha.split(":", 1)[1].strip().lower()
    else:
        want_sha = ""
    try:
        got_sha = _sha256(out, stop=stop, log=log)
    except Exception as e:                 # noqa: BLE001
        return {"ok": False, "path": str(out), "error": f"校验读不动：{e}", "sha256": ""}
    if want_sha and got_sha != want_sha:
        return {"ok": False, "path": str(out), "sha256": got_sha,
                "error": f"摘要对不上（上游 {want_sha[:12]}…，拿到 {got_sha[:12]}…）"}
    if log:
        log("摘要一致" if want_sha else "上游没给摘要，只核了体积")
    return {"ok": True, "path": str(out), "error": "", "sha256": got_sha,
            "checked": bool(want_sha)}


def install(path, quiet: bool = True) -> bool:
    """静默装（NSIS `/S`）并交给安装器接管；壳自己随后该退就退。"""
    p = Path(str(path or ""))
    if not p.is_file():
        return False
    try:
        subprocess.Popen([str(p), "/S"] if quiet else [str(p)],
                         close_fds=True, cwd=str(p.parent))
        return True
    except OSError as e:
        logging.problem("update.install 起不来安装器", f"{p}：{e}")
        return False


__all__ = ["REPO", "API", "PAGE", "MIRRORS", "ver_of", "newer", "latest", "check",
           "pick", "due", "download", "install"]
