"""视图 ⇄ 内核的唯一一道门（S7l / U01，方案 §5）。

**为什么要有这一层**：视图（窗口、面板、对话框）现在到处 `from core import ...`、
到处自己 `Agent(...)`、自己接 `emit` 回调。后果是「换个入口就得改一遍驱动」、
「面板想看一眼指标得认识 Tracer」。这层把视图会用到的东西收成一组**只读端口**：

    kernels.bus()          事件流（订阅/退订，S7i）
    kernels.commands()     命令口（S7l 起有默认命令）
    kernels.sessions()     注册表里现在有哪些会话
    kernels.busy(sid)      这条会话在跑哪一轮
    kernels.stop(sid)      叫停
    kernels.metrics()      最近几轮指标（S7j）
    kernels.summary()      累计读数
    kernels.slow()         最近一份轨迹里最慢的几步（S7o-18）
    kernels.find(code)     按错误码翻全链路
    kernels.domains()      8 个能力域的声明（S7g）
    kernels.capabilities() 85 个工具的能力简报
    kernels.cfg()          配置的只读快照（S8-3c，内容页读、管理台写）
    kernels.data_dir()     数据根目录
    kernels.short_model()  模型名给界面看的那一版

**这一层不许做的事**（写下来是为了以后别顺手加）：
* 不造 Agent、不跑一轮——那是 `Runner` 与 `TurnBroker` 的职责，门面一旦能跑
  就变成第二套入口（S7c 的「唯一入口」立刻作废）；
* **不写配置、不写会话**——只读与叫停。改配置是管理台（设置页 / 引擎中心）的活，
  内容页拿到一个 save，迟早会各自长出一套「顺手帮你改一下」（S8-3c 定的口径）；
* 不 import PySide——这样它可以被无界面测试直接跑，视图层才需要 Qt。

**边界**：S7l 先把门建好并让新代码只走门；老视图逐个搬走是 S7n 的事（绞杀者），
搬一个改一处调用，不搞「一次全换」。
"""


class Kernels:
    """内核端口的集合。所有方法都是「去问内核」，自己不留状态。"""

    # ---------- 事件 ----------

    def bus(self):
        from core.runtime import BUS
        return BUS

    def commands(self):
        from core.runtime import COMMANDS
        return COMMANDS

    def observe(self):
        from core.runtime.observe import OBSERVE
        return OBSERVE

    def watch(self, fn, sid: str = "") -> int:
        """订阅事件，返回 token（退订时还给 `unwatch`）。"""
        return self.bus().subscribe(fn, sid=sid or None)

    def unwatch(self, token) -> bool:
        if token is None:
            return False
        return self.bus().unsubscribe(token)

    # ---------- 会话与轮次 ----------

    def sessions(self) -> list:
        from core.runtime import BROKER
        return BROKER.sessions()

    def busy(self, sid: str) -> str:
        from core.runtime import BROKER
        return BROKER.busy(sid)

    def live(self) -> dict:
        from core.runtime import BROKER
        return BROKER.live()

    def stop(self, sid: str = "") -> dict:
        """叫停。不给 sid 就全停（退出那条路）。返回叫停了几条。"""
        return self.commands().send("stop", sid=sid)

    def cancel_all(self) -> int:
        from core.runtime import BROKER
        return BROKER.cancel_all()

    # ---------- 读数 ----------

    def metrics(self, limit: int = 20) -> list:
        return self.observe().metrics(int(limit))

    def summary(self) -> dict:
        return self.observe().summary()

    def errors(self, limit: int = 20) -> list:
        return self.observe().errors(int(limit))

    def slow(self, limit: int = 6) -> list:
        """最近一份轨迹里最慢的几步（工具名 / 耗时 / 成败）。"""
        return self.observe().slow_steps(int(limit))

    def find(self, code: str, limit: int = 20) -> dict:
        return self.observe().find(code, int(limit))

    def trace_path(self, sid: str):
        return self.observe().trace_path(sid)

    def log_root(self):
        """账本所在的目录（var/log）。不建目录、不落盘——只是给界面显示路径用。"""
        return self.observe().root

    # ---------- 能力 ----------

    def domains(self) -> dict:
        """能力域声明（名字 → brief）。读的是 AST 声明，不 import 域包。"""
        from core.tools._framework import domains
        table, errors = domains.load()
        out = {name: d.brief() for name, d in table.items()}
        return {"domains": out, "errors": errors}

    def capabilities(self) -> list:
        """能力域简报（每域一条：name/label/caps/desc），给「能力页」直接铺卡片。"""
        from core import tools
        return tools.capability_brief()

    def capability_catalog(self) -> dict:
        """能力页的全量表：域 → 工具，外加当前的权限档与危险开关。

        权限档不在这里「算」，只把进程里那份快照读出来——
        界面显示的必须是**实际生效**的那份（`perm()`），不是配置里的意图。
        """
        from core.tools._framework import domains
        from core.tools._framework.registry import perm

        data = domains.catalog()
        p = perm()
        data["perm"] = {"label": p.label(), "access": p.access}
        data["shell"] = bool(p.shell_allowed)
        return data

    # ---------- 配置（只读，S8-3c） ----------
    #
    # 这里只开「读」，不开「写」：内容页（出图 / 出视频 / 观察窗）需要知道当前是哪家
    # 服务商、模型叫什么、数据放哪儿；而**改配置是管理台的活**（设置页 / 引擎中心）。
    # 一旦给内容页一个 save，它们迟早各自长出一套「顺手帮你改一下」。

    def cfg(self) -> dict:
        """配置的只读快照（每次调用都读一遍盘，是一次性的拷贝，改它不影响盘上）。"""
        from core.infra import config
        return config.load()

    def data_dir(self) -> str:
        """数据根目录（会话 / 附件 / 日志都在这下面）。"""
        from core.infra import config
        return config.data_dir()

    def short_model(self, name: str) -> str:
        """模型名给界面看的那一版。llama.cpp 报的是完整 gguf 路径，直接塞下拉框能撑爆。"""
        from core.infra import config
        return config.short_model(str(name or ""))


KERNELS = Kernels()
