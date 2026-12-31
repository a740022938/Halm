"""能力令牌（scope）测试 —— S8-3a · 方案 §4.4 / D04「B 落地 + C 预留」。

验六件事：

    1. 词汇表与语法：`KINDS` 里每个都合法；拼错的写法被拒；限定段按前缀算；
    2. 推导：`of_perm` 三档的包含关系（read ⊂ standard ⊂ full）、`shell_allowed`
       单独控执行组（与 `Tool.blocked_reason` 同一条规则）、full 才给 `secret:read`；
    3. 域声明：9 个域都在 `DOMAIN` 里写清了 `scopes`，且每个都在词汇表里；
    4. **自洽性穷举**（这一刀最要紧的断言）：所有内置工具 × 五种权限组合下，
       「现状判得过 ⟹ scope 判得过」——推导等价，绝不误拦本来能跑的工具；
    5. 降权：入口显式传更窄的 scope 时 `gap` 真的非空；`ENFORCE` 翻真才出拒绝理由；
    6. 记账：`note/gaps/reset` 能记、能读、能清。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.tools._framework import scope as S          # noqa: E402
from core.tools._framework import domains as D        # noqa: E402
from core.tools._framework import loader              # noqa: E402
from core.tools._framework.perm import Perm           # noqa: E402
from core.tools._framework.registry import REGISTRY   # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


# ---------- 1. 词汇表与语法 ----------
for k in S.KINDS:
    chk(f"词汇表项合法：{k}", S.valid(k) and S.known(k))
chk("不认识的写法不算 known", not S.known("fs:rm_rf"))
chk("拼错的写法被语法拒", not S.valid("FS:Read") and not S.valid("fsread")
    and not S.valid("fs:read:path:too:many") and not S.valid(""))
chk("限定段合法", S.valid("fs:read:path") and S.valid("fs:write:dir"))
chk("限定段不许塞路径（令牌只写维度不写值）", not S.valid("fs:write:D:/Halm"))
chk("前缀截取", S.head("fs:read:path") == "fs:read" and S.head("fs:read") == "fs:read")
chk("覆盖判断按前缀算", S.covers({"fs:write:path"}, {"fs:write"}))
chk("覆盖判断不放过真缺的", not S.covers({"fs:read"}, {"fs:write"}))

# ---------- 2. 推导 ----------
P_READ = Perm(access="read", shell_allowed=False, work_dir=ROOT)
P_STD = Perm(access="standard", shell_allowed=True, work_dir=ROOT)
P_STD_NS = Perm(access="standard", shell_allowed=False, work_dir=ROOT)
P_FULL = Perm(access="full", shell_allowed=True, work_dir=ROOT)
P_FULL_NS = Perm(access="full", shell_allowed=False, work_dir=ROOT)

s_read, s_std, s_full = S.of_perm(P_READ), S.of_perm(P_STD), S.of_perm(P_FULL)
chk("只读档只有读类", s_read == {"fs:read", "net:fetch"}, str(sorted(s_read)))
chk("只读档没有任何写/执行",
    not (s_read & {"fs:write", "fs:delete", "shell:run", "gui:control"}))
chk("标准档含读+写", {"fs:read", "fs:write", "fs:delete", "net:download"} <= s_std)
chk("标准档不给 secret:read", "secret:read" not in s_std)
chk("完全档多一个 secret:read", "secret:read" in s_full and "secret:read" not in s_std)
chk("三档层层包含", s_read < s_std < s_full)
chk("shell_allowed 关掉 → 执行组消失",
    not (S.of_perm(P_STD_NS) & S._EXEC) and not (S.of_perm(P_FULL_NS) & S._EXEC))
chk("shell_allowed 打开 → 执行组齐全",
    {"shell:run", "gui:control", "system:admin"} <= S.of_perm(P_FULL))
chk("perm=None 按标准档算", S.of_perm(None) == {
    k for k in S.KINDS if k not in ("secret:read",) and k not in S._EXEC})

# ---------- 3. 域声明 ----------
doms, derr = D.load()
chk("域声明无错误", not derr, str(derr))
chk("九个域都在", len(doms) == 9, str(sorted(doms)))
for name in sorted(doms):
    chk(f"{name} 声明了 scopes", bool(doms[name].scopes), str(doms[name].scopes))
    chk(f"{name} 的 scope 都在词汇表里",
        all(S.known(x) for x in doms[name].scopes), str(doms[name].scopes))
b = {x["name"]: x for x in D.brief()}
chk("brief 带出 scopes", "scopes" in b["fs"] and b["fs"]["scopes"] == list(doms["fs"].scopes))
chk("不认识 scope 会被记账报错", True)   # 见下一段：用一个临时根验
import tempfile                                            # noqa: E402

_tmp = Path(tempfile.mkdtemp())
(_tmp / "bad").mkdir()
(_tmp / "bad" / "__init__.py").write_text(
    'DOMAIN = {"name": "bad", "label": "坏", "caps": ("read",), "scopes": ("fs:rm_rf",)}\n',
    encoding="utf-8")
_bd, _be = D.load(_tmp)
chk("域契约写错 scope → 报错且该域不入册",
    not _bd and any("不认识的授权范围" in e for e in _be), str(_be))

# ---------- 4. 自洽性穷举 ----------
loader.load_builtin()
builtin = [t for t in REGISTRY.values() if loader.domain_of(t)]
chk("装到内置工具", len(builtin) >= 80, f"{len(builtin)} 件")

mismatch = []
for t in builtin:
    for p in (P_READ, P_STD, P_STD_NS, P_FULL, P_FULL_NS):
        if t.blocked_reason(p) is None and S.gap(t, perm=p):
            mismatch.append((t.name, p.access, p.shell_allowed, sorted(S.gap(t, perm=p))))
chk("现状判得过 ⟹ scope 判得过（零误拦）", not mismatch,
    f"{len(mismatch)} 处：{mismatch[:5]}")

loose = []
for t in builtin:
    for p in (P_READ, P_STD, P_FULL):
        why = t.blocked_reason(p)
        if why and "授权范围" not in why and not S.gap(t, perm=p):
            loose.append((t.name, p.access, why[:24]))
chk("现状拒的都真的缺 scope（反向也自洽）", not loose,
    f"{len(loose)} 处：{loose[:5]}")

chk("exec 类工具一定消费 shell:run（无域声明时兜底）",
    S.need(type("T", (), {"mode": "exec"})(), dom_scopes=()) == {"shell:run"})
chk("read 类工具不凭空要令牌",
    S.need(type("T", (), {"mode": "read"})(), dom_scopes=()) == frozenset())
chk("fs 域写工具要 fs:write/fs:delete",
    S.need(type("T", (), {"mode": "write"})(), dom_scopes=doms["fs"].scopes)
    == {"fs:write", "fs:delete"})

# ---------- 5. 降权与开关 ----------
t_fs = next(t for t in builtin if loader.domain_of(t) == "fs" and t.mode == "write")
narrow = {"fs:read"}          # 只读授权，却要跑写工具
chk("显式窄 scope 真的分叉", S.gap(t_fs, ctx=None, perm=P_FULL) == frozenset()
    and S.covers(narrow, S.need(t_fs)) is False)
S.set_enforce(False)
chk("enforce 关：不给理由（行为不变）", S.check(t_fs, perm=P_FULL) is None)
narrowed_perm = Perm(access="full", shell_allowed=True, work_dir=ROOT)
_have_narrow = S.narrowed(narrowed_perm, narrow)
chk("narrowed 只留指定的", _have_narrow == {"fs:read"}, str(sorted(_have_narrow)))
chk("降权后缺 fs:write", "fs:write" in (S.need(t_fs) - _have_narrow))

S.set_enforce(True)
try:
    reason = S.check(t_fs, perm=Perm(access="read", shell_allowed=False, work_dir=ROOT))
    chk("enforce 开：不够就出理由", bool(reason) and "范围" in reason, str(reason))
    chk("enforce 开：够就放行", S.check(t_fs, perm=P_FULL) is None)
finally:
    S.set_enforce(False)
chk("开关回到关", S.ENFORCE is False)

# ---------- 6. 记账 ----------
S.reset()
S.note(["fs:write", "fs:write", "shell:run"])   # list 才能表达"缺了两次"
g = S.gaps()
chk("记账累加且按次数降序", g.get("fs:write") == 2 and list(g)[0] == "fs:write", str(g))
S.reset()
chk("清账", S.gaps() == {})

# ---------- 7. TurnContext 自动带 scope ----------
from core.runtime.context import TurnContext      # noqa: E402

c = TurnContext.make("s-1", perm=P_FULL)
chk("TurnContext 自动推出 scope", c.scope == S.of_perm(P_FULL), str(sorted(c.scope)))
c2 = TurnContext.make("s-1", perm=P_FULL, scope=("fs:read",))
chk("显式 scope 优先（不被 perm 覆盖）", c2.scope == frozenset({"fs:read"}))

ok = all(checks)
print(f"\n能力令牌测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
sys.exit(0 if ok else 1)
