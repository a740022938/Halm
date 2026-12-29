"""工具加载器。

- 内置工具：core/tools/<domain>/*.py（域见 domains()）
- 自定义工具：tools/ 下任意层级 *.py（子目录即分类，如 tools/image/）

单个文件坏掉只记错误、不影响其它工具，界面启动时汇总提示。
"""
import importlib
import importlib.util
import sys
from pathlib import Path

from core.infra import config

_LOADED: set = set()
_TOOLS_DIR = Path(__file__).resolve().parent.parent   # core/tools —— 本文件在 _framework/ 下，包根要上跳一层


def domains() -> list:
    """列出 core/tools/ 下的能力域目录名。

    域名在前是这套目录的规矩：想知道「现在有哪些能力」，看目录名就够了，
    不用读任何清单文件。下划线开头的是机制层/缓存，不算域。
    """
    return sorted(p.name for p in _TOOLS_DIR.iterdir()
                  if p.is_dir() and not p.name.startswith("_") and (p / "__init__.py").is_file())


def domain_of(tool) -> str:
    """一个工具属于哪个能力域——**按它写在哪个目录里**算，不按 `group` 算。

    为什么不按 group：`group` 是给人分组用的细标签（`job`/`memory`/`av`/`doc`…），
    一个域里可以有好几个 group；「这个域能干什么」是**目录级**的事实，两者混在一起
    S7c 分家时就出过「目录是 fs、group 还是 shell」的对不上。权威来源只留一个：模块路径。
    """
    mod = getattr(getattr(tool, "func", None), "__module__", "") or ""
    parts = mod.split(".")
    if len(parts) > 3 and parts[0] == "core" and parts[1] == "tools" and parts[2] != "_framework":
        return parts[2]
    return ""


def load_builtin() -> list:
    """按域装载内置工具：core/tools/<domain>/*.py。

    一个域一个包，装域只 import 这个域的文件，域之间互不牵连；
    某个域里单文件坏掉只记账，不影响其它域（界面启动时汇总提示）。

    装完再过一遍**域契约**（S7g）：本域声明的 `caps` 必须覆盖它注册的每个工具的 `mode`。
    声明里没写 `exec` 却注册了 `mode="exec"` 的工具，就是「这个域偷了别人家的权限」——
    记账报出来，不静默放过（但它已经装上了，别把用户的功能当场停掉）。
    """
    from core.tools._framework import domains as dom_mod
    from core.tools._framework import registry

    errors = []
    doms, dom_err = dom_mod.load(_TOOLS_DIR)
    errors.extend(dom_err)
    for dom in domains():
        for f in sorted((_TOOLS_DIR / dom).glob("*.py")):
            if f.name.startswith("_"):
                continue
            try:
                importlib.import_module(f"core.tools.{dom}.{f.stem}")
            except Exception as e:
                errors.append(f"{dom}/{f.name}: {type(e).__name__}: {e}")
    # 契约校验：工具声明的 mode 必须在本域 caps 里
    for name, t in list(registry.REGISTRY.items()):
        dom = domain_of(t)
        if not dom or dom not in doms:
            continue
        mode = getattr(t, "mode", "read") or "read"
        if not doms[dom].allows(mode):
            errors.append(f"{dom}/{name}: 本域 caps={list(doms[dom].caps)} 没声明 {mode}，"
                          f"权限口径对不上")
    return errors


def load_user_tools(root: Path = None) -> list:
    root = root or config.TOOLS_DIR
    errors = []
    if not root.is_dir():
        return errors
    for f in sorted(root.rglob("*.py")):
        rel = f.relative_to(root)
        if f.name.startswith("_"):
            continue
        if any(p.startswith(("_", ".")) for p in rel.parts[:-1]):
            continue
        key = str(f.resolve())
        if key in _LOADED:          # 重复加载会撞名，直接跳过
            continue
        _LOADED.add(key)
        mod_name = "user_tools_" + "_".join(rel.with_suffix("").parts)
        try:
            spec = importlib.util.spec_from_file_location(mod_name, f)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
        except Exception as e:
            errors.append(f"{rel}: {type(e).__name__}: {e}")
    return errors


def load_all() -> dict:
    return {"builtin": load_builtin(), "user": load_user_tools()}
