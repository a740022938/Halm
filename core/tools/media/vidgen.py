"""文生视频工具：把 `core/videogen.py` 那条链路说成人话（S7m-2c-13o）。

工具层只做三件事：接参数、把「等多久」「为什么慢」「会断多久对话」说清、把产物路径标出来。
引擎起停、参数覆盖、停大模型让卡、停完再拉回来——全在 `core/videogen.py`。

**为什么默认只给 1 秒片。** 这台 3060 12G 跑 LTX-2.3 22B 是贴边的：显存靠 `--max-vram`
把主模型和文本编码器轮着上卡，内存 23G 权重压着 24G 可用。25 帧（≈1 秒）是实测能稳出的量；
想要长一点就加 frames，代价是时间按帧数往上叠，而且内存峰值也跟着涨。
"""
from __future__ import annotations

import os

from core import artifacts, videogen
from core.readers import size_text
from core.tools._framework.registry import tool


def _paths_block(paths) -> str:
    return "\n".join(f"{artifacts.MARK}{p}" for p in paths)


@tool(
    "video_generate",
    "在本机出一段短视频（文生视频，**带声音**）。给一句提示词就行，引擎起停、显存腾挪都由壳安排。"
    "本机用的是 LTX-2.3 22B（音视频同生成），3060 12G 上是贴边跑："
    "**第一次很慢**（要读 22.7G 权重，实测首条约 2 分钟才出 1 秒片），后面同进程内会快些；"
    "出片期间会先把本地大模型停下、出完自动拉回来，所以**对话会中断一两分钟以上**（片子越长越久）。"
    "默认 512×320、25 帧（≈1 秒、24fps）、8 步。想要更长的就把 frames 加上去，"
    "但耗时和内存峰值会跟着涨；一次只出一段，不能中途停（要停请用界面上的「出视频」页）。",
    {
        "type": "object",
        "properties": {
            "prompt": {"type": "string",
                       "description": "要拍什么。写「主体 + 动作 + 场景 + 光线 + 运镜」，"
                                      "比如「木桌上一颗红苹果，镜头缓慢推近，柔光，浅景深」。"
                                      "写静态描述也可以，模型会自己让画面动起来。"},
            "negative": {"type": "string",
                         "description": "不要出现的东西（可省）。比如「文字, 水印, 抖动, 变形」"},
            "width": {"type": "integer",
                      "description": "宽（像素，会向下对齐到 32 的倍数）。0 = 512。"
                                     "显存吃紧先降尺寸，别先降帧数。"},
            "height": {"type": "integer",
                       "description": "高（像素，同上）。0 = 320。"},
            "frames": {"type": "integer",
                       "description": "帧数。0 = 25（≈1 秒 @24fps）。长片按帧数线性变慢，"
                                      "且内存峰值上升；这台机器建议 25~49。"},
            "fps": {"type": "integer",
                    "description": "帧率。0 = 24。帧数不变时，fps 越低片子越长。"},
            "steps": {"type": "integer",
                      "description": "采样步数。0 = 8（distilled 版够用）。"},
            "cfg": {"type": "number",
                    "description": "提示词强度。0 = 1.0（LTX 蒸馏版只认这个量级，给大会糊）。"},
            "seed": {"type": "integer",
                     "description": "随机种子（可省，负数或省略 = 随机）。想复现就填上次回执里的种子。"},
            "fmt": {"type": "string",
                    "description": "输出格式：webm（默认，浏览器直接能放）或 avi。"},
            "name": {"type": "string",
                     "description": "文件名（不含扩展名，可省）。不填按时间戳 vid-年月日-时分秒。"},
            "keep_engine": {"type": "boolean",
                            "description": "出完是否让引擎继续挂着（默认 false = 关掉把显存还给大模型）。"
                                           "连着出好几条时给 true 会快很多。"},
        },
        "required": ["prompt"],
    },
    group="av",
    mode="write",
)
def video_generate(prompt: str, negative: str = "", width: int = 0, height: int = 0,
                   frames: int = 0, fps: int = 0, steps: int = 0, cfg: float = 0.0,
                   seed: int = -1, fmt: str = "webm", name: str = "",
                   keep_engine: bool = False) -> str:
    st = videogen.status()
    if not st["ok"]:
        return (f"现在出不了视频：{st['why']}"
                f"（在「设置 → 插件 → 引擎与启动器」里能装引擎、看模型缺什么）")

    try:
        res = videogen.generate(prompt, negative=negative, width=width, height=height,
                                frames=frames, fps=fps, steps=steps, cfg=cfg,
                                seed=None if seed is None or seed < 0 else seed,
                                fmt=fmt, name=name, keep_engine=keep_engine)
    except videogen.VideoError as e:
        return f"出视频没成：{e}"
    except Exception as e:                          # noqa: BLE001
        return f"出视频时出了意外（{type(e).__name__}）：{e}"

    path = res["path"]
    size = os.path.getsize(path)
    secs = res["frames"] / max(1, res["fps"])
    head = (f"出好了：{res['w']}×{res['h']} · {res['frames']} 帧 · {res['fps']}fps "
            f"（≈{secs:.1f} 秒）· {res['steps']} 步 · 带音轨 · {size_text(size)} · "
            f"耗时 {res['seconds']}s → {path}")
    notes = []
    if res["seconds"] >= 90:
        notes.append("这一次含首次读权重（22.7G），后面同一进程内会快一些")
    if res.get("paused"):
        notes.append("出片期间停下了 " + "、".join(res["paused"]) + "，已在后台拉回"
                     "（对话要等它加载完才能继续回）")
    if res.get("kept"):
        notes.append("引擎留着没关，接着再出一条会快很多")
    elif res.get("keep_denied"):
        notes.append("本来要留着引擎，但大模型要先拉回来（一张卡装不下两个），所以引擎已关")
    else:
        notes.append("引擎已关掉，显存已还")
    body = head + ("\n" + "；".join(notes) if notes else "")
    return f"{body}\n{_paths_block([path])}"
