"""麦克风听写测试：listen / listen_devices。

真开麦克风会依赖「当时有没有人说话」，测试里不能这么干。所以：
- 录音层（core/mic.py）用一个假 sounddevice 喂确定的波形，核 VAD 什么时候收手、
  静音时会不会干等、到上限会不会截断、wav 是不是 16k 单声道；
- 工具层把 mic.record 与 asr.text_of_wav 换成确定结果，核回执话术、临时音频删没删；
- 设备列表与「没装依赖」的兜底走真代码。
"""
from __future__ import annotations

import os
import sys
import types
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


class FakeStream:
    """假麦克风：按脚本吐块。loud 里的块是中气十足的 3000，其余是安静的 3。"""

    def __init__(self, script):
        self.script = script
        self.i = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        import numpy as np
        if self.i < len(self.script):
            loud = self.script[self.i]
            self.i += 1
        else:
            loud = False                       # 脚本走完就一直安静下去
        val = 3000 if loud else 3
        return np.full((n, 1), val, dtype="int16"), False


def fake_sd(script, fail=False):
    m = types.ModuleType("sounddevice")

    class InputStream:
        def __init__(self, **kw):
            if fail:
                raise OSError("没有可用的输入设备")
            self.kw = kw
            self._s = FakeStream(script)

        def __enter__(self):
            return self._s.__enter__()

        def __exit__(self, *a):
            return False

    m.InputStream = InputStream
    m.query_devices = lambda: [
        {"name": "麦克风（假）", "max_input_channels": 2, "max_output_channels": 0},
        {"name": "扬声器（假）", "max_input_channels": 0, "max_output_channels": 2},
    ]
    return m


def main():
    from core import asr, mic
    from core.tools._framework import loader, registry
    from core.toolnames import ZH

    loader.load_builtin()
    print("1. 登记接线")
    for name, zh, mode in (("listen", "听我说", "read"),
                           ("listen_devices", "看麦克风", "read")):
        t = registry.REGISTRY.get(name)
        check(f"{name} 已登记", t is not None)
        check(f"{name} 走 read 档", getattr(t, "mode", "") == mode, getattr(t, "mode", ""))
        check(f"{name} 挂在音视频组", getattr(t, "group", "") == "av", getattr(t, "group", ""))
        check(f"{name} 有中文名", ZH.get(name) == zh, ZH.get(name))

    print("2. 录音层：说完自己收手")
    real_sd = sys.modules.get("sounddevice")
    sys.modules["sounddevice"] = fake_sd([False] * 3 + [True] * 10 + [False] * 20)
    try:
        r = mic.record(max_seconds=20)
        check("开口 + 停顿 → 正常收手", r["reason"] == "ok", r)
        check("说话时长约 1 秒", abs(r["speech"] - 1.0) <= 0.15, r["speech"])
        check("录到的总长 = 说话 + 停顿后收手那段", 2.0 <= r["seconds"] <= 2.6, r["seconds"])
        p = Path(r["path"])
        with wave.open(str(p)) as w:
            check("wav 是 16k 单声道 16bit",
                  (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2),
                  (w.getframerate(), w.getnchannels(), w.getsampwidth()))
            check("wav 长度与报的秒数对得上",
                  abs(w.getnframes() / 16000 - r["seconds"]) < 0.15, w.getnframes())
        p.unlink()
    finally:
        if real_sd is None:
            sys.modules.pop("sounddevice", None)
        else:
            sys.modules["sounddevice"] = real_sd

    print("3. 录音层：一直没人说话、到上限、设备报错")
    sys.modules["sounddevice"] = fake_sd([False] * 100)
    try:
        r = mic.record(max_seconds=20)
        check("没人开口 → 六秒就放弃，不干等", r["reason"] == "silent", r["reason"])
        check("放弃时没录满上限", r["seconds"] <= 6.2, r["seconds"])
        Path(r["path"]).unlink()
    finally:
        sys.modules.pop("sounddevice", None)

    sys.modules["sounddevice"] = fake_sd([False] * 3 + [True] * 100)
    try:
        r = mic.record(max_seconds=2)
        check("一直在说 → 到上限截断", r["reason"] == "capped", r["reason"])
        check("截断不超过上限", r["seconds"] <= 2.1, r["seconds"])
        Path(r["path"]).unlink()
    finally:
        sys.modules.pop("sounddevice", None)

    sys.modules["sounddevice"] = fake_sd([], fail=True)
    try:
        r = mic.record(max_seconds=5)
        check("设备打不开 → reason=error 并带人话",
              r["reason"] == "error" and "麦克风" in r.get("error", ""), r.get("error"))
        check("出错时不留空文件", not r["path"] or not Path(r["path"]).exists(), r["path"])
    finally:
        sys.modules.pop("sounddevice", None)

    print("4. 工具层：回执话术与临时音频")
    calls = {}

    def fake_record(max_seconds=20.0, device=None):
        calls["max"] = max_seconds
        calls["dev"] = device
        tmp = Path(ROOT) / "work" / "fake-mic.wav"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 16000)
        return {"path": str(tmp), "seconds": 1.0, "speech": 0.8, "peak": 900.0,
                "reason": "ok"}

    real_record, real_text = mic.record, asr.text_of_wav
    mic.record = fake_record
    asr.text_of_wav = lambda p: {"text": "把这句话打出来", "took": 0.4,
                                 "noise": 0, "seconds": 1.0, "hard": 0}
    try:
        r = registry.REGISTRY["listen"].func()
        check("认出的话原样回来", "把这句话打出来" in r, r[:120])
        check("回执标了麦克风来源", "麦克风" in r, r[:60])
        check("临时音频用完就删", not Path(ROOT, "work", "fake-mic.wav").exists())
        r2 = registry.REGISTRY["listen"].func(max_seconds=5, device=2)
        check("参数传到录音层", calls["max"] == 5 and calls["dev"] == 2, calls)
        r3 = registry.REGISTRY["listen"].func(device=0)
        check("device=0 当有效设备传下去", calls["dev"] == 0, calls["dev"])

        asr.text_of_wav = lambda p: {"text": "", "took": 0.3, "noise": 1,
                                     "seconds": 1.0, "hard": 0}
        r4 = registry.REGISTRY["listen"].func()
        check("只有环境噪声时说没认出人话", "没认出人话" in r4, r4[:80])

        mic.record = lambda max_seconds=20.0, device=None: {
            "path": "", "seconds": 6.0, "speech": 0.0, "peak": 2.0, "reason": "silent"}
        r5 = registry.REGISTRY["listen"].func()
        check("一直没说话 → 提示查静音/换设备", "没听到人说话" in r5 and "静音" in r5, r5[:100])

        mic.record = lambda max_seconds=20.0, device=None: {
            "path": "", "seconds": 0.0, "speech": 0.0, "peak": 0.0,
            "reason": "error", "error": "录音失败：OSError: 没有设备"}
        r6 = registry.REGISTRY["listen"].func()
        check("设备错 → 把原话递回去", "没有设备" in r6, r6[:80])
    finally:
        mic.record, asr.text_of_wav = real_record, real_text

    print("5. 设备列表与缺依赖兜底")
    r = registry.REGISTRY["listen_devices"].func()
    check("设备列表要么给人话要么给清单",
          "录音设备" in r or "没列出" in r or "没装" in r, r[:80])
    if "录音设备" in r:
        check("清单里带序号", "#" in r, r[:80])
        check("说明怎么指定设备", "device=" in r, r[-40:])

    real_mod = sys.modules.pop("sounddevice", None)
    old = mic._unavailable
    mic._unavailable = ""
    try:
        import builtins
        real_import = builtins.__import__

        def no_sd(name, *a, **kw):
            if name == "sounddevice":
                raise ImportError("No module named 'sounddevice'")
            return real_import(name, *a, **kw)

        builtins.__import__ = no_sd
        try:
            miss = mic.available()
        finally:
            builtins.__import__ = real_import
        check("缺 sounddevice → 给出装法", "pip install sounddevice" in miss, miss)
        check("缺依赖时工具直接说，不炸", "sounddevice" in registry.REGISTRY["listen"].func())
    finally:
        mic._unavailable = old
        if real_mod is not None:
            sys.modules["sounddevice"] = real_mod

    print(f"\n麦克风听写测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
