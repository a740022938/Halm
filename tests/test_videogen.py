"""出视频（S7m-2c-13o）：参数覆盖、两套参数辨识、模型定位、作业轮询与取消。

一律打桩，**不碰真显卡、不发真请求**：这条链路的真实验证在打包版上手工做过
（512×320×25 帧 ≈ 2 分钟一条，见施工日志）。这里守住的是「会不会说错话」：
同一台 sd-server 被两套参数复用，最怕的就是分不清现在跑的是哪一套。

验这些：
    1. `params.override_args`：同名键整段换掉、新键追加、裸值不吞、`-1`/`0.5`/路径不当键；
    2. `videogen.flavor`：带 `--embeddings-connectors` 或 `-m ...ltx...` 认成视频那套，
       其余认成出图那套，没起是空；
    3. 模型定位：按「模型根 + 相对路径」找，缺哪个点名哪个；
    4. `status`：清单没这台 / 模型缺 / 在跑但是出图那套 → 三种话不一样；
    5. 作业轮询：completed 拿结果、failed 带原因、取消只发一次、超时会请求取消；
    6. `generate` 端到端（全打桩）：尺寸对齐 32、产物落盘、回执里带音轨和耗时。
"""
import contextlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine import params as pm                     # noqa: E402
from core import videogen as vg                                 # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="halm_vid_"))


# ---- 1. override_args ----
print("— 启动参数覆盖：换掉出图那套 —")
t = ["--listen-ip", "127.0.0.1", "--listen-port", "8188",
     "-m", "h3.gguf", "--vae", "h3vae.safetensors", "--llm", "qwen.gguf",
     "--steps", "4", "--max-vram", "11"]
got = pm.override_args(t, ["-m", "ltx.gguf", "--steps", "8"])
chk("同名键换成视频的", got[got.index("-m") + 1] == "ltx.gguf", str(got))
chk("旧值不留（h3.gguf 不在）", "h3.gguf" not in got)
chk("步数也换了", got[got.index("--steps") + 1] == "8")
chk("没提的键原样留着（--vae/--llm/--max-vram）",
    "h3vae.safetensors" in got and "qwen.gguf" in got and "11" in got)
chk("监听地址一个字不动", got[:4] == t[:4], str(got[:4]))

got = pm.override_args(t, ["--embeddings-connectors", "c.safetensors", "--audio-vae", "a.safetensors"])
chk("新键追加在后面", got[-4:] == ["--embeddings-connectors", "c.safetensors",
                                  "--audio-vae", "a.safetensors"], str(got[-4:]))
chk("追加不影响原有项数以外的内容", "--max-vram" in got and got.count("-m") == 1)

chk("空 extra 原样返回", pm.override_args(t, []) == t)
chk("空 tail 只放 extra", pm.override_args([], ["-m", "x"]) == ["-m", "x"])

got = pm.override_args(["--seed", "7"], ["--seed", "-1"])
chk("负值不会被当成参数名", got == ["--seed", "-1"], str(got))
got = pm.override_args(["--cfg", "4"], ["--cfg", "0.5"])
chk("小数也不会", got == ["--cfg", "0.5"], str(got))
got = pm.override_args([], ["C:\\a b\\x.gguf"])
chk("裸词原样追加", got == ["C:\\a b\\x.gguf"], str(got))
got = pm.override_args(["-m", "a.gguf"], ["-m", "b.gguf", "c.safetensors"])
chk("键后多个值都跟着走", got == ["-m", "b.gguf", "c.safetensors"], str(got))


# ---- 2. flavor ----
print("— 在跑的是哪一套 —")
chk("没起 → 空", vg.flavor([]) == "")
chk("带 connectors → 视频", vg.flavor(["sd-server.exe", "-m", "x.gguf",
                                       "--embeddings-connectors", "c.safetensors"]) == "video")
chk("= 写法也认", vg.flavor(["sd-server.exe", "--embeddings-connectors=c.safetensors"]) == "video")
chk("模型名带 ltx 也认", vg.flavor(["sd-server.exe", "-m", "D:\\m\\LTX-2.3.gguf"]) == "video")
chk("出图那套 → image", vg.flavor(["sd-server.exe", "-m", "minimax_h3_image.gguf",
                                  "--vae", "v.safetensors"]) == "image")


# ---- 3/4. 模型定位与 status ----
print("— 模型找得到吗、缺了怎么说 —")
MODELS = TMP / "models"
for rel in vg.VIDEO_FILES.values():
    p = MODELS / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * 64)

_roots_backup = vg.md.roots
vg.md.roots = lambda cfg=None: [MODELS]
try:
    got = vg.files()
    chk("五件全找到", all(p is not None for p in got.values()), str(list(got)))
    chk("missing 为空", vg.missing() == [])
    ex = vg.argv_extra()
    chk("argv 里带 -m 和四个附件参数",
        "-m" in ex and "--embeddings-connectors" in ex and "--vae" in ex
        and "--audio-vae" in ex and "--llm" in ex, str(ex))
    chk("路径是绝对路径", all(str(MODELS) in a for a in ex if a not in ("-m", "--embeddings-connectors",
                                                                     "--vae", "--audio-vae", "--llm")),
        str(ex))

    # 缺一件
    (MODELS / vg.VIDEO_FILES["audio_vae"]).unlink()
    chk("缺音频 VAE 时点名", vg.missing() == ["audio_vae"], str(vg.missing()))
    try:
        vg.argv_extra()
        chk("缺文件时 argv_extra 要报错", False)
    except vg.VideoError as e:
        chk("缺文件时 argv_extra 报错并点名", "audio_vae" in str(e), str(e))
finally:
    vg.md.roots = _roots_backup


class _FakeManifest:
    port = 8188
    label = "本地出图"


class _FakeHost:
    def __init__(self, alive=False, cmd=()):
        self._alive = alive
        self._cmd = list(cmd)

    def alive(self, name):
        return self._alive

    def cmdline(self, name):
        return self._cmd


_host_backup = vg.EngineHost
_manifest_backup = vg._manifest
_rd_backup = vg.rd


class _FakeReady:
    """13n 那套自检的替身：默认「引擎就位」。"""

    verdict = {"ok": True, "kind": "", "why": ""}

    @classmethod
    def check(cls, name):
        return dict(cls.verdict)


vg.rd = _FakeReady
vg._manifest = lambda: _FakeManifest()
try:
    vg.EngineHost = type("H", (), {"instance": staticmethod(lambda: _FakeHost())})
    vg.md.roots = lambda cfg=None: [MODELS]
    st = vg.status()
    chk("模型缺 → kind=models", st["kind"] == "models", st["kind"])
    chk("点名到标签和文件名", "音频 VAE" in st["why"] and "audio_vae" in st["why"], st["why"])
    chk("不糊地说「出不了」", st["why"].startswith("出视频要的模型文件不全"), st["why"])

    # 补齐 → 空闲可出
    p = MODELS / vg.VIDEO_FILES["audio_vae"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * 64)
    st = vg.status()
    chk("补齐且没在跑 → ok", st["ok"] and st["flavor"] == "", str(st["flavor"]))

    # 在跑，但是出图那套
    vg.EngineHost = type("H", (), {"instance": staticmethod(
        lambda: _FakeHost(True, ["sd-server.exe", "-m", "h3.gguf"]))})
    st = vg.status()
    chk("在跑出图那套 → ok 但要说明会重起",
        st["ok"] and st["flavor"] == "image" and "重起" in st["why"], st["why"])

    # 在跑就是视频那套
    vg.EngineHost = type("H", (), {"instance": staticmethod(
        lambda: _FakeHost(True, ["sd-server.exe", "--embeddings-connectors", "c"]))})
    st = vg.status()
    chk("在跑视频那套 → ok 且不多话", st["ok"] and st["flavor"] == "video" and st["why"] == "",
        st["why"])

    # 清单里没这台
    vg.EngineHost = type("H", (), {"instance": staticmethod(lambda: _FakeHost())})
    vg._manifest = lambda: None
    st = vg.status()
    chk("清单没这台 → kind=manifest", st["kind"] == "manifest", st["why"])

    # 引擎 exe 不在（打包版不带引擎本体）——**这一条是本轮打包验收抓出来的**：
    # 模型齐、端口空，页面原来会说「空闲（出片时自动起）」，点下去才炸 server_path。
    vg._manifest = lambda: _FakeManifest()
    _FakeReady.verdict = {"ok": False, "kind": "engine",
                          "why": "sd-server 解压不完整：找不到 exe（去引擎中心装一次）"}
    st = vg.status()
    chk("引擎没装 → kind=engine", st["kind"] == "engine", st["kind"])
    chk("说的是引擎的事、不是模型的事", "解压不完整" in st["why"], st["why"])
    chk("不冒充能出片", st["ok"] is False)

    # ready 报的是「出图那套的模型缺」→ 不归视频管，不该拦
    _FakeReady.verdict = {"ok": False, "kind": "models",
                          "why": "缺 VAE（minimax_h3_image_vae_fp16.safetensors）"}
    st = vg.status()
    chk("出图模型缺不该拦视频", st["ok"] is True, st["why"])
    _FakeReady.verdict = {"ok": True, "kind": "", "why": ""}
finally:
    vg.EngineHost = _host_backup
    vg._manifest = _manifest_backup
    vg.rd = _rd_backup
    vg.md.roots = _roots_backup


# ---- 5. 作业轮询 ----
print("— 作业轮询：成、败、取消、超时 —")
_seq = []
_cancels = []


def _fake_req(path, payload=None, timeout=60.0, method="GET"):
    if path.endswith("/cancel"):
        _cancels.append(path)
        return {}
    item = _seq.pop(0)
    if isinstance(item, Exception):
        raise item
    return item


_req_backup = vg._req
vg._req = _fake_req
try:
    _seq = [{"status": "queued", "progress": {"stage": "queued"}},
            {"status": "completed", "progress": {"stage": "encoding"},
             "result": {"b64_json": "AA=="}}]
    seen = []
    j = vg._wait("job_1", 10.0, lambda pr, st: seen.append((pr.get("stage"), st)))
    chk("拿到 completed", j["status"] == "completed")
    chk("进度回调收到了", [s for s, _ in seen] == ["queued", "encoding"], str(seen))

    _seq = [{"status": "failed", "error": "out of memory", "progress": {}}]
    j = vg._wait("job_2", 10.0, None)
    chk("failed 原样回给调用方", j["status"] == "failed" and "out of memory" in j["error"])

    _seq = [{"status": "generating", "progress": {"stage": "sampling"}},
            {"status": "generating", "progress": {"stage": "sampling"}, "cancel_requested": True},
            {"status": "cancelled", "progress": {}}]
    _cancels.clear()
    vg._STATE["cancel"] = True
    j = vg._wait("job_3", 10.0, None)
    chk("取消只发一次", len(_cancels) == 1, str(_cancels))
    chk("取消了就说 cancelled", j["status"] == "cancelled")
    chk("标志位已清", vg._STATE["cancel"] is False)

    _seq = [{"status": "generating", "progress": {"stage": "sampling"}}] * 4
    try:
        vg._wait("job_4", 0.5, None)
        chk("超时要报错", False)
    except vg.VideoError as e:
        chk("超时会请求取消并说清", "等太久" in str(e), str(e))
finally:
    vg._req = _req_backup
    vg._STATE["cancel"] = False


# ---- 6. generate 端到端（全打桩） ----
print("— 出一段（全打桩） —")
out = TMP / "videos"
out.mkdir(parents=True, exist_ok=True)
_sent = {}


@contextlib.contextmanager
def _fake_turn(keep=False):
    yield {"paused": ["llama-server"], "started": True, "kept": bool(keep), "keep_denied": False}


def _req2(path, payload=None, timeout=60.0, method="GET"):
    if payload is not None and path.endswith("/vid_gen"):
        _sent.update(payload)
        return {"id": "job_9", "status": "queued"}
    if "/jobs/" in path:
        return {"status": "completed", "progress": {"stage": "encoding"},
                "result": {"b64_json": "UklGRg==", "frame_count": 25, "fps": 24}}
    return {}


_b = (vg.gpu_turn, vg._req, vg.out_dir)
vg.gpu_turn = _fake_turn
vg._req = _req2
vg.out_dir = lambda: out
try:
    res = vg.generate("一颗苹果", width=500, height=300, frames=25, fps=24, steps=8, seed=7)
    chk("宽对齐到 32", _sent.get("width") == 480, str(_sent.get("width")))
    chk("高对齐到 32", _sent.get("height") == 288, str(_sent.get("height")))
    chk("帧数/fps 传对了", _sent.get("video_frames") == 25 and _sent.get("fps") == 24)
    chk("步数在 sample_params 里", (_sent.get("sample_params") or {}).get("sample_steps") == 8)
    chk("种子传了", _sent.get("seed") == 7)
    chk("产物落盘", Path(res["path"]).is_file(), res["path"])
    chk("回执说带音轨", res["audio"] is True)
    chk("回执里有帧数和耗时", res["frames"] == 25 and res["seconds"] >= 0)
    chk("停过大模型的名单带出去", res["paused"] == ["llama-server"], str(res["paused"]))

    try:
        vg.generate("   ")
        chk("空提示词要拦", False)
    except vg.VideoError as e:
        chk("空提示词拦住了", "空的" in str(e), str(e))
    try:
        vg.generate("x", fmt="gif")
        chk("怪格式要拦", False)
    except vg.VideoError as e:
        chk("怪格式拦住了", "不认" in str(e), str(e))
finally:
    vg.gpu_turn, vg._req, vg.out_dir = _b


# ---- 收尾 ----
fails = checks.count(False)
print(f"\n{len(checks) - fails}/{len(checks)} 通过")
sys.exit(1 if fails else 0)
