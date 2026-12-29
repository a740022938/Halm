"""轻量调度层：在注册表闸门之外，给工具执行包一层超时 / 缓存 / 分类 / 克制重试。

分层关系（别混）：
    registry.call  查表 → 权限闸门 → 参数校验 → 进函数，仍是底层执行入口
    dispatch.run   生产链路在这一层过：缓存查 → 线程限时执行 → 失败分类 → 缓存写

设计尺子：
    - 不改 ``registry.call(name, args) -> str`` 签名，老测试和脚本直接调它行为不变；
      只有 agent 生产链路改走 ``dispatch.run``。
    - 缓存只收本地纯读工具；写 / 执行 / 挂起等人的工具一律不缓存。
    - 重试只对瞬时类（超时 / 网络）最多 1 次；参数 / 权限 / 找不到 / 程序错不重试。
    - 超时是外层兜底：Python 没法强杀线程，超时后后台线程跑完结果丢弃，不卡住主流程。
"""
import json
import functools
import inspect
import threading
import time
from contextlib import nullcontext as _null

from core.tools._framework import errors
from core.tools._framework import registry

# 缓存上限：会话内只读结果，超了按写入先后淘汰最早的。
CACHE_MAX = 64
# 瞬时失败重试前的短退避秒数。
_BACKOFF = 0.5

# 默认超时（秒），按工具 mode 分档；配置 tools.scheduler.timeout 可覆盖。
_DEFAULT_TIMEOUT = {"read": 30, "write": 120, "exec": 120}

# 挂起等人 / 改面板类工具：不套调度层限时。它们的等待口径归内核自己管
# （ask_user 走 answer_timeout，审批 / 授权闸门各有定时）；read 档 30 秒
# 会把一个等人的提问当成超时掐断——人还没点，回执先被丢弃，界面定格成
# "已选"、内核却记成"没选"，两边对不上。
_NO_DEADLINE = {"ask_user", "update_plan"}

# 允许缓存的本地纯读工具白名单。网络读（web_search/fetch_page）结果随时间变，不收；
# 写 / 执行 / 改面板 / 挂起等人的工具也不收。
CACHEABLE = {
    "list_dir", "find_files", "read_file", "grep", "count_lines",
    "lnk_target", "recall", "find_sessions", "read_session",
    "media_probe", "system_report",
}

# 这些参数键当成"文件路径"，用来取 mtime+size 做缓存失效判断。
_PATH_KEYS = ("path", "from_dir", "dest", "save_to")

_CFG = {
    "cache": True,
    "retry": True,
    "timeout": dict(_DEFAULT_TIMEOUT),
}

_cache: dict = {}
_lock = threading.Lock()


def configure(cfg: dict) -> None:
    """从配置读调度开关。cfg 为空 / 没配过就用默认值（缓存、重试都开）。

    配置 / 目录重载等同一次会话边界重置：旧只读缓存一并清掉，不沿用陈旧结果。
    """
    global _CFG
    s = (cfg or {}).get("tools") or {}
    sched = s.get("scheduler") or {}
    timeout = dict(_DEFAULT_TIMEOUT)
    timeout.update(sched.get("timeout") or {})
    _CFG = {
        "cache": bool(sched.get("cache", True)),
        "retry": bool(sched.get("retry", True)),
        "timeout": timeout,
    }
    with _lock:
        _cache.clear()


def _args_key(args: dict) -> str:
    """缓存键：参数排序后 JSON，保证 ``{a:1,b:2}`` 和 ``{b:2,a:1}`` 同一条。"""
    return json.dumps(args or {}, ensure_ascii=False, sort_keys=True, default=str)


def _path_stats(args: dict) -> dict | None:
    """取路径参数的 mtime+size；路径不存在记 None（失效时重新读）。"""
    stats = {}
    for k in _PATH_KEYS:
        v = args.get(k)
        if not isinstance(v, str) or not v.strip():
            continue
        try:
            p = registry.resolve(v)
            st = p.stat()
            stats[k] = (st.st_mtime_ns, st.st_size)
        except Exception:                    # noqa: BLE001
            stats[k] = None
    return stats or None


def _still_fresh(entry: dict, args: dict) -> bool:
    """缓存条目还有效吗：文件类比对 mtime+size，无路径类直接算新鲜。"""
    old = entry.get("stat")
    if old is None:
        return True
    now = _path_stats(args)
    return now == old


def _cache_get(name: str, args: dict, allowed: bool):
    if not (allowed and _CFG["cache"] and name in CACHEABLE):
        return None
    with _lock:
        entry = _cache.get((name, _args_key(args)))
        if entry is None:
            return None
        if not _still_fresh(entry, args):
            _cache.pop((name, _args_key(args)), None)
            return None
        return entry["result"]


def _cache_put(name: str, args: dict, result: str, allowed: bool) -> None:
    if not (allowed and _CFG["cache"] and name in CACHEABLE):
        return
    key = (name, _args_key(args))
    entry = {"result": result, "stat": _path_stats(args), "at": time.time()}
    with _lock:
        if len(_cache) >= CACHE_MAX:
            oldest = min(_cache, key=lambda k: _cache[k]["at"])
            _cache.pop(oldest, None)
        _cache[key] = entry


@functools.lru_cache(maxsize=256)
def _takes_kw(fn, key: str) -> bool:
    """这个后端吃不吃 `key=` 这个关键字（perm / ctx）。

    测试里 mock 出来的假后端多半只认 `(name, args)`，硬塞关键字会 TypeError；
    而且**不能**靠 except TypeError 兜底——那会把工具内部真抛的 TypeError 也当成
    「签名不对」再跑一遍，副作用翻倍。所以只问签名，不问运气。
    """
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False   # silent-ok: 拿不到签名就不塞关键字，退回最保守的两参数调用
    if key in params:
        return True
    return any(p.kind is p.VAR_KEYWORD for p in params.values())


def _kw(backend, perm, ctx) -> dict:
    """按后端签名决定传哪几个关键字（见 `_takes_kw` 里为什么不能靠 catch）。"""
    kw = {}
    if perm is not None and _takes_kw(backend, "perm"):
        kw["perm"] = perm
    if ctx is not None and _takes_kw(backend, "ctx"):
        kw["ctx"] = ctx
    return kw


@functools.lru_cache(maxsize=256)
def _takes_perm(fn) -> bool:
    """这个后端吃不吃 perm 关键字。

    真后端是 registry.call / tools.call，都吃；测试里 mock 出来的假后端多半只认
    (name, args)——拿 perm 硬顶会 TypeError，而且**不能**靠 except TypeError 兜底：
    那会把工具内部真抛的 TypeError 也当成「签名不对」再跑一遍，副作用翻倍。
    """
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return True   # silent-ok: 拿不到签名（内建/C 扩展）就按能接受处理，真不接受会在调用处明报
    if "perm" in params:
        return True
    return any(p.kind is p.VAR_KEYWORD for p in params.values())


def _exec_with_timeout(backend, name: str, args: dict, timeout: float | None,
                       perm=None, ctx=None) -> str:
    """把底层执行放进**本次调用自己的** daemon 线程，到点不等了。

    线程不可强杀，超时后它还在后台跑，结果丢弃。这里不用固定大小的共享池：
    卡死的底层调用（读网络盘 / 调 COM / 等驱动）只能等它自己回来，但**不会占住
    别人的位置**——固定池满员后所有工具一起超时、只能重启的那种连坐没有了。
    代价是每个卡死的调用各留一个僵尸线程（连同它手里的句柄），要真回收只能上子进程；
    换来的是「一次卡住不拖死整进程」，这个取舍更划算。

    timeout 为 None 表示不套限时（挂起等人 / 改面板类工具），一直等到底层返回。

    perm 原样传给底层（registry.call / tools.call）。必须在**这个新线程里**才生效：
    权限快照绑的是「跑这一刀的线程」，顺着线程一路带过去才不会被别的会话串改。

    ctx 同理（S7h）：`TurnContext` 也在这个新线程里**重新绑一次**——工具函数里调
    `report()` / `ask_user()` / `schemas()` 时看到的就是提交这一轮的状态，
    而不是进程默认值。这正是「不靠 ContextVar 隐式传播」的落地方式。
    """
    box: dict = {}
    done = threading.Event()

    def work() -> None:
        try:
            with (registry.bind(ctx) if ctx is not None else _null()):
                box["out"] = backend(name, args, **_kw(backend, perm, ctx))
        except BaseException as e:              # noqa: BLE001  原样带回，按老口径分类
            box["err"] = e
        finally:
            done.set()

    t = threading.Thread(target=work, daemon=True, name=f"disp-{name}")
    t.start()
    if not done.wait(timeout):
        raise TimeoutError(f"工具 {name} 超过 {timeout:.0f}s 未返回")
    if "err" in box:
        raise box["err"]
    return box["out"]


def run(name: str, args: dict, backend=None, perm=None, ctx=None) -> dict:
    """生产链路入口。返回 ``{ok, output, kind, cached, elapsed}``。

    kind 为 "ok" 表示成功；失败时是 errors.py 的类别名。
    backend 是底层执行入口（默认 ``registry.call``）；agent 传 ``tools.call``，
    这样既有老测试 mock ``tools.call`` 拦截后端的链路仍然生效。
    perm 是「这一次调用该按哪份权限」（agent 传自己这一轮的快照）；
    不传就按进程级快照，老调用方与测试行为不变。
    ctx 是「这一轮的上下文」（S7h，agent 传自己那份 `TurnContext`）：它会被带进
    执行工具的那个子线程重新绑定，工具里读到的组/停用/回调都按这一轮算。
    不在这一层抛异常——失败也结构化回给 agent，由它决定回灌和换手。
    """
    backend = backend or registry.call
    # 只有真实注册表后端的结果才缓存；测试 / 脚本注入的假后端不缓存，
    # 免得一次假成功被记进会话缓存，挡住后面真实的失败重试。
    allowed_cache = backend is registry.call
    tool = registry.REGISTRY.get(name)
    cached = _cache_get(name, args, allowed_cache)
    if cached is not None:
        # 缓存是首次执行过闸门时记下的；这里再复查一次，权限 / 禁用变了不放行旧结果。
        # 工具已查不到（未知 / 已注销）也不放行陈旧缓存，交后端闸门走未知工具口径。
        if tool is None:
            cached = None
        elif tool.blocked_reason(perm):
            why = tool.blocked_reason(perm)
            return {"ok": False, "output": why, "kind": errors.PERMISSION,
                    "cached": False, "elapsed": 0.0}
        if cached is not None:
            return {"ok": True, "output": cached, "kind": "ok",
                    "cached": True, "elapsed": 0.0}

    # 工具级超时优先（出图 / 长任务显式给长一点）；没给再按 mode 分档。
    if name in _NO_DEADLINE:
        deadline = None
    else:
        deadline = (getattr(tool, "timeout", None)
                    or _CFG["timeout"].get(
                        getattr(tool, "mode", "read"), _DEFAULT_TIMEOUT["read"]))
    attempts = 1 + (1 if _CFG["retry"] else 0)
    t0 = time.time()
    last_kind = errors.RUNTIME

    for i in range(attempts):
        try:
            out = _exec_with_timeout(backend, name, args or {}, deadline, perm, ctx)
            _cache_put(name, args or {}, out, allowed_cache)
            return {"ok": True, "output": out, "kind": "ok",
                    "cached": False, "elapsed": time.time() - t0}
        except Exception as e:            # noqa: BLE001
            last_kind, _label = errors.classify(e, f"{type(e).__name__}: {e}")
            if errors.is_retryable(last_kind) and i < attempts - 1:
                time.sleep(_BACKOFF)
                continue
            output = f"{type(e).__name__}: {e}"
            return {"ok": False, "output": output, "kind": last_kind,
                    "cached": False, "elapsed": time.time() - t0}

    # 走到这里只可能是最后一次循环也没 return，兜底返回（理论上不会到）。
    return {"ok": False, "output": "工具执行未返回", "kind": last_kind,
            "cached": False, "elapsed": time.time() - t0}


def clear_cache() -> None:
    """清空只读缓存（会话切换 / 手动刷新时用）。"""
    with _lock:
        _cache.clear()
