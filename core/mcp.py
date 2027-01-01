"""MCP 客户端：把外部的 MCP server 接成自家工具。

只实现真正用得上的三件事——**握手、列工具、调工具**。传输只做 stdio
（拉起子进程，每行一个 JSON-RPC），因为本机服务都是本地进程；HTTP 那套要会话、
要鉴权，个人自用没必要。

协议要点（MCP 2025-06-18）：
    → initialize            ← {protocolVersion, capabilities, serverInfo}
    → notifications/initialized   （通知，没有 id，不等回复）
    → tools/list            ← {tools: [{name, description, inputSchema}]}
    → tools/call            ← {content: [{type:"text", text}], isError}

为什么不引官方 SDK：stdio 分帧就是「一行一条 JSON」，一个读线程 + 一个 pending 表
就够了，比拉进 pydantic / anyio / httpx 一堆依赖划算，也符合本项目「内核纯标准库」。
"""
import base64
import collections
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from core.infra.logging import problem

PROTOCOL = "2025-06-18"
CLIENT_INFO = {"name": "halm", "version": "0.1"}
DEFAULT_CALL_TIMEOUT = 120
HANDSHAKE_TIMEOUT = 30
NAME_MAX = 64

_SAFE = re.compile(r"[^A-Za-z0-9_-]")


class MCPError(Exception):
    pass


def wire_name(server: str, tool: str) -> str:
    """服务端工具名 → 能给模型看的函数名。

    OpenAI 的 function name 只允许 [A-Za-z0-9_-] 且不超 64 字，
    中文服务名/工具名会被压成下划线；原始对应关系存在 Tool.meta 里。
    """
    raw = f"mcp__{server}__{tool}"
    name = _SAFE.sub("_", raw)
    if len(name) > NAME_MAX:
        # 保头保尾，中间的哈希用时间戳没意义，用 index 更稳
        name = name[: NAME_MAX - 9] + "~" + str(abs(hash(raw)) % 100000).zfill(5)
    return name


class Server:
    """一个 MCP server 进程。懒启动：第一次真要用了才拉。"""

    def __init__(self, name: str, spec: dict, log_dir: Path = None):
        from core import mcpcfg
        self.name = name
        # 占位符（{py}/{shell}/{data}）在这里换一次真路径：全仓只有 `Server` 会开进程，
        # 收在这一处才不会出现「探测看到的是 A、真跑起来是 B」。配置里照旧存占位符。
        self.spec = mcpcfg.render(spec or {})
        self.log_dir = Path(log_dir) if log_dir else None
        self.proc = None
        self.info = {}
        self.tools = []                 # 服务端原样的工具清单
        self.last_error = ""
        self._id = 0
        self._pending = {}
        self._lock = threading.Lock()
        self._errbuf = collections.deque(maxlen=20)   # stderr 末尾几句（死因取证用）
        self._reader = None
        self._dead = threading.Event()
        self._gen = 0                    # 第几代进程：旧进程的读线程不许碰新进程的请求

    # ---------- 配置读取 ----------

    @property
    def command(self) -> str:
        return self.spec.get("command") or ""

    @property
    def args(self) -> list:
        return list(self.spec.get("args") or [])

    @property
    def timeout(self) -> float:
        try:
            return float(self.spec.get("timeout") or DEFAULT_CALL_TIMEOUT)
        except (TypeError, ValueError):
            return DEFAULT_CALL_TIMEOUT

    def _log_path(self) -> Path:
        d = self.log_dir or Path(".")
        d.mkdir(parents=True, exist_ok=True)
        return d / f"mcp-{_SAFE.sub('_', self.name)}.log"

    # ---------- 进程 ----------

    def alive(self) -> bool:
        return bool(self.proc) and self.proc.poll() is None

    def boot(self) -> None:
        """起进程 + 握手 + 拉工具清单。supervisor 认的「启动」就是这一个动作。"""
        self.start()
        self.handshake()
        self.list_tools()

    def start(self) -> None:
        if self.alive():
            return
        if not self.command:
            raise MCPError(f"server「{self.name}」没配 command")
        env = dict(os.environ)
        # 主进程按 utf-8 读子进程 stdout（_read_loop），子进程若是 Python，得让它也用 utf-8 输出；
        # 否则中文 Windows 上子进程默认 GBK，中文工具名 / 报错会乱码（test_mcp 里「秘密工具 / 炸了」全花）。
        env["PYTHONIOENCODING"] = "utf-8"
        env.update({str(k): str(v) for k, v in (self.spec.get("env") or {}).items()})
        kwargs = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "env": env,
            "cwd": self.spec.get("cwd") or None,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x08000000          # 不弹黑框
        try:
            self.proc = subprocess.Popen([self.command, *self.args], **kwargs)
        except FileNotFoundError:
            # 路径过期（仓库搬家、venv 重建）最常见的症状就是这一句：
            # 只说「找不到命令」等于让人去猜哪一段不对，把参数首项也带出来。
            first = (self.args or [""])[0]
            raise MCPError(f"找不到命令：{self.command}"
                           + (f"（参数首项 {first}）" if first else ""))
        except Exception as e:                            # noqa: BLE001
            raise MCPError(f"拉不起来：{type(e).__name__}: {e}")

        self._dead.clear()
        self._pending.clear()
        self._gen += 1
        gen = self._gen
        self._reader = threading.Thread(target=self._read_loop, args=(gen, self.proc),
                                        daemon=True)
        self._reader.start()
        threading.Thread(target=self._err_loop, args=(self.proc,), daemon=True).start()

    def _read_loop(self, gen: int, proc) -> None:
        out = proc.stdout
        while True:
            try:
                line = out.readline()
            except Exception:                             # noqa: BLE001
                break
            if not line:
                break
            s = line.decode("utf-8", "replace").strip()
            if not s:
                continue
            try:
                msg = json.loads(s)
            except json.JSONDecodeError:
                continue                                  # 服务端往 stdout 打日志的，忽略
            if not isinstance(msg, dict):
                continue
            if "id" in msg and ("result" in msg or "error" in msg):
                q = self._pending.pop(msg.get("id"), None)
                if q is not None:
                    q.put(msg)
            # 服务端发来的请求/通知（sampling、logging 之类）一律不应答：
            # 我们没声明这些能力，正常实现不会真发。
        if gen != self._gen:
            return                                        # 旧那一代退出了，别管现在的事
        self._dead.set()
        # 起来就死的时候，stderr 里那句才是真原因（can't open file '...' / 缺模块），
        # 只回「server 进程已退出」等于把现场扔了
        tail = " / ".join(list(self._errbuf)[-3:]).strip()
        why = "server 进程已退出" + (f"：{tail[-300:]}" if tail else "")
        for rid, q in list(self._pending.items()):
            q.put({"id": rid, "error": {"message": why}})
        self._pending.clear()

    def _err_loop(self, proc) -> None:
        path = self._log_path()
        try:
            with path.open("ab") as f:
                f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} start "
                        f"{self.command} {' '.join(self.args)} =====\n".encode("utf-8"))
                for line in proc.stderr:
                    f.write(line)
                    f.flush()
                    # 末尾几句留在内存里：进程一起来就死时（最常见的是脚本路径过期，
                    # python 会往 stderr 打 can't open file '...'），错误里要能直接看见
                    try:
                        s = line.decode("utf-8", "replace").strip()
                    except Exception:                     # noqa: BLE001
                        s = ""
                    if s:
                        self._errbuf.append(s)
        except Exception:                                 # noqa: BLE001
            pass

    def close(self) -> None:
        p = self.proc
        self.proc = None
        self._gen += 1                                    # 让旧读线程失效
        if not p:
            return
        pid = p.pid
        try:
            p.terminate()
            p.wait(timeout=3)
        except Exception:                                 # noqa: BLE001
            try:
                p.kill()
            except Exception:                             # noqa: BLE001
                pass
        # 优雅退出后仍没散：按进程树杀透，别留孙进程孤儿
        try:
            if p.poll() is None:
                from core import execproc
                execproc.kill_tree(pid)
        except Exception:                                 # noqa: BLE001
            pass

    # ---------- JSON-RPC ----------

    def _write(self, msg: dict) -> None:
        if not self.alive():
            raise MCPError(f"server「{self.name}」没在跑")
        line = json.dumps(msg, ensure_ascii=False) + "\n"
        try:
            self.proc.stdin.write(line.encode("utf-8"))
            self.proc.stdin.flush()
        except Exception as e:                            # noqa: BLE001
            raise MCPError(f"写不进 server：{e}")

    def _next_id(self) -> int:
        with self._lock:
            self._id += 1
            return self._id

    def request(self, method: str, params: dict = None, timeout: float = None) -> dict:
        rid = self._next_id()
        q = queue.Queue(maxsize=1)
        self._pending[rid] = q
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        try:
            msg = q.get(timeout=timeout or self.timeout)
        except queue.Empty:
            self._pending.pop(rid, None)
            raise MCPError(f"{method} 超时（{timeout or self.timeout:.0f}s）")
        if "error" in msg:
            err = msg.get("error") or {}
            raise MCPError(f"{method} 失败：{err.get('message') or err}")
        return msg.get("result") or {}

    def notify(self, method: str, params: dict = None) -> None:
        self._write({"jsonrpc": "2.0", "method": method, "params": params or {}})

    # ---------- 协议动作 ----------

    def handshake(self) -> dict:
        if not self.alive():
            self.start()
        res = self.request("initialize", {
            "protocolVersion": PROTOCOL,
            "capabilities": {},                            # 我们不给 sampling / roots
            "clientInfo": CLIENT_INFO,
        }, timeout=HANDSHAKE_TIMEOUT)
        self.info = res or {}
        self.notify("notifications/initialized")
        return self.info

    def ensure(self) -> None:
        """要用之前调：没跑就拉起来并握手。"""
        if self.alive() and self.info:
            return
        if self.alive():
            self.close()
        self.handshake()

    def list_tools(self) -> list:
        self.ensure()
        res = self.request("tools/list", {}, timeout=HANDSHAKE_TIMEOUT)
        self.tools = res.get("tools") or []
        return self.tools

    def call(self, tool: str, arguments: dict = None, timeout: float = None) -> tuple:
        """返回 (文本, 是否错误, 图片附件 id 列表)。

        图片走 attach 仓库：这里只把 id 塞进文本，真正展开成 data URI 是
        client 发请求那一刻的事（见 attach.expand）。否则一张截图几 MB 的
        base64 会一路躺在消息里，会话文件和上下文估算全被拖垮。
        """
        self.ensure()
        res = self.request("tools/call", {"name": tool, "arguments": arguments or {}},
                           timeout=timeout or self.timeout)
        is_err = bool(res.get("isError"))
        texts, images = [], []
        for item in res.get("content") or []:
            if not isinstance(item, dict):
                continue
            t = item.get("type")
            if t == "text":
                texts.append(item.get("text") or "")
            elif t == "image":
                att = _save_image(item)
                if att:
                    images.append(att)
                    # 光给标记模型不知道自己拿到了图，会反复重截；把话说白
                    texts.append(f"[[attach:att://{att}]]（这张图已经附在你这边了，能直接看）")
                else:
                    texts.append("[图片存不下来，跳过]")
            elif t == "resource":
                r = item.get("resource") or {}
                texts.append(f"[资源 {r.get('uri') or ''}]")
            else:
                texts.append(f"[{t or '未知内容'}]")
        text = ("\n".join(texts).strip() or "(server 没返回文字)")
        return (text, is_err, images)


_MIME_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg",
             "image/webp": ".webp", "image/gif": ".gif", "image/bmp": ".bmp"}


def _save_image(item: dict) -> str:
    """MCP 的 image content（base64）落进附件仓库，返回附件 id。

    存不下来就当没有——一张图片存不下不该让整轮任务崩掉。
    """
    try:
        raw = item.get("data") or ""
        if not raw:
            return ""
        ext = _MIME_EXT.get(str(item.get("mimeType") or "").lower(), ".png")
        data = base64.b64decode(raw)
        if len(data) < 64:                 # 空图或坏图，别当附件塞进去
            return ""
        from core import attach
        return attach.save_bytes(data, ext)
    except Exception as e:                     # noqa: BLE001
        # 存不下不该让整轮崩，但也不能当没发生过：界面上凭空少一张图，
        # 事后只有这一行能说明它去哪了。
        problem("core.mcp._save_image", e)
        return ""


class Manager:
    """一串 server 的统一入口：加载、注册工具、关掉。

    生命周期交给 `core.infra.supervisor`（S7f）：每台 server 是一台「服务」，
    启动/停止/健康/重拉策略/关停顺序都由它管，这里只负责「起完之后把工具注册进 registry」。
    """

    def __init__(self):
        self.servers = {}
        self.errors = []
        from core.infra import supervisor
        self.sup = supervisor.Supervisor(on_event=self._on_life)
        self._sup_built = False

    @staticmethod
    def _on_life(what: str, data: dict) -> None:
        """生命周期事件进日志（不加噪声到界面：这里只留痕，界面按 errors 说话）。"""
        from core.infra import logging as applog
        if what == "start":
            applog.log(f"mcp {data.get('name')} 启动 gen={data.get('gen')} {data.get('ms')}ms")
        elif what == "restart":
            applog.log(f"mcp {data.get('name')} 重拉 gen={data.get('gen')} ok={data.get('ok')}")
        elif what == "stop_all":
            applog.log(f"mcp 关停顺序：{data.get('names')}")

    def _build_supervisor(self, spec_all: dict, log_dir) -> None:
        """把每台 server 登记成一台服务（幂等：重复 load 只登记新增的）。

        `restart` / `order` 这类「怎么管这台」的默认值写在**侧车 manifest**里
        （`mcp/manifests/<name>.json`）；用户配置里显式写了就先认用户的。
        """
        from core import mcpcfg
        from core.infra import supervisor
        for name, spec in spec_all.items():
            if not isinstance(spec, dict):
                continue
            mf = mcpcfg.manifest_of(name) or {}
            srv = self.servers.get(name) or Server(name, spec, log_dir)
            self.servers[name] = srv
            order = spec.get("order", mf.get("order"))
            self.sup.add(supervisor.Service(
                name=name,
                start=srv.boot,
                stop=srv.close,
                healthy=srv.alive,
                restart=spec.get("restart") or mf.get("restart") or supervisor.NEVER,
                order=int(order) if str(order or "").isdigit() else 0,
                desc=spec.get("label") or spec.get("desc") or mf.get("label") or "",
            ))
        self._sup_built = True

    def load(self, cfg: dict, log_dir: Path = None) -> list:
        """按配置建 server、经 supervisor 起、把工具注册进 registry。返回错误列表（不抛）。"""
        from core import mcpcfg
        from core.tools._framework import registry

        mcpcfg.migrate(cfg)                  # 就地升级（幂等），返回值只是「动过没有」
        spec_all = (cfg.get("mcp") or {}).get("servers") or {}
        self.errors = []
        self._build_supervisor(spec_all, log_dir)
        # 关掉的先摘掉：不参加启动，也不留在服务表里吓人
        for name, spec in spec_all.items():
            if isinstance(spec, dict) and not spec.get("enabled", True):
                self.sup.stop(name)
        live = {n: s for n, s in spec_all.items()
                if isinstance(s, dict) and s.get("enabled", True)}
        for name in list(self.sup.names()):
            if name not in live:
                continue
            r = self.sup.start(name)
            srv = self.servers.get(name)
            if not r.ok:
                if srv:
                    srv.last_error = r.get("error") or srv.last_error
                    srv.close()
                self.errors.append(f"{name}: {r.get('error') or '没起来'}")
                continue
            self._register(name, srv, spec_all[name], registry)
        return self.errors

    def ensure(self, name: str) -> tuple:
        """「这台要用」——不健康就按它的 restart 策略拉一把，返回 (可用?, 回执)。"""
        return self.sup.ensure(name)

    def _register(self, name: str, srv: Server, spec: dict, registry) -> None:
        allow = set(spec.get("allow") or [])
        deny = set(spec.get("deny") or [])
        mode = spec.get("mode") or "read"
        # 个别工具单独提权：{"browser_click": "write"}。整台 server 提权太粗，
        # 读页面和点按钮的风险差得远，按工具分开更实在。
        per_tool = {str(k): str(v) for k, v in (spec.get("tool_modes") or {}).items()}
        per_tool_to = {str(k): float(v) for k, v in (spec.get("tool_timeouts") or {}).items()}
        for t in srv.tools:
            tname = t.get("name")
            if not tname:
                continue
            if allow and tname not in allow:
                continue
            if tname in deny:
                continue
            wire = wire_name(name, tname)
            desc = (t.get("description") or "").strip() or f"{name} 提供的 {tname}"
            if len(desc) > 900:
                desc = desc[:900] + "…"
            schema = t.get("inputSchema") or {"type": "object", "properties": {}}
            tmode = per_tool.get(tname) or per_tool.get(wire) or mode
            t_timeout = (per_tool_to.get(tname) or per_tool_to.get(wire)
                         or getattr(srv, "timeout", None))
            registry.register_remote(
                name=wire,
                description=desc,
                parameters=schema,
                func=self._caller(srv, tname, name),
                mode=tmode,
                group=f"mcp:{name}",
                meta={"server": name, "tool": tname, "wire": wire},
                timeout=t_timeout,
            )

    def _caller(self, srv: Server, tool_name: str, server_name: str = ""):
        def call(**kwargs):
            # 调用前先问 supervisor「它还活着吗」：策略是 on-fail 的能自愈（浏览器进程
            # 被系统杀掉之后，下一次点击不该直接报「连不上」，而该重拉一次再试）。
            if server_name:
                ok, r = self.sup.ensure(server_name)
                if not ok:
                    return f"（插头 {server_name} 不可用：{r.get('error') or '没起来'}）"
            text, is_err, _imgs = srv.call(tool_name, kwargs)
            return text if not is_err else f"（工具报错）{text}"
        return call

    def close(self) -> None:
        """逆序关（supervisor 管顺序），然后清表。"""
        self.sup.clear()
        self.servers = {}
        self._sup_built = False
