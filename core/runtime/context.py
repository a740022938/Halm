"""一轮的上下文：`TurnContext`（S7c / 方案 §4.1、§4.2）。

为什么要有这个东西：ACCESS / 权限快照 / 无人值守这些「每轮都可能不一样」的东西，
以前是摆在模块全局里的——桌面正在跑，手机进来一改，两边互相污染（体检 P1-2/P1）。

这里只装**本轮**的信息，跟着这一轮从入口走到工具调用，用完就丢。
它不是全局，也不靠 ContextVar 隐式传播（`threading.Thread` 拿不到父线程的
context，S7a 之后工具是独立线程，隐式传播一定失效）。
"""
from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field, replace

_seq = itertools.count(1)
_seq_lock = threading.Lock()

# 哨兵：`with_tools(active_groups=_UNSET)` 表示「这个字段不动」，
# 与「显式传 None = 全量下发」区分开——不然改一个字段会把别的字段抹平。
_UNSET = object()


class ToolState:
    """这一轮的工具表状态：哪些组开着、哪几组被锁、哪些工具停用、工具自己的配置段。

    为什么是一个**可变对象**而不是几个冻结字段：`enable_group` 是在工具调用里执行的，
    它要在**这一轮中途**把一组工具挂上来（`set_active(cur | {group})`），之后同一轮
    下一步拼提示词时就得看见这批新工具。如果做成冻结字段，ctx 一换副本，正在跑的
    Agent 手里那份就还是旧的——挂上了却调不到。

    所以：**每轮一个 ToolState，谁拿到同一个 ctx 就拿到同一份状态**（Agent 线程、
    dispatch 子线程、工具函数里改的都是它）。跨轮隔离仍由「每轮一个新对象」保证。
    """

    __slots__ = ("disabled", "active", "deny", "settings", "_lock")

    def __init__(self, disabled=(), active_groups=None, deny_groups=(), settings=None):
        self._lock = threading.Lock()
        self.disabled = set(disabled or ())
        self.active = None if active_groups is None else set(active_groups)
        self.deny = set(deny_groups or ())
        self.settings = dict(settings or {})

    # ── 读 ──
    def groups(self):
        return None if self.active is None else set(self.active)

    def is_active(self, group: str) -> bool:
        if group in self.deny:
            return False
        return self.active is None or group in self.active

    # ── 写（都在一轮之内，加锁只为并发工具同改时别把 set 写坏）──
    def set_active(self, groups) -> None:
        with self._lock:
            self.active = None if groups is None else set(groups)

    def widen(self, groups) -> None:
        """把几组挂上来（`enable_group` 用）；已经是全量就什么都不做。"""
        with self._lock:
            if self.active is not None:
                self.active |= set(groups or ())

    def set_deny(self, groups) -> None:
        with self._lock:
            self.deny = set(groups or ())

    def set_disabled(self, names) -> None:
        with self._lock:
            self.disabled = set(names or ())

    def brief(self) -> str:
        bits = ["tools=all" if self.active is None else f"tools={len(self.active)}组"]
        if self.deny:
            bits.append(f"deny={','.join(sorted(self.deny))}")
        if self.disabled:
            bits.append(f"off={len(self.disabled)}件")
        return " ".join(bits)

    def __repr__(self):
        return f"<ToolState {self.brief()}>"


def run_agent(agent, ctx=None) -> None:
    """调 `agent.run(ctx)`，但按签名决定带不带 ctx。

    为什么要有这个小函数：测试里常年是假 Agent（`def run(self)` 收不到参数），
    硬塞 ctx 会 TypeError；而**不能**用 `except TypeError` 兜底重试——Agent 内部
    真抛的 TypeError 会被当成「签名不对」再跑一整轮，副作用翻倍。所以只问签名。
    """
    import inspect

    try:
        takes = "ctx" in inspect.signature(agent.run).parameters
    except (TypeError, ValueError):        # silent-ok: 拿不到签名就按老口径调，行为不变
        takes = False
    if takes:
        agent.run(ctx)
    else:
        agent.run()


def new_turn_id() -> str:
    """`t_<毫秒>-<序号>`：日志里能按时间排，同一毫秒内也不会撞。"""
    with _seq_lock:
        n = next(_seq)
    return "t_%d-%d" % (int(time.time() * 1000), n)


@dataclass(frozen=True)
class TurnContext:
    """一轮的身份证 + 本轮参数。**冻结**：跑起来之后谁都不许改它。

    - `sid`      这轮挂在哪个会话上（串行化、事件、认领都按它）
    - `turn_id`  全链路追踪号（S7j 的 trace 用它串）
    - `perm`     权限快照（`tools.registry.Perm`），None 表示用进程级那份
    - `access`   只读/标准/完全（perm 的 label 副本，给日志和界面看）
    - `unattended` 无人可问（手机/自治）：遇到审批一律拒，不挂起
    - `scope`    这一轮被允许的能力域（S7g 之后按域校验，现在只记账）
    - `origin`   谁提交的：desktop / phone / auto / resume / cli
    - `extras`   各入口自己的零碎（比如手机的订阅回调），不参与比较
    """

    sid: str
    turn_id: str = field(default_factory=new_turn_id)
    perm: object = None
    access: str = ""
    unattended: bool = False
    scope: frozenset = frozenset()
    origin: str = "desktop"
    started: float = field(default_factory=time.time)
    extras: dict = field(default_factory=dict)
    # ── 本轮的工具表状态（S7h 从 registry 模块全局收进来的四样）──────────────
    # 以前这四样挂在 registry 上：DISABLED / ACTIVE_GROUPS / DENY_GROUPS / SETTINGS，
    # 桌面正在跑、手机一进来自治一改，两边互相踩（体检 P1）。现在它们属于「这一轮」，
    # 收在一个可变对象 `tools` 里，跟着 ctx 走；registry 只留一份进程级默认值兜底。
    # `disabled/active_groups/deny_groups/settings` 这几个名字仍在（只读属性），
    # 老代码照旧能读，但**改要走 `tools`**（改的地方只有 registry.set_active/set_deny）。
    tools: object = field(default_factory=ToolState)
    # ── 本轮的两个回调（原来也是 registry 上的模块全局）────────────────────
    ask: object = None                 # 模型要问用户时走它；None = 没人可问
    progress: object = None            # 工具中途报进度；None = 静默

    @classmethod
    def make(cls, sid: str, perm=None, *, access: str = "",
             unattended: bool = False, scope=(), origin: str = "desktop",
             extras: dict = None, disabled=(), active_groups=None,
             deny_groups=(), settings: dict = None, ask=None,
             progress=None) -> "TurnContext":
        """按入口口径造一份。`access` 不传就从 perm 里取。"""
        if not access and perm is not None:
            access = str(getattr(perm, "access", "") or "")
        act = None if active_groups is None else frozenset(active_groups)
        # scope 没显式给就按权限快照推（S8-3a：`of_perm` 严格镜像 Perm 的语义，
        # 所以缺省推导与她等价，永远不会拦掉现在能跑的工具）。入口显式传更窄的
        # scope 时以它为准——那是将来「子任务降权 / 只读旁观」的落点。
        sc = frozenset(scope or ())
        if not sc and perm is not None:
            from core.tools._framework import scope as _scope
            sc = _scope.of_perm(perm)
        return cls(sid=str(sid or ""), perm=perm, access=access,
                   unattended=bool(unattended),
                   scope=sc, origin=origin,
                   extras=dict(extras or {}),
                   tools=ToolState(disabled=disabled, active_groups=act,
                                   deny_groups=deny_groups, settings=settings),
                   ask=ask, progress=progress)

    # ── 只读视图：老代码读 ctx.disabled / ctx.active_groups 仍然成立，
    #    真值是 `tools` 里那份（enable_group 中途挂组之后，这里看到的就是新的）。
    @property
    def disabled(self):
        return frozenset(self.tools.disabled)

    @property
    def active_groups(self):
        return None if self.tools.active is None else frozenset(self.tools.active)

    @property
    def deny_groups(self):
        return frozenset(self.tools.deny)

    @property
    def settings(self):
        return dict(self.tools.settings)

    def with_perm(self, perm) -> "TurnContext":
        """换一份权限快照（同一次提交里改档用；返回副本，原对象不动）。"""
        return replace(self, perm=perm,
                       access=str(getattr(perm, "access", "") or self.access))

    def with_tools(self, *, disabled=None, active_groups=_UNSET, deny_groups=None,
                   settings: dict = None) -> "TurnContext":
        """换本轮的工具表状态（返回副本，**新的 ToolState**）。

        `active_groups` 传 None 表示「全量」。只有每轮开头布置这一轮时才用它；
        一轮跑起来之后要挂组请走 `tools.widen()`（同一份对象，全员可见）。
        """
        cur = self.tools
        return replace(self, tools=ToolState(
            disabled=cur.disabled if disabled is None else disabled,
            active_groups=(cur.active if active_groups is _UNSET else active_groups),
            deny_groups=cur.deny if deny_groups is None else deny_groups,
            settings=cur.settings if settings is None else settings))

    def with_hooks(self, ask=_UNSET, progress=_UNSET) -> "TurnContext":
        """换本轮的两个回调（返回副本）；传 None 表示这一轮不要回调。"""
        kw = {}
        if ask is not _UNSET:
            kw["ask"] = ask
        if progress is not _UNSET:
            kw["progress"] = progress
        return replace(self, **kw)

    @property
    def age(self) -> float:
        """这轮已经跑了多久（秒）。看门狗与日志用。"""
        return max(0.0, time.time() - self.started)

    def brief(self) -> str:
        """一行摘要，给日志/事件用。不塞 perm 整份（太大，且带路径）。"""
        bits = [f"turn={self.turn_id}", f"sid={self.sid[:8]}",
                f"origin={self.origin}"]
        if self.access:
            bits.append(f"access={self.access}")
        if self.unattended:
            bits.append("unattended")
        return " ".join(bits)

    def state_brief(self) -> str:
        """工具表状态的一行摘要（哪几组开着、哪几组锁着、关了几个工具）。"""
        bits = []
        bits.append("tools=all" if self.active_groups is None
                    else f"tools={len(self.active_groups)}组")
        if self.deny_groups:
            bits.append(f"deny={','.join(sorted(self.deny_groups))}")
        if self.disabled:
            bits.append(f"off={len(self.disabled)}件")
        return " ".join(bits)
