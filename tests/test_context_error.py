"""400 不是「连不上」（#44）：上下文不够要说清「这次要多少、窗口只有多少」。

现场（2026-12-31 作者机）：`连不上本地 llama.cpp(127.0.0.1:8686/v1)：Bad Request` 全屏红字。
真相不是断网——`llama-server` 默认 `-c 4096`，18 个工具的说明书就 4231 tokens，服务端回
400 `exceed_context_size_error`。壳把这句「400」当成了「连不上」，于是提示用户去查网络与
接口地址，方向全反。

验这些：
    1. 认得 llama.cpp 那句 400，给出人话 + 两个数字（要多少 / 只有多少）；
    2. 文案里不许出现「连不上 / 检查网络」这类误导；
    3. 认得出别的写法（`exceeds the available context size`）；
    4. 其它 400 仍走原来的「HTTP 400 + 上游原话」，别把不相干的原因也套成上下文；
    5. 上游 body 必须落进运行日志——`HTTPError.reason` 只有一句「Bad Request」，
       不记 body 事后无从查起。
"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMPLOG = Path(tempfile.mkdtemp(prefix="halm-ctxlog-"))
os.environ["AGENT_LOG_DIR"] = str(TMPLOG)

from core.client import LLMClient, ModelError                      # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


BODY_LLAMA = {"error": {"code": 400, "message": "the request exceeds the available context size",
                        "type": "exceed_context_size_error",
                        "n_prompt_tokens": 4231, "n_ctx": 4096}}


class _H(BaseHTTPRequestHandler):
    body = BODY_LLAMA

    def do_POST(self):                     # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        raw = json.dumps(self.body).encode()
        self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


srv = HTTPServer(("127.0.0.1", 0), _H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

CFG = {"provider": "本地",
       "providers": {"本地": {"label": "本地 llama.cpp",
                              "base_url": f"http://127.0.0.1:{port}/v1",
                              "model": "x.gguf", "api_key": "sk-local",
                              "request_timeout": 10, "model_ctx": {}}},
       "context": {"max_tokens": 32768, "reserve": 8000}}


def _err(body) -> str:
    _H.body = body
    try:
        LLMClient(CFG).stream([{"role": "user", "content": "hi"}], [])
    except ModelError as e:
        return str(e)
    except Exception as e:                 # noqa: BLE001
        return f"{type(e).__name__}: {e}"
    return "（没报错？）"


print("— 1. llama.cpp 那句 400 翻成人话 —")
msg = _err(BODY_LLAMA)
chk("说是上下文不够", "上下文窗口不够" in msg, msg[:200])
chk("带「这次要多少」", "4231" in msg, msg[:200])
chk("带「窗口只有多少」", "4096" in msg, msg[:200])
chk("明说不是断网", "不是断网" in msg, msg[:200])
chk("不许再说「连不上」", "连不上" not in msg, msg[:200])
chk("不许让人去查网络/接口地址", "网络" not in msg and "接口地址" not in msg, msg[:200])
chk("给出可走的路（调大上下文 / 少带工具）",
    "上下文" in msg and ("调大" in msg or "少带" in msg), msg[:200])

print("\n— 2. 另一种写法也认 —")
msg2 = _err({"error": {"message": "request (4321 tokens) exceeds the available context size"}})
chk("只给一句英文也认得出", "上下文窗口不够" in msg2, msg2[:200])
chk("没给数字时不硬编数字", "4231" not in msg2 and "tokens" not in msg2.replace("tokens，", ""),
    msg2[:160])

print("\n— 3. 别的 400 别套成上下文 —")
msg3 = _err({"error": {"message": "model not found"}})
chk("不相关 400 仍是 HTTP 400", "HTTP 400" in msg3, msg3[:200])
chk("不相关 400 不许说上下文不够", "上下文窗口不够" not in msg3, msg3[:200])
chk("上游原话照样带出来", "model not found" in msg3, msg3[:200])

print("\n— 4. body 落进运行日志 —")
logs = list(TMPLOG.glob("agent-*.log"))
text = "\n".join(f.read_text(encoding="utf-8") for f in logs) if logs else ""
chk("日志文件有了", bool(logs), str([f.name for f in logs]))
chk("日志里有上游原话（exceed_context_size_error）",
    "exceed_context_size_error" in text, text[-200:] if text else "空")
chk("日志里记了 HTTP 400", "HTTP 400" in text)
chk("日志里那两个数字也在", "4231" in text and "4096" in text)

srv.shutdown()

fails = checks.count(False)
print(f"\n{len(checks) - fails}/{len(checks)} 通过")
sys.exit(1 if fails else 0)
