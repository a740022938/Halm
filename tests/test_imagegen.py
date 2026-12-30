"""出图链路（core/imagegen.py + core/tools/media/genimg.py）的硬规矩。

**不真起引擎、不真出图**：这里只钉住「参数怎么归一、卡怎么轮转、回执说什么、错在哪停」。
真出图的验证在 `scripts/shots/shot_genimg.py`（首张要 170 秒，不进回归）。

这一刀替掉的是旧 `tools/image/imagegen.py`（起 `D:\\AI-Models\\sd-shell` 的子进程）。
它已经被删：出图现在归壳自己——`sd-server` 常驻引擎 + 单卡轮转，不依赖外部目录。
"""
from __future__ import annotations

import base64
import contextlib
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import imagegen                       # noqa: E402
from core.tools._framework.loader import load_builtin      # noqa: E402
from core.tools._framework import registry                   # noqa: E402
from core.tools.media import genimg                          # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}   {extra}")


def png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def turn_ctx(paused=(), started=True):
    @contextlib.contextmanager
    def ctx(*a, **k):
        yield {"paused": list(paused), "started": started}
    return ctx()


def fake_manifest(name):
    m = mock.Mock()
    m.kind = "llm" if name == "llama-server" else "image"
    m.port = 8686 if name == "llama-server" else 8188
    m.params = []
    return m


def gen_with(tmp: str, post, **kw) -> dict:
    with mock.patch.object(imagegen, "_out_dir", lambda: Path(tmp)), \
            mock.patch.object(imagegen, "_post", post), \
            mock.patch.object(imagegen, "gpu_turn", lambda *a, **k2: turn_ctx()):
        return imagegen.generate(**kw)


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="gen-")

    print("— 注册：老外部插件位已退场，内置的接手 —")
    load_builtin()
    t = registry.REGISTRY.get("image_generate")
    ok(t is not None, "image_generate 已注册")
    ok(t is not None and t.func.__module__ == "core.tools.media.genimg",
       "注册的是内置那一份（不是 tools/ 下的插件）",
       getattr(getattr(t, "func", None), "__module__", ""))
    ok(not any((ROOT / "tools" / "image").glob("*.py")), "旧 tools/image 已删（不留 .py）")
    ok(t is not None and t.mode == "write", "write 档（本域 caps 含 write）")

    print("— 参数归一：0 就听引擎的，给了就听请求的 —")
    post = mock.Mock(return_value={"images": [b64(png_bytes())]})
    res = gen_with(tmp, post, prompt="一颗苹果")
    sent = post.call_args[0][1]
    ok((res["w"], res["h"]) == (512, 512), "默认尺寸来自 manifest", (res["w"], res["h"]))
    ok(sent["steps"] == 4, "默认 4 步（H3 蒸馏版）", sent.get("steps"))
    ok("seed" not in sent, "没给种子就不传（让引擎随机）")

    post = mock.Mock(return_value={"images": [b64(png_bytes())]})
    res = gen_with(tmp, post, prompt="横图", width=768, height=432, steps=6, cfg=2.5)
    sent = post.call_args[0][1]
    ok((res["w"], res["h"]) == (768, 432), "请求级宽高生效", (res["w"], res["h"]))
    ok(sent["cfg_scale"] == 2.5 and sent["steps"] == 6, "cfg/步数按请求走", sent)

    print("— 多张：种子要岔开，文件不能互相盖 —")
    post = mock.Mock(return_value={"images": [b64(png_bytes())]})
    res = gen_with(tmp, post, prompt="三张", seed=7, count=3)
    seeds = [c[0][1]["seed"] for c in post.call_args_list]
    ok(seeds == [7, 8, 9], "同一次连出，种子逐个 +1", seeds)
    names = [Path(p).name for p in res["paths"]]
    ok(len(names) == len(set(names)) == 3, "三张落在三个文件上", names)
    ok(all(Path(p).is_file() for p in res["paths"]), "文件真的写下去了")

    print("— 图怎么解：base64 / data-url / 坏数据 —")
    raw = png_bytes()
    ok(imagegen._one_image({"images": [b64(raw)]}) == raw, "裸 base64 解得开")
    ok(imagegen._one_image({"images": ["data:image/png;base64," + b64(raw)]}) == raw,
       "data-url 前缀被剥掉")
    for bad in ({"images": []}, {"images": ["@@@not base64@@@"]}):
        try:
            imagegen._one_image(bad)
            ok(False, f"坏数据应报错 {bad}")
        except imagegen.ImageError:
            ok(True, "坏数据报 ImageError（不写半截文件）")

    print("— 空提示词：起引擎之前就拦住 —")
    turn = mock.Mock(side_effect=lambda *a, **k: turn_ctx())
    with mock.patch.object(imagegen, "gpu_turn", turn):
        try:
            imagegen.generate("   ")
            ok(False, "空提示词应报错")
        except imagegen.ImageError:
            ok(True, "空提示词报 ImageError")
    ok(turn.call_count == 0, "空提示词时一次都没去碰引擎", turn.call_count)

    print("— 单卡轮转：停大模型 → 起出图 → 出完关掉 → 拉回大模型 —")
    # 引擎"在不在跑"要跟着 start/stop 真变化，否则测不到「出完把引擎关掉」这一刀
    running = {"sd-server": False, "boot_ok": True}
    host = mock.Mock()

    def _alive(name):
        return bool(running.get(name, False))

    def _start(name):
        if name == "sd-server":
            if not running["boot_ok"]:
                return {"ok": False, "error": "退出码 1"}
            running[name] = True
        return {"ok": True}

    def _stop(name):
        running[name] = False

    host.alive.side_effect = _alive
    host.start.side_effect = _start
    host.stop.side_effect = _stop
    host.running.side_effect = lambda: [n for n in ("llama-server", "sd-server") if running.get(n)]
    resumed = []

    def _record_resume(names, lock_held=False):
        resumed.append(list(names))
        return [{"name": n, "ok": True, "error": ""} for n in names]

    patches = [
        mock.patch.object(imagegen.EngineHost, "instance", classmethod(lambda cls: host)),
        mock.patch.object(imagegen, "manifest", fake_manifest),
        mock.patch.object(imagegen, "_resume_async", lambda names: resumed.append(list(names))),
        mock.patch.object(imagegen, "_resume", _record_resume),
    ]
    for p in patches:
        p.start()
    try:
        # llm 在跑，出图引擎不在
        running["llama-server"] = True
        with imagegen.gpu_turn("sd-server") as info:
            ok(info["paused"] == ["llama-server"], "进临界区前把 llm 停了", info["paused"])
            ok(running["sd-server"] is True, "临界区里出图引擎在跑")
        ok(running["sd-server"] is False, "出完把出图引擎关了（显存还回去）")
        ok(running["llama-server"] is False, "llm 此刻是真停的（后台线程才拉）")
        ok(resumed == [["llama-server"]], "出完把 llm 丢给后台拉回", resumed)

        resumed.clear()
        running["llama-server"] = True
        try:
            with imagegen.gpu_turn("sd-server"):
                raise RuntimeError("出图炸了")
        except RuntimeError:
            pass
        ok(resumed == [["llama-server"]], "出图中途报错，llm 照样拉回来", resumed)

        resumed.clear()
        running["llama-server"] = True
        running["boot_ok"] = False
        try:
            with imagegen.gpu_turn("sd-server"):
                pass
            ok(False, "引擎起不来应报错")
        except imagegen.ImageError as e:
            ok("退出码 1" in str(e), "引擎起不来说明原因", str(e)[:60])
        ok(resumed == [["llama-server"]],
           "引擎起不来也把 llm 还回去（同步拉，不等后台）", resumed)

        running["boot_ok"] = True
        running["sd-server"] = True
        host.start.reset_mock()
        with imagegen.gpu_turn("sd-server"):
            pass
        ok(("sd-server" not in [c[0][0] for c in host.start.call_args_list]),
           "引擎已在跑就不重复起")

        # 「留着引擎」这条得分开验：有大模型要拉回时不许留（一张卡装不下两个），
        # 没有大模型时才真留——不然下一张还要再等 170 秒加载。
        running["llama-server"] = True
        running["sd-server"] = False
        resumed.clear()
        with imagegen.gpu_turn("sd-server", keep=True) as info:
            ok(info["kept"] is False and info["keep_denied"] is True,
               "有大模型要拉回时，keep 被否掉", info)
        ok(running["sd-server"] is False, "否掉 keep 时引擎照样关")

        running["llama-server"] = False
        running["sd-server"] = False
        with imagegen.gpu_turn("sd-server", keep=True) as info:
            ok(info["kept"] is True, "没大模型要拉回时，keep 真留下引擎", info)
        ok(running["sd-server"] is True, "引擎留着（下一张不用重新加载）")
    finally:
        for p in patches:
            p.stop()

    print("— 状态：说得出「为什么不能出图」 —")
    with mock.patch.object(imagegen, "manifest", lambda name="": None):
        st = imagegen.status()
    ok(not st["ok"] and "没有 sd-server" in st["why"], "没装就直说没装", st["why"])
    m = mock.Mock(kind="image", port=0, params=[])
    with mock.patch.object(imagegen, "manifest", lambda name="": m):
        st = imagegen.status()
    ok(not st["ok"] and "端口" in st["why"], "没端口也算不能出", st["why"])

    # 孤儿引擎：宿主不知道它，但端口占着（上次壳被强杀留下的）——要说出来，
    # 不能说「能出图」然后绑不上端口、或者默认它没占显存。
    m2 = mock.Mock(kind="image", port=8189, params=[])
    host_free = mock.Mock()
    host_free.alive.return_value = False
    with mock.patch.object(imagegen, "manifest", lambda name="": m2), \
            mock.patch.object(imagegen, "_listening", lambda p, timeout=0.35: True), \
            mock.patch.object(imagegen.EngineHost, "instance", classmethod(lambda cls: host_free)):
        st = imagegen.status()
    ok(not st["ok"] and st["stray"] is True, "端口被孤儿占着要认出来", st)
    ok("占着" in st["why"] and "显存" in st["why"], "并且说清后果（大模型起不来）", st["why"])
    with mock.patch.object(imagegen, "manifest", lambda name="": m2), \
            mock.patch.object(imagegen, "_listening", lambda p, timeout=0.35: False), \
            mock.patch.object(imagegen.ready, "check",
                              lambda *a, **k: {"ok": True, "why": "", "kind": "",
                                               "files": [], "missing": [],
                                               "missing_text": ""}), \
            mock.patch.object(imagegen.EngineHost, "instance", classmethod(lambda cls: host_free)):
        st = imagegen.status()
    ok(st["ok"] and st["stray"] is False, "端口没人听就算正常", st)

    # 13n：引擎装了、端口也通，但模型缺一个——sd-server 是「起得快、权重首次请求才加载」，
    # 这种缺口以前只在出图那一刻炸，且报的是引擎自己的 400，最容易被当成「壳坏了」。
    gap = {"ok": False, "why": "sd-server 缺 1 个模型文件：VAE（h3-vae.safetensors）",
           "kind": "models", "files": [], "missing": [], "missing_text": "VAE（h3-vae.safetensors）"}
    with mock.patch.object(imagegen, "manifest", lambda name="": m2), \
            mock.patch.object(imagegen, "_listening", lambda p, timeout=0.35: False), \
            mock.patch.object(imagegen.ready, "check", lambda *a, **k: gap), \
            mock.patch.object(imagegen.EngineHost, "instance", classmethod(lambda cls: host_free)):
        st = imagegen.status()
    ok(not st["ok"] and st["kind"] == "models", "缺模型时不许说能出图", st)
    ok("VAE" in st["why"], "并且点名缺哪个", st["why"])
    ok(st["ready"] is gap, "原始自检结果也带出去给界面用")

    # 引擎在跑就不用再扫目录挑毛病：权重早加载过了
    host_up = mock.Mock()
    host_up.alive.return_value = True
    called = []
    with mock.patch.object(imagegen, "manifest", lambda name="": m2), \
            mock.patch.object(imagegen.ready, "check",
                              lambda *a, **k: called.append(1) or gap), \
            mock.patch.object(imagegen.EngineHost, "instance", classmethod(lambda cls: host_up)):
        st = imagegen.status()
    ok(st["ok"] and not called, "在跑就直接算能出图，不再扫目录", st)

    print("— 回执：产物标记 + 为什么慢 + 卡去哪了 —")
    fake = {"ok": True, "paths": ["C:/x/a.png", "C:/x/a-2.png"], "count": 2,
            "w": 512, "h": 512, "steps": 4, "cfg": 1.0, "engine": "sd-server",
            "seconds": 172.0, "paused": ["llama-server"], "kept": False, "keep_denied": True}
    with mock.patch.object(imagegen, "status", lambda **k: {"ok": True, "why": ""}), \
            mock.patch.object(imagegen, "generate", lambda *a, **k: fake), \
            mock.patch("core.tools.media.genimg.os.path.getsize", lambda p: 1000):
        out = genimg.image_generate("苹果", count=2)
    arts = [ln[8:] for ln in out.splitlines() if ln.startswith("__ART__ ")]
    ok(arts == ["C:/x/a.png", "C:/x/a-2.png"], "两张都出了产物行", arts)
    ok("首次加载权重" in out, "慢的时候说清是首加载")
    ok("llama-server" in out, "交代大模型被停过、已拉回")
    ok("512×512" in out, "回执写明尺寸")

    with mock.patch.object(imagegen, "status", lambda **k: {"ok": False, "why": "没装"}):
        ok("出不了图" in genimg.image_generate("苹果"), "引擎不可用给人话，不抛栈")

    def boom(*a, **k):
        raise imagegen.ImageError("连不上出图引擎")
    with mock.patch.object(imagegen, "status", lambda **k: {"ok": True, "why": ""}), \
            mock.patch.object(imagegen, "generate", boom):
        out = genimg.image_generate("苹果")
    ok("连不上出图引擎" in out and "__ART__" not in out, "失败回一句人话、不出产物行", out[:60])

    print(f"\n{PASS} 过 / {FAIL} 挂")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
