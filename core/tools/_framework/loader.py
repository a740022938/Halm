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


def load_builtin() -> list:
    """按域装载内置工具：core/tools/<domain>/*.py。

    一个域一个包，装域只 import 这个域的文件，域之间互不牵连；
    某个域里单文件坏掉只记账，不影响其它域（界面启动时汇总提示）。
    """
    errors = []
    for dom in domains():
        for f in sorted((_TOOLS_DIR / dom).glob("*.py")):
            if f.name.startswith("_"):
                continue
            try:
                importlib.import_module(f"core.tools.{dom}.{f.stem}")
            except Exception as e:
                errors.append(f"{dom}/{f.name}: {type(e).__name__}: {e}")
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
