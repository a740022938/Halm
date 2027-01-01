# -*- coding: utf-8 -*-
"""引擎发布源（S7m-2c-4a）：问上游「最新是哪一版」，再把那一版拉下来装好。

**为什么单开一件。** 三件事本来要挤在一个地方：manifest 说「我这台从哪个仓库拿」、
网络说「最新是哪版」、磁盘说「装到哪个目录」。第三件已经归 `manager`，第一件归
manifest（数据），中间那件要联网、会被 GitHub API 限流、要放后台线程——跟文件层
不是一类事，所以拆出来。

**三条实测结论写进默认值里**（2026-12-30，本机）：

1. GitHub 的 API 直连能过（3.2s），但**资产直连只有 23 KB/s**（375MB 的包要下 4 小时）；
   同一个包经 `gh-proxy.com` 是 3 MB/s（2 分钟）。所以镜像**排在原生前面**，原生垫底
   兜底（镜像全挂了才回原生，慢总比没有强）。
2. 公共镜像会死：`ghfast.top` 当时直接连不上（返回 000）。所以 `mirrors` 是可配的多条，
   `download_engine` 本来就会按顺序回退——这里只负责把顺序排好。
3. llama.cpp 的 Windows CUDA 版是**两个包**：`llama-<tag>-bin-win-cuda-12.4-x64.zip` 和
   `cudart-llama-bin-win-cuda-12.4-x64.zip`（CUDA 运行时）。少了第二个，起进程会缺
   `cudart64_*.dll`。所以装一版要「下多个资产 → 合并解压到一个版本目录」，不能
   `extract_zip`（它会先删目标目录，第二个包会把第一个包解出来的东西删掉）。

**这一层不做的事**：不自动切版（装和切是两件事，切由 `manager.activate` 或用户点）、
不自己决定要不要装（只在用户点「安装」时跑）、不重复问 API（一次检测拿一份清单，
装的时候用这份清单，别让 60 次/小时的限额被刷掉）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import urllib.request
import zipfile
from dataclasses import dataclass

from core.infra import tls
from core.infra.engine import downloader as dl

API = "https://api.github.com"
API_MIRROR = "https://gh-proxy.com/"     # 实测比直连快两个数量级，见模块说明
PER_PAGE = 20
UA = "Halm/1.0 (engine-manager)"


class ReleaseError(ValueError):
    """问不到上游、上游的包与清单对不上、或解压出来起不了。"""


@dataclass(frozen=True)
class Release:
    """一份 manifest 的 `release` 段：从哪个仓库拿、认哪些 tag、要哪几个资产。"""

    repo: str
    tag_re: str = r"^b\d+$"
    assets: tuple = ()          # 资产名模板，`${TAG}` 会换成 tag
    variant: str = ""           # 版本目录名是 `<tag>-<variant>`
    mirrors: tuple = ()

    def asset_names(self, tag) -> list:
        """资产名模板换真名。`${TAG}` 整串、`${TAIL}` 只取 tag 最后一段
        （sd.cpp 的包叫 `sd-master-400a530-bin-win-cuda12-x64.zip`——用的是 tag
        `master-1352-400a530` 的尾巴，不是整串）。"""
        tag = str(tag)
        tail = tag.rsplit("-", 1)[-1]
        return [str(a).replace("${TAG}", tag).replace("${TAIL}", tail)
                for a in self.assets]

    def version_dir_name(self, tag) -> str:
        return f"{tag}-{self.variant}"

    def brief(self) -> dict:
        return {"repo": self.repo, "tag_re": self.tag_re, "variant": self.variant,
                "assets": list(self.assets), "mirrors": list(self.mirrors)}


def parse(raw, owner: str = "engine"):
    """读 manifest 的 `release` 段。没写就返回 None（这台只能手工放包）。"""
    if raw in (None, {}, []):
        return None
    if not isinstance(raw, dict):
        raise ReleaseError(f"{owner}：release 必须是对象")
    repo = str(raw.get("repo") or "").strip()
    if "/" not in repo or repo.count("/") != 1:
        raise ReleaseError(f"{owner}：release.repo 要写成 owner/name，给的是 {repo!r}")
    tag_re = str(raw.get("tag_re") or r"^b\d+$")
    try:
        re.compile(tag_re)
    except re.error as e:
        raise ReleaseError(f"{owner}：release.tag_re 不是合法正则（{e}）") from None
    assets = raw.get("assets") or []
    if not isinstance(assets, list) or not assets:
        raise ReleaseError(f"{owner}：release.assets 不能空（要写清装一版下哪几个包）")
    variant = str(raw.get("variant") or "").strip()
    if not variant:
        raise ReleaseError(f"{owner}：release.variant 不能空——版本目录名是 <tag>-<variant>")
    mirrors = [str(m).strip() for m in (raw.get("mirrors") or []) if str(m).strip()]
    return Release(repo=repo, tag_re=tag_re,
                   assets=tuple(str(a) for a in assets), variant=variant,
                   mirrors=tuple(mirrors))


# ---------------------------------------------------------------- 网络

def _get_json(url, timeout):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "application/vnd.github+json"})
    # 走壳内的证书池（#42 的 tls），不用 `urlopen(url)` 那条裸路：打包态下
    # OpenSSL 找不到系统 CA，裸调用一律 `[SSL: CERTIFICATE_VERIFY_FAILED]`，
    # 界面上就是「问不到 …发布页」——现场撞过。
    with tls.opener().open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def release_list(rel: Release, timeout: float = 12.0) -> list:
    """最近的发布页。直连不行就走镜像（镜像也能代理 API）。"""
    url = f"{API}/repos/{rel.repo}/releases?per_page={PER_PAGE}"
    first = None
    try:
        return _get_json(url, timeout)
    except Exception as e:                 # silent-ok: 直连失败本该走镜像，这一发不算错
        first = e
    try:
        return _get_json(API_MIRROR + url, timeout)
    except Exception as e:
        raise ReleaseError(f"问不到 {rel.repo} 的发布页：{e}（直连也失败：{first}）") from None


def _digest(v) -> str:
    """release 资产自带的 sha256（形如 `sha256:abc…`）；没有给空串。"""
    s = str(v or "")
    return s.split(":", 1)[1].strip().lower() if s.startswith("sha256:") else ""


def latest(rel: Release, timeout: float = 12.0, allow_pre: bool = True) -> dict:
    """挑**最近一个资产齐全**的版本。返回 {tag, assets[{name,url,size,sha256}], total}。

    资产不齐的直接跳过（llama.cpp 有些老 build 少了 cuda 包）——装一半比不装更糟，
    所以「所有 need 都在」才认这一版。

    `allow_pre` 默认 **True**：llama.cpp 的日常 build（`b13806` 这种）在 GitHub 上
    全标着 prerelease，按「跳过预发布」筛就一个都不剩（这一版就是这么栽的）。draft
    仍然一律跳过——那才是真没做完的。
    """
    data = release_list(rel, timeout)
    if not isinstance(data, list):
        raise ReleaseError("上游返回的不是发布列表（多半是被限流了，等一会儿再试）")
    rx = re.compile(rel.tag_re)
    skipped = []
    for r in data:
        if not isinstance(r, dict) or r.get("draft"):
            continue
        if r.get("prerelease") and not allow_pre:
            continue
        tag = str(r.get("tag_name") or "")
        if not rx.fullmatch(tag):
            continue
        by_name = {str(a.get("name")): a for a in (r.get("assets") or [])
                   if isinstance(a, dict)}
        need = rel.asset_names(tag)
        missing = [n for n in need if n not in by_name]
        if missing:
            skipped.append(f"{tag} 缺 {missing[0]}")
            continue
        assets = []
        for n in need:
            a = by_name[n]
            assets.append({"name": n,
                           "url": str(a.get("browser_download_url") or ""),
                           "size": int(a.get("size") or 0),
                           "sha256": _digest(a.get("digest"))})
        return {"tag": tag, "assets": assets,
                "total": sum(x["size"] for x in assets)}
    tail = f"（跳过：{'；'.join(skipped[:3])}）" if skipped else ""
    raise ReleaseError("上游最近的发布里没有资产齐全的版本" + tail)


def urls_for(rel: Release, url: str) -> list:
    """下载顺序：镜像在前、原生垫底。"""
    out = [m + url for m in rel.mirrors if m]
    if url:
        out.append(url)
    return out


def _num(tag) -> int:
    m = re.search(r"(\d+)", str(tag or ""))
    return int(m.group(1)) if m else -1


def newer(tag, current) -> bool:
    """上游的 tag 是不是比当前这版新。认不出数字就一律当「不比它新」。"""
    if not tag:
        return False
    if not current:
        return True
    return _num(tag) > _num(current)


# ---------------------------------------------------------------- 装

def _extract_merge(zip_path, dest_dir) -> int:
    """把一个包解到 dest_dir，**已有文件保留**（多资产合并装一版）。

    跟 `downloader.extract_zip` 的区别就在这儿：那个是「装一整版」，先删目标目录；
    这里 cudart 包要在 bin 包已经解出来的目录上追加，所以逐文件搬、同名才覆盖。
    返回搬了几个文件（排障时能看出第二个包到底有没有东西）。
    """
    tmp = str(dest_dir) + ".tmp"
    if os.path.exists(tmp):
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp)
    os.makedirs(dest_dir, exist_ok=True)
    moved = 0
    for root, _dirs, files in os.walk(tmp):
        rel = os.path.relpath(root, tmp)
        target = dest_dir if rel == "." else os.path.join(dest_dir, rel)
        os.makedirs(target, exist_ok=True)
        for f in files:
            src = os.path.join(root, f)
            dst = os.path.join(target, f)
            try:
                if os.path.exists(dst):
                    os.remove(dst)
                os.replace(src, dst)
                moved += 1
            except OSError as e:
                raise ReleaseError(f"解压 {os.path.basename(zip_path)} 时写不进 {dst}：{e}") from None
    shutil.rmtree(tmp, ignore_errors=True)
    return moved


#: VC++ 运行库三件（#43）。精简/离线 Windows 的 System32 里**只有** `*_clr0400.dll`
#: 那对 CLR 专用版，标准这三个一个都没有 → 引擎 exe 起来当场 `0xc0000135`，
#: 进程零行输出，界面上就是「点了启动什么反应都没有」。
RUNTIME_DLLS = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll")


def runtime_dll_dirs() -> list:
    """壳自带那三份 DLL 可能在的地方，按优先级排。

    打包态在 `_internal/assets/runtime/`（spec 的 datas 带进去），源码态在
    `<壳根>/assets/runtime/`；`sys._MEIPASS` 是 onedir 的兜底路径。
    """
    here = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))))          # -> 壳根 / _MEIPASS
    cands = [os.path.join(here, "assets", "runtime")]
    mp = getattr(sys, "_MEIPASS", "")
    if mp:
        cands.append(os.path.join(mp, "assets", "runtime"))
    exe_dir = os.path.dirname(os.path.abspath(sys.executable or ""))
    if exe_dir:
        cands += [os.path.join(exe_dir, "_internal", "assets", "runtime"),
                  os.path.join(exe_dir, "assets", "runtime")]
    out = []
    for c in cands:
        if c and c not in out:
            out.append(c)
    return out


def find_runtime_dll(file_name: str) -> str:
    """在三件里找一份；找不到返回空串（不是每台机器都需要，缺了就缺了）。"""
    for d in runtime_dll_dirs():
        p = os.path.join(d, file_name)
        if os.path.isfile(p):
            return p
    return ""


def _place_runtime_dlls(dest_dir) -> list:
    """把三件 DLL 摆到引擎 exe 同目录（app-local，不用管理员、不装组件）。

    Windows 加载 DLL 的顺序是「exe 所在目录」优先于 System32，所以摆在版本目录里
    就够，**不受系统有没有 VC++ Redist 影响**（微软允许随应用分发这几份）。

    已有同名且体积一致的跳过（重复装同一版不白拷）。拷不动只记不抛——引擎多数
    情况还是能起来（系统装了 Redist 的机器本来就不缺），不该因为这一下把整包装失败。
    """
    if os.name != "nt":          # 别的平台没有这套，直接跳过
        return []
    placed = []
    for fn in RUNTIME_DLLS:
        src = find_runtime_dll(fn)
        if not src:
            continue
        dst = os.path.join(str(dest_dir), fn)
        try:
            if os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(src):
                placed.append(fn)
                continue
            shutil.copy2(src, dst)
            placed.append(fn)
        except OSError as e:          # silent-ok: 拷不动不该让整包装失败，日志里留一句
            _note(f"运行库 {fn} 没摆进去：{e}")
    missing = [f for f in RUNTIME_DLLS if f not in placed]
    if missing:
        _note(f"缺运行库 {', '.join(missing)}（壳内没找到这几份）")
    return placed


def _note(msg: str) -> None:
    """落一行日志：装引擎不许静默。没配日志就 print，别再抛。"""
    try:
        from core.infra import logging as logmod
        logmod.get("engine").info(msg)
    except Exception:                 # silent-ok: 日志本身不该成为失败原因
        print(f"[引擎] {msg}")


def _download_proxy() -> str:
    """引擎下载走的代理（config.download_proxy）；空串 = 不指定，走系统代理自动检测。

    #57：GitHub release 资产国内直连被墙、公共 gh 镜像基本全死，接用户自备的
    局域网代理（如 Shadowrocket 共享 http://192.168.31.128:1082）才能满速。
    只给「引擎包」用——模型下载走 ModelScope 国内直连更快，不掺这条。
    """
    try:
        from core.infra import config
        return str((config.load() or {}).get("download_proxy") or "").strip()
    except Exception:                 # silent-ok: 读不到配置就按不指定处理
        return ""


def install(rel: Release, manager, name: str, info: dict, binary: str = "",
            on_progress=None, stop_event=None, keep_zip: bool = False,
            threads: int = 8, timeout: int = 30) -> dict:
    """把 `info`（`latest()` 的结果）这一版装到 `engines/<name>/<tag>-<variant>/`。

    **只装不切**：指针不动，装完由调用方决定要不要 `manager.activate()`。
    返回 {tag, dir, version_dir, size}。失败抛 `ReleaseError`（带人话原因）。
    """
    tag = str((info or {}).get("tag") or "")
    assets = list((info or {}).get("assets") or [])
    if not tag or not assets:
        raise ReleaseError("没有可装的资产清单：先问一次上游")
    total = sum(int(a.get("size") or 0) for a in assets)
    dl_dir = manager.downloads_dir(name)
    dl_dir.mkdir(parents=True, exist_ok=True)
    proxy = _download_proxy()

    have, base = [], 0
    for a in assets:
        if stop_event is not None and stop_event.is_set():
            raise ReleaseError("已停止")
        dest = str(dl_dir / str(a["name"]))
        size = int(a.get("size") or 0)
        if size and os.path.isfile(dest) and os.path.getsize(dest) == size:
            have.append(dest)                      # 上一次已经下完的，不重下
            base += size
            continue

        # 第 4 个形参必须是 *_segs：downloader 心跳回调是
        # `on_tick(done, size, speed, segs)`（见 downloader.py 的 segment_fractions），
        # 以前这里把第 4 位写成 `_b=base`，segs 一顶上来 `_b + int(done)` 就抛
        # TypeError，又被下面的 except 吞掉——表现就是包明明在下（.part 一路长大），
        # 进度条永远停在 0%（1.1.3 真机实测踩到）。
        def tick(done, tot, speed, *_segs, _b=base, _t=total, _n=str(a["name"])):
            if not on_progress:
                return
            try:
                on_progress(_b + int(done or 0), _t, float(speed or 0), _n)
            except Exception:      # silent-ok: 进度回调抛异常不该把下载带崩
                pass

        # 先报一次「从这个资产开始」：几 MB 的小包会在毫秒内下完，downloader 的
        # 每 0.35s 心跳可能一次都不触发，进度条就会一直停在 0。
        tick(0, total, 0)
        ok, detail = dl.download_engine(
            urls_for(rel, str(a.get("url") or "")), dest,
            sha256=(a.get("sha256") or None), threads=threads,
            on_tick=tick, stop_event=stop_event, timeout=timeout, proxy=proxy)
        if not ok:
            raise ReleaseError(f"{a['name']} 没下下来：{detail}")
        have.append(dest)
        base += size
        tick(size, total, 0)

    vdir = manager.version_dir(name, tag, rel.variant)
    for z in have:
        try:
            _extract_merge(z, str(vdir))
        except zipfile.BadZipFile as e:
            raise ReleaseError(f"{os.path.basename(z)} 不是完整 zip：{e}") from None

    # #43：解压干净了也得能起来。精简 Win10 的 System32 里只有 *clr0400 那种 CLR 专用
    # 运行库，标准 vcruntime140/msvcp140 一个都没有，`llama-server.exe` 直接 0xc0000135。
    # Windows 加载 DLL 时**先看 exe 同目录**，所以把壳自带那三份摆在引擎目录旁边，
    # 不装组件、不要管理员。
    _place_runtime_dlls(vdir)

    if binary:
        sp = manager.resolve_server_path(name, tag, rel.variant, binary)
        if not os.path.isfile(sp):
            raise ReleaseError(f"包装好了但里面没有 {binary}：{vdir}")
    if not keep_zip:
        for z in have:
            try:
                os.remove(z)
            except OSError:        # silent-ok: 删下载包失败只占点盘，版本目录已经好了
                pass
    return {"tag": tag, "dir": vdir.name, "version_dir": str(vdir), "size": total}


__all__ = ["Release", "ReleaseError", "parse", "release_list", "latest", "urls_for",
           "newer", "install"]
