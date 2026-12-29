"""侧车生命周期 supervisor（S7f / D05+E03）：启动 / 停止 / 健康 / 重启策略 / 关停顺序。

为什么要有这一层：MCP server、启动器拉起的引擎、scheduler 现在各起各的——
谁负责关、失败了谁能重拉、退出时按什么顺序收，散在各个调用点里，加一台就得回头改代码。
统一到这里之后，加一台的策略写在它自己的声明里（manifest 的 `restart` / `order`），
代码只认「服务」这一个形状。

口径：
    · `start` / `stop` / `healthy` 都是**注入进来的**，supervisor 本身不认识 MCP 也不认识引擎
      ——所以同一套东西能管 stdio 子进程、HTTP 侧车、本地模型服务，测试里能用假服务全跑。
    · 失败**不抛给调用方**：`start_all()` 收一份 `Booted` 清单，谁没起来、为什么，逐台记账；
      一台挂了不挡别人（体检 P2-6 的教训：预热线程互相覆盖时，界面看到的是「时好时坏」）。
    · 关停**逆序**：先起的后关（后起的通常依赖先起的）。
    · 每台服务带**代次号**：第几代启动/重启。`ensure()` 只在「不健康 + 策略允许 + 这一代确实死了」
      时才重拉，避免两个线程同时判断「它死了」各拉一次（P2-6 的同类问题）。
    · `LatestGen`：给「后台预热线程」用的通用防覆盖令牌——后发起的算数，先发起的晚回来就不算数。
"""
import threading
import time

NEVER = "never"          # 死了就死了，不重拉（默认：安静比自动重启更重要）
ON_FAIL = "on-fail"      # 不健康时才重拉
ALWAYS = "always"        # 每次 ensure() 都重拉（调试用）
RESTARTS = (NEVER, ON_FAIL, ALWAYS)


class Booted(dict):
    """一台服务一次的启动回执：`{name, ok, error, gen, ms}`（dict 便于直接塞日志/JSON）。"""

    def __init__(self, name: str, ok: bool, error: str = "", gen: int = 0, ms: float = 0.0):
        super().__init__(name=name, ok=bool(ok), error=error, gen=gen, ms=round(ms, 1))

    def __getattr__(self, k):                    # r.ok 也能读
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k) from None


class Service:
    """一台可起可停的服务。三个钩子都是可选的，没给就按「没有这回事」处理。"""

    def __init__(self, name: str, start, stop=None, healthy=None,
                 restart: str = NEVER, order: int = 0, desc: str = "", max_restarts: int = 3):
        self.name = name
        self.desc = desc
        self.order = int(order or 0)
        self._start = start
        self._stop = stop
        self._healthy = healthy
        self.restart = restart if restart in RESTARTS else NEVER
        self.max_restarts = int(max_restarts or 0)
        self.gen = 0                 # 第几代（启动或重启一次 +1）
        self.restarts = 0            # 这一代之前重拉过几次
        self.started_at = 0.0
        self.last_error = ""
        self.running = False

    def start(self) -> Booted:
        t0 = time.perf_counter()
        try:
            self._start()
        except Exception as e:                       # noqa: BLE001
            self.running = False
            self.last_error = f"{type(e).__name__}: {e}"
            return Booted(self.name, False, self.last_error, self.gen, (time.perf_counter() - t0) * 1000)
        self.gen += 1
        self.started_at = time.time()
        self.running = True
        self.last_error = ""
        return Booted(self.name, True, "", self.gen, (time.perf_counter() - t0) * 1000)

    def stop(self) -> None:
        self.running = False
        if not self._stop:
            return
        try:
            self._stop()
        except Exception as e:                       # noqa: BLE001
            # 关不掉的常见原因：进程卡在 IO、文件被占用。记账即可，退出流程不能被一台拖住
            self.last_error = f"close: {type(e).__name__}: {e}"

    def healthy(self) -> bool:
        if not self._healthy:
            return self.running
        try:
            return bool(self._healthy())
        except Exception:                            # noqa: BLE001
            return False

    def snapshot(self) -> dict:
        return {
            "name": self.name, "desc": self.desc, "order": self.order,
            "restart": self.restart, "gen": self.gen, "restarts": self.restarts,
            "running": self.running, "healthy": self.healthy(),
            "error": self.last_error, "started_at": self.started_at,
        }


class Supervisor:
    """一组服务的生命周期。线程安全：桌面预热线程与手机请求线程都会碰它。"""

    def __init__(self, on_event=None):
        self._items = {}             # name -> Service
        self._lock = threading.RLock()
        self._on_event = on_event    # 可选：回调 (事件名, 数据) 给上层记账/打日志

    # ---------- 登记 ----------

    def add(self, svc: Service) -> Service:
        with self._lock:
            self._items[svc.name] = svc
            return svc

    def names(self) -> list:
        with self._lock:
            return [s.name for s in sorted(self._items.values(), key=lambda s: s.order)]

    def get(self, name: str):
        return self._items.get(name)

    def _say(self, what: str, data: dict) -> None:
        if not self._on_event:
            return
        try:
            self._on_event(what, data)
        except Exception:                            # noqa: BLE001
            pass                                    # silent-ok: 记账回调不许反过来打断生命周期

    # ---------- 起 ----------

    def start(self, name: str) -> Booted:
        with self._lock:
            svc = self._items.get(name)
        if not svc:
            return Booted(name, False, "没有这台服务")
        r = svc.start()
        self._say("start", dict(r))
        return r

    def start_all(self) -> list:
        """按 order 起；一台失败不影响后面的（清单里逐台回执）。"""
        out = []
        for name in self.names():
            r = self.start(name)
            out.append(r)
            if not r.ok:
                # 起不来就别挡别人：继续下一台，失败原因留在回执里
                continue
        return out

    def heal(self, name: str) -> Booted:
        """按策略重拉一台（`ensure()` 的显式版）：策略允许才动，次数到顶就停手。"""
        svc = self._items.get(name)
        if not svc:
            return Booted(name, False, "没有这台服务")
        if svc.restart == NEVER:
            return Booted(name, False, "策略是 never，不重拉", svc.gen)
        if svc.restarts >= svc.max_restarts and svc.max_restarts > 0:
            return Booted(name, False, f"重拉次数到顶（{svc.max_restarts}）", svc.gen)
        svc.stop()
        svc.restarts += 1
        r = svc.start()
        self._say("restart", dict(r))
        return r

    def ensure(self, name: str):
        """「要用这台了，确保它活着」。返回 (可用?, 回执)。"""
        svc = self._items.get(name)
        if not svc:
            return False, Booted(name, False, "没有这台服务")
        if svc.healthy():
            return True, Booted(name, True, "", svc.gen)
        if svc.restart == ALWAYS:
            r = self.heal(name)
            return bool(r.ok and svc.healthy()), r
        if svc.restart == ON_FAIL:
            r = self.heal(name)
            return bool(r.ok and svc.healthy()), r
        return False, Booted(name, False, svc.last_error or "不健康（策略 never）", svc.gen)

    # ---------- 停 ----------

    def stop(self, name: str) -> None:
        with self._lock:
            svc = self._items.get(name)
        if svc:
            svc.stop()
            self._say("stop", {"name": name})

    def stop_all(self) -> list:
        """逆序关：后起的先关（它多半依赖先起的）。"""
        names = list(reversed(self.names()))
        for name in names:
            svc = self._items.get(name)
            if svc:
                svc.stop()
        self._say("stop_all", {"names": names})
        return names

    def clear(self) -> list:
        """关完再清表（真正的「散伙」：Manager.close 用这个）。"""
        names = self.stop_all()
        with self._lock:
            self._items.clear()
        return names

    # ---------- 看 ----------

    def health(self) -> dict:
        with self._lock:
            items = dict(self._items)
        return {n: s.healthy() for n, s in items.items()}

    def snapshot(self) -> list:
        with self._lock:
            items = sorted(self._items.values(), key=lambda s: s.order)
        return [s.snapshot() for s in items]

    def errors(self) -> list:
        with self._lock:
            items = dict(self._items)
        return [f"{n}: {s.last_error}" for n, s in items.items() if s.last_error]


class LatestGen:
    """「最后一次发起算数」的令牌（体检 P2-6：预热线程晚回来别覆盖新结果）。

    用法：

        tok = gens.issue("mcp")
        ...慢活...
        if gens.current("mcp") == tok:   # 只有最新那一发能写回界面状态
            apply(result)
    """

    def __init__(self):
        self._n = {}
        self._lock = threading.Lock()

    def issue(self, key: str) -> int:
        with self._lock:
            self._n[key] = self._n.get(key, 0) + 1
            return self._n[key]

    def current(self, key: str) -> int:
        with self._lock:
            return self._n.get(key, 0)

    def is_current(self, key: str, token: int) -> bool:
        with self._lock:
            return self._n.get(key, 0) == token
