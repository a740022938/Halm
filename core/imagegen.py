"""本地出图（S7m-2c-13m）：一句话 → 一张图，且**只有一张卡**。

**谁来出。** `sd-server`（stable-diffusion.cpp），端口和健康路径读它的 manifest，
不在这里写死。出图走 A1111 兼容的 `POST /sdapi/v1/txt2img`，回来的图是 base64。

**为什么不是 ComfyUI。** ComfyUI 也能跑本机的 minimax_h3 gguf（见 S7m-2c-13f 的五道坎），
但它是「一条工作流一张图」：要出 1024×768、要换步数，就得改工作流 JSON 再排队。
sd-server 是 HTTP 端点，宽高/步数/种子**按请求传**（实测：启动参数给 512×512，
请求里要 384×384，回来的就是 384×384）。一句话出图，这条便宜得多。

**为什么要「轮转」。** 这台是 3060 12G：H3 出图光权重就要 10.6G（扩散）+ 17G（文本编码器），
跟 llama-server（Qwen4 35B-A3B）同时挂着装不下，同开的结果是两边都 OOM。
所以顺序是：**停下占着卡的大模型 → 起出图引擎 → 出图 → 停出图引擎 → 把大模型拉回来**。
一次只许一条链路动，靠模块级锁串行（`_LOCK`）。

**把大模型拉回来这一步不许挡着回话。** llama-server 冷启动 4.6s～60s，如果同步等它，
用户要多盯一分钟才看到图。所以恢复放在后台线程里做，图立刻回。
同一把锁：恢复也在锁里做，于是「出下一张」会等它恢复完再开始，不会撞车。

**一个必须记住的事实：健康 ≠ 就绪。** sd-server 一监听 `8188` 就算健康（实测 1.6s），
但第一张图要 169.8s——权重是在**首次请求**时才加载的。所以：
  * 默认超时给 900s，不给 30s；
  * 回执里写清「第一张慢、后面快」，别让人以为卡死了。
"""
from __future__ import annotations

import base64
import contextlib
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from core.infra import home
from core.infra.engine import ready
from core.infra.engine import registry as reg
from core.infra.engine.host import EngineHost

ENGINE = "sd-server"
GEN_TIMEOUT = 900.0          # 首张要加载 27G 权重，实测 169.8s；给足
POLL_STEP = 0.4

_LOCK = threading.Lock()     # 单卡：同一时刻只许一条链路动
_STATE = {"paused": [], "resuming": False, "last": ""}

# 请求级默认（manifest 里的 params 优先；这里只是 manifest 缺项时的兜底）
_DEF = {"steps": 4, "cfg": 1.0, "width": 512, "height": 512}


class ImageError(RuntimeError):
    """出图链路上任何一环不成立（引擎没装/起不来/请求失败）。"""


# ---------------------------------------------------------------- 引擎

def manifest(name: str = ENGINE):
    try:
        return reg.Registry().load().get(name).manifest
    except Exception:                              # noqa: BLE001
        return None


def _param(name: str, key: str, fallback):
    """manifest 里那个参数的默认值。引擎参数是用户能在界面上改的，这里跟着它走。"""
    m = manifest(name)
    if m is None:
        return fallback
    for p in (m.params or ()):
        if p.key == key:
            return p.default if p.default not in (None, "") else fallback
    return fallback


def _port(name: str = ENGINE) -> int:
    m = manifest(name)
    return int(getattr(m, "port", 0) or 0)


def _listening(port: int, timeout: float = 0.35) -> bool:
    """端口上有没有人在听。**只用来分辨「孤儿」**：壳自己管的引擎看 `host.alive()`，
    这里问的是「宿主不知道、但端口占着」那种——上次壳被强杀/崩了，引擎还在。
    这种进程占着 11G 显存，大模型就起不来，所以要看得见。

    用 `connect_ex` 不用 `create_connection`：前者返回 errno，「没人听」是**答案**
    不是异常——写成 try/except 会让审计把它当成一处静默兜底（S7m-2c-13n 顺手改的）。
    """
    import socket
    s = socket.socket()
    s.settimeout(timeout)
    try:
        return s.connect_ex(("127.0.0.1", int(port))) == 0
    finally:
        s.close()


def status(name: str = ENGINE) -> dict:
    """能不能出图，一句话说清。给人的「现在什么状态」和给工具的前置检查都用它。

    S7m-2c-13n：这台不只看「引擎在不在」，也看**模型文不文全**。sd-server 起来是
    秒级、权重却是第一次请求才加载，于是最容易碰上「引擎装了、端口也通，一请求 400」
    这种最难解释的失败——所以把缺口在这一层先说清楚。
    """
    m = manifest(name)
    out = {"ok": False, "engine": name, "why": "", "kind": "", "port": 0, "running": False,
           "stray": False, "busy": _LOCK.locked(), "paused": list(_STATE["paused"]),
           "ready": None}
    if m is None:
        r = ready.check(name)
        out["why"] = r["why"] or f"没有 {name} 这台引擎（清单里没这台）"
        out["kind"] = "manifest"
        return out
    out["port"] = int(getattr(m, "port", 0) or 0)
    try:
        host = EngineHost.instance()
        out["running"] = bool(host.alive(name))
    except Exception as e:                         # noqa: BLE001
        out["why"] = f"引擎宿主起不来：{type(e).__name__}: {e}"
        return out
    if not out["port"]:
        out["why"] = f"{name} 的清单没写端口，没法发请求"
        return out
    if out["running"]:
        # 已经在跑 = 权重早加载过了，别再去扫目录挑毛病
        out["ok"] = True
        return out
    if _listening(out["port"]):
        out["stray"] = True
        out["why"] = (f"{out['port']} 端口被别的进程占着（多半是上次壳没关干净留下的 "
                      f"{name}）。它占着显存，本地大模型会起不来："
                      f"先去「引擎」页把它停掉，或在任务管理器里结束它。")
        return out
    r = ready.check(name)
    out["ready"] = r
    if not r["ok"]:
        out["why"] = r["why"]
        out["kind"] = r["kind"]
        return out
    out["ok"] = True
    return out


def _base(name: str = ENGINE) -> str:
    return f"http://127.0.0.1:{_port(name)}"


def _post(path: str, payload: dict, timeout: float, base: str = "") -> dict:
    """发一次 JSON 请求。**故意不走 core.net.request**：那里超时上限 300s，
    而首张图实测 169.8s、大图更久，卡在 300 会把正常出图判成失败。"""
    url = (base or _base()) + path
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:             # 服务在，但拒了这个请求
        text = ""
        try:
            text = e.read().decode("utf-8", "replace")[:400]
        except Exception:                           # noqa: BLE001  silent-ok: 连错误正文都读不出来时，状态码本身已经够判断
            pass
        raise ImageError(f"引擎回了 HTTP {e.code}：{text or e.reason}") from None
    except urllib.error.URLError as e:
        raise ImageError(f"连不上出图引擎（{url}）：{getattr(e, 'reason', e)}") from None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        raise ImageError(f"引擎回的不是 JSON（前 200 字：{raw[:200]!r}）") from None


def _out_dir() -> Path:
    d = Path(home.ROOT) / "data" / "images"
    d.mkdir(parents=True, exist_ok=True)
    return d


def out_dir() -> Path:
    """图库目录（界面「打开图库」用这个，不用去摸私有的那个）。"""
    return _out_dir()


# ---------------------------------------------------------------- 轮转

def _booted_ok(r) -> bool:
    """`EngineHost.start()` 回来的东西，到底是成是败。

    它回来的是 `supervisor.Booted`——一个 **dict 子类**（`{name, ok, error, gen, ms}`），
    靠 `__getattr__` 才让 `r.ok` 读得到。这意味着：
      * 只有 Booted 才认属性；换成一个普通 dict（替身/单测/别处的回执）就读不到，
        而 `getattr(dict, "ok", True)` 会静默给 True —— 引擎崩了当成功，用户白等 900 秒；
      * 所以统一走 dict 语义，属性只是兼容。
    """
    if isinstance(r, dict):
        return bool(r.get("ok", True))
    return bool(getattr(r, "ok", True))


def _booted_error(r) -> str:
    if isinstance(r, dict):
        return str(r.get("error", "") or "")
    return str(getattr(r, "error", "") or "")


@contextlib.contextmanager
def gpu_turn(engine: str = ENGINE, restore: bool = True, keep: bool = False):
    """借卡：停掉占着卡的大模型 → 保证出图引擎在跑 → yield → 收尾（默认把大模型拉回来）。

    收尾分两段：
      * `keep`（出图引擎）—— 默认关掉，把显存还回去；**有大模型要拉回时，`keep` 不算数**
        （一张卡装不下两个，留着图引擎 llama 就起不来，等于把对话弄断）。没大模型在跑时
        `keep=True` 才真留着，下一张图就不用再等权重加载；
      * 被停掉的大模型 —— 默认在**后台线程**里起回，图立刻交付，不等它冷启动。
    异常路径也走同一套收尾：出图中途报错，大模型照样要回来。
    """
    st = status(engine)
    if not st["ok"]:
        raise ImageError(st["why"] or "出图引擎不可用")

    with _LOCK:
        host = EngineHost.instance()
        paused: list[str] = []
        for n in host.running():
            if n == engine:
                continue
            m = manifest(n)
            if m is not None and getattr(m, "kind", "") == "llm":
                host.stop(n)
                paused.append(n)
        _STATE["paused"] = paused

        started = False
        if not host.alive(engine):
            r = host.start(engine)
            if not _booted_ok(r):
                err = _booted_error(r) or "启动失败"
                _resume(paused, lock_held=True)         # 起不来也得把大模型还回去
                raise ImageError(f"出图引擎起不来：{err}"[:400])
            started = True

        # 想留着出图引擎（下一张快）？**只有在没有大模型要拉回时才算数**：
        # 卡就一张，图引擎占着 10.6G，llama 那 10G+ 就起不来——留它等于把对话弄断。
        keep_now = bool(keep) and not paused

        try:
            yield {"paused": paused, "started": started, "kept": keep_now,
                   "keep_denied": bool(keep) and bool(paused)}
        finally:
            try:
                if not keep_now and host.alive(engine):
                    host.stop(engine)
            finally:
                _STATE["paused"] = []
                if restore and paused:
                    _resume_async(paused)


def _resume(names, lock_held: bool = False) -> list:
    """把停掉的大模型起回来。返回 [{name, ok, error}]。"""
    host = EngineHost.instance()
    got = []
    for n in names:
        try:
            r = host.start(n)
            got.append({"name": n, "ok": _booted_ok(r), "error": _booted_error(r)})
        except Exception as e:                     # noqa: BLE001
            got.append({"name": n, "ok": False, "error": f"{type(e).__name__}: {e}"})
    return got


def _resume_async(names) -> None:
    """后台起回大模型。持锁做，所以「下一张图」会排在它后面，不会两边抢卡。"""
    def run():
        _STATE["resuming"] = True
        try:
            with _LOCK:
                got = _resume(names)
                _STATE["last"] = "；".join(
                    f"{g['name']}{'已拉起' if g['ok'] else '没起来：' + g['error']}" for g in got)
        finally:
            _STATE["resuming"] = False

    t = threading.Thread(target=run, name="imagegen-resume", daemon=True)
    t.start()


# ---------------------------------------------------------------- 出图

def _one_image(data: dict) -> bytes:
    imgs = data.get("images") or []
    if not imgs:
        info = data.get("info") or ""
        raise ImageError(f"引擎说成功了，但没给图（info：{str(info)[:200]}）")
    raw = imgs[0]
    if isinstance(raw, str) and raw.startswith("data:"):
        raw = raw.split(",", 1)[-1]
    try:
        return base64.b64decode(raw)
    except Exception:                              # noqa: BLE001
        raise ImageError("引擎回来的图不是合法 base64，八成是半截响应") from None


def generate(prompt: str, negative: str = "", width: int = 0, height: int = 0,
             steps: int = 0, cfg: float = 0.0, seed: int | None = None,
             count: int = 1, name: str = "", keep_engine: bool = True,
             timeout: float = GEN_TIMEOUT) -> dict:
    """出一张（或几张）图。**调用方不用管引擎起停**，这里全包了。

    参数给 0 / None 就走 manifest 里的默认（本机 H3：4 步、cfg 1.0、512×512）。
    `keep_engine=True` 是默认——连续出图时别每次都等权重重新加载（那是 170 秒的事）；
    但有本地大模型要拉回来时它**不生效**（一张卡装不下两个），回执里的 `kept` 会说实情。
    """
    prompt = (prompt or "").strip()
    if not prompt:
        raise ImageError("提示词是空的：要让模型画什么？")
    count = max(1, min(int(count or 1), 4))
    w = int(width or _param(ENGINE, "width", _DEF["width"]) or _DEF["width"])
    h = int(height or _param(ENGINE, "height", _DEF["height"]) or _DEF["height"])
    st = int(steps or _param(ENGINE, "steps", _DEF["steps"]) or _DEF["steps"])
    cf = float(cfg or _param(ENGINE, "cfg", _DEF["cfg"]) or _DEF["cfg"])

    out_dir = _out_dir()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    stem = (name or "").strip() or f"gen-{stamp}"
    paths: list[str] = []
    t0 = time.time()

    with gpu_turn(ENGINE, restore=True, keep=bool(keep_engine)) as turn:
        for i in range(count):
            payload = {"prompt": prompt, "steps": st,
                       "width": w, "height": h, "cfg_scale": cf}
            if negative.strip():
                payload["negative_prompt"] = negative.strip()
            if seed is not None:
                payload["seed"] = int(seed) + i          # 连出几张时别给同一颗种子
            data = _post("/sdapi/v1/txt2img", payload, timeout)
            raw = _one_image(data)
            path = out_dir / (f"{stem}.png" if count == 1 else f"{stem}-{i + 1}.png")
            path.write_bytes(raw)
            paths.append(str(path))
    took = round(time.time() - t0, 1)

    return {"ok": True, "paths": paths, "count": len(paths), "w": w, "h": h,
            "steps": st, "cfg": cf, "engine": ENGINE, "seconds": took,
            "seed": seed, "paused": turn["paused"], "kept": turn.get("kept", False),
            "keep_denied": turn.get("keep_denied", False),
            "resuming": list(_STATE["paused"]) or _STATE["resuming"]}


if __name__ == "__main__":                         # 手工排查：python -m core.imagegen 提示词
    import sys
    print(json.dumps(status(), ensure_ascii=False, indent=1))
    if len(sys.argv) > 1:
        print(json.dumps(generate(" ".join(sys.argv[1:])), ensure_ascii=False, indent=1))
