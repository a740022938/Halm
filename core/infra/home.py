# -*- coding: utf-8 -*-
"""壳根：程序「外面」的那一层。

配置、数据、模型仓、引擎、工具都挂在这一层下面：

    <壳根>/config/   <壳根>/data/   <壳根>/models/
    <壳根>/engines/  <壳根>/tools/  <壳根>/var/

源码态壳根就是项目根（本文件往上三层 → D:\\Halm）。

打包态壳根是 **exe 所在目录**，不是 PyInstaller 的 `_internal`。
`_internal` 是私货：用户看不见、也不该改，更不该往里写数据——写进去等于写进
安装目录，升级覆盖一遍就没了，卸载更是一起带走（2026-12-30 db.py 落点漂移
就是这个病，见施工日志 S7m-2c-13i）。

`HALM_HOME` 环境变量优先：便携版换个盘、安装器装到 Program Files，都靠这一处说清，
免得各模块自己推各自的。
"""
import os
import sys
from pathlib import Path


def shell_root() -> Path:
    """壳根（绝对路径，已 resolve）。"""
    env = (os.environ.get("HALM_HOME") or "").strip()
    if env:
        return Path(env).expanduser().resolve()
    if getattr(sys, "frozen", False):
        # 打包态：sys.executable 是 Halm.exe 自己
        return Path(os.path.dirname(os.path.abspath(sys.executable))).resolve()
    return Path(__file__).resolve().parent.parent.parent


ROOT = shell_root()

# 常用子目录（不自动创建；要不要建、什么时候建，由用它的那一方决定）
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
MODELS_DIR = ROOT / "models"
ENGINES_DIR = ROOT / "engines"
TOOLS_DIR = ROOT / "tools"
VAR_DIR = ROOT / "var"
