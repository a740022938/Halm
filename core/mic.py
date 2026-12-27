"""麦克风录音：录一段会自己收手的语音，交给 ASR 转文字。

为什么要「自己收手」：这是一条给模型用的工具，模型按下去就没法在录的过程中
再跟你说句话。所以不能靠人按停止——只能靠：
  1. 听见人说过话了，之后安静够久（SILENCE_STOP 秒）就停；
  2. 一直没人说话，到「开口等待」就放弃，别把整段空录塞给 ASR；
  3. 再不行，到硬上限（max_seconds）截断。
静音不靠固定阈值：先量一段环境底噪，再按它的倍数抬门槛——风扇、空调、
笔记本麦底噪各不相同，写死一个数在安静房间会把呼吸当说话，在吵的房间会把话漏掉。
"""
from __future__ import annotations

import os
import tempfile
import wave
from pathlib import Path

SR = 16000                 # ASR 那头吃 16k（core/asr.py 的 _pcm 按 wav 头读，这里对齐）
BLOCK = 0.1                # 每块多少秒，VAD 的判断粒度
SILENCE_STOP = 1.1         # 说完之后安静这么久就收手
NO_SPEECH_GIVEUP = 6.0     # 一直没人开口，等这么久就放弃
MIN_SPEECH = 0.25          # 认定为「真的说了一句」的最短有声时长
_CEIL = 400                # 底噪门槛下限（int16 量级）：太灵敏会把呼吸声当说话
_GAIN = 3.2                # 底噪的多少倍算开口

_unavailable = ""


def available() -> str:
    """能用返回空串；不能用返回一句人话。"""
    global _unavailable
    if _unavailable:
        return _unavailable
    try:
        import sounddevice  # noqa: F401
    except ImportError:
        _unavailable = ("本机没装 sounddevice（一行就能装：pip install sounddevice）。"
                        "缺它，麦克风录不进来。")
        return _unavailable
    return ""


def inputs() -> list[dict]:
    """有哪些录音设备：[{index, name, channels}]。列不出来就空列表。"""
    if available():
        return []
    import sounddevice as sd
    out = []
    try:
        for i, d in enumerate(sd.query_devices()):
            if int(d.get("max_input_channels", 0)) > 0:
                out.append({"index": i, "name": str(d.get("name", "")),
                            "channels": int(d["max_input_channels"])})
    except Exception:                              # noqa: BLE001
        return out
    return out


def _rms(block) -> float:
    import numpy as np
    x = np.asarray(block, dtype="float32")
    if x.size == 0:
        return 0.0
    return float(np.sqrt((x * x).mean()))


def record(max_seconds: float = 20.0, device: int | None = None) -> dict:
    """录一段。返回 {path, seconds, speech, peak, reason, text?}。

    reason：ok 正常说完 / silent 一直没开口 / capped 到上限截断 / error 设备问题。
    """
    err = available()
    if err:
        return {"path": "", "seconds": 0.0, "speech": 0.0, "peak": 0.0,
                "reason": "error", "error": err}
    import sounddevice as sd
    max_seconds = max(1.0, min(120.0, float(max_seconds)))
    nblock = int(SR * BLOCK)

    fd, name = tempfile.mkstemp(suffix=".wav", prefix="mic-")
    os.close(fd)
    path = Path(name)
    frames = []
    speech = 0.0
    quiet_run = 0.0
    peak = 0.0
    reason = "silent"
    try:
        with sd.InputStream(samplerate=SR, channels=1, dtype="int16", device=device) as st:
            # 先量底噪：头 3 块（0.3s）只用来定门槛，不算进录音内容
            base = []
            for _ in range(3):
                blk, _ = st.read(nblock)
                base.append(_rms(blk))
            floor = sorted(base)[len(base) // 2] if base else 0.0
            gate = max(_CEIL, floor * _GAIN)
            while True:
                blk, overflowed = st.read(nblock)
                frames.append(blk.copy())
                lvl = _rms(blk)
                peak = max(peak, lvl)
                # 计时按「已经吃进多少块」算，不按墙钟：read(nblock) 本身阻塞到块满，
                # 块数就是真实时长；墙钟在多线程/抖动下反而会飘（测试里也才能确定性地跑）。
                elapsed = len(frames) * BLOCK
                if lvl >= gate:
                    speech += BLOCK
                    quiet_run = 0.0
                elif speech >= MIN_SPEECH:
                    quiet_run += BLOCK
                if speech >= MIN_SPEECH and quiet_run >= SILENCE_STOP:
                    reason = "ok"
                    break
                if not speech and elapsed >= NO_SPEECH_GIVEUP:
                    reason = "silent"
                    break
                if elapsed >= max_seconds:
                    reason = "capped"
                    break
    except Exception as e:                         # noqa: BLE001
        try:
            path.unlink()
        except OSError:
            pass
        return {"path": "", "seconds": 0.0, "speech": 0.0, "peak": 0.0,
                "reason": "error",
                "error": f"麦克风打不开：{type(e).__name__}: {e}"}

    import numpy as np
    data = np.concatenate(frames) if frames else np.zeros(0, dtype="int16")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data.astype("int16").tobytes())
    seconds = len(data) / float(SR)
    if speech < MIN_SPEECH and reason != "error":
        reason = "silent"
    return {"path": str(path), "seconds": round(seconds, 2),
            "speech": round(speech, 2), "peak": round(peak, 1), "reason": reason}
