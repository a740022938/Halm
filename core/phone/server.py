"""局域网手机接入服务：标准库 HTTP + SSE，token 鉴权。

不引第三方 Web 框架：`http.server.ThreadingHTTPServer` 足够一个单会话手机端。
路由：
  GET  /              手机对话页（内嵌 HTML）
  GET  /events        SSE 长连接，回流内核事件
  GET  /api/state     空闲/忙碌 + 会话历史 + 角色清单
  GET  /api/launchers 本机启动器清单 + 各自探活（探活在电脑这侧做）
  GET  /qr            二维码 PNG（软导入 qrcode，缺库回 404）
  POST /api/chat      发消息
  POST /api/approval  审批回送（允许/拒绝）
  POST /api/answer    提问选项回送
  POST /api/grant     目录授权回送
  POST /api/persona   切角色档（下一句生效）
  POST /api/launcher/fire  点「启动」，只认清单里登记过的路径
  POST /api/launcher/close  点「关闭」，只关「从这儿起、且记着了进程」的那几个
  POST /api/models/probe   问服务端 GET /models，把线上模型清单捞回来（只返回、不落盘）

鉴权：token 走 query `?token=` 或请求头 `X-Token`；局域网内只防随手连，
真要暴露公网必须再加白名单/HTTPS（第二阶段的事，先不做）。
"""
from __future__ import annotations

import base64
import json
import secrets
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from core import artifacts, attach, convert, launchers, personas, tools, tts as tts_engine
from core.infra import config, events
from core.phone import netutil
from core.phone.remote import RemoteAgent
from core.phone.static import page

MAX_BODY = 64 * 1024            # 普通 JSON 请求（聊天、闸门回送）
MAX_ATTACH_BODY = 12 * 1024 * 1024   # 上传 body（base64 膨胀后放宽）
MAX_ATTACH = 8 * 1024 * 1024    # 单张原图上限
MAX_IMAGES = 6                  # 单条消息最多带图数


class _PhoneHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # 手机/浏览器断开长连接属正常，重置/管道破裂不往 stderr 刷 traceback。
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class PhoneServer:
    """持有一个远程会话 Agent，起后台 HTTP 线程。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        phone_cfg = cfg.get("phone") or {}
        self.host = str(phone_cfg.get("host") or "0.0.0.0")
        self.port = int(phone_cfg.get("port") or 8765)
        self.token = str(phone_cfg.get("token") or secrets.token_hex(8))
        self.remote = RemoteAgent(cfg)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        # 产物文件 token → 真实路径（只注册过、且落在放行根/附件库内的）
        self._files: dict[str, Path] = {}
        self._flock = threading.Lock()

    # ── 产物文件安全 ──────────────────────────────────────────

    def _file_allowed(self, p: Path) -> bool:
        """二次闸门：必须在工具放行根内，或就在附件库里。"""
        try:
            rp = p.resolve()
            if tools.is_inside(str(rp)):
                return True
            att_root = attach.root().resolve()
            return rp == att_root or att_root in rp.parents
        except OSError:
            return False

    def _register_file(self, real) -> str | None:
        if not real:
            return None
        try:
            p = Path(str(real)).resolve()
        except OSError:
            return None
        if not p.is_file() or not self._file_allowed(p):
            return None
        with self._flock:
            tok = secrets.token_hex(8)
            self._files[tok] = p
        return tok

    def _register_att(self, att_id) -> str | None:
        """附件库的图 id → 文件 token；id 不认或文件不在就返回 None。"""
        p = attach.path_of(str(att_id or ""))
        if p is None:
            return None
        return self._register_file(p)

    # 朗读语速档位 → 后端合成 speed（与前端 Web Speech 三档对齐）
    _TTS_SPEED = {"slow": 0.85, "normal": 1.0, "fast": 1.15}

    def tts_synthesize(self, text: str, rate: str = "normal") -> dict:
        """离线合成普通话音频并注册成文件；返回 {file, seconds, size, ext}。

        缺引擎/模型/空文本抛 RuntimeError，原因是人话。压 mp3 失败回落 wav。
        """
        err = tts_engine.available()
        if err:
            raise RuntimeError(err)
        wav_dir = Path(config.DATA_DIR) / artifacts.ROOT_NAME / "tts"
        wav_dir.mkdir(parents=True, exist_ok=True)
        wav = wav_dir / f"read-{secrets.token_hex(4)}.wav"
        res = tts_engine.synthesize(text, wav, speed=self._TTS_SPEED.get(rate, 1.0))
        final = wav
        try:
            mp3 = convert.convert(wav, ".mp3", quality="medium")
            final = mp3["dst"]
            wav.unlink(missing_ok=True)
        except Exception:          # noqa: BLE001  缺 ffmpeg / 转码失败回落 wav
            final = wav
        tok = self._register_file(final)
        if not tok:
            raise RuntimeError("合成音频落盘后未通过文件放行校验")
        return {"file": tok, "seconds": res["seconds"],
                "size": final.stat().st_size, "ext": final.suffix.lower()}

    def _rewrite(self, ev: dict) -> dict | None:
        """artifact / image / task_done 事件不下发绝对路径，换成文件 token；打不开的丢掉。"""
        if ev.get("type") == events.ARTIFACT:
            tok = self._register_file(ev.get("path"))
            if not tok:
                return None
            out = dict(ev)
            out["file"] = tok
            out.pop("path", None)
            return out
        if ev.get("type") == events.IMAGE:
            toks = [t for t in (self._register_att(i) for i in ev.get("images") or []) if t]
            if not toks:
                return None
            out = dict(ev)
            out["images"] = toks
            return out
        if ev.get("type") == events.TASK_DONE:
            # 自治任务终态带的产物是真实路径：换成 file token，绝对路径一律不出网关。
            arts = []
            for a in ev.get("artifacts") or []:
                if not isinstance(a, dict):
                    continue
                tok = self._register_file(a.get("path"))
                if not tok:
                    continue
                arts.append({"name": a.get("name") or Path(str(a.get("path"))).name,
                             "kind": a.get("kind") or "file",
                             "size": a.get("size"), "file": tok})
            out = dict(ev)
            out["artifacts"] = arts
            return out
        return ev

    def _wrap_history(self, msgs: list) -> list:
        """历史消息回传前，把附件图 id / 产物路径换成文件 token（同 _rewrite 口径），不下发绝对路径。"""
        out = []
        for m in msgs or []:
            if not isinstance(m, dict):
                out.append(m)
                continue
            m = dict(m)
            # 消息级附件图（用户上传 / 工具回传）：id 换成可访问的文件 token
            imgs = [t for t in (self._register_att(i) for i in m.get("images") or []) if t]
            if imgs:
                m["images"] = imgs
            else:
                m.pop("images", None)
            ui = m.get("ui")
            if isinstance(ui, dict) and ui.get("arts"):
                arts = []
                for a in ui["arts"]:
                    if not isinstance(a, dict):
                        continue
                    tok = self._register_file(a.get("path"))
                    if not tok:
                        continue
                    arts.append({"name": a.get("name"), "kind": a.get("kind"),
                                 "size": a.get("size"), "file": tok})
                m["ui"] = {**ui, "arts": arts}
            out.append(m)
        return out

    def _wrap_auto(self, task):
        """自治任务视图里的产物路径换成文件 token（与 task_done 事件同口径）。"""
        if not isinstance(task, dict):
            return task
        out = dict(task)
        arts = []
        for a in task.get("artifacts") or []:
            if not isinstance(a, dict):
                continue
            tok = self._register_file(a.get("path"))
            if not tok:
                continue
            arts.append({"name": a.get("name") or Path(str(a.get("path"))).name,
                         "kind": a.get("kind") or "file",
                         "size": a.get("size"), "file": tok})
        out["artifacts"] = arts
        return out

    # ── 生命周期 ──────────────────────────────────────────────

    def start(self) -> None:
        from core.tools import configure, load_all
        configure(self.cfg)
        load_all()
        self._httpd = _PhoneHTTPServer((self.host, self.port), _Handler)
        self._httpd.phone = self  # type: ignore[attr-defined]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, daemon=True, name="phone-http")
        self._thread.start()

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()
            self._httpd.server_close()

    # ── 地址 ──────────────────────────────────────────────────

    def base_url(self) -> str:
        return f"http://{netutil.lan_ip()}:{self.port}"

    def page_url(self) -> str:
        return f"{self.base_url()}/?token={self.token}"

    # ── 本机启动器（手机上叫醒电脑那边的模型）──────────────────
    #
    # 探活必须在**电脑进程**里做：手机上访问 127.0.0.1 指的是手机自己，
    # 前端不能自己探，只能问这里。

    def launchers_view(self) -> list[dict]:
        """清单 + 各自端点活没活（没配 probe 的给空状态，前端画成没配）。

        `canClose` 表示「这条是我们从这儿起的、还记着进程」，前端据此决定
        「关闭」按钮亮不亮——从桌面手动开的那份，这儿关不了也不该假装能关。
        """
        out = []
        for it in launchers.entries(self.cfg):
            kind, text = launchers.probe(it["probe"], it.get("expect", ""))
            # 刚点过「启动」的那段窗口里，端口还空着不代表没起——别让人以为白点了
            kind, text = launchers.settle(it, kind, text)
            out.append({**it, "state": kind, "detail": text,
                        "cold": int(launchers.cold_seconds(it)),
                        "canClose": bool(launchers.recorded_pids(self.cfg, it["path"]))})
        return out

    def _launcher_hit(self, path: str) -> dict:
        """白名单：只认配置里登记过的那几条。

        `launchers.fire` 本质是「在这台电脑上执行一个程序」，而手机端 token 只防
        局域网随手连（见本模块开头）。所以路径必须是清单里的，**不接受前端传
        任意路径来执行**——否则拿到这个链接的人在手机上就能起任意 exe。
        """
        low = str(path or "").strip().strip('"').lower()
        if not low:
            raise ValueError("没给要动哪一条")
        hit = next((it for it in launchers.entries(self.cfg)
                    if it["path"].lower() == low), None)
        if not hit:
            raise ValueError("这条启动器不在电脑的清单里，先在电脑「设置·插件」里加")
        return hit

    def launcher_fire(self, path: str) -> dict:
        """点「启动」：交给系统起，并记住这次新冒出来的进程（给「关闭」用）。"""
        hit = self._launcher_hit(path)
        ok, msg, pids = launchers.fire_tracked(self.cfg, hit["path"])
        if not ok:
            raise RuntimeError(msg)
        if pids:
            config.save(self.cfg)          # 记下的 pid 落盘，重启壳也还知道
        kind, text = launchers.probe(hit["probe"], hit.get("expect", ""))
        kind, text = launchers.settle(hit, kind, text)
        return {"path": hit["path"], "label": hit["label"], "message": msg,
                "state": kind, "detail": text, "pids": pids,
                "cold": int(launchers.cold_seconds(hit)),
                "canClose": bool(pids) or bool(
                    launchers.recorded_pids(self.cfg, hit["path"]))}

    def launcher_close(self, path: str) -> dict:
        """点「关闭」：只关「从这儿起、且记着了进程」的那几个（含子进程）。"""
        hit = self._launcher_hit(path)
        ok, msg = launchers.close(self.cfg, hit["path"], probe=hit.get("probe", ""))
        config.save(self.cfg)              # 记录可能已清空，一并落盘
        kind, text = launchers.probe(hit["probe"], hit.get("expect", ""))
        kind, text = launchers.settle(hit, kind, text)
        if not ok:
            raise RuntimeError(msg)
        return {"path": hit["path"], "label": hit["label"], "message": msg,
                "state": kind, "detail": text, "pids": [],
                "cold": int(launchers.cold_seconds(hit)),
                "canClose": bool(launchers.recorded_pids(self.cfg, hit["path"]))}


class _Handler(BaseHTTPRequestHandler):
    server: ThreadingHTTPServer

    # ── 基础应答 ──────────────────────────────────────────────

    def _phone(self) -> PhoneServer:
        return self.server.phone  # type: ignore[attr-defined]

    def _authorized(self) -> bool:
        q = urllib.parse.urlparse(self.path).query
        tok = urllib.parse.parse_qs(q).get("token", [""])[0]
        if not tok:
            tok = self.headers.get("X-Token", "")
        return secrets.compare_digest(tok, self._phone().token)

    def _safe_headers(self) -> None:
        """任何应答都带的一条安全头：Referrer-Policy: no-referrer。

        手机页面的地址上挂着 ``?token=``。不压 Referer 的话，用户在手机对话里点开
        任意外链（正文里的链接渲染成 ``<a target=_blank rel="noopener">``，noopener
        不拦 Referer），浏览器就把带 token 的完整地址当 Referer 送给对方站点——
        等于把进门钥匙贴在信封上寄出去。页面里的 meta referrer 是第二道闸，
        这一条管的是页面之外所有请求（图、产物、事件流）。
        """
        self.send_header("Referrer-Policy", "no-referrer")

    def _send(self, status: int, body: bytes, ctype: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._safe_headers()
        self.end_headers()
        self.wfile.write(body)

    def _html(self, body: str) -> None:
        self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")

    def _json(self, obj: dict, status: int = 200) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _unauthorized(self) -> None:
        # 返回可读 HTML，别让手机浏览器把 JSON 错误体当成 document.json 下载。
        body = (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>未连接</title><style>"
            "body{margin:0;background:#f5f6f8;color:#1c2330;font-family:-apple-system,"
            "\"Microsoft YaHei\",\"PingFang SC\",sans-serif;display:flex;min-height:100vh;"
            "align-items:center;justify-content:center;padding:24px;}"
            ".box{max-width:340px;background:#fff;border:1px solid #e6e9ef;border-radius:16px;"
            "padding:24px;text-align:center;}"
            "h2{font-size:17px;margin:0 0 10px;}p{font-size:14px;color:#6b7484;line-height:1.6;"
            "margin:0;}</style></head><body><div class=\"box\"><h2>链接未授权或已失效</h2>"
            "<p>请回到电脑上点「手机」按钮，用弹窗里的最新二维码重新扫码；"
            "不要用旧书签或历史地址打开。</p></div></body></html>"
        )
        self._send(401, body.encode("utf-8"), "text/html; charset=utf-8")

    def _read_json(self, max_body: int = MAX_BODY) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > max_body:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def log_message(self, fmt, *args):  # 压掉默认控制台噪音
        pass

    # ── GET ─────────────────────────────────────────────────

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if not self._authorized():
            self._unauthorized()
            return
        path = parsed.path
        if path in ("/", "/index.html"):
            self._html(page.PAGE)
        elif path == "/events":
            self._sse()
        elif path == "/api/state":
            r = self._phone().remote
            self._json({
                "busy": r.busy,
                "history": self._phone()._wrap_history(r.history()),
                "settings": r.current(),
                "personas": personas.items(),
                "session": r.current_session(),
                "sessions": r.list_sessions(),
            })
        elif path == "/api/sessions":
            self._json({"sessions": self._phone().remote.list_sessions()})
        elif path == "/api/launchers":
            self._json({"launchers": self._phone().launchers_view()})
        elif path == "/api/auto":
            snap = self._phone().remote.auto_snapshot()
            snap["current"] = self._phone()._wrap_auto(snap.get("current"))
            self._json(snap)
        elif path == "/qr":
            self._qr()
        elif path.startswith("/file/"):
            self._serve_file(urllib.parse.unquote(path[len("/file/"):]))
        else:
            self._json({"error": "not found"}, 404)

    def _sse(self) -> None:
        remote = self._phone().remote
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self._safe_headers()
        self.end_headers()

        gone = threading.Event()

        def push(ev: dict) -> None:
            try:
                self.wfile.write(
                    f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
            except OSError:
                gone.set()

        def watched(ev: dict) -> None:
            w = self._phone()._rewrite(ev)
            if w:
                push(w)

        # 先回填历史，再订阅后续事件
        for ev in remote.events_history():
            watched(ev)
        remote.subscribe(watched)
        try:
            # 15s 一次心跳探活：空闲断连最迟一个周期内被感知，线程不长期泄漏。
            while not gone.is_set():
                if gone.wait(15):
                    break
                try:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                except OSError:
                    gone.set()
        finally:
            remote.unsubscribe(watched)

    def _qr(self) -> None:
        png = netutil.qr_png_bytes(self._phone().page_url())
        if png is None:
            self._json({"error": "qrcode 库未安装"}, 404)
            return
        self._send(200, png, "image/png")

    _AUDIO_MIME = {
        ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
        ".flac": "audio/flac", ".ogg": "audio/ogg", ".aac": "audio/aac",
    }

    def _serve_file(self, tok: str) -> None:
        with self._phone()._flock:
            p = self._phone()._files.get(tok)
        if not p or not p.is_file():
            self._json({"error": "not found"}, 404)
            return
        if not self._phone()._file_allowed(p):
            self._json({"error": "forbidden"}, 403)
            return
        data = p.read_bytes()
        ext = p.suffix.lower()
        if ext in attach.MIME:
            mime = attach.MIME[ext]
        elif ext in self._AUDIO_MIME:
            mime = self._AUDIO_MIME[ext]
        elif ext in artifacts.VIDEO:
            mime = "video/mp4"
        else:
            mime = "application/octet-stream"
        inline = ext in attach.MIME or ext in artifacts.AUDIO or ext in artifacts.VIDEO
        disp = "inline" if inline else (
            "attachment; filename*=UTF-8''" + urllib.parse.quote(p.name))
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", disp)
        self.send_header("Cache-Control", "no-store")
        self._safe_headers()
        self.end_headers()
        self.wfile.write(data)

    # ── POST ─────────────────────────────────────────────────

    def do_POST(self) -> None:
        if not self._authorized():
            self._unauthorized()
            return
        path = urllib.parse.urlparse(self.path).path
        remote = self._phone().remote
        body = self._read_json(MAX_ATTACH_BODY if path == "/api/attach" else MAX_BODY)

        if path == "/api/attach":
            ids: list[str] = []
            for f in (body.get("files") or [])[:MAX_IMAGES]:
                name = str(f.get("name") or "")
                ext = Path(name).suffix.lower()
                if ext not in attach.MIME:
                    continue
                try:
                    raw = base64.b64decode(str(f.get("data") or ""), validate=False)
                except ValueError:
                    continue
                if not raw or len(raw) > MAX_ATTACH:
                    continue
                ids.append(attach.save_bytes(raw, ext))
            self._json({"ok": True, "images": ids})
            return

        if path == "/api/chat":
            images = [str(i) for i in (body.get("images") or [])
                      if attach.path_of(str(i))]
            try:
                remote.send(str(body.get("text", "")), images)
                self._json({"ok": True})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/approval":
            remote.resolve_approval(str(body.get("call_id", "")), bool(body.get("allow")))
            self._json({"ok": True})
            return
        if path == "/api/answer":
            remote.resolve_answer(str(body.get("call_id", "")), body.get("picks") or [])
            self._json({"ok": True})
            return
        if path == "/api/grant":
            remote.resolve_grant(str(body.get("call_id", "")), bool(body.get("allow")))
            self._json({"ok": True})
            return

        if path == "/api/stop":
            remote.stop()
            self._json({"ok": True})
            return

        if path == "/api/tts":
            try:
                res = self._phone().tts_synthesize(str(body.get("text", "")),
                                                   str(body.get("rate", "normal")))
                self._json({"ok": True, **res})
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/switch-provider":
            try:
                remote.switch_provider(str(body.get("name", "")))
                self._json({"ok": True, "settings": remote.current()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/switch-model":
            try:
                remote.switch_model(str(body.get("model", "")))
                self._json({"ok": True, "settings": remote.current()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/models/probe":
            try:
                self._json({"ok": True, **remote.probe_models(
                    str(body.get("provider", "")),
                    str(body.get("base_url", "")),
                    str(body.get("api_key", "")))})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/thinking":
            v = body.get("value")
            val = True if v == "on" else (False if v == "off" else "auto")
            remote.set_thinking(val)
            self._json({"ok": True, "settings": remote.current()})
            return

        if path == "/api/persona":
            try:
                self._json({"ok": True, **remote.set_persona(str(body.get("key", "")))})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/launcher/fire":
            try:
                self._json({"ok": True, **self._phone().launcher_fire(
                    str(body.get("path", "")))})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/launcher/close":
            try:
                self._json({"ok": True, **self._phone().launcher_close(
                    str(body.get("path", "")))})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/new-session":
            try:
                remote.new_session()
                self._json({"ok": True, "session": remote.current_session(),
                            "history": self._phone()._wrap_history(remote.history()),
                            "sessions": remote.list_sessions(),
                            "persona": remote.persona()})
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/session/load":
            try:
                remote.load_session(str(body.get("sid", "")))
                self._json({"ok": True, "session": remote.current_session(),
                            "history": self._phone()._wrap_history(remote.history()),
                            "sessions": remote.list_sessions(),
                            "persona": remote.persona()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/session/delete":
            try:
                remote.delete_session(str(body.get("sid", "")))
                self._json({"ok": True, "session": remote.current_session(),
                            "sessions": remote.list_sessions(),
                            "persona": remote.persona()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            return

        if path == "/api/settings/save":
            try:
                remote.save_settings(body)
                self._json({"ok": True, "settings": remote.current()})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        # ── 自治长程任务 ──────────────────────────────────────
        if path == "/api/auto/start":
            try:
                task = remote.auto_start(str(body.get("goal", "")))
                self._json({"ok": True, "task": self._phone()._wrap_auto(task)})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/auto/resume":
            try:
                task = remote.auto_resume(str(body.get("tid", "")))
                self._json({"ok": True, "task": self._phone()._wrap_auto(task)})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/auto/confirm":
            try:
                acc = body.get("acceptance")
                task = remote.auto_confirm(acc if isinstance(acc, list) else None)
                self._json({"ok": True, "task": self._phone()._wrap_auto(task)})
            except ValueError as e:
                self._json({"ok": False, "error": str(e)}, 400)
            except RuntimeError as e:
                self._json({"ok": False, "error": str(e)}, 409)
            return

        if path == "/api/auto/stop":
            remote.auto_stop()
            self._json({"ok": True})
            return

        self._json({"error": "not found"}, 404)
