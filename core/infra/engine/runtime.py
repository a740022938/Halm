"""引擎运行时：把「manifest + 激活指针」包装成 supervisor 能起停的 Service（S7m-2c-2）。

两条路并存（方案 §七）：
- `launchers.py`：用户桌面启动器那条路——`fire` 不留句柄，谁起的谁负责；
- 这里：**Halm 自管引擎**那条路——用真实 server_path 直接起 exe、留句柄、health 探活、
  stop 握句柄关。引擎类逐步从 launchers 迁到这条。

server_path 的优先级（`EngineProcess.command`）：
    激活指针（engines/<name>/engine.json 的 tag-variant）→ engines/<name>/<tag>-<variant>/<binary>
    回退 manifest 里写的 exe（S7m-1 兼容，老 manifest 还没迁）。

起进程用 CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP：不弹黑窗、不跟父进程共用
进程组（Halm 自己退出时不会顺手把它 Ctrl+C 掉，停靠句柄显式收）。
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from core.infra import config
from core.infra import engine
from core.infra.engine import models as md
from core.infra.engine import params as pm
from core.infra.engine import reap           # #53：pid 记账（壳崩了也知道起过谁）
from core.infra.engine import runtime_env as envm
from core.infra.supervisor import NEVER, Service

#: 「进程刚起就退」里属于**缺 DLL** 的那几个退出码（#43）。0xC0000135 是找不到 Dll，0xC000007B 是位宽/依赖错配，两个在人话里都是「运行库不对」。DEAD_DLL_CODES 只认第一个（实测就是这个），第二个并进同一句。
DEAD_DLL_CODES = {3221225781, -1073741515}          # 0xC0000135

_CREATIONFLAGS = 0
_CREATIONFLAGS_GRACEFUL = 0
if os.name == "nt":
    _CREATIONFLAGS = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | \
        getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # 想让引擎自己收尾就得让它继承壳的 console（见 ensure_console），所以不带 NO_WINDOW
    _CREATIONFLAGS_GRACEFUL = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

_CONSOLE_STATE = {"ok": None}         # None=还没试；True=壳有一份（隐藏的）console 可继承

_READY_STATES = ("ok", "loading")     # 端口有应答就算「活着」；loading 是模型还在加载，别重拉


def ensure_console() -> bool:
    """壳给自己拿一份**隐藏 console**，好让引擎继承它（S7m-2c-13p）。

    为什么非得绕这一圈：Windows 上想让引擎「自己收尾」，唯一通用的路是 `CTRL_BREAK`，
    而事件只能发给**同一个 console 里的进程**。实测（2026-12-31）：`CREATE_NO_WINDOW`
    起的引擎有它自己那份 console，事件怎么发都进不去（API 返回成功、进程纹丝不动），
    于是只剩 `terminate()` = `TerminateProcess` = 硬杀。

    壳（GUI）本来没有 console，`AllocConsole()` 拿一份再把窗口 `SW_HIDE` 藏起来：
    界面上看不到任何黑框，引擎却能继承它，Ctrl+Break 才送得到。
    拿不到（系统策略挡了、或环境里没有 conhost）就返回 False，调用方保持原来的
    `CREATE_NO_WINDOW` 起法——**宁可不优雅，也不能闪出黑窗**。
    """
    if os.name != "nt":
        _CONSOLE_STATE["ok"] = False
        return False
    if _CONSOLE_STATE["ok"] is not None:
        return bool(_CONSOLE_STATE["ok"])
    ok = False
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetConsoleWindow.restype = ctypes.c_void_p
        k32.AllocConsole.argtypes = []
        k32.AllocConsole.restype = ctypes.c_bool
        if k32.GetConsoleWindow():
            ok = True                                    # 从命令行起的，本来就有一份
        elif k32.AllocConsole():
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.ShowWindow.restype = ctypes.c_bool
            hwnd = k32.GetConsoleWindow()
            if hwnd:
                user32.ShowWindow(hwnd, 0)               # SW_HIDE：藏起来，别露黑框
            ok = True
    except (OSError, AttributeError):                    # silent-ok: 拿不到 console 就退回旧的硬停起法，别影响起引擎
        ok = False
    _CONSOLE_STATE["ok"] = ok
    try:
        from core.infra import logging as lg
        lg.log(f"引擎优雅退出：{'可用（引擎继承壳的隐藏 console）' if ok else '不可用（引擎只能硬停，不会有黑窗）'}")
    except (ImportError, OSError):              # silent-ok: 日志写不进去不该影响起引擎
        pass
    return ok


def flags_for(stop: str, console_ok: bool) -> int:
    """起引擎用哪套 creationflags：**能优雅停 + 拿得到 console** 才不用 NO_WINDOW。"""
    if str(stop or "").lower() != "kill" and console_ok:
        return _CREATIONFLAGS_GRACEFUL
    return _CREATIONFLAGS


def ctrl_break(pid: int) -> bool:
    """给自管引擎发一次 CTRL_BREAK，请它**自己收尾**（S7m-2c-13p）。

    为什么绕这一圈：Windows 上 `Popen.terminate()` 就是 `TerminateProcess` —— **硬杀**，
    跟我以前在 PowerShell 里 `Stop-Process -Force` 是同一性质。引擎被硬杀时 CUDA 上下文
    和显存未必收干净，反复几次会把显卡驱动推进 `CM_PROB_FAILED_POST_START`（12-31 那次
    就是这么栽的）。让它自己走退出路径，才会释放显存、写完文件尾。

    实测（2026-12-31，两台现役引擎）：
        llama-server 收到 CTRL_BREAK → 打 `cleaning up before exit...`、退出码 0，**真优雅**；
        sd-server    收到 CTRL_BREAK → 0xC000013A 直接倒（它没写 handler），不算优雅但也算换了条路；
        `CREATE_NO_WINDOW` 起的进程 → 事件送不进去（它有自己那份 console），只能硬杀。

    两条路都试：
        一、子进程自带 console → `AttachConsole(pid)` 进去，往那份 console 全组发；
        二、父子同 console（壳用 `ensure_console` 拿的隐藏 console）→ 直接按进程组发。
    返回 True = 事件确实送进去了（不代表它一定退，退没退由调用方 wait 判）。
    """
    if os.name != "nt":
        return False
    # 本进程没有 console 时，下面的 AttachConsole/GenerateConsoleCtrlEvent 序列会死锁
    # （实测 2027-01-01：offscreen 测试 / 无 console 的 PowerShell 下卡在
    #   AttachConsole(ATTACH_PARENT_PROCESS)）。没有 console 就不谈优雅停机，
    #   直接返回 False 让 stop() 降级 terminate -> kill，退出流程永不卡死。
    try:
        import ctypes
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.GetConsoleWindow.restype = ctypes.c_void_p
        if not _k32.GetConsoleWindow():
            return False
    except (OSError, AttributeError):       # silent-ok: 拿不到 console 就当没有，降级硬停
        return False
    return _ctrl_break_impl(pid)


def _ctrl_break_impl(pid: int) -> bool:
    """ctrl_break 的真正实现（原逻辑不动）：console API 序列，只在有 console 时被调用。"""
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # 签名必须显式写：默认按 int 收，ATTACH_PARENT_PROCESS(0xFFFFFFFF) 会 OverflowError
        k32.AttachConsole.argtypes = [ctypes.c_uint]
        k32.AttachConsole.restype = ctypes.c_bool
        k32.FreeConsole.argtypes = []
        k32.FreeConsole.restype = ctypes.c_bool
        k32.GenerateConsoleCtrlEvent.argtypes = [ctypes.c_uint, ctypes.c_uint]
        k32.GenerateConsoleCtrlEvent.restype = ctypes.c_bool
        k32.SetConsoleCtrlHandler.argtypes = [ctypes.c_void_p, ctypes.c_bool]
        k32.SetConsoleCtrlHandler.restype = ctypes.c_bool
        parent = 0xFFFFFFFF                          # ATTACH_PARENT_PROCESS
        kid = int(pid)

        # 路一：进它自己的那份 console
        k32.FreeConsole()
        if k32.AttachConsole(kid):
            k32.SetConsoleCtrlHandler(None, True)    # 别让事件绕回来打死自己
            ok = bool(k32.GenerateConsoleCtrlEvent(1, 0))   # 1 = CTRL_BREAK_EVENT，0 = 那份 console 全组
            k32.SetConsoleCtrlHandler(None, False)
            k32.FreeConsole()
            k32.AttachConsole(parent)
            if ok:
                return True
        else:
            k32.AttachConsole(parent)                # 回自己的 console

        # 路二：父子同一个 console，直接按进程组发（只发给它那组，不波及自己）
        k32.SetConsoleCtrlHandler(None, True)
        ok = bool(k32.GenerateConsoleCtrlEvent(1, kid))
        k32.SetConsoleCtrlHandler(None, False)
        return ok
    except (OSError, AttributeError):                # silent-ok: 送不进去就退回硬停，别把这台引擎卡在退出流程里
        return False



class EngineProcess:
    """一台自管引擎的进程句柄 + 起 / 停 / 健康。三个方法签名正好喂给 supervisor.Service。"""

    def __init__(self, engine, manager=None, timeout: float = 5.0, values: dict = None,
                 log_dir=None, roots=None, extra=None):
        self.engine = engine
        self.manager = manager
        self.timeout = float(timeout or 5.0)
        self.values = values        # 可调参数；None = 读 manager 上存的那份
        self.log_dir = Path(log_dir) if log_dir else (config.DATA_DIR / "logs")
        self.roots = list(roots) if roots else None   # 模型根（None = 起时才读配置）
        # 启动时临时覆盖的那几个参数（S7m-2c-13o）：同一台 sd-server 出图一套、出视频一套。
        # **只在这一次 start 里有效**，`host.start(name, extra=...)` 用完就清掉——
        # 否则下一次出图会莫名其妙带着视频的模型。
        self.extra = list(extra) if extra else None
        self._proc = None

    # ---------- 输出落盘 ----------

    @property
    def log_path(self) -> Path:
        """这台引擎的输出落到 data/logs/engine-<name>.log（每次起追加一段）。

        早先 stdout/stderr 直接进 DEVNULL：起不来时用户在界面上只看到「起不来」，
        原因一句话都不留——真装 llama.cpp 时 `-fa` 要带值那条报错就是这么被吞掉的（2c-7）。
        """
        return self.log_dir / f"engine-{self.engine.manifest.name}.log"

    def tail(self, n: int = 8) -> list:
        """日志最后几行（排障用；读不出来就当没有）。"""
        try:
            with open(self.log_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                back = min(size, 8192)
                f.seek(size - back)
                raw = f.read().decode("utf-8", "replace")
        except OSError:                     # silent-ok: 日志读不出来不该影响起停判断
            return []
        lines = [ln.rstrip() for ln in raw.splitlines()]
        return [ln for ln in lines if ln.strip()][-max(1, int(n)):]

    # ---------- 命令行 ----------

    def _values(self) -> dict:
        """这一台现在该用的参数：显式给 > manager 存的 > manifest 默认。

        先用 `pm.normalize` 把默认补进来，再解析 `type=="model"` 那几项——不然
        「一次没调过」的时候值表是空的，模型名就还是清单里那个短名，起不来（2c-9）。
        """
        if self.values is not None:
            vals = dict(self.values)
        elif self.manager is not None and self.manager.load_params(self.engine.manifest.name):
            vals = dict(self.manager.load_params(self.engine.manifest.name))
        else:
            vals = {}
        vals = pm.normalize(self.engine.manifest.params, vals)
        return self._with_models(vals)

    def _with_models(self, vals: dict) -> dict:
        """`type=="model"` 的那几项：把「文件名 / 片段」换成真路径（S7m-2c-9）。

        只在拼命令行那一刻换——存的还是人写的那短短一个名字，换个盘、换台机器，
        同一个名字还能解析到那边的那份模型。
        """
        mf = self.engine.manifest
        if not any(p.type == "model" for p in mf.params or ()):
            return vals
        roots = self.roots if self.roots else md.roots()
        out = dict(vals)
        for p in mf.params or ():
            if p.type != "model":
                continue
            cur = out.get(p.key)
            if cur:
                out[p.key] = md.resolve(cur, roots) or cur
            elif p.key == "model":
                # #52：清单不再替用户预设模型名，而「装完什么都不选直接点启动」是第一次
                # 用必定发生的事。这里补一手：留空就用扫到的第一个，扫不到才保持空
                # （`build_args` 会把空值整段跳过，界面另有「还没检测到模型」的提示）。
                got = md.scan(roots, suffixes=md.suffixes_for(getattr(mf, "kind", "")))
                if got:
                    out[p.key] = str(got[0].get("path") or "")
        return out

    def _missing_model(self, cmd: list) -> str:
        """这台要模型、可命令行里却没有那一段：起起来也是空壳，当场说清楚。

        #55 现场：`model_packs.json` 的 files 清空之后（#52 的口径是「只认检测到的」），
        新机器上「装完引擎 → 点启动」会起一台**不带 `-m`** 的 llama-server：进程活着、
        端口应着、发一句就报错。人看到的是「引擎在跑但什么都干不了」，日志里也没有
        一句解释。这里把话说在前头：缺的是模型，去哪儿拿、放哪儿。

        判定只看「清单要 `-m` 这类参数」而「拼出来的命令行里没有它」——不猜为什么
        没有（没扫到 / 人填的名字解析不出来，两种都一样：起不来）。
        """
        mf = self.engine.manifest
        wants = [p for p in (mf.params or ())
                 if p.type == "model" and (p.key or "") == "model"]
        if not wants:
            return ""
        arg = (wants[0].arg or "-m").strip()
        if not arg or arg in cmd:
            return ""
        roots = self.roots if self.roots else md.roots()
        where = "、".join(str(r) for r in roots) if roots else "模型目录"
        return (f"{mf.label or self.engine.name}：没有模型可跑——"
                f"模型目录里没扫到能喂给它的权重（找过 {where}）。"
                "先去下一份（引擎卡上的「填仓库下模型」），"
                "或者把 .gguf 直接放进上面任一目录，再点启动。")

    def _tail(self) -> list:
        """args + 可调参数拼出来的那一段（两边的拼法只有一套，走 params.build_args）。

        `self.extra`（出视频那套）在这一层覆盖：同名键换掉、新键追加，见
        `params.override_args`。清单本身一个字都不改。
        """
        mf = self.engine.manifest
        if not mf.params:
            tail = list(mf.args)
        else:
            tail = pm.build_args(mf.params, self._values(), mf.args)
        return pm.override_args(tail, self.extra) if self.extra else tail

    def command(self):
        """拼起这台引擎的命令行。激活指针的 server_path 优先，回退 manifest.exe。

        返回 list 或 None（None = 没装这一版、exe 又不存在，起不了）。

        S7m-2c-13 起多一支：manifest 写了 `runtime` 的引擎（ComfyUI 这类 Python
        工程），命令是「环境里的解释器 + 入口脚本 + 参数」。环境没装就返回 None，
        `start()` 会把 `runtime_env.check()` 那句话抛给人看。
        """
        mf = self.engine.manifest
        tail = self._tail()
        rt = getattr(mf, "runtime", None)
        if rt and self.manager:
            py = envm.python_of(self.manager, mf.name)
            if py.is_file():
                entry = str(getattr(rt, "entry", "") or "")
                path = (Path(self.manager.engine_dir(mf.name)) / entry) if entry else None
                if path is None or path.is_file():
                    return [str(py), "-s", str(path), *tail]
        if self.manager:
            ptr = self.manager.current(mf.name)
            if ptr and ptr.get("tag") and ptr.get("variant") and mf.binary:
                sp = self.manager.resolve_server_path(
                    mf.name, ptr["tag"], ptr["variant"], mf.binary)
                if sp and os.path.isfile(sp):
                    return [str(sp), *tail]
        if mf.exe and os.path.isfile(mf.exe):
            return [mf.exe, *tail]
        return None

    # ---------- 三个钩子 ----------

    def start(self):
        cmd = self.command()
        if not cmd:
            hint = ""
            if self.manager:
                try:
                    hint = envm.check(self.manager, self.engine.manifest.name,
                                      getattr(self.engine.manifest, "runtime", None))
                except Exception:        # silent-ok: 体检本身出错不该盖掉真正的起不来原因
                    hint = ""
            raise RuntimeError(hint or
                f"{self.engine.name}：没有可用的 server_path（没装这一版，或 exe 不在）")
        why = self._missing_model(cmd)
        if why:
            raise RuntimeError(why)
        if self._proc is not None and self._proc.poll() is None:
            return                       # 已经在跑，别重复起
        cwd = self.engine.manifest.cwd or os.path.dirname(cmd[0]) or None
        env = dict(os.environ)
        env.update(self.engine.manifest.env or {})
        # 输出落盘：起不来那天，日志里得有上游自己说的那一句
        out = subprocess.DEVNULL
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            fh = open(self.log_path, "ab")
            fh.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} 起 "
                     f"{' '.join(cmd)}\n".encode("utf-8"))
            fh.flush()
            out = fh
        except OSError:                  # silent-ok: 落不了盘也得让它起，日志只是诊断
            out = subprocess.DEVNULL
        try:
            self._proc = subprocess.Popen(
                cmd, cwd=cwd, env=env,
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                creationflags=flags_for(getattr(self.engine.manifest, "stop", ""), ensure_console()))
        finally:
            if out is not subprocess.DEVNULL:
                out.close()              # 子进程已继承句柄，父进程这一份可以放掉
        # 记一笔 pid 账（#53）：内存句柄断了（壳崩、被强行结束）之后，退出时只剩这条
        # 记录还知道「壳曾经起过这台」。落不了盘不抛，退回只有内存句柄的旧行为。
        try:
            reap.record(self.engine.name, self._proc.pid, exe=(cmd[0] if cmd else ""),
                        port=int(getattr(self.engine.manifest, "port", 0) or 0))
        except Exception:                # silent-ok: 记账失败不该让引擎起不来
            pass
        self._catch_instant_death()

    def _catch_instant_death(self) -> None:
        """起完马上看它是不是当场就死了（#43）。

        **为什么非要这一下。** 缺 VC++ 运行库时 `llama-server.exe` 是**瞬退**：
        Windows 连 DLL 都加载不起来，进程一个字节都不输出（`0xc0000135` 写在退出码里，
        不在 stdout 里）。壳这边只看得到「Popen 成功了，然后什么都没发生」——用户在界面上
        就是「点了启动什么反应都没有，日志也没有一行」，比下载慢难受得多。

        做法：等一小会儿（默认 0.9 秒，正常起来的引擎不会在这个窗口里退），若已经退出，
        按退出码给出人话。**只在确知是缺 DLL 那几码时点名运行库**；别的非零码也抛，
        但把上游自己最后那几行原样带上——不猜。
        """
        p = self._proc
        if p is None or os.name != "nt":
            return
        deadline = time.monotonic() + 0.9
        while time.monotonic() < deadline:
            if p.poll() is not None:
                break
            time.sleep(0.05)
        if p.poll() is None:
            return                   # 还活着：正常路径，别多话
        rc = int(p.returncode or 0)
        self._proc = None
        try:
            reap.forget(self.engine.name)   # 已经死了，账不能留（否则退出时当成孤儿去停）
        except Exception:        # silent-ok: 销账失败不影响给用户那句理由
            pass
        tail = "\n".join(self.tail(20)).strip()
        if rc in DEAD_DLL_CODES:
            raise RuntimeError(
                "引擎起不来：缺 VC++ 运行库（退出码 0xc0000135）。"
                "这一版 Windows 的 System32 里没有 vcruntime140 / msvcp140，"
                f"引擎目录旁边应该有壳自带那三份：{os.path.dirname(str(p.args[0]) if p.args else '')}。"
                + (f"\n上游最后几行：\n{tail}" if tail else "\n上游一个字都没输出（典型的缺 DLL）。"))
        raise RuntimeError(
            f"引擎起不来：进程刚起就退了（退出码 {rc}）。"
            + (f"\n上游最后几行：\n{tail}" if tail else "\n上游没有输出。"))

    def tail(self, lines: int = 20) -> list:
        """日志末尾几行——起不来时给用户看的原始证据。

        **返列表不返字符串**：`EngineHost.tail()` 把结果直接交给卡片一行行渲染
        （那边兜底也是 `[]`），返字符串会被当字符逐个迭代。
        """
        try:
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
                got = f.readlines()
            return [ln.rstrip("\n") for ln in got[-int(lines):]]
        except OSError:          # silent-ok: 没有日志就没有，别把诊断本身变成异常
            return []

    def stop(self):
        """停这台引擎：**先请它自己收尾，再谈硬停**（S7m-2c-13p）。

        四级序 —— Ctrl+Break → terminate → kill。清单里显式写 `stop: kill` 的引擎
        （已知不认 Ctrl 的）跳过第一级，保持它原来的行为。
        """
        p = self._proc
        if p is None:
            return
        if p.poll() is None:
            mode = str(getattr(self.engine.manifest, "stop", "") or "").lower()
            if mode != "kill" and self._ask_nicely(p):
                self._proc = None
                reap.forget(self.engine.name)     # 它自己收完了，账也该销（#53）
                return
            p.terminate()
            try:
                p.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(timeout=self.timeout)
        self._proc = None
        reap.forget(self.engine.name)             # 已停：这条账再留着，退出时会被当成孤儿

    def _ask_nicely(self, p) -> bool:
        """发 Ctrl+Break 并等它自己退。等的时间比平常长：sd.cpp 收尾要释放 CUDA、写完尾部。"""
        if not ctrl_break(p.pid):
            return False
        grace = max(self.timeout, 15.0)
        try:
            p.wait(timeout=grace)
            return True
        except subprocess.TimeoutExpired:            # silent-ok: 它 15 秒没退就交给调用方降级（terminate→kill），这里不必再报
            return False

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def cmdline(self) -> list:
        """这台引擎进程**现在实际在跑**的那条命令行；没起就返回空表（S7m-2c-13o）。

        为什么要有它：同一台 sd-server 会被两套参数起（出图的 H3 / 出视频的 LTX），
        光看「端口在听」分不出这次是哪一套——视频页要据此判断「要不要重起一次」。
        读的是进程自己的 argv，不是我们记的账，所以壳重启过后留下的孤儿也认得出。
        """
        p = self._proc
        if p is None or p.poll() is not None:
            return []
        args = getattr(p, "args", None)
        if isinstance(args, (list, tuple)):
            return [str(a) for a in args]
        return [str(args)] if args else []

    def healthy(self) -> bool:
        mf = self.engine.manifest
        if mf.port:
            h = engine.health(mf.url(), timeout=1.5, path=mf.health)
            return h.get("state") in _READY_STATES
        return self.alive()               # 没配端口，退化成「进程还在不在」


def make_service(engine, manager=None, restart=NEVER, order: int = 0) -> Service:
    """把一台引擎包装成 supervisor 认得的 Service。"""
    proc = EngineProcess(engine, manager=manager)
    return Service(
        name=engine.name,
        desc=engine.manifest.label or engine.name,
        start=proc.start,
        stop=proc.stop,
        healthy=proc.healthy,
        restart=restart,
        order=int(order or 0),
    )


def attach(supervisor, registry, manager=None, restart=NEVER) -> Service | None:
    """把 registry 里所有引擎按依赖拓扑序挂进 supervisor。返回挂进去的第一台（可省）。

    依赖顺序沿用 registry.order()（有环则退回名字序），起的时候先起被依赖的。
    """
    try:
        ordered = registry.order()
    except (ValueError, KeyError):
        ordered = registry.names()
    first = None
    for i, name in enumerate(ordered):
        e = registry.get(name)
        if e is None:
            continue
        svc = supervisor.add(make_service(e, manager=manager, restart=restart, order=i))
        if first is None:
            first = svc
    return first
