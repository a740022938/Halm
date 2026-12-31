"""截「出图页」看排版与状态文案（13m / 13n）。

用法：
  python scripts/shots/shot_imagegen.py           用图库里最新一张填预览，不真出图
  python scripts/shots/shot_imagegen.py --live    真出图（首张约 170s，会占显存）
  python scripts/shots/shot_imagegen.py --gap     假装「模型缺一个」，截那张红字 + 去引擎中心按钮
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

from core import imagegen  # noqa: E402
from ui.theme import theme  # noqa: E402


def newest() -> str:
    files = sorted(Path(imagegen.out_dir()).glob("*.png"), key=lambda p: p.stat().st_mtime)
    return str(files[-1]) if files else ""


def main():
    live = "--live" in sys.argv
    gap = "--gap" in sys.argv
    app = QApplication(sys.argv)
    theme.apply(app)

    if gap:
        # 缺模型是「引擎装了、端口也通，就是一请求就 400」那种最难解释的失败：
        # 这张图是给人看「它会怎么拦」的，所以只换状态、不碰真引擎。
        from unittest import mock

        from core.infra.engine import ready as rdy
        fake = {"ok": False, "kind": "models", "files": [], "missing": [],
                "why": ("sd-server 缺 1 个模型文件：VAE（minimax_h3_image_vae_fp16.safetensors）"
                        "（放好后在引擎中心点「环境自检」会消掉这条）"),
                "missing_text": "VAE（minimax_h3_image_vae_fp16.safetensors）", "engine": {}}
        with mock.patch.object(rdy, "check", lambda *a, **k: fake):
            from ui.views.imagegen import open_imagegen
            win = open_imagegen(None)
            win.resize(1120, 760)
            win.show()
            app.processEvents()
            win._page.prompt.setPlainText("木桌上一颗红苹果，柔光，浅景深，写实摄影")
            win._page.neg.setText("文字, 水印")
            win._page.refresh()
            app.processEvents()
            out = SHOTS / "shot-imagegen-gap.png"
            win.grab().save(str(out))
            print("saved", out, win.width(), "x", win.height())
            return 0

    from ui.views.imagegen import open_imagegen
    win = open_imagegen(None)
    win.resize(1120, 760)
    win.show()
    page = win._page
    app.processEvents()

    page.prompt.setPlainText("木桌上一颗红苹果，柔光，浅景深，写实摄影")
    page.neg.setText("文字, 水印")
    app.processEvents()

    shot = newest()
    if shot:
        page._show(shot)
        page._say(f"已有样张：{shot}")
        page.foot.setText(f"1 张 · 用时 178.3s · 512×512 · 图库 {Path(shot).parent}")
    app.processEvents()

    if live:
        page.width.setValue(512)
        page.height.setValue(512)
        page._go()
        t0 = time.time()
        while page._worker is not None and time.time() - t0 < 900:
            app.processEvents()
            time.sleep(0.2)

    app.processEvents()
    out = SHOTS / "shot-imagegen.png"
    win.grab().save(str(out))
    print("saved", out, win.width(), "x", win.height())
    return 0


if __name__ == "__main__":
    _rc = main()
    sys.stdout.flush()
    os._exit(_rc)                    # 与 shot_browser 同一口径：图落盘就走，不留 Qt 收尾的坑
