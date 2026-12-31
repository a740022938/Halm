"""引擎协议层（S8-3b）：一台引擎不是「一个进程」，是「一组能力」。

方案 §12.5 要的是这件事：界面和调用方**只认能力，不认是谁家的进程**。
以前「本机能聊天的只有这一家」写死在代码里，加第二台就得改分支；现在
`registry` 按 manifest 的 `transport` 挑一个适配器，`provider` 只回答
「你有什么能力 / 现在活着吗 / 我不支持这个」，换引擎 = 改一份 json。

三件事分开：

    manifest  这台引擎的身份证（怎么起、听哪个口、什么协议、哪些能力）
    provider  这台引擎的协议面（本文件）
    adapters/ 具体协议怎么讲（openai_compat.py 等）

**探活只有一套口径**：直接调 `_endpoint.health`，不在这里重写一遍探测逻辑——
否则「引擎中心说活着、聊天说连不上」这种两套账迟早出现。
"""
from __future__ import annotations

from core.infra.engine import _endpoint


class CapabilityNotSupported(NotImplementedError):
    """这台引擎没这个能力。

    继承 NotImplementedError 而不是 RuntimeError：调用方可以拿它当
    「换一台试试」的信号，而不是当错误上报。
    """

    def __init__(self, provider: str, capability: str, have=()):
        got = "/".join(have) or "无"
        super().__init__(f"{provider} 不支持 {capability}（它的能力：{got}）")
        self.provider = provider
        self.capability = capability


class EngineProvider:
    """一台引擎的协议面：叫什么、有什么能力、活着吗。

    子类只实现自己真会的那几种能力，其余一律由基类抛 `CapabilityNotSupported`——
    「没实现」和「不支持」在调用方看来是同一件事，别让它俩长出两种错误处理。
    """

    def __init__(self, manifest, cfg=None, host: str = ""):
        self.manifest = manifest
        self.cfg = cfg or {}
        self.host = str(host or getattr(manifest, "host", "") or "127.0.0.1")

    # ---------- 身份 ----------

    @property
    def id(self) -> str:
        return self.manifest.name

    @property
    def kind(self) -> str:
        return self.manifest.kind

    @property
    def capabilities(self) -> tuple:
        return tuple(self.manifest.capabilities)

    def can(self, capability: str) -> bool:
        return self.manifest.can(capability)

    def base_url(self, versioned: bool = True) -> str:
        """这个引擎的 OpenAI 兼容根（`http://host:port/v1`）。没写端口给空串。"""
        u = self.manifest.url(self.host)
        if not u:
            return ""
        return u + "/v1" if versioned else u

    # ---------- 活着吗 ----------

    def health(self, timeout: float = 0) -> dict:
        """{"state": ok|loading|down|error, "detail", "code"}，口径同引擎中心。"""
        u = self.manifest.url(self.host)
        if not u:
            return {"state": "down", "detail": "没写端口", "code": 0}
        return _endpoint.health(u, float(timeout or self.manifest.timeout or 2.0),
                                self.manifest.health)

    def alive(self) -> bool:
        return self.health().get("state") == "ok"

    # ---------- 能力（默认都不支持） ----------

    def chat_stream(self, *args, **kwargs):
        raise CapabilityNotSupported(self.id, "chat", self.capabilities)

    def describe(self) -> dict:
        """给界面/日志用的一行：身份 + 协议 + 能力 + 现在什么状态（不探活）。"""
        m = self.manifest
        return {"id": self.id, "label": m.label, "kind": self.kind,
                "transport": m.transport, "capabilities": list(self.capabilities),
                "base_url": self.base_url(), "port": m.port}


class ChatProvider(EngineProvider):
    """会把 messages 变成 token 的那类引擎。子类实现 `chat_stream`。"""

    def chat_stream(self, messages, tool_schemas=None, **kwargs):
        """返回 (完整文本, tool_calls)。回调参数逐字透传实现层，不自造协议。"""
        raise NotImplementedError
