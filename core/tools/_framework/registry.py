"""工具注册表：定义、注册、路径沙箱、统一调用入口。

所有工具（内置的、你写在 tools/ 下的）最终都注册进同一张表，
上层只认 call() / schemas()，不关心工具从哪来。

权限分三档，工具自己也分三类（mode）：
    只读 read   → 允许 read
    标准 standard → 允许 read + write（写前有备份）
    完全 full   → 允许 read + write + exec（不再逐次审批）
工具声明 mode="exec"（等价老写法 danger=True）时，只有 standard 及以上才可用，
且 standard 档下每次执行都要人工确认。
"""
import os
import re
import threading
from contextlib import nullcontext as _null
from dataclasses import replace
from pathlib import Path

from core.tools._framework.perm import (ACCESS_HINTS, ACCESS_LABELS,
                                        ALLOWED_MODES, Perm)
from core.tools._framework.perm import WRITE_DENY_HINT as _WRITE_DENY_HINT
from core.tools._framework import scope as _scope
from core.tools._framework.validate import validate

REGISTRY: dict = {}
DISABLED: set = set()
# 懒加载：只下发这些组，其余挂起。None = 全量下发（老行为，测试和界面照旧）。
# 69 个工具的说明书本身就是 15.7K token，占 57K 窗口的 27.5%，而且每轮请求
# 都要重新预填充一遍——本地 35B 慢，有一截就慢在这里。
ACTIVE_GROUPS = None
# 元工具永远下发：否则模型手上没有「把别的组挂上来」这个动作，全挂起就等于瞎了
ALWAYS_GROUPS = {"meta"}
# 厂房锁：这一轮点名的组真的调不到（enable_group 也揽不回来），给业务系统插头用。
DENY_GROUPS: set = set()
SETTINGS: dict = {}          # 工具自己的配置段（web 等），configure 时现取
ASK_HANDLER = None           # agent 每轮挂上：模型要问用户时走这个回调
PROGRESS = None              # agent 每轮挂上：工具执行中上报进度，界面上要看得到

# ── 权限快照（S7b-5 · ADR-002 D01-C）────────────────────────────────────
# 原来这里是六个模块级可变全局：ACCESS / SHELL_ALLOWED / EXTRA_ROOTS /
# SESSION_ROOTS / WRITE_DENY / PROTECT_SOURCE。谁都能 `registry.ACCESS = "full"`
# 改一行，于是「这一轮该按什么权限」和「这一次调用实际按什么权限」不是一回事：
# 界面切档会改到别的会话那条正在跑的链路上；自治任务改完忘了改回来，人回来
# 干活时档位是错的。现在收成一份冻结的 Perm：
#   · _PERM 进程级快照，configure() 整体换一份，没有就地改的口子
#   · _CALL 这一次调用用的那份（线程本地）。call(perm=...) 显式传进来就绑它、
#           退出还原；工具函数里调 resolve_write() 看到的正是这一份，
#           所以两个会话各按各的权限跑，谁也串不到谁。
_PERM = Perm()
_CALL = threading.local()

# ── 本轮状态的绑定（S7h · ADR-002 D01-B）────────────────────────────────
# 上面那几个模块级名字（DISABLED / ACTIVE_GROUPS / DENY_GROUPS / SETTINGS /
# ASK_HANDLER / PROGRESS）从这一刀起**只是进程级默认值**，给脚本、测试、老调用方兜底。
# 真跑一轮的时候，Agent 每轮造一份 TurnContext 显式带下来，经 `bind(ctx)` 绑在本线程
# （dispatch 起的工作线程会再绑一次，见 `dispatch.run`），下面这些 `cur_*()` 优先读它。
# 为什么要显式带：S7a 之后工具跑在独立线程里，threading.Thread 拿不到父线程的
# context，靠 ContextVar 隐式传播一定失效（方案 §4.1 的关键工程决定）。


_UNSET = object()


def bind(ctx):
    """把一轮的 `TurnContext` 绑到当前线程（用 `with`）。没有库依赖，返回上下文管理器。

    支持嵌套：内层跑完还原外层，退出后回到 `None`（= 无人绑定，读进程默认）。
    """
    return _Binder(ctx)


class _Binder:
    def __init__(self, ctx):
        self.ctx = ctx
        self.prev = _UNSET

    def __enter__(self):
        self.prev = getattr(_CALL, "ctx", _UNSET)
        _CALL.ctx = self.ctx
        return self.ctx

    def __exit__(self, *exc):
        if self.prev is _UNSET:
            try:
                del _CALL.ctx
            except AttributeError:            # silent-ok: 本来就没有绑过，删不掉等于已还原
                pass
        else:
            _CALL.ctx = self.prev
        return False


_UNSET_KEEP = _UNSET



def cur():
    """当前线程绑着的那份 `TurnContext`；没人绑返回 None。"""
    return getattr(_CALL, "ctx", None)


def cur_disabled() -> set:
    """这一轮停用了哪些工具：绑了上下文读它，否则读进程默认。"""
    ctx = cur()
    return set(ctx.disabled) if ctx is not None else set(DISABLED)


def cur_active() -> set | None:
    """这一轮只下发哪些组（None = 全量）。"""
    ctx = cur()
    if ctx is not None:
        return None if ctx.active_groups is None else set(ctx.active_groups)
    return set(ACTIVE_GROUPS) if ACTIVE_GROUPS is not None else None


def cur_deny() -> set:
    """这一轮被厂房锁点名的组。"""
    ctx = cur()
    return set(ctx.deny_groups) if ctx is not None else set(DENY_GROUPS)


def cur_settings() -> dict:
    """这一轮工具自己的配置段（web 等）。"""
    ctx = cur()
    if ctx is not None and ctx.settings:
        return ctx.settings
    return SETTINGS


def cur_ask():
    """这一轮「问用户」的回调；绑了上下文时**以它为唯一口径**（None 就是没人可问）。"""
    ctx = cur()
    return ctx.ask if ctx is not None else ASK_HANDLER


def cur_progress():
    """这一轮「报进度」的回调。"""
    ctx = cur()
    return ctx.progress if ctx is not None else PROGRESS


def perm() -> Perm:
    """进程级权限快照（只读）。要改就 set_perm() 换一份。"""
    return _PERM


def set_perm(p: Perm) -> Perm:
    global _PERM
    _PERM = p
    return _PERM


def _call_perm() -> Perm:
    """这一次调用该按哪份权限：显式传的优先，没有就用进程级快照。"""
    return getattr(_CALL, "perm", None) or _PERM


_LOCKED_NAMES = frozenset({
    "ACCESS", "SHELL_ALLOWED", "WORK_DIR", "EXTRA_ROOTS",
    "SESSION_ROOTS", "WRITE_DENY", "PROTECT_SOURCE"})


def __getattr__(name):
    """老名字仍能读（`registry.WORK_DIR` 这类 9 处调用点不用改）。

    模块 __getattr__ 只在本模块真找不到这个名字时才会被调用——所以我们故意
    不再定义这些模块级变量：留着就是留了「又能就地改」的第二个来源。
    """
    fields = {"ACCESS": "access", "SHELL_ALLOWED": "shell_allowed",
              "WORK_DIR": "work_dir", "EXTRA_ROOTS": "extra_roots",
              "SESSION_ROOTS": "session_roots", "WRITE_DENY": "write_deny",
              "PROTECT_SOURCE": "protect_source"}
    if name in fields:
        return getattr(_PERM, fields[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class _PermLocked(type(__import__(__name__))):
    """模块级「写不进去」。

    只加 __getattr__ 还不够：`registry.ACCESS = "full"` 会**悄悄**在模块字典里
    盖一层同名属性——读它的人看见 full，真正判权限的 _PERM 还是老档，
    于是「看着改成功了、其实一点没变」，比直接报错难查得多。这里把赋值当场
    变成 AttributeError，逼调用方走 set_access() / set_perm()。
    """

    def __setattr__(self, name, value):
        if name in _LOCKED_NAMES:
            raise AttributeError(
                f"registry.{name} 不能直接赋值（S7b-5）：权限是一份冻结快照，"
                "改档位用 set_access()、换整份用 set_perm()、"
                "加/删会话目录用 grant_root() / revoke_root()。")
        super().__setattr__(name, value)


_GUARD_VERBS = re.compile(
    r"(>>?|out-file|set-content|add-content|clear-content|remove-item|new-item|"
    r"move-item|copy-item|rename-item|tee-object|\|\s*tee)", re.IGNORECASE)

class Tool:
    def __init__(self, name, description, parameters, func,
                 danger=False, group="general", mode="read", meta=None,
                 par=False, timeout=None):
        self.name = name
        self.description = description
        self.parameters = parameters
        self.func = func
        self.danger = danger or mode == "exec"
        self.mode = "exec" if danger else mode      # read / write / exec
        self.group = group          # 界面分组用：fs / shell / image / media / mcp:<名字>
        self.meta = meta or {}      # 远端工具记着它本来的名字，报错时要还原
        # 工具级超时（秒）。None = 走调度层按 mode 分档；出图 / 长任务这类
        # 显式给一个更长的，免得被 write/exec 档 120s 先掐断。
        self.timeout = timeout
        # 并发安全：true 表示这个工具是纯读、不碰界面、不写共享状态，
        # 模型一次发好几个时可以并发跑（见 core.agent.MAX_PAR）。
        # mode=read 本身不够——ask_user / update_plan / remember 也是 read 档，
        # 但一个要挂起等人、一个改面板、一个写记忆文件，并发跑就串味了。
        self.par = bool(par)

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def blocked_reason(self, perm=None):
        """这个工具在当前权限下能不能跑（不能跑就一句话说清为什么）。

        perm 传进来就按它判，不传按本次调用那份（见 `_call_perm`）——这就是
        「权限跟着调用走」而不是「跟着进程走」的落点。
        """
        p = perm or _call_perm()
        if self.name in cur_disabled():
            return f"工具 {self.name} 已在配置里禁用"
        if self.mode == "exec" and not p.shell_allowed:
            return f"危险工具 {self.name} 未放行（config.json → enable_shell）"
        if not p.can(self.mode):
            return (f"当前访问权限是「{p.label()}」，"
                    f"不允许 {self.mode} 类操作（{self.name}）")
        # 授权范围（S8-3a）：这一轮手上有没有这一步要的 scope。缺省推导与 Perm
        # 等价，所以这里永远不该拦住本来能跑的工具；`scope.ENFORCE` 为假时只记账。
        why_scope = _scope.check(self, perm=p)
        if why_scope:
            return why_scope
        return None


def tool(name, description, parameters, danger=False, group="general",
         mode="read", par=False, timeout=None):
    def deco(fn):
        if name in REGISTRY:
            raise ValueError(f"工具名重复：{name}")
        REGISTRY[name] = Tool(name, description, parameters, fn, danger, group,
                              mode, par=par, timeout=timeout)
        return fn

    return deco


def register_remote(name, description, parameters, func,
                    mode="read", group="mcp", meta=None, timeout=None) -> None:
    """注册远端（MCP）工具。它和本地工具走同一张表、同一套权限闸门。

    重连会重注册，所以同名直接覆盖，不报错。
    """
    REGISTRY[name] = Tool(name, description, parameters, func,
                          group=group, mode=mode, meta=meta, timeout=timeout)


def configure(cfg: dict) -> None:
    global DISABLED, SETTINGS
    # 停用清单按服务商分档：本地那档可以关掉一堆，云端那档全开。
    # 老结构（一份 list）也认，不至于让没迁移的调用方用不成。
    raw = (cfg.get("tools") or {}).get("disabled")
    if isinstance(raw, dict):
        DISABLED = set(raw.get(cfg.get("provider") or "local") or [])
    else:
        DISABLED = set(raw or [])
    SETTINGS = dict(cfg.get("web") or {})
    # 例外目录：浏览器的下载夹在 data 下，不进这个名单模型就读不到自己刚下的文件
    p = Perm.from_cfg(cfg, _guard_root(), tuple(build_deny(cfg)))
    # 项目根和写禁区都不该出现在「额外目录」里：留着就是把刚封的写区又开后门
    # （config.json 里那条 D:\Halm 就是这么来的，S2.5 时已删，这里再兜一次）。
    base = _guard_root()
    kept = tuple(r for r in p.extra_roots if r != base and not p.deny_hit(r))
    # 会话临时放行不跟着重载走（那是本次进程里用户当场放的，不是配置里的长期名单）
    set_perm(replace(p, extra_roots=kept, session_roots=_PERM.session_roots))
    # 调度层（超时 / 缓存 / 重试）跟着同一份配置走；延迟导入避免循环依赖。
    try:
        from core.tools._framework import dispatch
        dispatch.configure(cfg)
    except Exception:                    # noqa: BLE001
        pass


def clear_session_roots() -> None:
    """清空本次会话的临时放行（测试与「重开会话」用）。"""
    if _PERM.session_roots:
        set_perm(replace(_PERM, session_roots=()))


def set_access(level: str) -> str:
    """界面实时切档，不用重启。返回实际生效的档位。

    换的是一整份快照，不是改某个字段——正在跑的那一刀手里攥着旧快照，
    要等它跑完，下一刀才按新档位走。
    """
    return set_perm(_PERM.with_access(level)).access


def _norm_root(path_str: str) -> Path | None:
    """归一化一个授权目录：展开环境变量 / 用户目录，解析成绝对路径。

    解析失败或路径不存在（只是个文件）返回 None——授权目录只认已存在的文件夹。
    """
    try:
        p = Path(os.path.expandvars(str(path_str))).expanduser().resolve()
    except Exception:                    # noqa: BLE001
        return None
    if not p.is_dir():
        return None
    return p


def list_roots(perm=None) -> list[str]:
    """当前放行的额外目录（长期名单 + 会话临时放行，去重保序）。"""
    return (perm or _call_perm()).list_roots()


def grant_root(path_str: str, perm=None) -> tuple[bool, str]:
    """把一个目录加进会话临时放行名单（内存，不写配置）。

    返回 (是否新增, 说明)。已在名单里返回 (False, 原话)；非法路径返回 (False, 原因)。
    重启或重开会话后失效，长期放行仍要去 设置 → 额外目录 加。
    """
    p = _norm_root(path_str)
    if p is None:
        return False, f"路径不存在或不是文件夹，没放行：{path_str}"
    p0 = perm or _PERM
    target = str(p)
    for r in p0.roots():
        if str(r) == target:
            return False, f"已经在放行名单里：{target}"
    # 工作目录本身也不必重复加
    if str(p0.work_dir) == target:
        return False, "工作目录本来就放行，不用再加。"
    set_perm(_PERM.with_session_root(p))
    return True, f"本次会话临时放行：{target}（重启/重开后失效，不写进设置）"


def revoke_root(path_str: str) -> tuple[bool, str]:
    """从会话临时放行名单移除（长期名单不动，那是用户在设置里配的）。"""
    p = _norm_root(path_str)
    target = str(p) if p else str(path_str).strip()
    new, cut = _PERM.without_session_root(target)
    if not cut and target != str(path_str).strip():
        new, cut = new.without_session_root(str(path_str).strip())
    if not cut:
        return False, f"本次会话名单里没有这个目录：{target or path_str}"
    set_perm(new)
    return True, f"已移除本次会话临时放行：{target}"


def resolve(path_str: str, perm=None) -> Path:
    """相对路径按工作目录解析；越界直接拒绝（文件类工具的公共闸门）。

    「越界」以工作目录为准，长期例外 + 会话临时放行同样放行——浏览器的下载夹
    就是这样，否则模型下完文件读不了自己下的东西。

    perm 是「这一次调用该按哪份权限」；不传就用本次调用绑定的那份。
    """
    return (perm or _call_perm()).resolve_read(path_str)


def allowed_roots(perm=None) -> list[Path]:
    """当前放行的目录根（工作目录 + 长期例外 + 会话临时放行），保序。"""
    return list((perm or _call_perm()).roots())


def is_inside(path_str: str, perm=None) -> bool:
    """路径是否落在放行目录内（不抛异常，给 shell / 命令链路做闸门用）。"""
    p0 = perm or _call_perm()
    try:
        p = Path(os.path.expandvars(str(path_str))).expanduser()
        if not p.is_absolute():
            p = p0.work_dir / p
        p = p.resolve()
    except OSError:
        return False
    return p0.inside(p)


def _guard_root() -> Path:
    """写禁区的基准目录：项目根（延迟导入，避免 registry ↔ config 循环依赖）。"""
    try:
        from core.infra import config
        return Path(config.ROOT)
    except Exception:                    # noqa: BLE001
        return Path.cwd()


def build_deny(cfg: dict) -> list[Path]:
    """按配置算出写禁前缀。缺省就是 ADR-005 那一套：config/ + data/sessions/ + 源码。"""
    root = _guard_root()
    g = cfg.get("guard") or {}
    deny = [root / "config", root / "data" / "sessions"]
    if g.get("protect_source", True):
        deny += [root / x for x in ("core", "ui", "mcp", "tests")]
    for x in g.get("deny") or []:
        try:
            deny.append(Path(os.path.expandvars(str(x))).expanduser().resolve())
        except Exception:                # noqa: BLE001  # silent-ok: 配错一条 deny 就跳过那条，别把整个工具层拖死
            pass
    out, seen = [], set()
    for d in deny:
        key = str(d).lower()
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def deny_of(p, perm=None) -> Path | None:
    """这个路径落在哪个写禁区里（不在任何禁区返回 None）。"""
    return (perm or _call_perm()).deny_hit(p)


def resolve_write(path_str: str, perm=None) -> Path:
    """写类工具的统一闸门：先过路径沙箱，再过写禁区。

    跟 resolve() 分开是有意的——读配置、读会话记录是正常工作（模型要能看历史、
    要能解释配额），封的只是「写」。"""
    return (perm or _call_perm()).resolve_write(path_str)


def guard_command(command: str, perm=None) -> None:
    """命令类工具的兜底：命令行里明摆着要写禁区就挡在启动之前。

    只认「写得出来」的证据：绝对路径命中即拒；相对路径（config\\…、core\\…）
    还要同时出现重定向/写入动词才算，否则 `python core\\xxx.py` 这种正常调用会被
    误杀。这不是完整沙箱——真正的边界仍是「工具层不许写」，这里挡的是最省事的绕过。"""
    text = os.path.expandvars(str(command or "")).lower().replace("/", "\\")
    if not text.strip():
        return
    root = _guard_root()
    write_verb = bool(_GUARD_VERBS.search(text))
    for d in (perm or _call_perm()).write_deny:
        full = str(d).lower().replace("/", "\\")
        if full and full in text:
            raise PermissionError(_WRITE_DENY_HINT.format(d0=d))
        try:
            rel = str(d.relative_to(root)).lower().replace("/", "\\")
        except ValueError:               # 禁区不在项目根下，没有相对写法  # silent-ok: 那说明用户自己配了外部目录，绝对路径那一条已经管住了
            continue
        if not rel:
            continue
        if not re.search(r"(?<![a-z0-9_.\-])" + re.escape(rel) + r"(?![a-z0-9_.\-])", text):
            continue
        # 源码区（core/ui/mcp/tests）只在命令明显在写的时候才拒，别拦 python 调用
        if rel.split("\\")[0] in ("core", "ui", "mcp", "tests") and not write_verb:
            continue
        raise PermissionError(_WRITE_DENY_HINT.format(d0=d))


def call(name: str, args: dict, perm=None, ctx=None) -> str:
    """统一执行入口：查表 → 权限闸门 → 参数校验 → 进函数。

    perm 显式传入时，这一次调用（连同它内部所有路径闸门）就按这一份判，
    并且只绑在**跑这一刀的那个线程**上，退出即还原——另一个会话同时改成
    别的档位也影响不到它。不传就用进程级快照（脚本、测试、老调用方）。

    ctx 显式传入时同理：这一刀看哪几个组、哪些工具停用、进度报给谁，全按这份
    `TurnContext` 走（S7h）。不传就读进程级默认值。
    """
    t = REGISTRY.get(name)
    if t is None:
        raise KeyError(f"未知工具：{name}")
    if t.group in cur_deny():
        raise PermissionError(
            f"这一轮这几组是关着的：{t.group} 在被锁的那一份里。"
            "要动它请老板单独开一轮；"
            "**别换别的同类工具再试，也别 enable_group**——重试只会再拿一次这个错，"
            "直接用手里有的工具把用户问的事答完。"
        )
    own = perm if perm is not None else _call_perm()
    prev = getattr(_CALL, "perm", None)
    _CALL.perm = own
    try:
        with (bind(ctx) if ctx is not None else _null()):
            why = t.blocked_reason(own)
            if why:
                raise PermissionError(why)
            errs = validate(t.parameters, args)
            if errs:
                raise ValueError("工具参数校验未通过：" + "；".join(errs))
            out = t.func(**(args or {}))
    finally:
        _CALL.perm = prev
    return out if isinstance(out, str) else str(out)


def report(name: str, done: int = 0, total: int = 0, text: str = "") -> None:
    """工具执行中途报一句进度（下载了多少、装到哪一步）。

    工具是同步阻塞的，模型在等结果、看不到中间过程；这一路是给**人**看的。
    没挂回调（纯脚本跑、测试里）就静默丢弃——进度永远不是必需品。
    """
    cb = cur_progress()
    if cb is None:
        return
    try:
        cb(name, done, total, text)
    except Exception:            # noqa: BLE001
        pass                     # 界面挂了也不许把工具带崩


def set_active(groups) -> None:
    """懒加载开关：只下发这些组的工具。传 None 恢复全量（老行为）。

    ALWAYS_GROUPS 会被并进来——元工具不在，模型就没法把挂起的组唤回来。
    被「厂房锁」（set_deny）点名的组，连 ALWAYS_GROUPS 也算不进去。

    **绑了 ctx 就写 ctx**（S7h）：`enable_group` 在工具调用里执行，它要的是「这一轮
    多挂一组」，写进程全局的话，同一轮下一步拼提示词时看不见（那个全局还压着别人的
    场次）。写 `ctx.tools` 是同一份对象，Agent 线程与 dispatch 子线程立刻都看得见。
    """
    global ACTIVE_GROUPS
    ctx = cur()
    if groups is None:
        if ctx is not None:
            ctx.tools.set_active(None)
        ACTIVE_GROUPS = None
        return
    want = set(groups) | ALWAYS_GROUPS
    if ctx is not None:
        want -= set(ctx.tools.deny)
        ctx.tools.set_active(want)
        return
    ACTIVE_GROUPS = want - set(DENY_GROUPS)


def set_deny(groups) -> None:
    """这一轮真的调不到的那几组：`enable_group` 也揽不回来。

    给业务系统的「使用权不给拆房权」落地用：AI 在那类场景里只需要业务接口，
    文件、命令行、代码这些组一旦在场，它就能绕过接口去改数据库或改程序本身，
    应用层角色矩阵再严也没用。锁的是组，不是单个工具——漏一个工具就等于没锁。

    现在没有哪台插头在用它（原来那台「虚拟酿酒车间」随 S10-3 拆了）；
    机制留着，下一台业务插头在 `agent/prompt.plan_groups()` 里返回要锁的组即可。

    绑了 ctx 就写 ctx（同上）：锁是「这一轮」的。
    """
    global DENY_GROUPS
    ctx = cur()
    if ctx is not None:
        ctx.tools.set_deny(groups)
        return
    DENY_GROUPS = set(groups or ())


def deny_groups() -> set:
    return cur_deny()


def active() -> set | None:
    return cur_active()


def is_active(group: str) -> bool:
    if group in cur_deny():
        return False                     # 厂房锁优先：全量下发也扣掉
    act = cur_active()
    if act is None:
        return True
    return group in act


def parked() -> dict:
    """挂起中（没下发）的工具，按组汇总：{组名: [工具名]}。

    给 system prompt 里那句「挂起待激活」用——不说这一句，
    模型会以为手上没有这些能力，直接告诉用户「做不到」。
    被厂房锁点名的组不算「挂起」：它是这轮不许开，写成挂起等于骗模型去 enable_group。
    """
    act = cur_active()
    if act is None:
        return {}
    deny = cur_deny()
    out = {}
    for t in REGISTRY.values():
        if t.group in deny:
            continue
        if t.blocked_reason() is None and not is_active(t.group):
            out.setdefault(t.group, []).append(t.name)
    return {k: sorted(v) for k, v in out.items()}


def schemas(group: str = None) -> list:
    return [t.schema() for t in REGISTRY.values()
            if t.blocked_reason() is None
            and (group is None or t.group == group)
            and is_active(t.group)]


def groups() -> dict:
    """{组名: [工具名]}，界面按组展示用。"""
    out = {}
    for t in REGISTRY.values():
        out.setdefault(t.group, []).append(t.name)
    return {k: sorted(v) for k, v in out.items()}


# 最后一行才换模块类：模块体执行期间还是普通模块（下面的函数定义不受影响），
# 执行完再上锁——从这一刻起 registry.ACCESS = ... 直接报错。
import sys as _sys
_sys.modules[__name__].__class__ = _PermLocked
