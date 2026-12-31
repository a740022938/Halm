"""推理端点与侧车引擎（E1/E2/E3 的落点，S7m）。

    _endpoint.py   端点是什么：探活（health）、本机/远端分组、managed 口径
    manifest.py    一台侧车的「身份证」：怎么起、听哪个口、健康怎么算、怎么停、讲什么协议
    registry.py    把 manifests/*.json 读成一张表，按名字取；按 transport 造协议面
    provider.py    一台引擎的协议面：有什么能力、活着吗、不支持就说不支持（S8-3b）
    adapters/      具体协议怎么讲（openai_compat.py 等）
    manifests/     llama-server / sd-server 两台现役侧车的声明（样例，可改）
    downloader.py  引擎包下载原语：Range 续传 / sha256 校验 / 镜像回退 / 解压（S7m-2c-1）
    manager.py     引擎管理器：激活指针 + 切版 / 回滚 / 删旧版（S7m-2c-2，纯文件层）
    runtime.py     把 manifest + 激活指针包装成 supervisor 能起停的 Service（S7m-2c-2）
    params.py      可调参数：manifest 的 params 段 + 「值 → 命令行」拼装（S7m-2c-3）
    overview.py    总览：manifest + 指针 + 版本目录拼成界面要的那一行（S7m-2c-3）
    release.py     发布源：问上游最新是哪版、把那一版下下来装好（S7m-2c-4a）
    models.py      模型来源：扫各个模型根、把「名字」解析成真路径（S7m-2c-9）

**边界**：声明 + 读取 + 校验在 manifest/registry；下载在 downloader；版本指针在 manager；
真正起停进程由 runtime 接进 `core.infra.supervisor`。换引擎＝改一份 json，不动 Python。
"""
from core.infra.engine._endpoint import (  # noqa: F401
    LOCAL_HOSTS,
    external_names,
    health,
    is_local_url,
    managed,
)
from core.infra.engine.manifest import Manifest, ManifestError  # noqa: F401
from core.infra.engine.manager import EngineManager, EngineManagerError  # noqa: F401
from core.infra.engine import models as models  # noqa: F401
from core.infra.engine.overview import (  # noqa: F401
    describe,
    describe_all,
    dir_size,
    fmt_size,
    parse_dir,
    totals,
)
from core.infra.engine.params import (  # noqa: F401
    Param,
    ParamError,
    build_args,
    coerce,
    defaults,
    split_args,
)
from core.infra.engine.registry import REGISTRY, Engine, Registry, load  # noqa: F401
from core.infra.engine.provider import (  # noqa: F401
    CapabilityNotSupported,
    ChatProvider,
    EngineProvider,
)
from core.infra.engine.release import (  # noqa: F401
    Release,
    ReleaseError,
    install,
    latest,
    newer,
)
from core.infra.engine.runtime import EngineProcess, attach, make_service  # noqa: F401

__all__ = ["LOCAL_HOSTS", "external_names", "health", "is_local_url", "managed",
           "Manifest", "ManifestError", "Engine", "Registry", "REGISTRY", "load",
           "EngineProvider", "ChatProvider", "CapabilityNotSupported",
           "EngineManager", "EngineManagerError", "EngineProcess", "make_service", "attach",
           "Param", "ParamError", "build_args", "coerce", "defaults", "split_args",
           "describe", "describe_all", "dir_size", "fmt_size", "parse_dir", "totals",
           "Release", "ReleaseError", "install", "latest", "newer", "models"]
