"""下载内核（yt-dlp.exe）的检测与升级 —— 纯逻辑，不碰界面。

内核是一个独立的可执行文件：`engines/freedl/tools/yt-dlp.exe`。
壳内的下载器只用这一个 exe（不再有「pip 装一份 / exe 一份」的双轨），
所以升级的判据就一条：**现在跑的是谁，就升谁**。

三条规矩：
- **读不到就说读不到**，不拿空串冒充版本（界面上会显示「没找到」）；
- **最新版查不到不等于已是最新**：镜像和 PyPI 都失败时返回空，界面说「查不到」；
- **升级只在人点的时候发生**，而且先落到 `.new` 校验（MZ 魔数 + 大小）再原子替换，
  绝不把半个 exe 盖上去。模型没有升内核的工具（升级会打断正在跑的任务）。

为什么照搬 FreeDL 母本的那套：它的 `job.py` 已经踩过一遍坑——
GitHub 直连国内实测只能到几十 KB/s，镜像要优先；版本号里带 `dev/a/b/rc/post`
的不能当正式版比较；下载要有总时限，不能只看单次 socket 超时。
"""
import json
import os
import re
import subprocess
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SHELL = os.path.dirname(HERE)

# 内核位置（引擎块在壳里，随壳走）
KERNEL = os.path.join(SHELL, "engines", "freedl", "tools",
                      "yt-dlp.exe" if os.name == "nt" else "yt-dlp")

# 查最新版：镜像优先、直连兜底（与 FreeDL 母本同一顺序）
PIP_INDEX = "https://mirrors.huaweicloud.com/repository/pypi/simple"
PYPI_JSON = "https://pypi.org/pypi/yt-dlp/json"
EXE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
EXE_MIRROR = "https://gh-proxy.com/" + EXE_URL

# 最新版查一次缓存半小时：界面上连点两下不该打两遍网
_CACHE = {"latest": "", "checked": 0.0}
_TTL = 1800


def kernel_path() -> str:
    return KERNEL


def _no_window():
    if os.name == "nt":
        return {"creationflags": 0x08000000}
    return {}


def local_version(timeout: int = 30) -> str:
    """跑一下 `--version`。没有内核 / 跑不起来都返回空串，由调用方说原因。"""
    if not os.path.isfile(KERNEL):
        return ""
    try:
        p = subprocess.run([KERNEL, "--version"], capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace",
                           **_no_window())
    except Exception:  # silent-ok: 跑不起来就没有版本号，界面会说「内核在但读不出版本」
        return ""
    lines = [x.strip() for x in (p.stdout or "").splitlines() if x.strip()]
    return lines[-1] if lines else ""


def version_key(v: str):
    """版本号转可比较的元组。带 dev/a/b/rc/post 的预发布版返回 None（不参与比大小）。"""
    v = (v or "").strip()
    if not v or re.search(r"(dev|a|b|rc|post)\d*", v):
        return None
    nums = re.findall(r"\d+", v)
    if not nums:
        return None
    return tuple(int(x) for x in nums[:4])


def _latest_from_pypi() -> str:
    try:
        req = urllib.request.Request(PYPI_JSON,
                                     headers={"User-Agent": "agent-shell-updater"})
        with urllib.request.urlopen(req, timeout=6) as r:
            info = (json.loads(r.read().decode("utf-8") or "{}") or {}).get("info") or {}
        return str(info.get("version") or "")
    except Exception:  # silent-ok: 单个源查不到就换下一个，两个都失败由 check() 说「查不到最新版」
        return ""


def _latest_from_mirror() -> str:
    try:
        req = urllib.request.Request(PIP_INDEX + "/yt-dlp/",
                                     headers={"User-Agent": "agent-shell-updater"})
        with urllib.request.urlopen(req, timeout=8) as r:
            html = r.read().decode("utf-8", "replace")
        best, best_key = "", None
        for m in re.finditer(r"yt_dlp-([0-9][0-9A-Za-z.]*)-py3", html):
            cand = m.group(1)
            k = version_key(cand)
            if k and (best_key is None or k > best_key):
                best, best_key = cand, k
        return best
    except Exception:  # silent-ok: 镜像不通是常事，另一条源还会问一次
        return ""


def latest_version(force: bool = False) -> str:
    """最新正式版。两个源都问不到就返回空串（界面据此说「查不到」，不说「已最新」）。"""
    now = time.time()
    if not force and _CACHE["latest"] and now - _CACHE["checked"] < _TTL:
        return _CACHE["latest"]
    best, best_key = "", None
    for v in (_latest_from_mirror(), _latest_from_pypi()):
        k = version_key(v)
        if k and (best_key is None or k > best_key):
            best, best_key = v, k
    if best:
        _CACHE["latest"] = best
        _CACHE["checked"] = now
    return best


def check(force_net: bool = False) -> dict:
    """给界面用的一次性体检：本机版本、最新版、要不要升、各自的原因。

    注意 `can_upgrade` 只在两边都读到版本且新的更大时才为真；
    任一读不到都为假，但会带上 `why` 说清楚是哪一步没成。
    `install=True` 表示本机压根没有内核（新机器 / `engines/` 不进仓库），
    这时按钮的动作是「装一个」而不是「换一个」。
    """
    path = kernel_path()
    if not os.path.isfile(path):
        new = latest_version(force=force_net)
        return {"ok": True, "path": path, "cur": "", "new": new,
                "can_upgrade": bool(new), "install": True,
                "why": f"本机还没装内核（{new} 可装）" if new else "本机还没装内核，也查不到最新版"}
    cur = local_version()
    if not cur:
        return {"ok": False, "path": path, "cur": "", "new": "",
                "can_upgrade": False, "why": "内核在，但 `--version` 跑不出来"}
    new = latest_version(force=force_net)
    if not new:
        return {"ok": True, "path": path, "cur": cur, "new": "",
                "can_upgrade": False, "why": "查不到最新版（镜像和 PyPI 都没通）"}
    kc, kn = version_key(cur), version_key(new)
    can = bool(kc and kn and kn > kc)
    return {"ok": True, "path": path, "cur": cur, "new": new,
            "can_upgrade": can,
            "why": "" if can else "已是最新"}


def _download_exe(dest: str, url: str, timeout: int = 180,
                  deadline: int = 600) -> tuple:
    """下载到 `.new`，校验 MZ 魔数 + 大小，再原子替换。返回 (ok, 说明)。

    `timeout` 是单次 socket 操作上限（慢速滴流不会触发），`deadline` 才是总时限。
    """
    tmp = dest + ".new"
    t0 = time.time()
    try:
        req = urllib.request.Request(
            url, headers={"User-Agent": "agent-shell-updater"})
        with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
            while True:
                if time.time() - t0 > deadline:
                    raise TimeoutError("超过总时限 %ds" % deadline)
                chunk = r.read(1024 * 256)
                if not chunk:
                    break
                f.write(chunk)
        size = os.path.getsize(tmp)
        with open(tmp, "rb") as f:
            magic = f.read(2)
        if size < 5 * 1024 * 1024 or magic != b"MZ":
            _unlink(tmp)
            return False, "下载下来的不是有效 exe（%d 字节，魔数 %r）" % (size, magic)
        os.replace(tmp, dest)
        return True, "已下载并替换（%d 字节）" % size
    except Exception as e:                             # noqa: BLE001 各种网络/权限错一起说
        _unlink(tmp)
        return False, "下载失败：%s: %s" % (type(e).__name__, str(e)[:200])


def _unlink(path: str) -> None:
    try:
        os.remove(path)
    except Exception:  # silent-ok: 临时文件删不掉不影响晋级结果，下次写会被覆盖
        pass


def upgrade(deadline: int = 600) -> tuple:
    """下载最新内核并换上（本机没有就装一个）。返回 (ok, 说明)。

    Windows 上正在被执行的 exe 换不掉（另一个下载任务正拿它干活），
    那种情况下 os.replace 会抛 PermissionError，这里会翻成人话。
    `engines/` 不进仓库（22MB exe + 158MB ffmpeg），所以「新机器第一次」
    走的就是这条路：先把目录建出来，再下载。
    """
    path = kernel_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except Exception as e:  # noqa: BLE001 建不出目录就明说，别装作在下载
        return False, f"建不出内核目录：{type(e).__name__}: {e}"
    ok, detail = _download_exe(path, EXE_MIRROR, deadline=deadline)
    if not ok:
        ok, detail = _download_exe(path, EXE_URL, deadline=deadline)
    if ok:
        _CACHE["checked"] = 0.0                        # 升完让下次检测重新问最新版
    return ok, detail


def readable_size(n) -> str:
    try:
        n = float(n or 0)
    except (TypeError, ValueError):  # silent-ok: 数字解析不出来就不显示体积，不拿 0 冒充
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def kernel_size() -> str:
    return readable_size(os.path.getsize(KERNEL)) if os.path.isfile(KERNEL) else ""


def summary() -> str:
    """一行摘要，给别处（日志/状态栏）用。"""
    v = local_version()
    return f"yt-dlp {v} · {kernel_size()}" if v else "内核没找到"
