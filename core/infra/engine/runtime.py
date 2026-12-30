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
from core.infra.engine import runtime_env as envm
from core.infra.supervisor import NEVER, Service

_CREATIONFLAGS = 0
if os.name == "nt":
    _CREATIONFLAGS = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | \
        getattr(subprocess, "CREATE_NO_WINDOW", 0)

_READY_STATES = ("ok", "loading")     # 端口有应答就算「活着」；loading 是模型还在加载，别重拉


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
        return out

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
                creationflags=_CREATIONFLAGS)
        finally:
            if out is not subprocess.DEVNULL:
                out.close()              # 子进程已继承句柄，父进程这一份可以放掉

    def stop(self):
        if self._proc is None:
            return
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=self.timeout)
        self._proc = None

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
