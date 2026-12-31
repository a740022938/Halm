# -*- coding: utf-8 -*-
"""能力令牌（S8-3a · 方案 §4.4 / D04「B 落地 + C 预留」的 C 那一半）。

**为什么要这份东西**：`TurnContext.scope` 从 S7c 建好起就是个空的 `frozenset()`——
字段在、没人填、没人读。方案 D04 是「B 落地 + C 预留」：B（写禁前缀 / shell 同闸 /
DPAPI）S7b 已经落地，C（每次工具调用带一个 scope 授权范围）一直空着，于是
「只读档细分」「子任务降权」「自治任务限域」这些将来要做的授权，没有一个载体。

这一刀**不改任何行为**，只把 C 需要的四样补齐：

1. **词汇表** `KINDS`：scope 长什么样、有哪几种（`fs:read` / `shell:run` / …）；
2. **推导** `of_perm()`：一份权限快照（`Perm`）对应哪一组 scope——**严格镜像它现在的
   语义**，不擅自加严（加严就变成改行为了）；
3. **声明**：每个能力域在自己的 `DOMAIN` 里写清「我这域要哪些 scope」（见 `domains.py`）；
4. **判定** `gap()` / `check()`：这一轮授的够不够这个工具要的；默认**只记账不拦**。

**为什么不直接拦**：因为 `of_perm` 与 `Perm` 等价，缺省推导永远覆盖得住现在能跑的工具
（`tests/test_scope.py` 里有穷举自洽性断言钉着）。只有入口**显式传入更窄的 scope**
（将来子任务降权、只读旁观的形态）时才会真的分叉。要真拦，`set_enforce(True)`。

语法：`<域>:<动作>` 或 `<域>:<动作>:<限定>`，全小写字母数字下划线。
限定段留给将来（`fs:read:path` 这种把授权钉到具体路径上的写法），现在只做校验、不消费。
"""
from __future__ import annotations

import re
import threading

# ── 词汇表 ────────────────────────────────────────────────────────────────
# 加一种 scope = 往这里加一行 + 想清楚它属于下面哪一组（读 / 写 / 执行 / 密钥）。
# 组决定「哪一档权限能拿到它」，也决定「哪个 mode 的工具会消费它」。
KINDS = (
    "fs:read",        # 读盘上的文件
    "fs:write",       # 写 / 建 / 改文件
    "fs:delete",      # 删除（单独一个，将来「只读+可保存、不许删」要能区分）
    "net:fetch",      # 读远端：抓网页、搜索、GET
    "net:download",   # 往盘上下东西
    "shell:run",      # 跑命令 / 起子进程
    "gui:control",    # 操控窗口、鼠标键盘、内置浏览器点按
    "media:process",  # 转码、抽帧、出图、合成
    "office:edit",    # 改 Word/Excel/PPT/PDF 的排版与内容
    "secret:read",    # 读密钥、解 DPAPI 密文（只在完全档给）
    "system:admin",   # 装应用、改权限、动壳自己的状态
    "flow:plan",      # 改计划、流程、任务
    "memory:write",   # 写长期记忆
    "dev:build",      # 打包 / 构建产物
)

_READ = frozenset(("fs:read", "net:fetch"))
_WRITE = frozenset(("fs:write", "fs:delete", "net:download", "media:process",
                    "office:edit", "flow:plan", "memory:write"))
_EXEC = frozenset(("shell:run", "gui:control", "system:admin", "dev:build"))
_SECRET = frozenset(("secret:read",))

_KIND_SET = frozenset(KINDS)

# 工具 mode → 它消费哪一组 scope。read/write/exec 与 `perm.ALLOWED_MODES` 同一套词。
MODE_KINDS = {"read": _READ, "write": _WRITE, "exec": _EXEC}

# `exec` 类工具如果没有域声明可依，一律折成 shell:run——因为「exec 类必须过
# `Perm.shell_allowed`」这条现状规则，必须有一个 scope 能表达它，否则会出现
# 「scope 判过、闸门照拒」的不一致。
_EXEC_FALLBACK = frozenset(("shell:run",))

_SCOPE_RE = re.compile(r"^[a-z][a-z0-9_]*(:[a-z][a-z0-9_]*){1,2}$")

# 默认只记账不拦（开发轮是「完全访问」，一开就是 87 件工具一起变行为）。
ENFORCE = False

_LOCK = threading.Lock()
_GAPS = {}          # scope → 缺了几次（观测/界面可读，不落盘）
_DOM_SCOPES = None  # 域声明缓存：{域名: frozenset(scope)}


# ── 语法 ──────────────────────────────────────────────────────────────────
def valid(s) -> bool:
    """这串是不是合法的 scope 写法（只管语法，不管认不认识）。"""
    return bool(_SCOPE_RE.match(str(s or "").strip()))


def known(s) -> bool:
    """是不是词汇表里那几种。"""
    return str(s or "").strip() in _KIND_SET


def head(s) -> str:
    """前两段（`fs:read:path` → `fs:read`）：限定段不参与覆盖判断。"""
    parts = str(s or "").split(":")
    return ":".join(parts[:2]) if len(parts) >= 2 else str(s or "")


# ── 推导：一份权限快照 → 一组 scope ──────────────────────────────────────
def of_perm(perm) -> frozenset:
    """`Perm` 现在允许什么，就推出什么 scope。**严格镜像，不加严。**

    - 只读档：只有读类（`fs:read` `net:fetch`）；
    - 标准档：读 + 写；执行类看 `shell_allowed`（与 `Tool.blocked_reason` 的
      「exec 类工具未放行」是同一条规则，不能两处各说一套）；
    - 完全档：再多一个 `secret:read`（词汇表里唯一「只有全权才给」的项，现在没有
      工具消费它——它是给将来「读密钥要单独授权」留的位置）。

    perm 传 None 时按标准档算（脚本 / 测试 / 老调用方没有快照的情况）。
    """
    access = str(getattr(perm, "access", "") or "standard")
    if access not in ("read", "standard", "full"):
        access = "standard"
    shell = bool(getattr(perm, "shell_allowed", False))

    out = set(_READ)
    if access in ("standard", "full"):
        out |= _WRITE
        if shell:
            out |= _EXEC
    if access == "full":
        out |= _SECRET
    return frozenset(out)


def have_of(ctx=None, perm=None) -> frozenset:
    """这一轮手上有什么 scope：**显式传的优先**（降权的落点），否则从 perm 推。"""
    if ctx is not None:
        got = getattr(ctx, "scope", None)
        if got:
            return frozenset(got)
        p = perm if perm is not None else getattr(ctx, "perm", None)
        return of_perm(p)
    if perm is not None:
        return of_perm(perm)
    return of_perm(None)


def narrowed(perm, keep) -> frozenset:
    """从 perm 推出的一组 scope 里，只留 `keep` 那几种（子任务降权用）。"""
    return frozenset(of_perm(perm) & frozenset(keep or ()))


# ── 域声明 ────────────────────────────────────────────────────────────────
def _dom_scopes() -> dict:
    """读所有域的 scope 声明（缓存；`refresh()` 清）。"""
    global _DOM_SCOPES
    if _DOM_SCOPES is not None:
        return _DOM_SCOPES
    from core.tools._framework import domains as _domains

    doms, _errors = _domains.load()
    with _LOCK:
        _DOM_SCOPES = {name: frozenset(d.scopes) for name, d in doms.items()}
    return _DOM_SCOPES


def scopes_of_domain(name: str, root=None) -> frozenset:
    """某个域声明了哪些 scope（没有这个域 → 空集）。"""
    if root is not None:
        from core.tools._framework import domains as _domains
        doms, _ = _domains.load(root)
        d = doms.get(name)
        return frozenset(d.scopes) if d else frozenset()
    return _dom_scopes().get(str(name or ""), frozenset())


def domain_scopes() -> dict:
    """{域名: 一组 scope}（界面 / 能力页要列的时候用）。"""
    return dict(_dom_scopes())


def refresh() -> None:
    """丢掉域声明缓存（测试改目录、热改契约之后用）。"""
    global _DOM_SCOPES
    with _LOCK:
        _DOM_SCOPES = None


# ── 判定：这个工具要什么、这一轮够不够 ──────────────────────────────────
def need(tool, dom_scopes=None) -> frozenset:
    """这个工具需要哪几个 scope。

    取域声明里**与它 mode 同组**的那几种：一个 `fs` 域的写工具要 `fs:write`，
    `web` 域的下载工具要 `net:download`。域没声明对应组时：
    - read / write → 返回空（「读不需要专令牌」是现状，别凭空加严）；
    - exec → 折成 `shell:run`（必须能表达 `shell_allowed` 那条现状规则）。
    """
    mode = str(getattr(tool, "mode", "read") or "read")
    want = MODE_KINDS.get(mode, _READ)
    pool = dom_scopes if dom_scopes is not None else _scopes_for(tool)
    got = frozenset(s for s in (pool or ()) if s in want)
    if mode == "exec" and not got:
        return _EXEC_FALLBACK
    return got


def _scopes_for(tool) -> frozenset:
    from core.tools._framework.loader import domain_of

    name = domain_of(tool)
    return scopes_of_domain(name) if name else frozenset()


def covers(have, wanted) -> bool:
    """手上的 scope 够不够这一批（限定段按前缀算）。"""
    h = frozenset(head(x) for x in (have or ()))
    return all(head(w) in h for w in (wanted or ()))


def gap(tool, ctx=None, perm=None) -> frozenset:
    """还缺哪些 scope（空集 = 够）。"""
    wanted = need(tool)
    if not wanted:
        return frozenset()
    return frozenset(wanted - have_of(ctx=ctx, perm=perm))


def check(tool, ctx=None, perm=None) -> str | None:
    """能不能跑：不够就返回一句拒绝理由（够返回 None）。

    `ENFORCE` 为假时**只记账不返回理由**——这一刀的目标是补载体，不是加严。
    """
    miss = gap(tool, ctx=ctx, perm=perm)
    if not miss:
        return None
    note(miss)
    if not ENFORCE:
        return None
    return ("这一轮没有被授权这一步需要的范围：{}"
            "（缺 {}）。要放开请回「设置 · 权限」，或者让发起方给这一轮更宽的 scope；"
            "别换个工具再试，同一处换个写法还是这个错。").format(
        str(getattr(tool, "name", "")), "、".join(sorted(miss)))


# ── 记账（界面 / 观测可读；不落盘，重启即清）────────────────────────────
def note(miss) -> None:
    with _LOCK:
        for s in (miss or ()):
            _GAPS[s] = _GAPS.get(s, 0) + 1


def gaps() -> dict:
    """{scope: 缺了几次}，按次数降序。"""
    with _LOCK:
        return dict(sorted(_GAPS.items(), key=lambda kv: -kv[1]))


def reset() -> None:
    """清账（测试用）。"""
    with _LOCK:
        _GAPS.clear()


def set_enforce(on: bool) -> bool:
    """开/关真拦；返回改完之后的值。"""
    global ENFORCE
    ENFORCE = bool(on)
    return ENFORCE
