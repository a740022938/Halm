"""壳自己的「体检」：一套判据，回归脚本与设置页共用（待修 #57）。

起因（2027-01-02）：代理在不在、前台是不是全屏、配了哪些端点通不通、venv 在不在，
这套自检以前**只活在 `tests/regress.ps1` 里**——作者平时在壳里想看「我现在这套链路
到底通不通」，还得回来敲命令。最怕的不是没有这功能，是有两份：脚本一份、界面一份，
改了一处另一处就悄悄谎报。

所以这个模块只做两件事：

1. `run()` 跑一遍判据，回一份**结构化**结果（每条：名字、通/不通/看不出来、为什么、下一步）；
2. `notes()` / `skips()` 把它翻译成回归脚本要的两样东西——「照实打印的事实行」与
   「该跳过的测试 + 理由」。翻译逻辑也只在这里一份。

**硬规矩（写死在测试里）**：只**读**，不起任何进程——不拉引擎、不碰代理、不问模型要
token、不 spawn tasklist/ipconfig。能看到的东西全部来自：注册表、TCP 连一下、Win32 只读
接口、读文件。想加一条新判据，先问「它要不要起个东西」，要起就别进这儿。
"""
from __future__ import annotations

import json
import os
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "config.json"

#: 状态三档。**看不清**必须单独一档——把「没查到」写成「不通」，人就会去修一个没坏的东西。
OK, BAD, UNKNOWN = "ok", "bad", "unknown"

#: 判据要看的常见代理端口（Clash 7897/7890、v2ray 10808、其他 8889）
PROXY_PORTS = (7897, 7890, 10808, 8889)

#: 播放器宽判据。名单式探测总会漏（2026-12-27 就漏了 hifiplayer-app），所以名字走正则。
PLAYER_RE = ("player", "music", "hifi", "spotify", "foobar", "potplayer", "vlc",
             "mpv", "kugou", "kwmusic", "cloudmusic", "qqmusic")

#: 播放器的硬名单（和正则一起用；正则兜底，名单防误判普通窗口）
PLAYER_NAMES = {
    "qqmusic", "qqmusicsvr", "cloudmusic", "neteasecloudmusic", "kwmusic", "kugou",
    "potplayermini64", "potplayermini", "vlc", "foobar2000", "music.ui", "spotify",
    "wmplayer", "mpc-hc64", "mpv",
}

#: TUN 型代理的网卡名判据（注册表里的 DriverDesc）
TUN_WORDS = ("tun", "tunnel", "tap", "clash", "mihomo", "meta", "wireguard")

NET_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}"


# ── 小工具：只读的探法 ────────────────────────────────────────────────────

def _tcp(host: str, port: int, timeout: float = 0.35) -> bool:
    """能连上就算有人听。连不上/解析不了/超时一律 False，不抛。"""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:                 # silent-ok: 连不上本身就是一条判据结论，不是错误
        return False


def _cfg() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):   # silent-ok: 配置读不到/是坏 json 就按「没配」算，体检照跑
        return {}


def _item(kind: str, name: str, state: str, detail: str, nxt: str = "") -> dict:
    return {"id": kind, "name": name, "state": state, "detail": detail, "next": nxt}


# ── 1) 本机代理 ───────────────────────────────────────────────────────────

def check_proxy() -> tuple[dict, str, str]:
    """回 (条目, 事实行, 跳过口径)。跳过口径取 `wininet` / `port` / `env` / `tun` / 空。

    为什么分这么细：跳哪几条测试、理由怎么写，是**跟着代理形态**变的，不是跟着
    「有没有代理」变的。系统代理在接流量时 `.invalid` 会回 502；TUN 网卡时连
    端口都不一定在听——理由要说得出是哪一种，人才好判断要不要 -NoSkip 硬跑。
    """
    port_hit = ""
    for p in PROXY_PORTS:
        if _tcp("127.0.0.1", p):
            port_hit = f"127.0.0.1:{p}"
            break

    env_hit = ""
    for k in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
        v = (os.environ.get(k) or "").strip()
        if v:
            env_hit = f"{k}={v}"
            break

    wininet = ""            # 形如 "192.168.31.128:1082"，只有真连得上才算
    wininet_raw = ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            on = int(winreg.QueryValueEx(k, "ProxyEnable")[0])
            srv = str(winreg.QueryValueEx(k, "ProxyServer")[0] or "").strip()
        if on and srv:
            addr = srv.split(";")[0].strip()
            if "=" in addr:
                addr = addr.split("=", 1)[1].strip()
            wininet_raw = addr
            host, _, port = addr.rpartition(":")
            if host and port.isdigit() and _tcp(host, int(port)):
                wininet = addr
    except (OSError, ValueError, ImportError):   # silent-ok: 读注册表要权限/键变了，就当没系统代理
        pass

    tun = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, NET_CLASS) as k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:      # silent-ok: 枚举到头了（注册表就这么个语义）
                    break
                i += 1
                if not sub.isdigit():
                    continue
                try:
                    with winreg.OpenKey(k, sub) as sk:
                        desc = str(winreg.QueryValueEx(sk, "DriverDesc")[0] or "")
                except OSError:      # silent-ok: 这张网卡没写 DriverDesc，跟「不是 TUN」一个结论
                    continue
                low = desc.lower()
                if any(w in low for w in TUN_WORDS) and desc not in tun:
                    tun.append(desc)
    except (OSError, ImportError):   # silent-ok: 读不到网卡清单就说「没看到 TUN」，报错没意义
        pass

    if wininet:
        detail = f"系统代理（WinINET）开着并在听 → {wininet}"
        return (_item("proxy", "本机代理", OK, detail,
                      "代理在接流量：跑回归会跳 test_proxy / test_offline / test_netdiag"),
                "本机代理：" + detail, "wininet")
    if port_hit:
        detail = f"{port_hit} 有服务在听"
        return (_item("proxy", "本机代理", OK, detail, "本地代理在听，回归会跳那三条网络假红"),
                "本机代理：" + detail, "port")
    if env_hit:
        detail = f"环境变量把流量导走了（{env_hit}）"
        return (_item("proxy", "本机代理", OK, detail, "代理探活结论不可信，回归会跳那三条"),
                "代理环境变量：" + env_hit, "env")
    if wininet_raw:
        detail = f"系统代理开着但 {wininet_raw} 连不上（代理软件没起？）"
        return (_item("proxy", "本机代理", UNKNOWN, detail,
                      "要么把代理软件起起来，要么把「Internet 选项 → 局域网设置」里的代理关掉；"
                      "不清不楚时回归照跑，红了先看这一行"),
                "本机代理：系统代理写着 " + wininet_raw + " 但连不上", "wininet-dead")
    if tun:
        names = "、".join(tun)
        detail = f"没端口在听、没代理环境变量，但注册表里装着 TUN 网卡（{names}）"
        return (_item("proxy", "本机代理", UNKNOWN, detail,
                      "TUN 型代理的流量不一定走本机端口；回归会按「有隧道」跳那三条，"
                      "若你确认隧道没在跑，加 -NoSkip 硬跑"),
                "本机代理：无端口在听、无代理环境变量，但有 TUN 虚拟网卡 " + names, "tun")
    return (_item("proxy", "本机代理", OK, "没端口在听、没代理环境变量、没 TUN 网卡",
                  "直连状态，网络那三条测试照跑"),
            "本机代理：未在听、无代理环境变量、无 TUN 网卡", "")


# ── 2) 前台抢焦点的东西 ──────────────────────────────────────────────────

def _win_procs() -> list[str]:
    """枚举进程名（CreateToolhelp32Snapshot，只读，不起任何子进程）。"""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes as wt

    TH32CS_SNAPPROCESS = 0x2

    class PROCESSENTRY32(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
                    ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                    ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                    ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap in (0, -1):
        return []
    out = []
    try:
        e = PROCESSENTRY32()
        e.dwSize = ctypes.sizeof(PROCESSENTRY32)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile:
                out.append(str(e.szExeFile))
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return out


def _exe_of(pid: int) -> str:
    """按 pid 取进程名（QueryFullProcessImageNameW，只读）。拿不到回空串。"""
    if sys.platform != "win32" or not pid:
        return ""
    import ctypes
    from ctypes import wintypes as wt
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(len(buf))
        if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return ""
        return Path(buf.value).name
    finally:
        k32.CloseHandle(h)


def check_foreground() -> tuple[dict, str, str]:
    """回 (条目, 事实行, 跳过口径)。跳过口径：`fullscreen` / `player` / 空。"""
    fg_note, fg_kind = "", ""
    players = []
    for n in _win_procs():
        low = n.lower()
        stem = low[:-4] if low.endswith(".exe") else low
        if stem in PLAYER_NAMES or any(w in low for w in PLAYER_RE):
            players.append(stem)
    players = sorted(set(players))

    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes as wt

        class RECT(ctypes.Structure):
            _fields_ = [("Left", wt.LONG), ("Top", wt.LONG),
                        ("Right", wt.LONG), ("Bottom", wt.LONG)]

        u32 = ctypes.WinDLL("user32", use_last_error=True)
        h = u32.GetForegroundWindow()
        if h:
            r = RECT()
            if u32.GetWindowRect(h, ctypes.byref(r)):
                sw, sh = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
                w, hh = r.Right - r.Left, r.Bottom - r.Top
                pid = wt.DWORD(0)
                u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                name = _exe_of(pid.value)
                stem = name.lower()[:-4] if name.lower().endswith(".exe") else name.lower()
                if sw > 0 and sh > 0 and w >= sw * 0.95 and hh >= sh * 0.95:
                    fg_note, fg_kind = f"前台：全屏窗口 {name or '（名字没拿到）'}", "fullscreen"
                elif stem and (stem in PLAYER_NAMES or any(x in stem for x in PLAYER_RE)):
                    fg_note, fg_kind = f"前台：播放器 {name}", "player"

    if fg_note:
        return (_item("foreground", "前台", BAD, fg_note,
                      "它压在最上面，点真窗口的测试会被系统拒（关掉它再跑）"),
                fg_note, fg_kind)
    if players:
        j = "、".join(players)
        return (_item("foreground", "前台", BAD, f"播放器在跑（{j}）",
                      "播放器窗口会盖住测试台、弹窗抢不到焦点（关掉再跑，或接受那几条跳过）"),
                "前台：播放器在跑（" + j + "）", "player")
    return (_item("foreground", "前台", OK, "无全屏窗口、无播放器在跑",
                  "抢焦点的测试照跑"), "前台：无全屏窗口、无播放器", "")


# ── 3) 模型端点 ───────────────────────────────────────────────────────────

def check_endpoints() -> tuple[dict, str, dict]:
    """逐条列**配了的每个**端点，当前那个标「（当前）」。

    2027-01-02 的口径：以前只念 `config.provider` 一条，这台机 provider 是 local
    → 8686（早删了），天天挂一行「连不上」，而实际在用 strata 8080——提示和现实对不上，
    看久了就没人信。现在全列出来，只有**当前那个**连不上才影响跳过。
    """
    cfg = _cfg()
    active = str(cfg.get("provider") or "").strip()
    providers = cfg.get("providers") or {}
    if not isinstance(providers, dict) or not providers:
        return (_item("endpoints", "模型端点", UNKNOWN, "配置里没读到任何服务商",
                      "在设置·模型里配一个服务商，回归才能替你探活"),
                "模型端点：配置里没读到任何服务商，跳过这项自检", {})

    notes, active_url, active_reach = [], "", False
    for name, p in providers.items():
        url = str((p or {}).get("base_url") or "").strip() if isinstance(p, dict) else ""
        if not url:
            continue
        try:
            from urllib.parse import urlparse
            u = urlparse(url)
            host = u.hostname or ""
            port = u.port or (443 if u.scheme == "https" else 80)
            reach = bool(host) and _tcp(host, int(port), timeout=1.5)
        except ValueError:
            reach = False
        mark = "（当前）" if name == active else ""
        notes.append(f"{name}{mark} → {url} " + ("可达" if reach else "连不上"))
        if name == active:
            active_url, active_reach = url, reach

    line = "模型端点：" + "；".join(notes)
    if active_url and not active_reach:
        return (_item("endpoints", "模型端点", BAD,
                      f"当前服务商 {active}（{active_url}）连不上；其余见右",
                      "要么把它起起来（本地引擎 / 云端 key），要么在设置里换到能用的那个；"
                      "回归会跳 test_restore_live"),
                line, {"test_restore_live.py":
                       f"当前配置的服务商 {active}（{active_url}）连不上——本地模型没启动时"
                       f"它会拿不到工具回合，报出来像「回退坏了」"})
    # 名字已经叫「模型端点」了，说明里就别再把「模型端点：」重复一遍
    return (_item("endpoints", "模型端点", OK, "；".join(notes),
                  "当前端点活着，跟随配置的测试照跑"), line, {})


# ── 4) 运行环境（venv / 壳根） ─────────────────────────────────────────────

def check_venv() -> tuple[dict, str]:
    py = ROOT / "venv" / "Scripts" / "python.exe"
    if not py.is_file():
        alt = ROOT / "python" / "python.exe"
        if alt.is_file():
            return (_item("venv", "运行环境", OK, f"打包态的壳内解释器在（{alt.name}）",
                          "安装版照这个跑"), "运行环境：壳内解释器在")
        return (_item("venv", "运行环境", BAD, f"找不到解释器（{py} 与 python\\python.exe 都没有）",
                      "源码态要先建 venv；安装版重新装一遍壳"), "运行环境：找不到解释器")
    return (_item("venv", "运行环境", OK,
                  f"源码态 venv 在（{py.parent.parent.name}/Scripts/python.exe，当前 {sys.version.split()[0]}）",
                  "解释器与壳版本对得上就没别的事"),
            f"运行环境：venv 在（Python {sys.version.split()[0]}）")


# ── 5) 正文索引（#60 顺带纳入体检） ───────────────────────────────────────

def check_index() -> tuple[dict, str]:
    """只读：只问「索引库现在是什么样」，不灌。

    灌是写动作、还会扫全部 transcript，不该在「体检」里顺手做掉——体检要的是
    「现在通不通」，不是「帮你把它修好了」。没灌过就照实说没灌过。
    """
    try:
        from core.index import msg as msgidx
        if not msgidx.available():
            return (_item("index", "正文索引", UNKNOWN, "这块 sqlite 没编 FTS5，索引没开起来",
                          "搜索只能搜标题；换官方 python.org 的解释器就带 FTS5"),
                    "正文索引：FTS5 不可用，只能搜标题")
        st = msgidx.stats()
        if not st.get("exists"):
            return (_item("index", "正文索引", UNKNOWN, "还没灌过（第一次搜正文时自己灌）",
                          "打开一次搜索、或在手机上搜一句，索引就建起来了"),
                    "正文索引：还没灌过（第一次搜正文时自己灌）")
        return (_item("index", "正文索引", OK,
                      f"{st.get('sessions', 0)} 条会话 / {st.get('msgs', 0)} 条消息已入索引",
                      "搜索时发现新会话会自己补灌"),
                f"正文索引：{st.get('sessions', 0)} 条会话 / {st.get('msgs', 0)} 条消息")
    except Exception as e:      # noqa: BLE001 旁挂件，坏了就当没有，但要说一声
        return (_item("index", "正文索引", UNKNOWN, f"读不到索引状态（{type(e).__name__}）",
                      "删掉 data/index/msg.db 下次会重建"), "正文索引：读不到状态")


# ── 总装：一份判据，两处消费 ───────────────────────────────────────────────

def run(deep: bool = True) -> dict:
    """跑一遍体检。`deep=False` 时省掉端点探活（界面上一键体检够用，但快一点）。"""
    items, notes, skips = [], [], {}

    it, note, kind = check_proxy()
    items.append(it)
    notes.append(note)
    if kind == "wininet":
        for f in ("test_proxy.py", "test_offline.py", "test_netdiag.py"):
            skips[f] = (f"系统代理 {it['detail'].split('→ ')[-1]} 在接流量，"
                        + {"test_proxy.py": "它拿本地死端口当「死代理」样本，会被真代理接走",
                           "test_offline.py": ".invalid 域名会被代理接走、回 502 而不是 DNS 失败",
                           "test_netdiag.py": "它拿 .invalid 域名验「解析失败」，域名被接走就不算解析失败"}[f])
    elif kind == "port":
        for f in ("test_proxy.py", "test_offline.py", "test_netdiag.py"):
            skips[f] = (f"本机有代理在听（{it['detail'].split(' 有')[0]}），"
                        + {"test_proxy.py": "它把 7897 当「死代理」样本，会被真代理接走",
                           "test_offline.py": ".invalid 域名会被代理接走、回 502 而不是 DNS 失败",
                           "test_netdiag.py": "它拿 .invalid 域名验「解析失败」，域名被接走就不算解析失败"}[f])
    elif kind == "env":
        env = note.replace("代理环境变量：", "")
        for f in ("test_proxy.py", "test_offline.py", "test_netdiag.py"):
            skips[f] = (f"HTTP(S)_PROXY 已设置（{env}），"
                        + {"test_proxy.py": "代理探活结论不可信",
                           "test_offline.py": "「断网」现场被代理接管",
                           "test_netdiag.py": ".invalid 域名被代理接手，解析不会失败"}[f])
    elif kind == "tun":
        tun_note = "TUN 虚拟网卡在（" + it["detail"].split("（")[-1].rstrip("）") + "）"
        for f in ("test_proxy.py", "test_offline.py", "test_netdiag.py"):
            skips[f] = (tun_note + "，"
                        + {"test_proxy.py": "它把「死端口」接成活端点，代理探活结论不可信",
                           "test_offline.py": ".invalid 域名被隧道接走、回 502 而不是 DNS 失败",
                           "test_netdiag.py": "它那条「解析失败」被隧道接走、变成了回包"}[f])

    it, note, kind = check_foreground()
    items.append(it)
    notes.append(note)
    if kind:
        for f in ("test_see.py", "test_approval.py", "test_desk.py"):
            skips[f] = (note + "，"
                        + {"test_see.py": "真窗口点击会被系统拒（有失败样本 work\\see-fail.txt）",
                           "test_approval.py": "确认弹窗抢不到焦点，会等到超时",
                           "test_desk.py": "它那条「点在自己窗口上、被点前台」抢不回前台"}[f])

    if deep:
        it, note, sk = check_endpoints()
        items.append(it)
        notes.append(note)
        skips.update(sk)

    for fn in (check_venv, check_index):
        it, note = fn()
        items.append(it)
        notes.append(note)

    bad = [i for i in items if i["state"] == BAD]
    unknown = [i for i in items if i["state"] == UNKNOWN]
    return {"ok": not bad, "items": items, "notes": notes, "skips": skips,
            "bad": len(bad), "unknown": len(unknown),
            "at": time.strftime("%Y-%m-%d %H:%M:%S")}


def notes(rep: dict | None = None) -> list[str]:
    return list((rep or run()).get("notes") or [])


def skips(rep: dict | None = None) -> dict[str, str]:
    return dict((rep or run()).get("skips") or {})


#: 界面上一行怎么念（不引 Qt，界面自己加符号）
STATE_TEXT = {OK: "通", BAD: "不通", UNKNOWN: "看不出来"}


def _main(argv: list[str]) -> int:
    as_json = "--json" in argv
    quick = "--quick" in argv
    rep = run(deep=not quick)
    if as_json:
        print(json.dumps(rep, ensure_ascii=False))
        return 0
    for it in rep["items"]:
        print(f"[{STATE_TEXT.get(it['state'], it['state'])}] {it['name']}：{it['detail']}")
        if it.get("next"):
            print(f"      → {it['next']}")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
