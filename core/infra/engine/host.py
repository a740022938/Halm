"""引擎宿主：进程的命运归 Halm 主进程，不归某一页对话框（S7m-2c-5）。

**为什么要有这一层。** 2c-3 把 `EngineProcess` 的句柄存在 `EngineCenter` 里，
于是「关掉引擎页 = 关掉模型」——用户起完引擎顺手关页面，回来一看灯灭了，
还得重新等模型加载几分钟。句柄跟着控件走，是这一层要修掉的东西。

现在的分工：
    · `EngineHost`：**单例**。持 manager / registry / supervisor / 每台进程句柄，
      起停都走 supervisor（每台一台 `Service`，`restart=NEVER`）。
    · `EngineCenter`：只是个窗口。开它读状态、点它发起停，关它只收自己的线程。
    · `MainWindow.closeEvent`：壳真退出时调 `EngineHost.instance().shutdown()`。

**引擎不随壳自启。** 一台模型吃 10GB 显存，开机就吃上不等于用户想要。`order` 按
registry 的依赖拓扑排，但没人调 `start_all()`——只有用户点「启动」才起。

**关停顺序**：`shutdown()` 逆序关（与 supervisor 一致）。壳里引擎先于 MCP 关：
端口先让出来，工具后面走才不会撞上「端口还被占着」。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from core.infra import config
from core.infra import engine
from core.infra import supervisor as sv
from core.infra.engine import models as md
from core.infra.engine import runtime

_TH = threading.Lock()


class EngineHost:
    """进程级单例：谁起的、起多久、还活着吗，都在这儿。"""

    _one = None
    _lock = _TH

    def __init__(self, manager=None, registry=None, on_event=None, models=None, roots=None):
        self.mgr = manager if manager is not None else engine.EngineManager()
        # 模型目录只认一个来源：调用方显式给的 > 配置里的 models_dir。
        # 早先这里 engine.load() 不带 models，退到 `${ROOT}/models`——引擎页那侧
        # 传了 config，单例这侧没传，于是同一次运行里两处对 `${MODELS}` 算出两个路径，
        # 装好的引擎一按启动就报「模型文件不存在」。真装 llama.cpp 时踩到的（2c-7）。
        self.roots = self._roots_for(models, roots)
        self.models = str(self.roots[0]) if self.roots else self._models_from_config()
        self.reg = registry if registry is not None else engine.load(models=self.models)
        self.sup = sv.Supervisor(on_event=on_event or self._on_life)
        self._t0: dict = {}          # name -> time.monotonic()（起来那一刻）
        self._procs: dict = {}
        self._attach()

    @staticmethod
    def _models_from_config() -> str:
        try:
            return config.load().get("models_dir") or config.DEFAULTS["models_dir"]
        except Exception:                # silent-ok: 配置读不出来时退默认值，别让引擎登录不上
            return config.DEFAULTS["models_dir"]

    @staticmethod
    def _roots_for(models, roots) -> list:
        """模型根：显式 roots > 显式 models（单根）> 配置里的 model_roots（首根是 models_dir）。"""
        if roots:
            return [Path(p) for p in roots]
        if models:
            return [Path(str(models))]
        try:
            return md.roots(config.load())
        except Exception:                # silent-ok: 配置读不出来就跟单根旧行为一致
            return [Path(config.DEFAULTS["models_dir"])]

    # ---------- 单例 ----------

    @classmethod
    def instance(cls, manager=None, registry=None, on_event=None,
                 models=None, roots=None) -> "EngineHost":
        """进程内只有一台。第一次带参建，之后复用——参数只在建的时候算数。"""
        with cls._lock:
            if cls._one is None:
                cls._one = cls(manager=manager, registry=registry,
                               on_event=on_event, models=models, roots=roots)
            return cls._one

    @classmethod
    def reset(cls) -> None:
        """测试与「换引擎目录」用：散伙，下次 instance() 按新参数重建。"""
        with cls._lock:
            one = cls._one
            cls._one = None
        if one is not None:
            one.shutdown()

    @classmethod
    def shutdown_if_any(cls) -> list:
        """退出链路用：建过才关。没建过就别为一行清理白建一套 manager/registry。"""
        with cls._lock:
            one = cls._one
        if one is None:
            return []
        return one.shutdown()

    @staticmethod
    def _on_life(what: str, data: dict) -> None:
        from core.infra import logging as applog
        if what == "start":
            applog.log(f"engine {data.get('name')} 起 gen={data.get('gen')} "
                       f"ok={data.get('ok')} {data.get('ms')}ms {data.get('error') or ''}".rstrip())
        elif what == "stop" or what == "stop_all":
            applog.log(f"engine {what}：{data.get('names') or data.get('name')}")

    # ---------- 登记 ----------

    def _attach(self) -> None:
        """把清单里每台引擎挂成一台 Service（不启动，只登记）。"""
        if self.reg is None:
            return
        try:
            ordered = self.reg.order()
        except (ValueError, KeyError):       # silent-ok: 清单里依赖写环了，退回名字序照样能挂
            ordered = self.reg.names()
        for i, name in enumerate(ordered):
            e = self.reg.get(name)
            if e is None:
                continue
            proc = runtime.EngineProcess(e, manager=self.mgr, roots=self.roots)
            self._procs[name] = proc
            self.sup.add(sv.Service(
                name=name,
                desc=e.manifest.label or name,
                start=lambda p=proc: p.start(),
                stop=lambda p=proc: p.stop(),
                healthy=lambda p=proc: p.healthy(),
                restart=sv.NEVER,            # 死了不偷偷重拉：模型崩了自己说，别背着人重开
                order=i,
            ))

    def has(self, name: str) -> bool:
        return name in self._procs

    def process(self, name: str):
        """这台引擎的进程句柄（找命令行用；页面别直接摸 `_procs`）。"""
        return self._procs.get(name)

    def names(self) -> list:
        return self.sup.names()

    # ---------- 起停 ----------

    def start(self, name: str, extra=None) -> sv.Booted:
        """起这台引擎。`extra` = 这一次临时覆盖的参数（S7m-2c-13o，出视频用）。

        覆盖只活到这一条命令拼出来为止：`Popen` 一落地就清掉。所以「出完视频再出图」
        不会带着视频那套模型——**同一次 start 之外的任何路径都不受影响**。
        """
        proc = self._procs.get(name)
        old = getattr(proc, "extra", None) if proc is not None else None
        if proc is not None:
            proc.extra = list(extra) if extra else None
        try:
            r = self.sup.start(name)
        finally:
            if proc is not None:
                proc.extra = old
        if r.ok:
            self._t0[name] = time.monotonic()
        else:
            self._t0.pop(name, None)
            tail = self.tail(name, 2)      # 起不来要带一句上游自己说的话
            if tail:
                r["error"] = f"{r['error']}｜{tail[-1]}"[:400]
        return r

    def cmdline(self, name: str) -> list:
        """这台引擎此刻在跑的命令行（判断「现在用的是哪套参数」用）；没起回空表。"""
        p = self._procs.get(name)
        return p.cmdline() if p is not None else []

    def stop(self, name: str) -> None:
        self.sup.stop(name)
        self._t0.pop(name, None)

    def restart(self, name: str) -> sv.Booted:
        """切版本之后要做的动作：先关再起（换的是 exe 路径，不是参数）。"""
        self.stop(name)
        return self.start(name)

    # ---------- 看 ----------

    def alive(self, name: str) -> bool:
        p = self._procs.get(name)
        return bool(p is not None and p.alive())

    def started_at(self, name: str):
        return self._t0.get(name)

    def uptime(self, name: str) -> float:
        t0 = self._t0.get(name)
        return (time.monotonic() - t0) if t0 else 0.0

    def last_error(self, name: str) -> str:
        s = self.sup.get(name)
        return (s.last_error if s is not None else "") or ""

    def tail(self, name: str, n: int = 8) -> list:
        """这台引擎最后几行输出（页面上「起不来」时给人看原因）。"""
        p = self._procs.get(name)
        return p.tail(n) if p is not None else []

    def running(self) -> list:
        return [n for n in self.sup.names() if self.alive(n)]

    def snapshot(self) -> list:
        return self.sup.snapshot()

    # ---------- 收工 ----------

    def shutdown(self) -> list:
        """壳退出/换目录时叫停：逆序关，句柄清空。返回关掉的名单。"""
        names = self.sup.clear()
        self._t0.clear()
        self._procs.clear()
        return names


def host(models=None, roots=None) -> EngineHost:
    """取进程里那一台（懒建）。页面与退出链路都从这儿拿，别各自 new。"""
    return EngineHost.instance(models=models, roots=roots)


__all__ = ["EngineHost", "host"]
