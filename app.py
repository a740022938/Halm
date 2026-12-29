"""入口：自动切到项目 venv 的 Python 再启动界面。"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_PY = ROOT / "venv" / "Scripts" / "python.exe"


def _in_venv() -> bool:
    # 比父目录而不是比文件名：venv 里 python.exe / pythonw.exe 都可能被用来启动
    try:
        return Path(sys.executable).resolve().parent == VENV_PY.resolve().parent
    except OSError:
        return False


if VENV_PY.exists() and not _in_venv():
    subprocess.Popen([str(VENV_PY), str(Path(__file__).resolve())] + sys.argv[1:])
    sys.exit(0)

sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    # 可观测（S7j）：事件流 / 每轮指标 / 错误码。挂不上就算了——观测是旁路，
    # 起不来也不许挡住界面（真出事时界面上会缺轨迹，但对话照常）。
    try:
        from core.runtime.observe import OBSERVE
        OBSERVE.install()
    except Exception as e:        # noqa: BLE001  silent-ok: 观测层起不来不许挡住启动，原因由下面一行出声
        print(f"[warn] 可观测没挂上：{type(e).__name__}: {e}")

    from ui.shell.main_window import main

    try:
        main()
    finally:
        try:
            from core.runtime.observe import OBSERVE
            OBSERVE.stop()
        except Exception:         # noqa: BLE001  silent-ok: 退出途中摘订阅失败没有可修复的动作，进程马上结束
            pass
