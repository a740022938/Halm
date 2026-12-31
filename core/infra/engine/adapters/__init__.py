"""按 manifest 的 `transport` 选适配器（S8-3b）。

加一台新引擎 = 往 `manifests/` 扔一份 json（写对 `transport`）。要接一种新**协议**
才需要在这里加一行——这时候该另写一个模块，别在既有适配器里塞 if 分支。
"""
from core.infra.engine.adapters.openai_compat import OpenAICompatChat

# transport 值 → 适配器类。`native` / 空 没有通用适配器：它们只有探活，
# 具体调用由各域自己写（出图的 /sdapi、ComfyUI 的 /prompt 都在这类里）。
TRANSPORTS = {
    "openai-compat": OpenAICompatChat,
}

__all__ = ["TRANSPORTS", "OpenAICompatChat"]
