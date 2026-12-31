"""入口：自动切到项目 venv 的 Python 再启动界面。"""
import os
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

# 打包态：壳自己兼任解释器。
#
# mcp 插头是用 `{py} <脚本>` 拉起来的（见 core/mcpcfg.py 的 render），而打包后
# 没有外部 Python，`{py}` 就是 Halm.exe 自己。不认这个参数的话，每拉一次插头
# 就再开一份主界面——插头永远起不来，还留下一串窗口（打包首轮真踩）。
# 判据只取「第一个参数是个 .py 文件」：其余情况一律照常进 GUI。
if len(sys.argv) > 1 and sys.argv[1].lower().endswith(".py"):
    import runpy
    _script = sys.argv[1]
    sys.argv = [os.path.abspath(_script)] + sys.argv[2:]
    runpy.run_path(sys.argv[0], run_name="__main__")
    sys.exit(0)

if __name__ == "__main__":
    # 可观测（S7j）：事件流 / 每轮指标 / 错误码。挂不上就算了——观测是旁路，
    # 起不来也不许挡住界面（真出事时界面上会缺轨迹，但对话照常）。
    try:
        from core.runtime.observe import OBSERVE
        OBSERVE.install()
    except Exception as e:        # noqa: BLE001  silent-ok: 观测层起不来不许挡住启动，原因由下面一行出声
        print(f"[warn] 可观测没挂上：{type(e).__name__}: {e}")

    # 单实例（S8-4）：同一个安装目录只许开一份壳。
    # 位置必须在**这个 venv 子进程**里：上面那段「切 venv 再起一份自己」的父进程
    # 抢到锁就立刻退出、锁随进程释放，等于没锁。
    from core.infra import config, home, single
    if not single.acquire(config.APP_NAME, root=str(home.ROOT)):
        if single.activate_existing(config.APP_NAME):
            print(f"{config.APP_NAME} 已经在运行，已把它切到前台")
        else:
            print(f"{config.APP_NAME} 已经在运行（同一目录只开一份）。"
                  f"确实要再开一份：设 HALM_ALLOW_MULTI=1")
        sys.exit(0)

    # 出厂重置（S8-7）：设置里点过「恢复出厂」，当时只挂了号就退出——壳那会儿正
    # 占着会话库、日志、浏览器档案，Windows 上删不掉自己开着的东西。
    # 这里有三个「必须」：必须在单实例锁**之后**（不能和另一份壳抢同一个 data/）、
    # 必须在日志开文件**之前**（否则当天的 agent-*.log 还开着，清完剩一条假日志）、
    # 必须在界面**之前**（会话列表一开始就该是空的）。
    try:
        from core import factory
        from core.infra import logging as runlog
        if factory.pending():
            _r = factory.apply_pending(log=print)
            try:
                runlog.log("[出厂重置] " + _r.get("summary", ""))
            except Exception:     # noqa: BLE001  silent-ok: 记不上这条也不许把已经清好的事反过来搞坏
                pass
    except Exception as e:        # noqa: BLE001  silent-ok: 清不掉不许挡住起壳，理由由下面一行出声
        print(f"[warn] 出厂重置没做完：{type(e).__name__}: {e}")

    # 诊断底座（S7o-1）：启动横幅 + 未捕获异常钩子 + 清过期日志。
    # 要赶在起界面之前装——起界面过程里崩的那些栈也得留下痕迹。
    # 打包态没有控制台，默认异常处理等于「什么都不留」，用户只看到窗口一闪。
    try:
        from core.infra import logging as runlog
        runlog.setup()
    except Exception as e:        # noqa: BLE001  silent-ok: 日志装不上不该挡住起壳，界面还得能开
        print(f"[warn] 诊断日志没装上：{type(e).__name__}: {e}")

    # Qt 自己的告警（qWarning / qCritical / qFatal）也落进同一份日志：
    # 「窗口一闪就没了」有一半是 Qt 在内部报的，PySide 默认只往 stderr 打。
    try:
        from PySide6.QtCore import qInstallMessageHandler
        from core.infra import logging as runlog
        qInstallMessageHandler(runlog.qt_message)
    except Exception as e:        # noqa: BLE001  silent-ok: 同上，Qt 告警接不上不许影响起壳
        print(f"[warn] Qt 告警没接进日志：{type(e).__name__}: {e}")

    from ui.shell.main_window import main

    # main() 里是 `sys.exit(app.exec())`，所以关窗后会以 SystemExit 收场。
    # 这里接住它，把退出码留给下面那句硬退用。
    code = 0
    try:
        main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 0
    finally:
        try:
            from core.runtime.observe import OBSERVE
            OBSERVE.stop()
        except Exception:         # noqa: BLE001  silent-ok: 退出途中摘订阅失败没有可修复的动作，进程马上结束
            pass

    # 界面已经关、配置和日志也都落盘了，正常退出**不再走解释器的析构**。
    # 原因：PySide6 6.12 在 Windows 上退出时会去析构 Qt 对象，有概率 fastfail
    # （0xC0000409 / 退出码 -1073740791）——用户看到的是「关窗口时弹了个崩溃框」，
    # 其实一件事没少做。同一个坑在本仓已经复现三次（浏览器进程收尾、截图脚本、
    # tests/test_launchers.py），三次都是硬退修掉的（S7m-2c-13l）。
    # 打包态是 windowed（runw.exe），没有控制台：`sys.stdout`/`sys.stderr` 就是 None，
    # 直接 flush 会 AttributeError: 'NoneType' object has no attribute 'flush'，
    # 于是「正常退出」变成弹一个 Unhandled exception 框（2026-12-31 在 dist 里
    # 点「退出程序」现场撞的）。这里先判空再 flush。
    if sys.stdout is not None:
        sys.stdout.flush()
    if sys.stderr is not None:
        sys.stderr.flush()
    os._exit(code)
