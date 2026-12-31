"""能力域契约（S7g / D08 + D10）：一个域 = 一个目录 + 一份声明。

为什么要这份契约：S7c 已经把 86 个工具按 `core/tools/<域>/` 分了家，但「这个域能干什么」
只活在函数签名和注释里——界面上没法按能力列，权限也没法按能力给。补上声明之后：

    · 加一个域 = 建目录 + 在 `__init__.py` 里写一行 `DOMAIN = {...}`（loader 自动扫，不改别人文件）；
    · 每个域自己说清楚「我用到 read / write / exec 里的哪几种」，工具注册进来时按这份声明校验；
    · 界面/权限层要「按能力列工具」时，读这份声明就够了，不用 import 任何工具模块。

声明格式（写在 `core/tools/<域>/__init__.py`）：

    DOMAIN = {
        "name": "fs",            # 必须与目录名一致，路径的一部分
        "label": "文件",          # 界面上显示的中文名
        "caps": ("read", "write", "delete"),
        "desc": "盘上的东西：列目录、读写、批量、打包、检索",
        "scopes": ("fs:read", "fs:write", "fs:delete"),   # 本域会用到哪些授权范围（S8-3a）
    }

`caps` 只认 `CAPS` 里那几种（与 `perm.ALLOWED_MODES` 对齐的 read/write/exec，加上 delete/net/ui
这类「域专属风险位」）。**多写不认识的 → 记账报错**，不静默放过：声明写错了就是写错了。

`scopes` 是**授权范围**（S8-3a，方案 §4.4 的 C 预留）：本域的工具会用到哪几种 scope，
取值必须在 `core/tools/_framework/scope.py::KINDS` 里。它与 `caps` 不是一回事——
`caps` 说「这个域能不能写」，`scopes` 说「写的时候以什么名义被授权」，将来要钉到路径
（`fs:write:path`）时也只有 scope 这一层能承载。可以不写（缺省空集），写了就必须写对。

读声明用 AST，不 import 域包：域包一 import 就会连带装载工具模块（有副作用、慢、还可能抛），
而 loader 需要「先看契约、再决定装不装」。
"""
import ast
from pathlib import Path

from core.tools._framework import scope as _scope

# 权限语义（read/write/exec 与工具注册时的 mode 一一对应；其余是域专属风险位）
CAPS = ("read", "write", "exec", "delete", "net", "ui", "media", "office", "system", "flow", "memory")
# 与工具 mode 直接对照的那三种：注册进来的工具必须被本域 caps 覆盖
MODE_CAPS = ("read", "write", "exec")

_TOOLS_DIR = Path(__file__).resolve().parent.parent


class Domain:
    """一个能力域的声明。字段缺省都不许（缺了就是契约没写全）。"""

    def __init__(self, name: str, label: str = "", caps=(), desc: str = "", path: Path = None,
                 scopes=()):
        self.name = name
        self.label = label
        self.caps = tuple(caps or ())
        self.desc = desc
        self.path = Path(path) if path else None
        # 本域的授权范围（S8-3a）：空集表示「这个域还没有按 scope 表达过」，
        # 判定层对空集一律放行（读/写不需要专令牌），不凭空加严。
        self.scopes = tuple(scopes or ())

    def allows(self, mode: str) -> bool:
        """这个域声明自己能不能干 `mode`（read/write/exec）。"""
        return mode in self.caps or (mode in MODE_CAPS and mode in self.caps)

    def brief(self) -> dict:
        return {"name": self.name, "label": self.label, "caps": list(self.caps),
                "scopes": list(self.scopes), "desc": self.desc}

    def __repr__(self):
        return f"<Domain {self.name} caps={','.join(self.caps)}>"


def _read_domain(pkg_init: Path):
    """从域的 `__init__.py` 里取 `DOMAIN = {...}` 字面量。取不到返回 (None, 原因)。"""
    try:
        tree = ast.parse(pkg_init.read_text(encoding="utf-8"))
    except (OSError, SyntaxError) as e:
        return None, f"读不出来：{type(e).__name__}: {e}"
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(getattr(t, "id", "") == "DOMAIN" for t in node.targets):
            continue
        try:
            data = ast.literal_eval(node.value)
        except ValueError:
            return None, "DOMAIN 不是字面量（别用变量拼，loader 只认写死的）"
        if not isinstance(data, dict):
            return None, "DOMAIN 不是 dict"
        return data, ""
    return None, "没声明 DOMAIN"


def load(root: Path = None) -> tuple:
    """扫出所有能力域：返回 ({name: Domain}, [错误])。

    出错一律进错误清单（缺声明 / name 与目录不一致 / caps 里有不认识的 / 域名为空），
    不抛：一个域写坏了，别的域照旧能用；界面启动时把清单显示出来。
    """
    root = Path(root) if root else _TOOLS_DIR
    out, errors = {}, []
    if not root.is_dir():
        return out, [f"工具域目录不存在：{root}"]
    for p in sorted(root.iterdir()):
        if not p.is_dir() or p.name.startswith(("_", ".")):
            continue
        init = p / "__init__.py"
        if not init.is_file():
            continue
        data, why = _read_domain(init)
        if data is None:
            errors.append(f"{p.name}: {why}")
            continue
        name = str(data.get("name") or "").strip()
        if name != p.name:
            errors.append(f"{p.name}: name 必须与目录名一致（写的是 {name or '空'}）")
            continue
        caps = data.get("caps") or ()
        if isinstance(caps, str):
            caps = (caps,)
        bad = [c for c in caps if c not in CAPS]
        if bad:
            errors.append(f"{p.name}: caps 里有不认识的能力 {bad}（只认 {list(CAPS)}）")
            continue
        label = str(data.get("label") or "").strip()
        if not label:
            errors.append(f"{p.name}: 缺 label（界面要显示它）")
            continue
        raw_scopes = data.get("scopes") or ()
        if isinstance(raw_scopes, str):
            raw_scopes = (raw_scopes,)
        bad_scope = [s for s in raw_scopes if not _scope.known(s)]
        if bad_scope:
            errors.append(
                f"{p.name}: scopes 里有不认识的授权范围 {bad_scope}"
                f"（只认 scope.KINDS 里那几种）")
            continue
        out[name] = Domain(name, label, caps, str(data.get("desc") or ""), p,
                           scopes=tuple(raw_scopes))
    return out, errors


def of(group: str, root: Path = None):
    """按工具分组名找域；`mcp:xxx`、自定义工具这类不是域的，返回 None。"""
    doms, _ = load(root)
    return doms.get(group)


def brief(root: Path = None) -> list:
    """给界面/提示词用的一行行能力表（顺序按域名字典序）。"""
    doms, _ = load(root)
    return [doms[k].brief() for k in sorted(doms)]


def _one_line(text: str, limit: int = 56) -> str:
    """工具说明的第一句，压缩成一行。

    能力页一行只放一句话：卡里的说明是「让人认出来这是哪个工具」，
    不是文档。断在第一个句号/分号，超长再硬截——两行以上会把卡片撑高，
    一屏就看不到几个工具了。
    """
    s = " ".join(str(text or "").split())
    # 只断句号/分号，不断逗号：逗号断出来的半句常常是「者 git 仓库…」这种残片，
    # 卡上读起来像说明被谁咬了一口。
    for mark in ("。", "；", ";", "！", "!"):
        head = s.split(mark)[0]
        if 0 < len(head) < len(s):
            s = head
            break
    s = s.rstrip("。；;！!，,")
    return s if len(s) <= limit else s[:limit - 1] + "…"


def catalog(root: Path = None) -> dict:
    """给「能力页」的全量表：每个域 + 它下面每个工具。

    **域按目录算，不按 group 算**（同 `loader.domain_of` 的理由）：group 是
    给人看的细标签（job / memory / av / doc…），一个域里可以有好几个。
    界面上「这个域能干什么」必须和「它装在哪个目录」是同一份事实。

    只读 `REGISTRY`，不 import 任何工具模块、不碰 Qt：无界面也能跑。
    """
    from core.tools._framework.loader import domain_of
    from core.tools._framework.registry import REGISTRY

    doms, errors = load(root)
    buckets = {name: [] for name in doms}
    extra = []
    rank = {"read": 0, "write": 1, "exec": 2}
    by_mode = {"read": 0, "write": 0, "exec": 0}
    plugins = 0
    for t in REGISTRY.values():
        name = domain_of(t)
        item = {"name": t.name, "mode": t.mode, "danger": bool(getattr(t, "danger", False)),
                "group": t.group, "desc": _one_line(t.description)}
        by_mode[t.mode] = by_mode.get(t.mode, 0) + 1
        if str(t.group).startswith("mcp:"):
            plugins += 1
        if name in buckets:
            buckets[name].append(item)
        else:
            extra.append(dict(item, domain=name))

    out = []
    for name in sorted(doms):
        d = doms[name]
        tools = sorted(buckets[name], key=lambda x: (rank.get(x["mode"], 9), x["name"]))
        out.append({"name": name, "label": d.label, "desc": d.desc,
                    "caps": list(d.caps), "count": len(tools), "tools": tools})

    return {"domains": out, "errors": list(errors),
            "unfiled": sorted(extra, key=lambda x: x["name"]),
            "total": sum(len(v) for v in buckets.values()) + len(extra),
            "by_mode": by_mode, "plugins": plugins}
