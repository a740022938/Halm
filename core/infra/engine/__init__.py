"""推理端点与侧车引擎（E1/E2/E3 的落点，S7m）。

    _endpoint.py   端点是什么：探活（health）、本机/远端分组、managed 口径
    manifest.py    一台侧车的「身份证」：怎么起、听哪个口、健康怎么算、怎么停
    registry.py    把 manifests/*.json 读成一张表，按名字取
    manifests/     llama-server / sd-server 两台现役侧车的声明（样例，可改）

**边界**：这一版只做「声明 + 读取 + 校验」。真正按 manifest 起停进程、
重拉、逆序关停仍由 `core.infra.supervisor` 管（S7f 已经有那套）；把 supervisor
接上来是 S7m-2。所以现在换引擎＝改一份 json，不动 Python。
"""
from core.infra.engine._endpoint import (  # noqa: F401
    LOCAL_HOSTS,
    external_names,
    health,
    is_local_url,
    managed,
)
from core.infra.engine.manifest import Manifest, ManifestError  # noqa: F401
from core.infra.engine.registry import REGISTRY, Engine, Registry  # noqa: F401

__all__ = ["LOCAL_HOSTS", "external_names", "health", "is_local_url", "managed",
           "Manifest", "ManifestError", "Engine", "Registry", "REGISTRY"]
