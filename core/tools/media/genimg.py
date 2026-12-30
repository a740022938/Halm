"""文生图工具：把 `core/imagegen.py` 那条链路说成人话（S7m-2c-13m）。

工具层只做三件事：接参数、把「等多久」「为什么慢」说清、把产物路径标出来。
引擎起停、停大模型让卡、停完再拉回来——全在 `core/imagegen.py`，这里不重复。
"""
from __future__ import annotations

import os

from core import artifacts, imagegen
from core.readers import size_text
from core.tools._framework.registry import tool


def _paths_block(paths) -> str:
    return "\n".join(f"{artifacts.MARK}{p}" for p in paths)


@tool(
    "image_generate",
    "在本机出一张图（文生图）。给一句提示词就行，引擎起停、显存腾挪都由壳自己安排，"
    "不用你手动起服务。**第一次会很慢**（要加载 27G 权重，实测约 170 秒），"
    "之后同一进程内一般十几秒；本机是 3060 12G，出图时会先把本地大模型停下、出完自动拉回来，"
    "所以出图期间对话会短暂排队。默认 512×512、4 步（H3 蒸馏版够用）；"
    "想要方图/横图就传 width、height。产物是 png，会直接显示在对话里。",
    {
        "type": "object",
        "properties": {
            "prompt": {"type": "string",
                       "description": "要画什么。写具体的画面：主体 + 场景 + 风格 + 光线，"
                                      "比如「木桌上一颗红苹果，柔光，浅景深」。别写成命令句。"},
            "negative": {"type": "string",
                         "description": "不要出现的东西（可省）。比如「文字, 水印, 变形的手」"},
            "width": {"type": "integer",
                      "description": "宽（像素，64 的倍数）。0 = 用引擎默认（512）。"
                                     "显存不够先降宽高，别先降步数。"},
            "height": {"type": "integer",
                       "description": "高（像素，64 的倍数）。0 = 用引擎默认（512）。"
                                      "16:9 就传 768×432 这一档。"},
            "steps": {"type": "integer",
                      "description": "采样步数。0 = 引擎默认（H3 蒸馏版 4 步）。"
                                     "非蒸馏模型给 20~30；步数越多越慢。"},
            "seed": {"type": "integer",
                     "description": "随机种子（可省）。想复现同一张就填上一次回执里的种子；"
                                    "不给就是随机的。"},
            "count": {"type": "integer",
                      "description": "出几张（1~4，默认 1）。多张会连着跑，耗时按张数叠。"},
            "name": {"type": "string",
                     "description": "文件名（不含扩展名，可省）。不填按时间戳 gen-年月日-时分秒。"},
            "keep_engine": {"type": "boolean",
                            "description": "出完是否让出图引擎继续挂着（默认 true = 挂着，"
                                           "下一张快；false = 立刻关掉把显存还回去）。"},
        },
        "required": ["prompt"],
    },
    group="av",
    mode="write",
)
def image_generate(prompt: str, negative: str = "", width: int = 0, height: int = 0,
                   steps: int = 0, seed: int = -1, count: int = 1, name: str = "",
                   keep_engine: bool = True) -> str:
    st = imagegen.status()
    if not st["ok"]:
        return (f"现在出不了图：{st['why']}"
                f"（在「设置 → 插件 → 引擎与启动器」里能装引擎、看模型缺什么）")

    try:
        res = imagegen.generate(prompt, negative=negative, width=width, height=height,
                                steps=steps, seed=None if seed is None or seed < 0 else seed,
                                count=count, name=name, keep_engine=keep_engine)
    except imagegen.ImageError as e:
        return f"出图没成：{e}"
    except Exception as e:                          # noqa: BLE001
        return f"出图时出了意外（{type(e).__name__}）：{e}"

    files = res["paths"]
    total = sum(os.path.getsize(p) for p in files)
    head = (f"出好了 {len(files)} 张（{res['w']}×{res['h']}，{res['steps']} 步，"
            f"共 {size_text(total)}，耗时 {res['seconds']}s）→ {files[0]}")
    if len(files) > 1:
        head += f" 等 {len(files)} 个文件"
    notes = []
    if res["seconds"] >= 60:
        notes.append("这一次含首次加载权重（27G），后面同一进程内会快很多")
    if res.get("paused"):
        notes.append("出图期间停下了 " + "、".join(res["paused"]) + "，已自动在后台拉回"
                     "（对话要等它加载完才能继续回）")
    if res.get("kept"):
        notes.append("出图引擎留着没关，接着再出一张会快很多")
    elif res.get("keep_denied"):
        notes.append("本来要留着出图引擎，但大模型要先拉回来（一张卡装不下两个），"
                     "所以引擎已关；下一张仍要重新加载权重")
    else:
        notes.append("出图引擎已关掉，显存已还")
    body = head + ("\n" + "；".join(notes) if notes else "")
    return f"{body}\n{_paths_block(files)}"
