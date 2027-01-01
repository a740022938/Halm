"""OpenAI 兼容端点 → `ChatProvider`（S8-3b）。

**为什么是薄壳而不是重写**：真正说话的那 269 行在 `core/client.py::LLMClient.stream`
——SSE 解析、400 逐项降级（stream_options / thinking / chat_template_kwargs /
reasoning_effort 各占一格）、空闲读超时、tool_calls 分片拼接、速度账。那些坑是
一条一条踩出来的（本地 llama.cpp 只认 chat_template_kwargs、老服务不认 stream_options）。
把它们搬进适配器，等于把坑重踩一遍、还要让聊天主链路陪跑一次回归。所以这里
**持有一个 LLMClient**，只做两件薄事：

1. `entry()` / `standalone_cfg()`：把「manifest 里的 host:port」翻成配置里那种
   provider 条目——以前引擎中心显示这台活着、聊天却只能在 `config.providers`
   里选，两套账对不上；
2. 名字对齐：协议层叫 `chat_stream`，实现层叫 `stream`。

依赖方向是 adapters → core.client（实现层），不是反过来。想反转（让 LLMClient
变成适配器的私有细节）要等 S8 稳定期，那时聊天主链路已有回归兜底再动。
"""
from __future__ import annotations

from core.infra.engine.provider import ChatProvider


class OpenAICompatChat(ChatProvider):
    """讲 `/v1/chat/completions` 的引擎（llama.cpp / vLLM / SGLang / Ollama / 云端）。"""

    def __init__(self, manifest, cfg=None, host: str = "", client=None):
        super().__init__(manifest, cfg=cfg, host=host)
        self._client = client          # 测试里塞桩；生产里第一次用才造

    # ---------- 实现体 ----------

    @property
    def client(self):
        """实现层客户端。第一次用到才构造，免得只为探活就建一个对象。"""
        if self._client is None:
            from core.client import LLMClient
            self._client = LLMClient(self.cfg or {})
        return self._client

    def chat_stream(self, messages, tool_schemas=None, **kwargs):
        """透传给实现层。`messages` 已由实现层做 att:// 展开，这里不碰。"""
        return self.client.stream(messages, tool_schemas, **kwargs)

    # ---------- manifest → 配置条目 ----------

    def model_hint(self) -> str:
        """清单里那个 `model` 参数的默认值（界面预填用，不承诺服务端一定报这个名字）。"""
        from core.infra.engine import params as pm
        return str(pm.defaults(self.manifest.params).get("model") or "")

    def entry(self, model: str = "", api_key: str = "", label: str = "",
              idle_timeout: float = 180) -> dict:
        """翻成 `config.providers` 里那种条目。

        `managed=True` 不能省：思考档位要靠它选参数形状（llama.cpp 认
        chat_template_kwargs，云端认 thinking），错了就是「开关点了没反应」。
        """
        return {
            "base_url": self.base_url(),
            "model": str(model or self._model_name()),
            "api_key": str(api_key or "sk-local"),
            "label": str(label or self.manifest.label or self.id),
            "managed": True,
            "idle_timeout": float(idle_timeout or 180),
        }

    def _model_name(self) -> str:
        """条目里该写哪个模型名（#52）。

        清单不再预设模型名了，所以这里多一层：清单没写就用**本机扫到的第一个**
        （只取文件名，不写路径——这个字段是发给服务端的 model 参数，不是启动参数）。
        扫不到就留空，界面会写「（没配模型）」，而不是拿一个作者机上的权重名糊上去。
        """
        got = self.model_hint()
        if got:
            return got
        try:
            from core.infra.engine import models as md
            hit = md.scan(suffixes=md.suffixes_for(getattr(self.manifest, "kind", "")),
                          limit=1)
            return str(hit[0].get("name") or "") if hit else ""
        except Exception:                # noqa: BLE001 扫盘失败不该让「启用这台」失败
            return ""

    def standalone_cfg(self, name: str = "", **entry_kw) -> dict:
        """拼一份「只指向这台引擎」的配置，可直接喂 `LLMClient`。

        用途：引擎中心里点一台本机引擎直接对话，不接管用户当前选中的服务商。
        名字故意加 `engine:` 前缀，一眼看出它不是用户手配的那几家。
        """
        name = str(name or f"engine:{self.id}")
        return {"provider": name, "providers": {name: self.entry(**entry_kw)}}
