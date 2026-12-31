"""截「出视频页」看排版与三种状态（13o）。

用法：
  python scripts/shots/shot_videogen.py            空闲态 + 模拟跑到一半（不占显卡）
  python scripts/shots/shot_videogen.py --done     出片完成态（拿 data/videos 里最新那条填预览）
  python scripts/shots/shot_videogen.py --gap      假装模型缺一件，截那句红字怎么拦

一律不真出片：真链路（起引擎 → 提交作业 → 轮询 → 收尾停引擎）已用
`python -m core.videogen` 实跑过，这里只验界面。
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHOTS = ROOT / "docs" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import videogen  # noqa: E402
from ui.theme import theme  # noqa: E402

PROMPT = "木桌上一颗红苹果，镜头缓慢推近，窗边柔光，浅景深，写实摄影"


def newest() -> str:
    d = Path(videogen.out_dir())
    files = [p for p in d.glob("*") if p.suffix.lower() in (".webm", ".avi", ".mp4", ".mkv")]
    files.sort(key=lambda p: p.stat().st_mtime)
    return str(files[-1]) if files else ""


def main():
    done = "--done" in sys.argv
    gap = "--gap" in sys.argv
    app = QApplication(sys.argv)
    theme.apply(app)

    if gap:
        from unittest import mock
        fake = {"ok": False, "kind": "models", "why": ("出视频要的模型文件不全：主模型"
                                                      "（ltx-2.3-22b-distilled-1.1-Q3_K_M.gguf）"
                                                      "（放好后在引擎中心点「环境自检」会消掉这条）"),
                "engine": "sd-server", "port": 8188, "running": False, "flavor": "",
                "busy": False, "missing": ["model"], "files": {}, "job": "", "progress": {}}
        with mock.patch.object(videogen, "status", lambda *a, **k: fake):
            from ui.views.videogen import open_videogen
            win = open_videogen(None)
            win.resize(1120, 780)
            win.show()
            page = win._page
            app.processEvents()
            page.prompt.setPlainText(PROMPT)
            page.refresh()
            app.processEvents()
            out = SHOTS / "shot-videogen-gap.png"
            win.grab().save(str(out))
            print("saved", out, win.width(), "x", win.height())
            return 0

    from ui.views.videogen import open_videogen
    win = open_videogen(None)
    win.resize(1120, 780)
    win.show()
    page = win._page
    app.processEvents()

    page.prompt.setPlainText(PROMPT)
    page.neg.setText("文字, 水印, 闪烁")
    page.width.setValue(768)
    page.height.setValue(448)
    page._upd_dur()
    app.processEvents()

    if done:
        shot = newest()
        if shot:
            page._show(shot)
            page.foot.setText(f"1 条 · 用时 100.0s · 512×320 · 25 帧 24fps · 带音轨 · "
                              f"{Path(shot).parent}")
            page.bar.setValue(100)
            page.stage_lb.setText("出好了")
            page._say(f"出好了：{shot}")
        app.processEvents()
        out = SHOTS / "shot-videogen-done.png"
        win.grab().save(str(out))
        print("saved", out, win.width(), "x", win.height())
        return 0

    # 跑到一半的样子：进度条、阶段文字、已等秒数、「停」亮着
    page.stop_btn.setEnabled(True)
    page.stop_btn.show()
    page.bar.show()
    page.bar.setValue(62)
    page._on_progress({"stage": "sampling", "completed": 5, "total": 8}, "generating")
    page._t0 = time.time() - 64
    page._elapsed()
    page._say("读权重 626/626（30s）")
    page._say("采样 5/8")
    app.processEvents()
    out = SHOTS / "shot-videogen.png"
    win.grab().save(str(out))
    print("saved", out, win.width(), "x", win.height())
    return 0


if __name__ == "__main__":
    _rc = main()
    sys.stdout.flush()
    os._exit(_rc)                    # 与 shot_imagegen 同一口径：图落盘就走
