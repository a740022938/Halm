# -*- coding: utf-8 -*-
"""FreeDL 工具模块：Job 类 + 所有工具函数。

职责：
  - Job 数据类
  - 版本检测 / 升级
  - 测速 / 智能线程
  - 站点分流 / 代理
  - 分析 / 类型识别
  - 通知 / 关机
  - 构建 yt-dlp 参数
"""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

CODE = os.path.dirname(os.path.abspath(__file__))          # 代码目录（index.html 在这）


def _resolve_dirs(code):
    """定准「数据目录 / 引擎目录 / 宿主根」，认不出来才退回原地。

    以前只认 FREEDL_DATA / FREEDL_ROOT 两个环境变量，谁启动谁负责设。忘了设
    不会报错，只会读一份不存在的 config.json → 全部默认值 → 模型落到系统盘的
    ~/Downloads（本机实测踩过：8.4G 直冲 C 盘，而配置里写好的 hf_dir 根本没被读）。
    这种"静默走默认"比报错难查得多，所以壳内布局自己认得出来就自己认：

        <宿主>/mcp/freedl/app      ← 这里（code）
        <宿主>/data/freedl         ← 数据（config.json / freedl.db）
        <宿主>/engines/freedl      ← 引擎（tools/yt-dlp.exe、tools/pot…）

    顺序：显式环境变量 > 认壳内布局 > 源码独立版原地。
    """
    env_data = (os.environ.get("FREEDL_DATA") or "").strip()
    env_root = (os.environ.get("FREEDL_ROOT") or "").strip()
    if env_data or env_root:
        return env_data or code, env_root or os.path.dirname(code), ""

    host = os.path.dirname(os.path.dirname(os.path.dirname(code)))   # app → freedl → mcp → 宿主
    data = os.path.join(host, "data", "freedl")
    engine = os.path.join(host, "engines", "freedl")
    if os.path.isdir(data) or os.path.isdir(engine):
        try:
            os.makedirs(data, exist_ok=True)      # 数据目录可以按需建；引擎目录不能乱造
        except OSError:
            pass
        return data, engine, host
    return code, os.path.dirname(code), ""


# 数据目录 / 引擎目录 / 宿主根（独立版时 HOST 为空串：不替人猜模型该放哪）
BASE, ROOT, HOST = _resolve_dirs(CODE)
CONFIG_PATH = os.path.join(BASE, "config.json")
IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0

# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #

DEFAULT_CFG = {
    "download_dir": os.path.join(os.path.expanduser("~"), "Downloads", "FreeDL"),
    "concurrency": 2,
    "fragments": 8,
    "chunk_size": "10M",
    "cookies_browser": "",
    "cookies_file": "",
    "proxy": "",
    "proxy_mode": "auto",
    "direct_hosts": "",
    "notify": True,
    "after_action": "none",
    "open_folder": False,
    "limit_rate": "",
    "sub_langs": "zh-Hans,zh-CN,zh,en",
    "ffmpeg_dir": "",
    "port": 8787,
    # HF 模型下载：镜像前缀 + 落盘根目录（空则用 download_dir）。
    # 落点固定为 <hf_dir>/<作者>__<仓库>/<原路径>，与 LocModel 的模型目录一致。
    "hf_mirror": "https://hf-mirror.com",
    # 模型落盘根目录；留空则回退到 download_dir（换机器/装机时不写死盘符）
    "hf_dir": "",
    # gated 仓库（部分 abliterated / 商用模型）要登录才能拉，填 hf_ 开头的 token；只存本地
    "hf_token": "",
    # ModelScope 源：实测比 hf-mirror 快约 7 倍（单文件 22.9 → 160+ MB/s）
    "ms_mirror": "https://modelscope.cn",
    # 打开时 HF 链接会先探测 ModelScope 同仓库同名文件，命中就改投 MS
    "ms_prefer": True,
    # 打开时 HF 文件自动归档到 hf_dir（LocModel 能直接扫描到）；关闭则当普通直链处理
    "hf_auto_dir": True,
    # 迅雷云盘分享解析：Cookie 整串 + captcha 设备签名令牌，只存本地，不出明文
    "xl_cookie": "",
    "xl_captcha": "",
    "xl_pass_token": "",
    "xl_client_id": "Xqp0kJBXWhwaTpB6",
}

PIP_INDEX = "https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple"
CFG_LOCK = threading.RLock()


def model_root(cfg=None):
    """模型落盘根：配了能用的就用，否则按壳的布局给 <宿主>/models。

    规则单独留一份，是为了能被测到——塞在 load_cfg 里只能测「本次读出来是什么」，
    测不到「换台机器/配置留空时该是什么」，而那正是会出事的那个分支。
    宿主都认不出来（源码独立版）就给空串，让调用方回退下载目录，不替人猜盘符。
    """
    cfg = cfg or {}
    hd = (cfg.get("hf_dir") or "").strip()
    if hd and os.path.isdir(os.path.dirname(hd) or hd):
        return hd
    return os.path.join(HOST, "models") if HOST else ""


def load_cfg():
    with CFG_LOCK:
        cfg = dict(DEFAULT_CFG)
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
        except Exception:
            pass
        d = cfg.get("download_dir") or ""
        parent = os.path.dirname(d) if d else ""
        if not d or not parent or not os.path.isdir(parent):
            cfg["download_dir"] = DEFAULT_CFG["download_dir"]
        cfg["hf_dir"] = model_root(cfg)
        fd = cfg.get("ffmpeg_dir") or ""
        if fd and not os.path.isfile(os.path.join(fd, "ffmpeg.exe" if IS_WIN else "ffmpeg")):
            cfg["ffmpeg_dir"] = ""
        return cfg


def save_cfg(cfg):
    with CFG_LOCK:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- #
# 工具定位
# --------------------------------------------------------------------------- #

_COOKIE_COPIES = []


def cookie_copy(src=None):
    """给 yt-dlp 一份 cookies 副本，原件只读。

    yt-dlp 的 --cookies 不是只读的：它把 jar 读进来，收尾时整个写回原路径。
    直接喂用户导出的文件，每下一条就被精简一次——HttpOnly 行被改写、异域
    cookie 被丢掉，实测 SAPISID / LOGIN_INFO 会整个消失，然后就开始报
    「Sign in to confirm you're not a bot」。所以统一走临时副本。
    """
    src = src or (load_cfg() or {}).get("cookies_file") or ""
    if not src or not os.path.isfile(src):
        return ""
    try:
        import shutil
        import tempfile
        fd, dst = tempfile.mkstemp(prefix="freedl_ck_", suffix=".txt")
        os.close(fd)
        shutil.copyfile(src, dst)
        _COOKIE_COPIES.append(dst)
        return dst
    except Exception:
        return src


def cleanup_cookie_copies():
    for p in _COOKIE_COPIES:
        try:
            os.remove(p)
        except Exception:
            pass
    _COOKIE_COPIES.clear()


def find_ytdlp():
    """找一个能跑的 yt-dlp。返回拼好的命令行前缀（不含参数）。

    顺序：壳内自带 tools\\yt-dlp.exe → PATH 里的 yt-dlp → 打包版内嵌模块 → 便携 Python 的 -m

    自带的必须排第一。系统里那个（常见是 Python Scripts 下装的）版本旧、也没装
    PO Token 插件，YouTube 会直接给空格式，而界面上"yt-dlp 有版本号"看起来一切正常，
    极难排查——真机上就踩过一次。
    """
    local = os.path.join(ROOT, "tools", "yt-dlp.exe")
    if os.path.isfile(local):
        return [local]
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    try:
        import yt_dlp  # noqa: F401
    except Exception:
        return None
    if getattr(sys, "frozen", False):
        # 打包后 sys.executable 就是 FreeDL.exe，它没有 -m 语义：
        # 用 server.py 里的 --ytdlp 分支当入口，参数原样转给内嵌的 yt_dlp.main()
        return [sys.executable, "--ytdlp"]
    return [sys.executable, "-m", "yt_dlp"]


def find_ffmpeg_dir():
    cfg = load_cfg()
    cands = [
        os.path.join(ROOT, "tools", "ffmpeg", "bin"),
        os.path.join(ROOT, "tools", "ffmpeg"),
    ]
    if cfg.get("ffmpeg_dir"):
        cands.append(cfg["ffmpeg_dir"])
    exe = shutil.which("ffmpeg")
    if exe:
        cands.append(os.path.dirname(exe))
    for d in cands:
        if d and os.path.isfile(os.path.join(d, "ffmpeg.exe" if IS_WIN else "ffmpeg")):
            return d
    return ""


# --------------------------------------------------------------------------- #
# YouTube 增强链路：PO Token（bgutil）+ JS 运行时（Deno）+ 避开 SABR
#
# YouTube 现在对带登录态的请求强制要 PO Token，网页 client 又只给 SABR 流，
# 单靠 yt-dlp 单文件会看到三种现象：
#   PO Token Providers: none          → 被判机器人
#   n challenge solving failed        → 签名解不了，格式全丢
#   Some web client https formats ... → 只有 storyboard（SABR）
# 三件套补齐后才有正常格式。缺任何一件都只是「看起来在跑」，下回来是空。
# --------------------------------------------------------------------------- #

POT_PORT = 4416
POT_DIR_NAME = os.path.join("tools", "pot")
GH_MIRROR = "https://gh-proxy.com/"
POT_EXE_URL = ("https://github.com/jim60105/bgutil-ytdlp-pot-provider-rs/releases/"
               "latest/download/bgutil-pot-windows-x86_64.exe")
POT_PLUGIN_URL = ("https://github.com/jim60105/bgutil-ytdlp-pot-provider-rs/releases/"
                  "latest/download/bgutil-ytdlp-pot-provider-rs.zip")
DENO_URL = ("https://github.com/denoland/deno/releases/latest/download/"
            "deno-x86_64-pc-windows-msvc.zip")

POT_PROC = {"p": None}


def pot_exe():
    p = os.path.join(ROOT, POT_DIR_NAME, "bgutil-pot.exe" if IS_WIN else "bgutil-pot")
    return p if os.path.isfile(p) else ""


def pot_plugin_dir():
    d = os.path.join(ROOT, POT_DIR_NAME, "plugins")
    return d if os.path.isdir(os.path.join(d, "bgutil-ytdlp-pot-provider")) else ""


def deno_exe():
    p = os.path.join(ROOT, "tools", "deno", "deno.exe" if IS_WIN else "deno")
    return p if os.path.isfile(p) else ""


def is_youtube(url):
    u = (url or "").lower()
    return "youtube.com/" in u or "youtu.be/" in u or "youtube-nocookie.com/" in u


def youtube_args(url):
    """YouTube 专用增强参数。非 YouTube 链接返回 []（不影响其它站点）。"""
    if not is_youtube(url):
        return []
    args = []
    pd = pot_plugin_dir()
    if pd and pot_exe():
        args += ["--plugin-dirs", pd]
        args += ["--extractor-args",
                 "youtubepot-bgutilhttp:base_url=http://127.0.0.1:%d" % POT_PORT]
        # web client 被强制 SABR（只吐 storyboard），排除它；fetch_pot=always
        # 保证连 gvs 用的 token 也一并去取。
        args += ["--extractor-args", "youtube:player_client=default,-web;fetch_pot=always"]
    d = deno_exe()
    if d:
        args += ["--js-runtimes", "deno:" + d]
    return args


def pot_alive(timeout=1.5):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/ping" % POT_PORT,
                                    timeout=timeout) as r:
            return getattr(r, "status", 200) == 200
    except Exception:
        return False


def pot_version():
    """POT 服务版本；服务没在跑返回空串。"""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/ping" % POT_PORT,
                                    timeout=2) as r:
            return str((json.loads(r.read().decode("utf-8")) or {}).get("version") or "")
    except Exception:
        return ""


def ensure_pot(wait=6.0):
    """确保 POT 服务在跑，没跑就拉起。返回 (ok, 说明)。"""
    exe = pot_exe()
    if not exe:
        return False, "缺少 tools/pot/bgutil-pot.exe"
    if pot_alive():
        return True, "已在运行 v" + pot_version()
    try:
        POT_PROC["p"] = subprocess.Popen(
            [exe, "server", "--port", str(POT_PORT), "--host", "127.0.0.1"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, cwd=os.path.dirname(exe),
            creationflags=CREATE_NO_WINDOW)
    except Exception as e:
        return False, "启动失败: " + str(e)[:200]
    t0 = time.time()
    while time.time() - t0 < wait:
        if pot_alive(0.5):
            return True, "已启动 v" + pot_version()
        time.sleep(0.3)
    return False, "启动后 %d 秒内没响应" % int(wait)


def stop_pot():
    """收口 POT 子进程。FreeDL 退出时必须调，否则留孤儿占 4416。"""
    p = POT_PROC.get("p")
    if p is not None and p.poll() is None:
        try:
            p.terminate()
            p.wait(timeout=5)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    POT_PROC["p"] = None


# --------------------------------------------------------------------------- #
# 版本
# --------------------------------------------------------------------------- #

VERSION_CACHE = {"local": "", "latest": "", "checked": 0.0}
UPDATE_LOCK = threading.Lock()


def local_version():
    if VERSION_CACHE["local"]:
        return VERSION_CACHE["local"]
    v = ""
    try:
        rc, out = run_capture((find_ytdlp() or []) + ["--version"], timeout=30)
        lines = [x.strip() for x in (out or "").splitlines() if x.strip()]
        if lines:
            v = lines[-1]
    except Exception:
        pass
    VERSION_CACHE["local"] = v
    return v


def version_key(v):
    v = (v or "").strip()
    if not v or re.search(r"(dev|a|b|rc|post)\d*", v):
        return None
    nums = re.findall(r"\d+", v)
    if not nums:
        return None
    return tuple(int(x) for x in nums[:4])


def _latest_from_pypi():
    try:
        with urllib.request.urlopen("https://pypi.org/pypi/yt-dlp/json", timeout=6) as r:
            info = (json.loads(r.read().decode("utf-8")) or {}).get("info") or {}
        return info.get("version", "") or ""
    except Exception:
        return ""


def _latest_from_mirror():
    try:
        with urllib.request.urlopen(PIP_INDEX + "/yt-dlp/", timeout=8) as r:
            html = r.read().decode("utf-8", "replace")
        best, best_key = "", None
        for m in re.finditer(r"yt_dlp-([0-9][0-9A-Za-z.]*)-py3", html):
            cand = m.group(1)
            k = version_key(cand)
            if k and (best_key is None or k > best_key):
                best, best_key = cand, k
        return best
    except Exception:
        return ""


def latest_version(force=False):
    now = time.time()
    if not force and VERSION_CACHE["latest"] and now - VERSION_CACHE["checked"] < 1800:
        return VERSION_CACHE["latest"]
    best, best_key = "", None
    for v in (_latest_from_mirror(), _latest_from_pypi()):
        k = version_key(v)
        if k and (best_key is None or k > best_key):
            best, best_key = v, k
    if not best:
        best = VERSION_CACHE["latest"]
    VERSION_CACHE["latest"] = best
    VERSION_CACHE["checked"] = now
    return best


def has_update():
    cur, new = local_version(), latest_version()
    kc, kn = version_key(cur), version_key(new)
    return bool(kc and kn and kn > kc)


YTDLP_EXE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
# 国内直连 GitHub release 实测仅 ~70KB/s 且无进度反馈时极像卡死，镜像优先、直连兜底
YTDLP_EXE_MIRROR = "https://gh-proxy.com/" + YTDLP_EXE_URL


def _download_ytdlp_exe(dest, timeout=180, url=YTDLP_EXE_URL, deadline=600):
    """打包版升级：下载最新 yt-dlp.exe 到 dest。返回 (ok, 说明)。

    timeout 是单次 socket 操作上限，慢速滴流不会触发；deadline 才是总时限。
    """
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".exe.part")   # 落 %TEMP%，别在目标目录里写新 exe
    os.close(fd)
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "FreeDL-Updater"})
        with _opener(url).open(req, timeout=timeout) as r, open(tmp, "wb") as f:
            while True:
                if time.time() - t0 > deadline:
                    raise TimeoutError("超过总时限 %ds" % deadline)
                chunk = r.read(1024 * 256)
                if not chunk:
                    break
                f.write(chunk)
        size = os.path.getsize(tmp)
        # 基础校验：PE 可执行文件 + 合理大小（yt-dlp.exe 通常 > 10MB）
        with open(tmp, "rb") as f:
            magic = f.read(2)
        if size < 5 * 1024 * 1024 or magic != b"MZ":
            try:
                os.remove(tmp)
            except Exception:
                pass
            return False, "下载文件不是有效的 exe(size=%d, magic=%r)" % (size, magic)
        ok, why = _swap_in(tmp, dest)       # 同 S10-10：拷贝+重试，别赌一次改名
        if not ok:
            return False, why
        return True, "已下载 %d 字节" % size
    except Exception as e:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False, "下载异常: " + str(e)[:300]
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


def deno_version():
    d = deno_exe()
    if not d:
        return ""
    try:
        rc, out = run_capture([d, "--version"], timeout=15)
        for line in (out or "").splitlines():
            if line.strip().lower().startswith("deno"):
                return line.strip()
    except Exception:
        pass
    return ""


def _swap_in(tmp, dest, tries=8):
    """把下好的临时文件落成正式文件名。返回 (ok, 说明)。

    **为什么不直接下到目标目录再改名。** 现场（S10-10）：YouTube 组件补到一半死在
    `[WinError 5] 拒绝访问: ...bgutil-pot.exe.part -> ...bgutil-pot.exe`——刚从网上
    落地、还没被放行的 exe，会被 Windows 安全中心/受控文件夹访问攥着，改名一句
    「拒绝访问」就整个失败。现在改成「先落在 %TEMP%，再拷成正式名」：拷贝不要求
    拿到原文件的改名权，扫描只会让它慢一点。真碰上锁，退避重试——扫描一般几秒完。
    """
    last = ""
    for i in range(max(1, tries)):
        try:
            if os.path.exists(dest):
                os.remove(dest)             # 旧版先撤；它也可能正被攥着，那就下一轮再来
            shutil.copyfile(tmp, dest)
            return True, ""
        except OSError as e:
            last = str(e)[:200]
            if i < tries - 1:
                time.sleep(0.3 + 0.4 * i)
    return False, ("落到 %s 时被系统拒了（%s）。这多半是 Windows 安全中心或"
                   "受控文件夹访问在扫刚下来的 exe：稍后重试一次；老是拦就把 Halm "
                   "挪到 C:\\Halm 这类不受保护的位置。" % (os.path.basename(dest), last))


def _download_raw(url, dest, min_size=1024 * 512, timeout=180, deadline=900):
    """通用下载：临时名 + 体积校验 + 落到正式名。返回 (ok, 说明)。"""
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".part")      # 落 %TEMP%：避开目标目录的扫描锁
    os.close(fd)
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "FreeDL-Updater"})
        with _opener(url).open(req, timeout=timeout) as r, open(tmp, "wb") as f:
            while True:
                if time.time() - t0 > deadline:
                    raise TimeoutError("超过总时限 %ds" % deadline)
                chunk = r.read(1024 * 256)
                if not chunk:
                    break
                f.write(chunk)
        size = os.path.getsize(tmp)
        if size < min_size:
            os.remove(tmp)
            return False, "下载体积异常(%d 字节)" % size
        ok, why = _swap_in(tmp, dest)
        if not ok:
            return False, why
        return True, "已下载 %d 字节" % size
    except Exception as e:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False, "下载异常: " + str(e)[:300]
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


def _install_pot_plugin(d):
    """下载并铺开 yt-dlp 插件。目录结构必须是
    plugins/bgutil-ytdlp-pot-provider/yt_dlp_plugins/extractor/*.py
    —— 直接把 yt_dlp_plugins 放在 plugins 根下 yt-dlp 是不认的。"""
    import zipfile
    zpath = os.path.join(d, "plugin.zip")
    ok, detail = _download_raw(GH_MIRROR + POT_PLUGIN_URL, zpath, 1024)
    if not ok:
        ok, detail = _download_raw(POT_PLUGIN_URL, zpath, 1024)
    if not ok:
        return False, detail
    tmp = os.path.join(d, "_plugin_tmp")
    try:
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp, exist_ok=True)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(tmp)
        src = os.path.join(tmp, "yt_dlp_plugins")
        if not os.path.isdir(src):
            return False, "zip 里没有 yt_dlp_plugins"
        dst = os.path.join(d, "plugins", "bgutil-ytdlp-pot-provider")
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(dst, exist_ok=True)
        shutil.move(src, os.path.join(dst, "yt_dlp_plugins"))
        return True, "插件已更新"
    except Exception as e:
        return False, "插件解压失败: " + str(e)[:200]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            os.remove(zpath)
        except Exception:
            pass


def _update_pot():
    d = os.path.join(ROOT, POT_DIR_NAME)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception as e:
        return {"ok": False, "error": "建目录失败: " + str(e)[:200]}
    exe = os.path.join(d, "bgutil-pot.exe" if IS_WIN else "bgutil-pot")
    old = pot_version()
    log = []
    ok, detail = _download_raw(GH_MIRROR + POT_EXE_URL, exe, 5 * 1024 * 1024,
                               timeout=60, deadline=240)
    if not ok:
        ok, detail = _download_raw(POT_EXE_URL, exe, 5 * 1024 * 1024,
                                   timeout=60, deadline=240)
    log.append("内核: " + detail)
    if not ok:
        return {"ok": False, "old": old, "new": old, "changed": False,
                "log": log, "error": detail}
    okp, detailp = _install_pot_plugin(d)
    log.append("插件: " + detailp)
    stop_pot()
    oks, details = ensure_pot()
    log.append("服务: " + details)
    new = pot_version()
    return {"ok": bool(oks), "old": old, "new": new,
            "changed": bool(new) and new != old,
            "log": log, "error": "" if oks else details}


def _update_deno():
    import zipfile
    d = os.path.join(ROOT, "tools", "deno")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception as e:
        return {"ok": False, "error": "建目录失败: " + str(e)[:200]}
    zpath = os.path.join(d, "deno.zip")
    ok, detail = _download_raw(GH_MIRROR + DENO_URL, zpath, 5 * 1024 * 1024,
                               timeout=60, deadline=240)
    if not ok:
        ok, detail = _download_raw(DENO_URL, zpath, 5 * 1024 * 1024,
                                   timeout=60, deadline=240)
    if not ok:
        return {"ok": False, "old": "", "new": "", "changed": False,
                "log": [detail], "error": detail}
    old = deno_version()
    try:
        with zipfile.ZipFile(zpath) as z:
            z.extractall(d)
        os.remove(zpath)
    except Exception as e:
        return {"ok": False, "old": old, "new": old, "changed": False,
                "log": [detail], "error": "解压失败: " + str(e)[:200]}
    new = deno_version()
    return {"ok": bool(new), "old": old, "new": new, "changed": bool(new) and new != old,
            "log": [detail], "error": "" if new else "解压后找不到 deno.exe"}


def do_update(target="ytdlp"):
    if not UPDATE_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "已经有一个更新在进行中"}
    try:
        t = (target or "ytdlp").lower()
        if t == "pot":
            return _update_pot()
        if t == "deno":
            return _update_deno()
        old = local_version()
        # 判据只有一个：**现在跑的是谁，就升谁**。
        #
        # find_ytdlp() 的顺序是   PATH 里的 yt-dlp → tools\yt-dlp.exe →
        #                        （打包版）内嵌模块 → python -m yt_dlp
        # 所以「装在便携 Python 里」不等于「在用」。只要 tools\yt-dlp.exe 存在、
        # PATH 里又没有 yt-dlp，真正干活的就是那个 exe —— 这时候只跑 pip，
        # 装的是 site-packages，版本号一点不变，界面上就成了
        # 「升级成功、版本没变、按钮还能再点」，还白等两次 pip 的时间（实测 74 秒）。
        exe = os.path.join(ROOT, "tools", "yt-dlp.exe")
        # find_ytdlp() 现在自带优先，所以只要 tools\yt-dlp.exe 在，干活的就是它
        uses_own_exe = os.path.isfile(exe)
        if getattr(sys, "frozen", False) or uses_own_exe:
            # 下载最新独立 exe 覆盖 tools\yt-dlp.exe。
            ok, detail = _download_ytdlp_exe(exe, url=YTDLP_EXE_MIRROR)
            if not ok:
                ok, detail = _download_ytdlp_exe(exe, url=YTDLP_EXE_URL)
            # 替换 exe 后本进程持有的是旧句柄，local_version() 可能暂时读不到。
            # 从 GitHub URL 取不到版本时用最新版探测值兜底，保证界面立即刷新。
            new = ""
            if ok:
                try:
                    new = latest_version(force=True) or ""
                except Exception:
                    new = ""
                VERSION_CACHE["local"] = new
            else:
                VERSION_CACHE["local"] = ""
            return {
                "ok": ok,
                "old": old,
                "new": new,
                "changed": version_key(new) != version_key(old),
                "log": [detail],
                "error": "" if ok else detail,
            }
        # 走到这儿说明在用包（或 PATH 版），pip 才有意义。
        # PATH 版不归我们管：装进 site-packages 也升不到它，说清楚比默默白跑强。
        sys_exe = shutil.which("yt-dlp")
        if sys_exe and not os.path.isfile(exe):
            return {"ok": False, "old": old, "new": old, "changed": False, "log": [],
                    "error": "现在用的是系统 PATH 里的 yt-dlp：" + sys_exe +
                             "\nFreeDL 不接管它，也没法替它升级——要用装它的那个方式升"
                             "（pip / scoop / winget）。或者把它删掉，改用 FreeDL 自带的。"}
        cmd = [sys.executable, "-m", "pip", "install", "-U", "yt-dlp", "-i", PIP_INDEX,
               "--disable-pip-version-check", "--no-input"]
        rc, out = run_capture(cmd, timeout=900)
        VERSION_CACHE["local"] = ""
        new = local_version()

        if rc == 0 and new and version_key(new) and version_key(old) == version_key(new):
            official = _latest_from_pypi()
            if version_key(official) and version_key(official) > version_key(new):
                rc2, out2 = run_capture(
                    [sys.executable, "-m", "pip", "install", "-U", "yt-dlp",
                     "-i", "https://pypi.org/simple", "--disable-pip-version-check", "--no-input"],
                    timeout=900)
                VERSION_CACHE["local"] = ""
                if rc2 == 0:
                    new = local_version()
                    out = (out or "") + "\n" + (out2 or "")

        lines = [x for x in (out or "").splitlines() if x.strip()]
        ok = rc == 0
        return {
            "ok": ok,
            "old": old,
            "new": new,
            "changed": version_key(new) != version_key(old),
            "log": lines[-14:],
            "error": "" if ok else "\n".join(lines[-6:]),
        }
    except Exception as e:
        return {"ok": False, "error": str(e)[:400]}
    finally:
        UPDATE_LOCK.release()


def run_capture(cmd, timeout=120):
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    p = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
        creationflags=CREATE_NO_WINDOW,
    )
    return p.returncode, p.stdout or ""


# --------------------------------------------------------------------------- #
# 测速 & 线程
# --------------------------------------------------------------------------- #

SPEED_URLS = [
    "https://mirrors.tuna.tsinghua.edu.cn/speedtest/1000mb.bin",
    "https://registry.npmmirror.com/-/binary/ffmpeg-builds/v8.1.3/ffmpeg-8.1.3-linux-x64-gpl.tar.xz",
]
SPEED_CACHE = {"mbps": 0.0, "ts": 0.0}
SPEED_LOCK = threading.Lock()


def _probe(url, start, seconds, acc):
    total = 0
    t0 = time.time()
    try:
        req = urllib.request.Request(
            url,
            headers={
                "Range": "bytes=%d-%d" % (start, start + 32 * 1024 * 1024 - 1),
                "User-Agent": "FreeDL/1.0",
            },
        )
        with urllib.request.urlopen(req, timeout=12) as r:
            while time.time() - t0 < seconds:
                buf = r.read(262144)
                if not buf:
                    break
                total += len(buf)
    except Exception:
        pass
    acc.append((total, max(0.1, time.time() - t0)))


def quick_speedtest(seconds=4, conns=3, force=False):
    with SPEED_LOCK:
        now = time.time()
        if not force and SPEED_CACHE["mbps"] and now - SPEED_CACHE["ts"] < 1800:
            return SPEED_CACHE["mbps"], True
        mbps = 0.0
        for url in SPEED_URLS:
            acc = []
            t0 = time.time()
            ths = []
            for i in range(max(1, conns)):
                t = threading.Thread(target=_probe, args=(url, i * 40 * 1024 * 1024, seconds, acc))
                t.daemon = True
                ths.append(t)
                t.start()
            for t in ths:
                t.join(seconds + 12)
            elapsed = max(0.5, time.time() - t0)
            total = sum(a[0] for a in acc)
            mbps = total * 8 / elapsed / 1e6
            if mbps > 0.5:
                break
        if mbps > 0:
            SPEED_CACHE["mbps"] = mbps
            SPEED_CACHE["ts"] = time.time()
        return round(SPEED_CACHE["mbps"], 1), False


def tier_threads(mbps):
    if mbps < 30:
        return 3
    if mbps < 80:
        return 4
    if mbps < 200:
        return 6
    if mbps < 400:
        return 10
    if mbps < 700:
        return 12
    return 16


# --------------------------------------------------------------------------- #
# 站点分流
# --------------------------------------------------------------------------- #

DOMESTIC_TLDS = {"cn"}

DOMESTIC_HOSTS = {
    "bilibili.com", "b23.tv", "bilivideo.com", "hdslb.com",
    "douyin.com", "iesdouyin.com", "iqiyi.com", "youku.com", "alicdn.com",
    "qq.com", "gtimg.com", "weixin.qq.com", "163.com", "126.com",
    "weibo.com", "weibo.cn", "zhihu.com", "zhimg.com",
    "taobao.com", "tmall.com", "jd.com", "baidu.com", "baidustatic.com", "bdimg.com",
    "huawei.com", "aliyun.com", "aliyuncs.com", "tencent.com", "csdn.net",
    "cctv.com", "mgtv.com", "sohu.com", "sina.com.cn", "sinaimg.cn",
    "t.cn", "kuaishou.com", "ksyuncs.com", "xiaohongshu.com", "xhscdn.com", "acfun.cn",
    "mirrors.tuna.tsinghua.edu.cn", "tuna.tsinghua.edu.cn", "hf-mirror.com",
    "npmmirror.com", "registry.npmmirror.com", "ustc.edu.cn", "mirrors.ustc.edu.cn",
}


def is_domestic(host):
    host = (host or "").lower()
    if not host:
        return True
    if host in ("localhost", "127.0.0.1") or re.match(r"^\d{1,3}(\.\d{1,3}){3}$", host):
        return True
    tld = host.rsplit(".", 1)[-1]
    if tld in DOMESTIC_TLDS or host.endswith(".cn"):
        return True
    return any(host == d or host.endswith("." + d) for d in DOMESTIC_HOSTS)


def proxy_for(url):
    cfg = load_cfg()
    proxy = (cfg.get("proxy") or "").strip()
    if not proxy:
        return None
    mode = (cfg.get("proxy_mode") or "auto").strip().lower()
    if mode in ("off", "none", "direct", "直连"):
        return None
    if mode in ("all", "proxy", "global", "全局", "代理"):
        return proxy
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    extra_raw = cfg.get("direct_hosts") or ""
    extra = {s.strip().lower() for s in extra_raw.replace("，", ",").split(",") if s.strip()}
    if any(host == s or host.endswith("." + s) for s in extra):
        return None
    return None if is_domestic(host) else proxy


def system_proxy():
    """Windows 系统代理（「设置 → 网络和 Internet → 代理」那一栏），读不到返回空。

    S10-7 现场：用户在虚拟机里把系统代理连好了、浏览器能上外网，但下载器「升级内核」
    和「YouTube 组件」全超时。原因是 **urllib 只认环境变量，不吃系统代理**——浏览器
    走代理、后端直连，于是所有 GitHub 请求都卡死。这里把系统代理读出来补上这条。
    """
    if not IS_WIN:
        return ""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        try:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
        finally:
            winreg.CloseKey(key)
        if not int(enabled or 0) or not server:
            return ""
        s = str(server).strip()
        if "=" in s:                      # http=a:1;socks=b:2 这种分段写法，只取 http 那段
            parts = dict(p.split("=", 1) for p in s.split(";") if "=" in p)
            s = (parts.get("http") or parts.get("https") or "").strip()
        if not s:
            return ""
        return s if "://" in s else "http://" + s
    except Exception:                     # noqa: BLE001 silent-ok: 读不到就当没设代理
        return ""


def effective_proxy(url=""):
    """真正该用的代理：用户在「高级」里填的优先，没填就跟随系统代理。

    国内站与本机地址照旧直连（`is_domestic`），别让代理绕一圈反而更慢。
    """
    cfg = load_cfg()
    if (cfg.get("proxy_mode") or "").strip().lower() in ("off", "none", "direct", "直连"):
        return None
    px = proxy_for(url)
    if px:
        return px
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host and is_domestic(host):
        return None
    return system_proxy() or None


def _opener(url=""):
    """带代理的 opener。没代理就用默认的，行为与以前完全一致。"""
    px = effective_proxy(url)
    if not px:
        return urllib.request.build_opener()
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": px, "https": px}))


# --------------------------------------------------------------------------- #
# 通知 & 关机
# --------------------------------------------------------------------------- #

def notify(title, message):
    try:
        script = os.path.join(BASE, "notify.ps1")
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", script, str(title), str(message)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
        )
    except Exception:
        pass


def after_action_run():
    cfg = load_cfg()
    action = (cfg.get("after_action") or "none").strip().lower()
    if action not in ("shutdown", "sleep", "hibernate", "关机", "睡眠", "休眠"):
        return
    try:
        if action in ("shutdown", "关机"):
            subprocess.Popen(["shutdown", "/s", "/t", "60", "/c", "FreeDL：下载全部完成，60 秒后关机"],
                             creationflags=CREATE_NO_WINDOW)
        elif action in ("sleep", "睡眠"):
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
                             creationflags=CREATE_NO_WINDOW)
        else:
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "1,1,0"],
                             creationflags=CREATE_NO_WINDOW)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 任务
# --------------------------------------------------------------------------- #

PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)%")


class Job(object):
    def __init__(self, url, opts, job_id=None):
        self.id = job_id or uuid.uuid4().hex[:10]
        self.url = url
        self.opts = opts or {}
        self.status = "queued"
        self.percent = 0.0
        self.speed = ""
        self.eta = ""
        self.size = ""
        self.title = ""
        self.file = ""
        self.error = ""
        self.phase = "排队中"
        self.log = []
        self.proc = None
        self.stop_event = None
        self.last_save = 0.0
        self.threads = 8
        self.peak = 0.0
        self.curve = []
        self.resumed = False
        self.kind = ""
        self.kind_note = ""
        self.auto_note = ""
        self.segs = []
        self.created = time.time()
        self.finished = 0.0
        self.gen = 0               # 暂停/继续时 +1，旧实例不许再写最终状态
        self.run_lock = threading.Lock()

    def dict(self):
        return {
            "id": self.id,
            "url": self.url,
            "status": self.status,
            "percent": round(self.percent, 1),
            "speed": self.speed,
            "eta": self.eta,
            "size": self.size,
            "title": self.title,
            "file": self.file,
            "error": self.error,
            "phase": self.phase,
            "threads": self.threads,
            "kind": self.kind,
            "kind_note": self.kind_note,
            "auto_note": self.auto_note,
            "segs": self.segs,
            "curve": self.curve[-120:],
            "log": self.log[-40:],
        }


DIRECT_EXTS = {
    ".iso", ".img", ".exe", ".msi", ".msix", ".appx", ".zip", ".7z", ".rar",
    ".tar", ".gz", ".xz", ".bz2", ".zst", ".tgz", ".zstd", ".lz4", ".cab",
    ".json", ".safetensors", ".gguf",
    ".bin", ".onnx", ".pt", ".pth", ".ckpt", ".pdf", ".docx", ".xlsx", ".pptx",
    ".apk", ".dmg", ".deb", ".rpm", ".mp4", ".mkv", ".mp3", ".flac", ".wav",
    ".torrent", ".parquet", ".whl", ".jar",
}


def direct_filename(url):
    try:
        p = urllib.parse.urlparse(url)
        name = urllib.parse.unquote(os.path.basename(p.path or ""))
        if not name or "." not in name:
            return None
        ext = os.path.splitext(name)[1].lower()
        if ext not in DIRECT_EXTS:
            return None
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
        if not name:
            return None
        base, e = os.path.splitext(name)
        return base[:120] + e
    except Exception:
        return None


def _looks_like_file(url):
    """解析不出类型时的兜底：URL 末段是个裸文件名（无点、短）就当文件。

    这类就是 SHA256SUMS / LICENSE 这种无扩展名直链。网页末段通常带点或者
    是 watch/video 这类词，真把它们当文件下也只是存了个 HTML，不比下成
    .unknown_video 更糟。
    """
    n = safe_basename(url) or ""
    return bool(n) and "." not in n and len(n) <= 40


KIND_NAMES = {"video": "视频", "audio": "音频", "file": "文件"}


def safe_basename(url):
    """无扩展名的直链也给个像样的落点。

    direct_filename 要求「带已知扩展名」才认，它的用途是判断「这是不是直链文件」；
    但 SHA256SUMS、LICENSE 这类裸文件名也是真文件，落点不该是空字符串。
    """
    try:
        p = urllib.parse.urlparse(url)
        name = urllib.parse.unquote(os.path.basename(p.path or ""))
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
        if not name or len(name) > 120:
            return None
        return name
    except Exception:
        return None


def detect_kind(job):
    if direct_filename(job.url):
        return "file"
    try:
        # 解析逻辑在 api 里（依赖 download.YDL），这里就近导入避免循环依赖
        import api
        info = api.analyze(job.url, False)
    except Exception:
        return "file" if _looks_like_file(job.url) else "video"
    if not info or info.get("error"):
        # 镜像站、对象存储的直链经常会 403 或不让 yt-dlp 解析，但那不代表它不是文件
        return "file" if _looks_like_file(job.url) else "video"
    fmts = info.get("formats") or []
    # yt-dlp 对「根本不是媒体」的直链只给一条 ext=unknown_video 的假格式，
    # 交给它下就存成 xxx.unknown_video。这种一律按文件走原生多连接。
    if fmts and all((f.get("ext") or "").lower().startswith("unknown") for f in fmts):
        return "file"
    has_video = any((f.get("vcodec") or "none") != "none" for f in fmts)
    has_audio = any((f.get("acodec") or "none") != "none" for f in fmts)
    if has_video:
        return "video"
    if has_audio:
        return "audio"
    return "file"


def build_args(job_obj):
    """按任务配置拼 yt-dlp 参数（视频 / 音频 / 直链文件共用）。

    download.parse_line 依赖这里的 --progress-template 输出 FDLP| 进度行。
    """
    cfg = load_cfg()
    opts = job_obj.opts or {}
    kind = job_obj.kind or str(opts.get("mode") or "video")
    args = ["--no-warnings", "--ignore-config", "--newline",
            "--progress-template",
            "download:FDLP|%(progress._percent_str)s|%(progress._speed_str)s|"
            "%(progress._eta_str)s|%(progress._total_bytes_str)s|%(info.title)s"]

    # 输出位置与命名：播放列表自动建子文件夹并按序号排
    out_dir = opts.get("dir") or cfg["download_dir"]
    if opts.get("playlist"):
        args += ["--yes-playlist", "-o",
                 os.path.join(out_dir, "%(playlist_title)s", "%(playlist_index)s - %(title)s.%(ext)s")]
    elif kind == "file":
        # 直链文件必须给死文件名：%(title)s 在 [generic] 提取器里是 URL 的 sha1，
        # 原生多连接不可用回退到 yt-dlp 时会下成 bbe86bff….unknown_video 这种没人认得的残件。
        dest = getattr(job_obj, "file", "") or ""
        if not dest:
            name = direct_filename(job_obj.url)
            dest = os.path.join(out_dir, name) if name else ""
        if dest:
            try:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
            except Exception:
                pass
            args += ["--no-playlist", "-o", dest]
        else:
            args += ["--no-playlist", "-o", os.path.join(out_dir, "%(title)s.%(ext)s")]
    else:
        args += ["--no-playlist", "-o", os.path.join(out_dir, "%(title)s.%(ext)s")]

    quality = str(opts.get("quality") or "best")
    compat = bool(opts.get("compat", True))
    if kind == "audio":
        fmt = str(opts.get("audio_format") or "mp3").lower()
        args += ["-f", "bestaudio/best", "-x", "--audio-format", fmt, "--audio-quality", "0"]
    elif kind == "file":
        pass  # 直链文件原样保存，不挑轨道
    else:
        if quality == "best":
            sel = ("bestvideo*[vcodec^=avc1]+bestaudio[acodec^=aac]/"
                   "bestvideo*[vcodec^=avc]+bestaudio/bestvideo*+bestaudio/best") if compat \
                else "bestvideo*+bestaudio/best"
        else:
            h = re.sub(r"\D", "", quality) or "1080"
            if compat:
                sel = ("bestvideo*[height<=%s][vcodec^=avc1]+bestaudio[acodec^=aac]/"
                       "bestvideo*[height<=%s][vcodec^=avc]+bestaudio/"
                       "bestvideo*[height<=%s]+bestaudio/best[height<=%s]" % (h, h, h, h))
            else:
                sel = "bestvideo*[height<=%s]+bestaudio/best[height<=%s]" % (h, h)
        args += ["-f", sel, "--merge-output-format", "mp4"]

    # 并发分片 + 分块大小（直链的多连接由 dlfile 接管，这里只影响分片流）
    # 顺序是「任务自己说的」>「配置里的」> 8；后两档可能是 "auto" 这种字面量，别让 int() 崩
    raw_n = getattr(job_obj, "threads", 0) or cfg.get("fragments") or 8
    try:
        n = max(1, int(raw_n))
    except (TypeError, ValueError):
        n = 8
    args += ["-N", str(n), "--retries", "15", "--fragment-retries", "15"]
    chunk = str(cfg.get("chunk_size") or "").strip()
    if chunk:
        args += ["--http-chunk-size", chunk]

    if opts.get("subs"):
        args += ["--write-subs", "--embed-subs",
                 "--sub-langs", str(cfg.get("sub_langs") or "zh-Hans,zh-CN,zh,en")]
    if opts.get("thumb"):
        args += ["--embed-thumbnail"]
    if opts.get("meta"):
        args += ["--embed-metadata"]

    px = effective_proxy(job_obj.url)
    if px:
        args += ["--proxy", px]

    browser = opts.get("cookies_browser") or cfg.get("cookies_browser") or ""
    if browser:
        args += ["--cookies-from-browser", browser]
    if cfg.get("cookies_file"):
        # 走副本：yt-dlp 收尾会把这个文件整个写回去，原件会被逐次精简
        args += ["--cookies", cookie_copy(cfg["cookies_file"]) or cfg["cookies_file"]]

    rate = str(opts.get("limit_rate") or cfg.get("limit_rate") or "").strip()
    if rate:
        args += ["--limit-rate", rate]

    ff = find_ffmpeg_dir()
    if ff:
        args += ["--ffmpeg-location", ff]

    # YouTube 的三道坎（PO Token / n 签名 / SABR）靠这套参数补；其它站点返回空
    args += youtube_args(job_obj.url)

    args.append(job_obj.url)
    return args
