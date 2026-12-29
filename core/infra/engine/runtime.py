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

from core.infra import engine
from core.infra.engine import params as pm
from core.infra.supervisor import NEVER, Service

_CREATIONFLAGS = 0
if os.name == "nt":
    _CREATIONFLAGS = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | \
        getattr(subprocess, "CREATE_NO_WINDOW", 0)

_READY_STATES = ("ok", "loading")     # 端口有应答就算「活着」；loading 是模型还在加载，别重拉


class EngineProcess:
    """一台自管引擎的进程句柄 + 起 / 停 / 健康。三个方法签名正好喂给 supervisor.Service。"""

    def __init__(self, engine, manager=None, timeout: float = 5.0, values: dict = None):
        self.engine = engine
        self.manager = manager
        self.timeout = float(timeout or 5.0)
        self.values = values        # 可调参数；None = 读 manager 上存的那份
        self._proc = None

    # ---------- 命令行 ----------

    def _values(self) -> dict:
        """这一台现在该用的参数：显式给 > manager 存的 > manifest 默认。"""
        if self.values is not None:
            return dict(self.values)
        if self.manager is not None:
            got = self.manager.load_params(self.engine.manifest.name)
            if got:
                return got
        return {}

    def _tail(self) -> list:
        """args + 可调参数拼出来的那一段（两边的拼法只有一套，走 params.build_args）。"""
        mf = self.engine.manifest
        if not mf.params:
            return list(mf.args)
        return pm.build_args(mf.params, self._values(), mf.args)

    def command(self):
        """拼起这台引擎的命令行。激活指针的 server_path 优先，回退 manifest.exe。

        返回 list 或 None（None = 没装这一版、exe 又不存在，起不了）。
        """
        mf = self.engine.manifest
        tail = self._tail()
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
            raise RuntimeError(
                f"{self.engine.name}：没有可用的 server_path（没装这一版，或 exe 不在）")
        if self._proc is not None and self._proc.poll() is None:
            return                       # 已经在跑，别重复起
        cwd = self.engine.manifest.cwd or os.path.dirname(cmd[0]) or None
        env = dict(os.environ)
        env.update(self.engine.manifest.env or {})
        self._proc = subprocess.Popen(
            cmd, cwd=cwd, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=_CREATIONFLAGS)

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

    def healthy(self) -> bool:
        mf = self.engine.manifest
        if mf.port:
            h = engine.health(mf.url(), timeout=1.5)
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
