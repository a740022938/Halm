"""模型客户端：OpenAI 兼容 /chat/completions，SSE 流式 + tool_calls 分片拼接。

只依赖标准库，不引入 openai SDK——防止 SDK 版本变动影响本地 server 兼容性。
顺带把 usage（token 用量）从流尾捞出来；服务商不认 stream_options 时自动降级重试一次。

思考模式（thinking）：OpenAI 兼容服务商这边统一用 {"thinking": {"type": "..."}}，
DeepSeek V4 / V3.2 认这个字段，推理内容从 delta.reasoning_content 流回来。
不认这个字段的服务（比如本地 llama.cpp）会自动去掉再试一次，不会直接失败。

**这一层是实现层（S8-3b）**：协议面在 `core.infra.engine.adapters.openai_compat`，
那边持有本类做翻译、不重写这里的流式解析。下面这些坑是逐条踩出来的，改这里
之前先想清楚回归怎么跑。
"""
import json
import socket
import time
import urllib.error
import urllib.request


class ModelError(RuntimeError):
    pass


def _underlying_socket(resp):
    """从 HTTPResponse 取底层 socket；结构变动时返回 None，调用方退回原行为。"""
    try:
        return resp.fp.raw._sock
    except Exception:
        return None


def _meta(t0: float, ttft: float, pieces: int, usage, final: bool) -> dict:
    """这一轮的速度账。

    服务端给了 `completion_tokens` 就用真值；没给就按流片数估——估的会带
    `estimated` 标记，界面上写「（估）」，不装作精确。

    tps 用**生成阶段**算（总耗时减首字等待），不是总耗时：首字慢的模型要是
    按总时间除，速度会被冤枉成一半。
    """
    elapsed = time.monotonic() - t0
    real = int((usage or {}).get("completion_tokens") or 0)
    comp = real or pieces
    span = elapsed - (ttft or 0.0)
    # 生成阶段短到测不出来，就不能除。
    # 两个信号同时成立才敢给速度：
    #   ① 首字到收尾至少 0.15s（否则分母太小，34 tok 能算出 680 tok/s）
    #   ② 流至少分了 5 片（片数太少说明服务端把整段攒一块才发，
    #      这种"一次到齐"里根本不存在"每秒多少 token"这回事）
    # 测不出就给 0，界面那边 falsy 会跳过这一项——宁可不显示，不报假账。
    tps = (round(comp / span, 1)
           if comp and span >= 0.15 and pieces >= 5 else 0.0)
    return {"ttft": round(ttft, 2), "elapsed": round(elapsed, 2),
            "completion": comp, "tps": tps,
            "final": bool(final), "estimated": not bool(real)}


class LLMClient:
    def __init__(self, cfg: dict):
        self.cfg = cfg

    def stream(self, messages, tool_schemas, on_delta=None, should_stop=None,
               on_usage=None, thinking=None, on_reasoning=None, on_metrics=None):
        """发一次请求，边流边回调。返回 (完整文本, tool_calls 列表)。

        每次调用都重新解析当前服务商，所以界面上切换服务商即时生效。
        on_usage(usage_dict) 在拿到用量时同步调用一次。
        thinking: 档位。True 开 / False 关 / None 自动，也接受 "off" "auto" "on"
                  "low" "medium" "high"（见 core/think.py）。
        on_reasoning(piece) 只在服务端返回推理内容时被调用。
        on_metrics(meta) 报这一轮的速度账：流式里约 0.25s 一次，final=True 那次定稿。
        """
        from core import attach
        from core.infra import config as cfgmod
        from core.infra import engine

        p = cfgmod.active(self.cfg)
        idle = float(p.get("idle_timeout") or 180)
        messages = attach.expand(messages)      # att:// → data URI，最后一刻才读盘
        if not p.get("base_url"):
            raise ModelError("没有配置接口地址，请到「设置」里填")
        if p["name"] != "local" and not p.get("api_key"):
            raise ModelError(
                f"{p['label']} 缺少 API Key，请到「设置」里填，"
                f"或设环境变量 {p['name'].upper()}_API_KEY")

        payload = {
            "model": p["model"],
            "messages": messages,
            "temperature": p["temperature"],
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        # 思考档位：两种参数风格完全不同，实测过的（b13171 + Qwen4-35B-A3B）：
        #   DeepSeek 一系认 OpenAI 的 {"thinking":{"type":...}}
        #   llama.cpp 不认这个字段（发了等于没发），只认模板变量
        #       {"chat_template_kwargs":{"enable_thinking":true/false}}
        # 判据是"这是不是本机那一家的 llama.cpp"，不是猜：本机的引擎就那一个，
        # 参数就那一套。`managed` 这个名字是历史遗留（当年真在管进程），现在只
        # 用来分这两种参数风格——程序本身已经不再启停任何进程了。
        # 以前这里写的是 `and p.get("thinking")`，本地档 thinking=False 直接把整段
        # 跳过了——开关点了没反应，就是这一行。
        #
        # 档位（core/think.py）：off / auto / on / low / medium / high。
        # 「自动」= 这一整段都不发；其余都要发，区别只在能不能说到多细。
        # 低 / 中 / 高 额外带 `reasoning_effort`，但**只在模型能力位认它的时候**
        # （model_caps.effort）——给不认的模型发这个字段是拿 400 换教训。
        from core import think as thinkmod
        tier = thinkmod.norm(thinking)          # None → auto，True → on，False → off
        if tier != "auto":
            on = tier != "off"
            if engine.managed(self.cfg, p["name"]):
                payload["chat_template_kwargs"] = {"enable_thinking": on}
            elif p.get("thinking"):
                payload["thinking"] = {"type": "enabled" if on else "disabled"}
            if on and thinkmod.needs_effort(tier) and cfgmod.model_caps(self.cfg).get("effort"):
                payload["reasoning_effort"] = tier
        if tool_schemas:
            payload["tools"] = tool_schemas
            payload["tool_choice"] = "auto"

        url = p["base_url"].rstrip("/") + "/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {p['api_key'] or 'sk-local'}",
        }

        def post(body: dict):
            req = urllib.request.Request(
                url,
                data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            # 本机模型直连，绕过任何代理；云端端点仍走环境/系统代理。
            from core import httpopener
            return httpopener.open(url, req, p["request_timeout"])

        def explain(e, body: str) -> ModelError:
            # 把上游原话落进日志再给人话（#44）：`HTTPError.reason` 只有一句「Bad Request」，
            # 真正的原因（这次要多少 tokens、窗口只有多少）全在 body 里，不记下来事后查不了。
            try:
                from core.infra import logging as applog
                applog.log(f"模型返回 HTTP {e.code} {p['label']} "
                           f"{p.get('base_url', '')}｜{str(body)[:600]}")
            except Exception:              # silent-ok: 日志写不进去不该盖掉真正的报错
                pass
            low = str(body or "").lower()
            # 「上下文不够」不是「连不上」（#44）。llama.cpp 这条 400 长这样：
            #   {"error":{"type":"exceed_context_size_error","n_prompt_tokens":4231,"n_ctx":4096,...}}
            # 以前它落到 offline.hint 的「连不上…检查网络」，方向全反——用户会去查网线和地址。
            if e.code == 400 and ("exceed_context_size_error" in low
                                  or "exceeds the available context size" in low
                                  or "n_prompt_tokens" in low):
                need = ctx = 0
                try:
                    err = (json.loads(body or "{}").get("error") or {})
                    need = int(err.get("n_prompt_tokens") or 0)
                    ctx = int(err.get("n_ctx") or err.get("n_ctx_train") or 0)
                except (ValueError, TypeError, AttributeError):
                    pass
                say = f"{p['label']} 的上下文窗口不够"
                if need and ctx:
                    say = (f"{p['label']} 的上下文窗口不够：这一轮要 {need} tokens，"
                           f"模型只开了 {ctx}")
                return ModelError(
                    say + "（不是断网）。到「引擎中心 → 参数」把上下文调大，"
                          "或者这一轮少带些工具与文件再发。")
            hint = ""
            if e.code == 401:
                hint = "（API Key 无效或未填）"
            elif e.code == 402:
                hint = "（账户余额不足）"
            elif e.code == 404:
                hint = "（模型名或接口地址不对）"
            elif e.code == 429:
                hint = "（请求过频，等一会儿再试）"
            return ModelError(f"{p['label']} 返回 HTTP {e.code}{hint}：{body[:800]}")

        text_parts = []
        calls = {}
        usage = None
        reasoning_seen = False

        t0 = time.monotonic()
        ttft = 0.0              # 首字延迟：从发请求到第一段正文，这段是预填充+排队
        pieces = 0
        pinged = 0.0            # 上次报账的时刻，用来节流

        try:
            try:
                resp = post(payload)
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                low = body.lower()
                # 逐个降级：不认 stream_options 的老服务、不认思考参数的服务
                if e.code == 400 and "stream_option" in low:
                    payload.pop("stream_options", None)
                if e.code == 400 and "thinking" in low and "thinking" in payload:
                    payload.pop("thinking", None)
                if (e.code == 400 and "chat_template" in low
                        and "chat_template_kwargs" in payload):
                    payload.pop("chat_template_kwargs", None)
                # reasoning_effort 也单独一格：有服务认 thinking、不认 effort
                # （或者只认某几个取值）。掉了它仍保留 enable，等于退回「开」。
                if (e.code == 400 and "reasoning_effort" in low
                        and "reasoning_effort" in payload):
                    payload.pop("reasoning_effort", None)
                if e.code == 400 and ("stream_options" in payload
                                      or "thinking" in payload
                                      or "chat_template_kwargs" in payload
                                      or "reasoning_effort" in payload):
                    # 降级重试自己也会 400（比如上下文不够的 400 与参数无关，改什么都没用）。
                    # 这一下必须也交给 explain —— 否则异常会冒出内层 try、被外层
                    # `except URLError` 接住（HTTPError 是 URLError 的子类），
                    # 于是真相变成「连不上…Bad Request」：方向全反（#44）。
                    try:
                        resp = post(payload)
                    except urllib.error.HTTPError as e2:
                        raise explain(e2, e2.read().decode("utf-8", "replace")) from None
                else:
                    raise explain(e, body) from None

            # 空闲读超时：SSE 长连接里两次数据之间最多等 idle_timeout，
            # 避免引擎长思考/断连后 reader 一直挂到总超时才醒。socket 提取不到
            # 就退回默认行为（不阻断正常链路）。
            _sock = _underlying_socket(resp)
            if _sock is not None:
                _sock.settimeout(idle)

            with resp:
                for raw in resp:
                    if should_stop and should_stop():
                        break
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    if obj.get("usage"):
                        usage = obj["usage"]

                    choice = (obj.get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}

                    # 推理内容（思考模式的副产品），不混进正文
                    think = (delta.get("reasoning_content")
                             or delta.get("reasoning"))
                    if think:
                        reasoning_seen = True
                        if on_reasoning:
                            on_reasoning(think)

                    piece = delta.get("content")
                    if piece:
                        pieces += 1
                        if not ttft:
                            ttft = time.monotonic() - t0
                        text_parts.append(piece)
                        if on_delta:
                            on_delta(piece)
                        now = time.monotonic()
                        if on_metrics and now - pinged >= 0.25:
                            pinged = now
                            on_metrics(_meta(t0, ttft, pieces, usage, False))

                    for tc in delta.get("tool_calls") or []:
                        slot = calls.setdefault(
                            tc.get("index", 0),
                            {"id": "", "type": "function",
                             "function": {"name": "", "arguments": ""}},
                        )
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["function"]["name"] = fn["name"]
                        if fn.get("arguments"):
                            slot["function"]["arguments"] += fn["arguments"]

        except urllib.error.URLError as e:
            # HTTPError 是 URLError 的子类：漏到这里说明它绕过了上面那套降级/解释。
            # 状态码带回来的不是「断网」，别用 offline.hint 那套说法（#44）。
            if isinstance(e, urllib.error.HTTPError):
                try:
                    body2 = e.read().decode("utf-8", "replace")
                except Exception:          # noqa: BLE001  读不动就退回只有状态码的说法
                    body2 = ""
                raise explain(e, body2) from None
            from core import offline
            raise ModelError(
                offline.hint(self.cfg, p["name"], e.reason,
                             url=p.get("base_url", ""))) from None
        except TimeoutError:
            raise ModelError(
                f"读取超时（空闲 {idle:g}s 无数据 / 总 {p['request_timeout']}s），"
                "模型可能还在预填充") from None

        # 先报账再报 usage：这样 agent 在 _on_usage 里能拿到这次的 meta 一起发出去
        if on_metrics:
            on_metrics(_meta(t0, ttft, pieces, usage, True))
        if usage and on_usage:
            on_usage(usage)

        self._last_reasoning = reasoning_seen
        ordered = [calls[k] for k in sorted(calls)]
        for n, c in enumerate(ordered):
            if not c["id"]:
                c["id"] = f"call_{n}"
        return "".join(text_parts), ordered
