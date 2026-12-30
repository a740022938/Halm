"""本地出视频（S7m-2c-13o）：一句话 → 一段带声音的短片。

**为什么能复用出图那台引擎。** 现役 `sd-server`（stable-diffusion.cpp master-1352）
原生就带 `-M vid_gen`，而且服务端有视频端点 `/sdcpp/v1/vid_gen`、作业查询
`/sdcpp/v1/jobs/<id>`、取消 `/sdcpp/v1/jobs/<id>/cancel`。出图走 `/sdapi/v1/txt2img`，
出视频走 `/sdcpp/v1/vid_gen`——**同一个进程、同一张卡、同一个端口**，不用再装一套引擎。

**两套参数，一份清单。** manifest 里写的是出图那套（H3 的模型/VAE/编码器）。
视频要用 LTX-2.3 那套（主模型 + connectors + video VAE + audio VAE + gemma3），
所以起引擎时用 `host.start(name, extra=...)` 临时覆盖：同名键换掉、新键追加
（见 `params.override_args`）。清单文件一个字不改，覆盖只活这一次启动。

**怎么知道在跑的是哪一套。** 光看端口没用——同一台服务两套参数都占 8188。
所以读进程自己的 argv（`host.cmdline()`）：带 `--embeddings-connectors` 的就是视频那套。
要是发现正在跑的是出图那套，就停掉重起——**一张卡装不下两个，也不可能同时是两套**。

**必须带进度和中断。** 一条 512×320×25 帧的片子在这台 3060 上是分钟级（首次还要读
22.7G 权重），界面不能只有「等着」：作业的 `progress.stage/completed/total` 直接喂进度条，
「停」走 cancel 端点。这两样是出图那条没有的（`/sdapi/v1/txt2img` 一请求到底）。

**音视频同出。** LTX-2.3 一次同时给画面和声音（实测产物是 MJPG 视频 + 48kHz 立体声）。
默认输出 webm（浏览器直接能放）；要 AVI 就把 `fmt` 传 `avi`。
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

from core.infra import config, home
from core.infra.engine import models as md
from core.infra.engine import ready as rd
from core.infra.engine import registry as reg
from core.infra.engine.host import EngineHost

ENGINE = "sd-server"
API = "/sdcpp/v1"
GEN_TIMEOUT = 3600.0        # 一条十几分钟是常态，不按「请求超时」算
POLL_STEP = 0.6

_LOCK = threading.Lock()    # 单卡：跟出图共用同一张卡，靠这把锁串行
_STATE = {"job": "", "cancel": False, "progress": {}, "flavor": ""}

# 视频那套文件：写的是「模型根下的相对路径」，不写死盘符。
# 换盘、换机器、模型搬到别的根下，只要目录结构不变就能找到。
VIDEO_FILES = {
    "model": "image/ltx-2.3/ltx-2.3-22b-distilled-1.1-Q3_K_M.gguf",
    "connectors": "image/common/ltx-2.3-22b-distilled_embeddings_connectors.safetensors",
    "vae": "image/vae/ltx-2.3-22b-distilled_video_vae.safetensors",
    "audio_vae": "image/vae/ltx-2.3-22b-distilled_audio_vae.safetensors",
    "llm": "image/common/gemma-3-12b-it-qat-UD-Q4_K_XL.gguf",
}

# 请求级默认（实测这组能出片：512×320、25 帧、24fps ≈ 1 秒）
_DEF = {"width": 512, "height": 320, "frames": 25, "fps": 24, "steps": 8, "cfg": 1.0}

# 判「在跑的是视频那套」的标志：出图 manifest 里没有这一项
_VIDEO_MARK = "--embeddings-connectors"


class VideoError(RuntimeError):
    """出视频链路上任何一环不成立（引擎没装/模型不全/请求失败/作业报错）。"""


# ---------------------------------------------------------------- 文件

def _root() -> Path:
    return Path(home.ROOT)


def _find(rel: str) -> Path | None:
    """在模型根里找这个相对路径。找到第一个存在的就返回。"""
    for r in md.roots(config.load()):
        p = Path(r) / rel
        if p.is_file():
            return p
    return None


def files() -> dict:
    """视频那套现在找得到哪几个（值为 Path 或 None）。"""
    return {k: _find(v) for k, v in VIDEO_FILES.items()}


def missing() -> list:
    got = files()
    return [k for k, p in got.items() if p is None]


def argv_extra() -> list:
    """起引擎时临时覆盖的那一段。缺文件就报错——起得来也会在第一次请求时炸。"""
    got = files()
    lack = [k for k, p in got.items() if p is None]
    if lack:
        raise VideoError("出视频要的模型文件不全：" + "、".join(lack)
                         + "（在「设置 → 插件 → 引擎与启动器 → 环境自检」里能看到缺哪个）")
    return [
        "-m", str(got["model"]),
        "--embeddings-connectors", str(got["connectors"]),
        "--vae", str(got["vae"]),
        "--audio-vae", str(got["audio_vae"]),
        "--llm", str(got["llm"]),
    ]


def out_dir() -> Path:
    d = _root() / "data" / "videos"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- 引擎

def _manifest():
    try:
        return reg.Registry().load().get(ENGINE).manifest
    except Exception:                              # noqa: BLE001
        return None


def _port() -> int:
    m = _manifest()
    return int(getattr(m, "port", 0) or 0)


def _base() -> str:
    return f"http://127.0.0.1:{_port()}"


def flavor(cmd: list) -> str:
    """这条命令行跑的是哪一套：`video` / `image` / 空（没起）。

    只认一个标志：manifest 的出图参数里没有 `--embeddings-connectors`，
    所以带它就是视频那套。宁可认错也不猜——认错最多多重起一次（几十秒）。
    """
    if not cmd:
        return ""
    for i, tok in enumerate(cmd):
        if tok == _VIDEO_MARK or tok.startswith(_VIDEO_MARK + "="):
            return "video"
        if tok in ("-m", "--model") and i + 1 < len(cmd) and "ltx" in cmd[i + 1].lower():
            return "video"
    return "image"


def status() -> dict:
    """现在能不能出视频，一句话说清。界面首行和工具前置检查都读它。"""
    out = {"ok": False, "engine": ENGINE, "why": "", "kind": "", "port": 0,
           "running": False, "flavor": "", "busy": _LOCK.locked(),
           "missing": [], "files": {}, "job": _STATE["job"],
           "progress": dict(_STATE["progress"])}
    m = _manifest()
    if m is None:
        out["kind"] = "manifest"
        out["why"] = f"清单里没有 {ENGINE} 这台引擎"
        return out
    out["port"] = int(getattr(m, "port", 0) or 0)
    if not out["port"]:
        out["why"] = f"{ENGINE} 的清单没写端口，没法发请求"
        return out

    host = EngineHost.instance()
    out["running"] = bool(host.alive(ENGINE))
    out["flavor"] = flavor(host.cmdline(ENGINE)) if out["running"] else ""

    got = files()
    out["files"] = {k: (str(p) if p else "") for k, p in got.items()}
    out["missing"] = [k for k, p in got.items() if p is None]

    if out["running"] and out["flavor"] == "video":
        out["ok"] = True                       # 权重早加载好了，别再挑毛病
        return out

    # 引擎装没装、exe 在不在——借 13n 那套自检。**这条不能省**：
    # 打包产物里 `engines/` 只带 freedl junction、不带 sd-server 本体，
    # 少了这一步页面会显示「空闲（出片时自动起）」，点下去才炸
    # `RuntimeError: 没有可用的 server_path`。模型齐不齐是下一段的事，
    # 这里只看「能不能起得来」；ready 报 models 的（出图那套 H3）不归这条管。
    try:
        r = rd.check(ENGINE)
    except Exception as e:                     # noqa: BLE001
        r = {"ok": False, "kind": "engine",
             "why": f"引擎自检没跑起来（{type(e).__name__}）：{e}"}
    if not r.get("ok") and r.get("kind") in ("engine", "manifest"):
        out["kind"] = r["kind"]
        out["why"] = r["why"]
        return out

    if out["missing"]:
        out["kind"] = "models"
        out["why"] = ("出视频要的模型文件不全："
                      + "、".join(f"{_LABEL.get(k, k)}（{Path(VIDEO_FILES[k]).name}）"
                                 for k in out["missing"])
                      + "（放好后在引擎中心点「环境自检」会消掉这条）")
        return out
    out["ok"] = True
    if out["running"]:
        out["why"] = "引擎正用出图那套参数跑着，出视频时会自动重起成视频那套"
    return out


_LABEL = {"model": "主模型", "connectors": "connectors", "vae": "视频 VAE",
          "audio_vae": "音频 VAE", "llm": "文本编码器"}


@contextlib.contextmanager
def gpu_turn(keep: bool = False):
    """借卡：停掉大模型 → 保证 sd-server 用**视频那套**参数在跑 → yield → 收尾。

    跟出图共用同一张卡、同一个端口，所以：
      * 打图引擎正用出图那套跑着 → 停掉重起（不可能同时是两套）；
      * 收尾默认关掉引擎还显存，并把停过的大模型在后台拉回来（跟出图一致）。
    """
    st = status()
    if not st["ok"]:
        raise VideoError(st["why"] or "出视频引擎不可用")

    host = EngineHost.instance()

    # 参数不对就重起。**先看 argv 再看要不要停**：出图那套跑着时端口是通的，
    # 直接发 vid_gen 会得到「current model does not support vid_gen」这种绕弯的错。
    if host.alive(ENGINE) and flavor(host.cmdline(ENGINE)) != "video":
        host.stop(ENGINE)

    with _LOCK:
        paused: list = []
        for n in host.running():
            if n == ENGINE:
                continue
            mf = _manifest_of(n)
            if mf is not None and getattr(mf, "kind", "") == "llm":
                host.stop(n)
                paused.append(n)
        _STATE["paused"] = paused

        started = False
        if not host.alive(ENGINE):
            r = host.start(ENGINE, extra=argv_extra())
            if not _booted_ok(r):
                err = _booted_error(r) or "启动失败"
                _resume_async(paused)
                raise VideoError(f"出视频引擎起不来：{err}"[:400])
            started = True
            _STATE["flavor"] = "video"

        keep_now = bool(keep) and not paused
        try:
            yield {"paused": paused, "started": started, "kept": keep_now,
                   "keep_denied": bool(keep) and bool(paused)}
        finally:
            try:
                if not keep_now and host.alive(ENGINE):
                    host.stop(ENGINE)
                    _STATE["flavor"] = ""
            finally:
                _STATE["paused"] = []
                if paused:
                    _resume_async(paused)


def _manifest_of(name: str):
    try:
        return reg.Registry().load().get(name).manifest
    except Exception:                              # noqa: BLE001
        return None


def _booted_ok(r) -> bool:
    """`EngineHost.start` 回来的是 `supervisor.Booted`（dict 子类），统一走 dict 语义。"""
    if isinstance(r, dict):
        return bool(r.get("ok", True))
    return bool(getattr(r, "ok", True))


def _booted_error(r) -> str:
    if isinstance(r, dict):
        return str(r.get("error", "") or "")
    return str(getattr(r, "error", "") or "")


def _resume_async(names) -> None:
    """后台把大模型拉回来：片子先交付，不等它冷启动（跟出图一致）。"""
    if not names:
        return

    def run():
        host = EngineHost.instance()
        with _LOCK:
            for n in names:
                try:
                    host.start(n)
                except Exception:              # noqa: BLE001  silent-ok: 拉不回来只影响下一轮对话，片子已经交付了
                    pass

    threading.Thread(target=run, name="videogen-resume", daemon=True).start()


# ---------------------------------------------------------------- HTTP

def _req(path: str, payload: dict | None = None, timeout: float = 60.0,
         method: str = "GET") -> dict:
    url = _base() + path
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, body, {"Content-Type": "application/json"},
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:             # 服务在，但拒了这个请求
        text = ""
        try:
            text = e.read().decode("utf-8", "replace")[:400]
        except Exception:                           # noqa: BLE001  silent-ok: 连错误正文都读不出来时，状态码本身已经够判断
            pass
        raise VideoError(f"引擎回了 HTTP {e.code}：{text or e.reason}") from None
    except urllib.error.URLError as e:
        raise VideoError(f"连不上出视频引擎（{url}）：{getattr(e, 'reason', e)}") from None
    if not raw.strip():
        return {}
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        raise VideoError(f"引擎回的不是 JSON（前 200 字：{raw[:200]!r}）") from None


def _wait(job_id: str, timeout: float, on_progress) -> dict:
    """轮询作业直到出结果 / 报错 / 超时 / 被取消。返回作业对象。"""
    t0 = time.time()
    path = f"{API}/jobs/{job_id}"
    last_stage = ""
    while True:
        j = _req(path, timeout=60.0)
        pr = j.get("progress") or {}
        _STATE["progress"] = dict(pr)
        if on_progress is not None:
            try:
                on_progress(dict(pr), j.get("status", ""))
            except Exception:                       # noqa: BLE001  silent-ok: 界面回调出错不该把出片流程掐掉
                pass
        st = str(j.get("status", "") or "")
        stage = str(pr.get("stage", "") or "")
        if stage and stage != last_stage:
            last_stage = stage
        if st in ("completed", "failed", "cancelled", "canceled"):
            return j
        if _STATE["cancel"]:
            # 用户按了停：置一次标志、发一次取消。取消是让引擎自己收尾，不硬断进程——
            # 硬断会留下写了一半的文件，用户拿到的就是「打不开的 mp4」。
            _STATE["cancel"] = False
            if not j.get("cancel_requested"):
                try:
                    _req(f"{API}/jobs/{job_id}/cancel", {}, timeout=30.0, method="POST")
                except VideoError:                  # silent-ok: 取消请求失败就让它跑完，硬断进程代价更大
                    pass
        if time.time() - t0 > timeout:
            try:
                _req(f"{API}/jobs/{job_id}/cancel", {}, timeout=15.0, method="POST")
            except VideoError:                      # silent-ok: 超时收尾时取消失败，作业会在引擎里烂掉一条，不影响这次回话
                pass
            raise VideoError(f"等太久了（{int(timeout)}s 还没出片），已请求取消")
        time.sleep(POLL_STEP)


# ---------------------------------------------------------------- 出片

def generate(prompt: str, negative: str = "", width: int = 0, height: int = 0,
             frames: int = 0, fps: int = 0, steps: int = 0, cfg: float = 0.0,
             seed: int | None = None, fmt: str = "webm", name: str = "",
             keep_engine: bool = False, timeout: float = GEN_TIMEOUT,
             on_progress=None) -> dict:
    """出一段视频。**调用方不用管引擎起停**。

    `on_progress(progress_dict, status_str)` 每 0.6 秒被叫一次，界面拿它刷进度条。
    `fmt` 只认 webm / avi（引擎只给这两种「带声音的单文件」；webp 是动图不是视频）。
    """
    prompt = (prompt or "").strip()
    if not prompt:
        raise VideoError("提示词是空的：要拍什么？")
    fmt = (fmt or "webm").lower()
    if fmt not in ("webm", "avi"):
        raise VideoError(f"不认这种输出格式：{fmt}（只给 webm / avi）")

    w = int(width or _DEF["width"])
    h = int(height or _DEF["height"])
    fr = int(frames or _DEF["frames"])
    fp = int(fps or _DEF["fps"])
    st = int(steps or _DEF["steps"])
    cf = float(cfg or _DEF["cfg"])

    # 视频尺寸要能被 32 整除（LTX 的 patch 粒度），顺手对齐，别让引擎回 400 再猜
    w = max(64, (w // 32) * 32)
    h = max(64, (h // 32) * 32)

    t0 = time.time()
    _STATE.update({"job": "", "cancel": False, "progress": {}})
    with gpu_turn(keep=bool(keep_engine)) as turn:
        payload = {
            "prompt": prompt, "width": w, "height": h,
            "video_frames": fr, "fps": fp, "output_format": fmt,
            "sample_params": {"sample_steps": st, "txt_cfg": cf},
        }
        if negative.strip():
            payload["negative_prompt"] = negative.strip()
        if seed is not None:
            payload["seed"] = int(seed)
        got = _req(f"{API}/vid_gen", payload, timeout=120.0, method="POST")
        job_id = str(got.get("id", "") or "")
        if not job_id:
            raise VideoError(f"引擎没给作业号（回的是：{str(got)[:200]}）")
        _STATE["job"] = job_id
        j = _wait(job_id, timeout, on_progress)
        _STATE["job"] = ""

    if str(j.get("status")) not in ("completed",):
        err = str(j.get("error") or "").strip()
        if str(j.get("status")) in ("cancelled", "canceled") or j.get("cancel_requested"):
            raise VideoError("已停下（没出片）")
        raise VideoError(f"作业没成（{j.get('status')}）：{err or '引擎没给原因'}")

    res = j.get("result") or {}
    b64 = str(res.get("b64_json") or "")
    if not b64:
        raise VideoError("引擎说成了，但没给片子（result 里没有 b64_json）")
    try:
        raw = base64.b64decode(b64)
    except Exception:                               # noqa: BLE001
        raise VideoError("引擎给的片子不是合法 base64，八成是半截响应") from None

    stamp = time.strftime("%Y%m%d-%H%M%S")
    stem = (name or "").strip() or f"vid-{stamp}"
    path = out_dir() / f"{stem}.{fmt}"
    path.write_bytes(raw)

    took = round(time.time() - t0, 1)
    return {"ok": True, "path": str(path), "bytes": len(raw), "w": w, "h": h,
            "frames": int(res.get("frame_count") or fr), "fps": int(res.get("fps") or fp),
            "steps": st, "cfg": cf, "fmt": fmt, "engine": ENGINE, "seconds": took,
            "seed": seed, "job": job_id, "audio": True,
            "paused": turn["paused"], "kept": turn.get("kept", False),
            "keep_denied": turn.get("keep_denied", False)}


def cancel() -> bool:
    """请求停掉正在跑的那条。**幂等**：没在跑就返回 False，不报错。

    只置标志，**不在这儿发请求**：真正发取消的是轮询那一处（同一条作业只发一次）。
    两处都发就成了发两遍，引擎那边会回一次 404。
    """
    job = _STATE.get("job") or ""
    if not job:
        return False
    _STATE["cancel"] = True
    return True


if __name__ == "__main__":                         # 手工排查：python -m core.videogen 提示词
    import sys
    print(json.dumps(status(), ensure_ascii=False, indent=1))
    if len(sys.argv) > 1:
        def _p(pr, st):
            done, total = pr.get("completed"), pr.get("total")
            print(f"[{st}] {pr.get('stage')} {done}/{total}", flush=True)
        print(json.dumps(generate(" ".join(sys.argv[1:]), on_progress=_p),
                         ensure_ascii=False, indent=1))
