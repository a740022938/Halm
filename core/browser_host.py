"""浏览器进程入口：一个真 Qt WebEngine 窗口 + 一条 stdin/stdout 指令通道（13l）。

**它在自己的 venv 里跑**，只 import PySide6，不 import 壳的任何东西——
壳升级、卸载、重装都不影响它，它也不反过来污染壳。

协议：一行一条 JSON。
  进：{"id": 1, "op": "goto", "url": "example.com"}
  出：{"id": 1, "ok": true, "title": "…", "url": "…"}
没带 id 的是「屋里人说句话」，只推给壳看，不用回。

支持的 op：state / goto / back / forward / reload / text / click / fill /
          eval / shot / show / hide / quit

**stdout 只有协议**，人看的日志一律 stderr。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from browser_url import norm_url                          # noqa: E402  纯 stdlib，不拖 Qt

# 软件渲染：截图必须靠它，而且**必须在 import PySide6 之前设**。
# 踩过：默认 GPU 合成下 `QWebEngineView.grab()` 抓回来是一张**纯白图**
# （实测 example.com 整幅 1280×820 全白）；加 --disable-gpu 后同一页抓到了正文。
# 另一个坑：写进 main() 里不生效——Qt WebEngine 在 import 那一刻就读了这个变量。
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


try:
    from PySide6.QtCore import QEventLoop, QObject, QTimer, QUrl, Qt, Signal
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication
except Exception as e:                                  # noqa: BLE001
    print(json.dumps({"id": 0, "ok": False,
                      "error": f"浏览器引擎装不上：{type(e).__name__}: {e}"},
                     ensure_ascii=False), flush=True)
    sys.exit(3)

_WRITE_LOCK = threading.Lock()
LOAD_TIMEOUT_MS = 45000


def js_obj(v):
    """JS 侧一律 `JSON.stringify` 回字符串，这里解回来。

    **踩过的坑**：PySide6 6.12 的 `runJavaScript` 把 JS 对象/数组回成空串
    （实测 `({a:1})` 拿回来是 `''`，`JSON.stringify` 才是 `'{"a":1}'`）。
    所以每个要带数据的脚本都必须自己 stringify，别指望它替我们转。
    """
    if isinstance(v, str):
        try:
            return json.loads(v)
        except Exception:                        # noqa: BLE001  silent-ok: 不是 JSON 就当没有结构化结果，由调用方按空处理
            return None
    return None


def send(obj: dict) -> None:
    with _WRITE_LOCK:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()


class Inbox(QObject):
    """stdin 那条线程 → 主线程的传话筒。"""
    line = Signal(object)


class Browser(QObject):
    def __init__(self, profile_dir: Path, out_dir: Path, start_hidden: bool = False):
        super().__init__()
        self.app = QApplication.instance() or QApplication([sys.argv[0]])
        profile_dir.mkdir(parents=True, exist_ok=True)
        self.out_dir = out_dir
        self.out_dir.mkdir(parents=True, exist_ok=True)

        self.profile = QWebEngineProfile("halm", self)
        self.profile.setPersistentStoragePath(str(profile_dir))
        self.profile.setCachePath(str(profile_dir / "cache"))
        self.profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)

        self.page = QWebEnginePage(self.profile, self)
        self.view = QWebEngineView()
        self.view.setPage(self.page)
        self.view.setWindowTitle("Halm 浏览器")
        self.view.resize(1280, 820)
        if not start_hidden:
            self.view.show()

        self._waiters: dict[int, object] = {}       # id → 等加载完再回话的回调
        self.page.loadFinished.connect(self._on_loaded)
        self.view.titleChanged.connect(lambda t: self._push("title", t))
        self.view.urlChanged.connect(lambda u: self._push("url", u.toString()))

    # ---- 往壳那边推的状态（没 id，不用回）
    @staticmethod
    def _push(kind: str, value) -> None:
        send({"op": "event", "kind": kind, "value": value})

    @staticmethod
    def norm(url: str) -> str:
        # 纯字符串活，实现放在 core/browser_url.py（那个文件不 import Qt，能离线测）
        return norm_url(url)

    def _on_loaded(self, ok: bool) -> None:
        for i in list(self._waiters):
            cb = self._waiters.pop(i)
            cb(bool(ok))

    def _after_load(self, i: int, cb) -> None:
        """等这次加载结束（或超时）再回话。同一个 id 只认第一次。"""
        done = {"v": False}

        def fire(ok: bool) -> None:
            if done["v"]:
                return
            done["v"] = True
            self._waiters.pop(i, None)
            cb(ok)

        self._waiters[i] = fire
        QTimer.singleShot(LOAD_TIMEOUT_MS, lambda: fire(False))

    # ---- 每个 op

    def _ensure_visible(self) -> None:
        """要读字、要点东西之前，先把窗口摆出来。

        **踩过的坑**：窗口藏在后面的时候，`body.innerText` 只剩十几个字
        （实测同一个 bing 页：隐藏 15 字、显示 376 字）——Chrome 对不可见的
        渲染树不算 layout，`offsetParent`/`innerText` 这些都会失真，
        连点按钮的坐标都会错。所以「看不见也能操作」是假的，先显出来。
        """
        if not self.view.isVisible():
            self.view.show()
            self.view.raise_()

    def op_state(self, i, msg):
        self.reply(i, True, {"url": self.page.url().toString(),
                             "title": self.page.title(),
                             "visible": self.view.isVisible(),
                             "loading": bool(self._waiters)})

    def op_goto(self, i, msg):
        self._ensure_visible()
        url = self.norm(msg.get("url") or "")

        def done(ok: bool) -> None:
            if ok:
                self.reply(i, True, {"url": self.page.url().toString(),
                                     "title": self.page.title()})
            else:
                self.reply(i, False, {"error": f"没加载完（{LOAD_TIMEOUT_MS // 1000} 秒超时）：{url}"})

        self._after_load(i, done)
        self.page.setUrl(QUrl(url))

    def op_back(self, i, msg):
        self.page.triggerAction(QWebEnginePage.WebAction.Back)
        self.reply(i, True, {"url": self.page.url().toString()})

    def op_forward(self, i, msg):
        self.page.triggerAction(QWebEnginePage.WebAction.Forward)
        self.reply(i, True, {"url": self.page.url().toString()})

    def op_reload(self, i, msg):
        self._after_load(i, lambda ok: self.reply(
            i, ok, {"url": self.page.url().toString(), "title": self.page.title()}))
        self.page.triggerAction(QWebEnginePage.WebAction.Reload)

    def op_text(self, i, msg):
        self._ensure_visible()
        n = int(msg.get("max_chars") or 4000)
        off = int(msg.get("offset") or 0)
        sel = str(msg.get("selector") or "")
        pick = ("[document.querySelector(%s)]" % json.dumps(sel)) if sel else \
            "[document.querySelector('main'), document.querySelector('article'), document.body]"
        js = ("(function(){var cands=%s,n=%d,o=%d;"
              "var t='';cands.forEach(function(e){if(e){var x=e.innerText||'';"
              "if(x.length>t.length)t=x;}});"
              "t=t.replace(/\\n{3,}/g,'\\n\\n').replace(/[ \\t]+/g,' ').trim();"
              "return JSON.stringify({total:t.length, part:t.slice(o,o+n)});})()"
              ) % (pick, n, off)

        def got(v):
            d = js_obj(v)
            if isinstance(d, dict):
                self.reply(i, True, {"total": d.get("total") or 0,
                                     "text": d.get("part") or ""})
            else:
                self.reply(i, False, {"error": "页面没回话（可能还在加载）"})
        self.page.runJavaScript(js, got)

    def op_click(self, i, msg):
        self._ensure_visible()
        sel = str(msg.get("selector") or "")
        text = str(msg.get("text") or "")
        js = ("(function(){var sel=%s,t=%s;"
              "var el=sel?document.querySelector(sel):null;"
              "if(!el&&t){var all=[].slice.call("
              "document.querySelectorAll('a,button,input,label,li,span,div,td'));"
              "el=all.filter(function(e){return e.offsetParent!==null;})"
              ".find(function(e){return (e.innerText||e.value||'').trim()===t;})"
              "||all.find(function(e){return (e.innerText||'').indexOf(t)>=0;});}"
              "if(!el) return JSON.stringify({ok:false, err:'页面上没找到这个可点的东西'});"
              "el.scrollIntoView({block:'center'});"
              "try{el.click();}catch(e){return JSON.stringify({ok:false, err:String(e)});}"
              "return JSON.stringify({ok:true, tag:el.tagName,"
              " text:(el.innerText||el.value||'').slice(0,80)});})()"
              ) % (json.dumps(sel), json.dumps(text))

        def got(v):
            d = js_obj(v) or {"error": "页面没回话"}
            self.reply(i, bool(d.get("ok")), d)
        self.page.runJavaScript(js, got)

    def op_fill(self, i, msg):
        self._ensure_visible()
        sel = str(msg.get("selector") or "")
        val = str(msg.get("value") or "")
        hint = str(msg.get("text") or "")
        js = ("(function(){var sel=%s,hint=%s,val=%s;"
              "var el=sel?document.querySelector(sel):null;"
              "if(!el&&hint){var all=[].slice.call(document.querySelectorAll('input,textarea'));"
              "el=all.find(function(e){return (e.placeholder||'').indexOf(hint)>=0;})"
              "||all.find(function(e){return (e.name||'').indexOf(hint)>=0;});}"
              "if(!el) return JSON.stringify({ok:false, err:'没找到输入框'});"
              "el.focus();"
              "var proto=(el instanceof HTMLTextAreaElement)"
              "?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;"
              "var setter=Object.getOwnPropertyDescriptor(proto,'value').set;"
              "setter.call(el,val);"
              "el.dispatchEvent(new Event('input',{bubbles:true}));"
              "el.dispatchEvent(new Event('change',{bubbles:true}));"
              "return JSON.stringify({ok:true, tag:el.tagName});})()"
              ) % (json.dumps(sel), json.dumps(hint), json.dumps(val))

        def got(v):
            d = js_obj(v) or {"error": "页面没回话"}
            self.reply(i, bool(d.get("ok")), d)
        self.page.runJavaScript(js, got)

    def op_eval(self, i, msg):
        js = str(msg.get("code") or "")
        if not js.strip():
            self.reply(i, False, {"error": "没给 JS"})
            return
        wrapped = ("(function(){var r=(function(){%s})();"
                   "try{return JSON.stringify(r);}catch(e){return JSON.stringify(String(r));}})()"
                   % js)

        def got(v):
            val = v
            if isinstance(v, str):
                try:
                    val = json.loads(v)
                except Exception:                # noqa: BLE001  silent-ok: 不是 JSON 就原样回，让模型自己看
                    val = v
            self.reply(i, True, {"value": val})
        self.page.runJavaScript(wrapped, got)

    @staticmethod
    def _blank(pix) -> bool:
        """这张图是不是「还没画出来」的空板。

        **不判「白」，判「单一色调」**。踩过：以为空白就是白的，结果 grab 回来的是
        **透明**（alpha=0，保存成 PNG 看着是白，但 RGB 全 0），白判据当场漏过去，
        白图就被当正常图交出去了。所以按 8 位量化数颜色，出现频率最高的一种占
        99.5% 以上就算空板——空白、透明、纯色底都盖得住。
        """
        img = pix.toImage()
        if img.isNull():
            return True
        step_x = max(1, img.width() // 32)
        step_y = max(1, img.height() // 20)
        seen: dict = {}
        total = 0
        for y in range(0, img.height(), step_y):
            for x in range(0, img.width(), step_x):
                c = img.pixelColor(x, y)
                k = (c.red() >> 3, c.green() >> 3, c.blue() >> 3, c.alpha() >> 3)
                seen[k] = seen.get(k, 0) + 1
                total += 1
        if not total:
            return True
        return max(seen.values()) / total > 0.995

    def _grab_wait(self, tries: int = 20, step_ms: int = 120):
        """抓一张「已经画出来」的画面。

        踩过三回，记下来免得再走：
        1. 默认 GPU 合成时 `grab()` 全白 → 见文件顶部 `--disable-gpu`；
        2. **刚 goto 完立刻抓**，第一帧还没合成，抓回空板 → 这里轮询；
        3. 光 `app.processEvents()` + `time.sleep()` **不够**：sleep 把主线程按住，
           Qt 那边的绘制/合成排不上队，等两秒还是空板（实测：加了这个等待仍然 4927 字节白图）。
           改成**局部事件循环** `QEventLoop + QTimer` 让 Qt 真跑几帧，同样两秒就抓到正文了。
        """
        pix = self.view.grab()
        for _ in range(tries):
            if not self._blank(pix):
                return pix
            loop = QEventLoop()
            QTimer.singleShot(step_ms, loop.quit)
            loop.exec()
            pix = self.view.grab()
        return pix

    def op_shot(self, i, msg):
        path = self.out_dir / f"shot-{int(time.time() * 1000)}.png"
        self._ensure_visible()
        pix = self._grab_wait()
        if pix.isNull():
            self.reply(i, False, {"error": "画面抓不到（窗口可能被最小化）"})
            return
        pix.save(str(path), "PNG")
        self.reply(i, True, {"path": str(path), "w": pix.width(), "h": pix.height()})

    def op_show(self, i, msg):
        self.view.show()
        self.view.raise_()
        self.view.activateWindow()
        self.reply(i, True, {})

    def op_hide(self, i, msg):
        self.view.hide()
        self.reply(i, True, {})

    def op_quit(self, i, msg):
        self.reply(i, True, {"bye": True})
        # **硬退**，不走 Qt 的正常收尾：Chromium 子进程 + Qt 一起拆的时候
        # 有概率 fastfail（0xC0000409），壳那边会看到一个「崩了」的退出码，
        # 明明什么事都已经做完了。响应已经 flush 过，直接走。
        QTimer.singleShot(120, lambda: os._exit(0))

    # ---- 分发
    def reply(self, i, ok: bool, payload: dict) -> None:
        out = {"id": i, "ok": bool(ok)}
        out.update(payload or {})
        send(out)

    def dispatch(self, msg: dict) -> None:
        i = int(msg.get("id") or 0)
        op = str(msg.get("op") or "")
        fn = getattr(self, "op_" + op, None)
        if fn is None:
            self.reply(i, False, {"error": f"没有这个操作：{op}"})
            return
        try:
            fn(i, msg)
        except Exception as e:                    # noqa: BLE001
            log(traceback.format_exc())
            self.reply(i, False, {"error": f"{type(e).__name__}: {e}"})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--start-hidden", action="store_true")
    ap.add_argument("--url", default="")
    a = ap.parse_args()

    for s in (sys.stdin, sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:                        # noqa: BLE001  silent-ok: 老管道不支持重设编码，协议体键名是 ASCII，不影响解析
            pass

    # 软件渲染那条已在文件顶部设过（早于 import PySide6，见那里的注释）

    app = QApplication.instance() or QApplication([sys.argv[0]])
    br = Browser(Path(a.profile), Path(a.out), start_hidden=a.start_hidden)
    if a.url:
        br.page.setUrl(QUrl(Browser.norm(a.url)))
    send({"op": "ready", "pid": os.getpid()})

    inbox = Inbox()
    inbox.line.connect(br.dispatch, Qt.QueuedConnection)

    def reader():
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                inbox.line.emit(json.loads(line))
            except Exception:                    # noqa: BLE001  silent-ok: 一条坏行不该打断整条通道
                log("收到不是 JSON 的一行：", line[:120])

    threading.Thread(target=reader, daemon=True).start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
