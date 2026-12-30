"""本地出视频工具：文生视频，走 sd-shell 单次点火（LTX-2.3 22B 有声）。

链路边界与 `tools/image/imagegen.py` **完全同一条**：
  - 引擎（sd-cli.exe）、模型、参数拼装、台账都归 `D:\\AI-Models\\sd-shell`
    （独立 venv、独立目录）；
  - 这里不 import 它的任何代码，只起它 venv 里的 `src\\cli.py` 子进程，
    把命令行参数传进去，拿回产物路径。两边不共用依赖、不共用脚本；
  - 跑完进程退出、释放显存；不做常驻 server。
换引擎时这一份和 imagegen 那份**一起改**——它们共用同一条 sd-cli 边界。

为什么不复用 imagegen 的 `_run_cli`：两个插件在不同目录（`tools/image` 与
`tools/media`），跨目录 import 会让「谁的模块先被加载」变成隐式依赖；
同一份薄封装各留一份、改的时候一起改，比绕一层 import 好查。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import attach, execproc  # noqa: E402
from core.tools._framework import registry  # noqa: F401,E402
from core.tools._framework.registry import report, tool  # noqa: E402

SD_ROOT = Path(r"D:\AI-Models\sd-shell")
SD_PY = SD_ROOT / "venv" / "Scripts" / "python.exe"
SD_CLI = SD_ROOT / "src" / "cli.py"

# sd-shell 的模型族 id（config/models.json 里那条 type=video、mode=vid_gen）
MODEL_ID = "ltx-2.3"
# 25 帧 720P 竖屏实测约 4.4 分钟（gemma 编码器在 CPU），留一倍余量。
DEFAULT_TIMEOUT = 900
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _chain_ready() -> str:
    """链路不在位时返回一句人话；在位返回空串。"""
    if not SD_PY.is_file():
        return (f"本地视频链路不在位：找不到 {SD_PY}（sd-shell venv）。"
                "需要先装好 sd-shell 本地画壳。")
    if not SD_CLI.is_file():
        return (f"本地视频链路不在位：找不到 {SD_CLI}（cli 入口）。"
                "sd-shell 版本可能过旧，缺无界面点火入口。")
    return ""


def _run_cli(argv: list[str], timeout: int) -> tuple[int, str]:
    """起 sd-shell cli 子进程，返回 (退出码, 合并输出)。"""
    env = os.environ.copy()
    p = None
    job = None
    try:
        p = subprocess.Popen(
            [str(SD_PY), str(SD_CLI), *argv],
            cwd=str(SD_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_CREATE_NO_WINDOW,
            env=env,
        )
        job = execproc.attach_memory_limit(p, execproc.memory_limit_mb())
        out, _ = p.communicate(timeout=timeout)
        return p.returncode or 0, (out or "").strip()
    except subprocess.TimeoutExpired:
        if p is not None:
            execproc.kill_tree(p.pid)
            try:
                p.wait(timeout=5)
            except subprocess.SubprocessError:
                pass
        return -1, f"超时（{timeout}s），已中断出视频进程。"
    except (FileNotFoundError, OSError) as e:
        return -1, f"起不了出视频进程：{type(e).__name__}: {e}"
    finally:
        execproc.close_job(job)


def _pick_output(out: str) -> str:
    """从 cli 输出末段找 `OUTPUT: <路径>`。"""
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("OUTPUT:"):
            return line[len("OUTPUT:"):].strip()
    return ""


@tool(
    "video_generate",
    "本地文生视频：按提示词造一段带声音的短片（本机 sd-shell / LTX-2.3 22B，离线、不花钱）。"
    "要动态画面、镜头运动、短片素材就用它；做静态图用 image_generate。"
    "很慢（25 帧约 4~5 分钟，编码器在 CPU），单条别并发；"
    "帧数与帧率跟 sd-shell 里 ltx-2.3 的默认走（25 帧 / 24fps），不能从这条工具改。",
    {
        "type": "object",
        "properties": {
            "prompt": {"type": "string",
                       "description": "画面描述（提示词）；建议写清主体、动作、镜头与光线"},
            "width": {"type": "integer", "description": "宽像素，默认 704"},
            "height": {"type": "integer", "description": "高像素，默认 1280（竖屏）"},
            "steps": {"type": "integer", "description": "采样步数，默认 8（蒸馏）"},
            "cfg": {"type": "number", "description": "CFG 提示词贴合度，默认 1.0"},
            "seed": {"type": "integer", "description": "种子，-1 随机，默认 -1"},
            "negative": {"type": "string", "description": "负向提示词（CFG=1.0 时无效）"},
            "timeout": {"type": "integer", "description": "超时秒数，默认 900"},
        },
        "required": ["prompt"],
    },
    group="av",
    mode="exec",
    timeout=DEFAULT_TIMEOUT,
)
def video_generate(prompt: str, width: int = 704, height: int = 1280, steps: int = 8,
                   cfg: float = 1.0, seed: int = -1, negative: str = "",
                   timeout: int = DEFAULT_TIMEOUT) -> str:
    prompt = (prompt or "").strip()
    if not prompt:
        return "提示词不能为空：先说要拍什么。"
    ready = _chain_ready()
    if ready:
        return ready

    argv = ["--model", MODEL_ID, "--prompt", prompt]
    if negative:
        argv += ["--negative", negative]
    if width:
        argv += ["--width", str(width)]
    if height:
        argv += ["--height", str(height)]
    if steps:
        argv += ["--steps", str(steps)]
    if cfg:
        argv += ["--cfg", str(cfg)]
    if seed is not None:
        argv += ["--seed", str(seed)]

    report("video_generate", 0, 0, "本地出视频中（LTX-2.3，25 帧约 4~5 分钟）…")
    code, out = _run_cli(argv, int(timeout or DEFAULT_TIMEOUT))
    output = _pick_output(out)
    if code == 0 and output and Path(output).is_file():
        size_mb = Path(output).stat().st_size / 1048576
        try:
            sid = attach.save_file(output)
            mark = f"[[attach:att://{sid}]]"
        except Exception as e:                # noqa: BLE001
            mark = f"（产物附上失败：{type(e).__name__}）"
        return (f"本地出视频完成。\n产物：{output}（{size_mb:.2f} MB）\n{mark}\n"
                "文件已附在你这边；要换镜头 / 换时长再来一条。")
    tail = "\n".join(out.splitlines()[-20:])
    return f"出视频失败（退出码 {code}）。\n{tail}"
