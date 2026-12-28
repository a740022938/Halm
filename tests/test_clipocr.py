"""剪贴板认字测试：clip_ocr（剪贴板里的图 → 文字）。

分两层核：
1. 接线：工具登记了、走 read 档、有中文名，别在标准档弹确认；
2. 行为：剪贴板是文字/空着时给人话不炸；是图片文件时真能认出来；
   引擎不可用、认不出字这两种坏情况也要有明确说法，不能返回空白。
"""
from __future__ import annotations

import os
import sys
import tempfile
import traceback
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


def main():
    from core import desktop, ocr
    from core.tools._framework import loader, registry
    from core.toolnames import ZH

    loader.load_builtin()
    t = registry.REGISTRY.get("clip_ocr")
    print("1. 登记接线")
    check("clip_ocr 已登记", t is not None)
    check("走 read 档（标准档不弹确认）", getattr(t, "mode", "") == "read", getattr(t, "mode", ""))
    check("挂在桌面组", getattr(t, "group", "") == "desktop", getattr(t, "group", ""))
    check("有中文名", ZH.get("clip_ocr") == "认截图字", ZH.get("clip_ocr"))
    check("无必填参数（拿来就跑）", not (getattr(t, "params", {}) or {}).get("required"),
          getattr(t, "params", {}))

    print("2. 剪贴板里不是图时给人话")
    desktop.clipboard_set("这一段是文字，不是图")
    im, note = desktop.clipboard_image()
    check("文字剪贴板拿不到图", im is None, type(im))
    check("说了为什么（提示先截图）", "没有图" in note and "截" in note, note)
    r = t.func()
    check("工具返回同一句人话，不炸", r == note, r[:80])

    print("3. 剪贴板里是图片文件 → 认出文字")
    tmpdir = Path(tempfile.mkdtemp(prefix="clipocr-"))
    png = tmpdir / "shot.png"
    from PIL import Image, ImageDraw, ImageFont
    im0 = Image.new("RGB", (720, 240), "white")
    d = ImageDraw.Draw(im0)
    font = None
    for cand in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"):
        if Path(cand).is_file():
            font = ImageFont.truetype(cand, 64)
            break
    d.text((30, 60), "剪贴板认出这四个字", fill="black", font=font)
    im0.save(png)
    from PIL import ImageGrab
    real = ImageGrab.grabclipboard
    ImageGrab.grabclipboard = lambda: [str(png)]
    try:
        im, note = desktop.clipboard_image()
        check("文件列表里挑出了图", im is not None and im.size == (720, 240), getattr(im, "size", None))
        check("说明里带上了文件路径", "shot.png" in note, note)
    finally:
        ImageGrab.grabclipboard = real

    OCR_ON = not ocr.available()
    if OCR_ON:
        ImageGrab.grabclipboard = lambda: [str(png)]
        try:
            r = t.func()
        finally:
            ImageGrab.grabclipboard = real
        check("真认字：四个字里至少认出三个",
              sum(ch in r for ch in "剪贴板认出这四个字") >= 3, r[:120])
        check("回执报出图尺寸", "720×240" in r, r[:60])
    else:
        print(f"  --   本机 OCR 不可用（{ocr.available()}），跳过真认字，只核兜底话术")
        ImageGrab.grabclipboard = lambda: [str(png)]
        try:
            r = t.func()
        finally:
            ImageGrab.grabclipboard = real
        check("引擎缺失时明说，不返回空白", "上不了" in r or "未装" in r, r[:120])

    print("4. 认不出字、读图失败两种坏情况都有说法")
    blank = tmpdir / "blank.png"
    Image.new("RGB", (300, 200), "white").save(blank)
    ImageGrab.grabclipboard = lambda: [str(blank)]
    try:
        if OCR_ON:
            r = t.func()
            check("纯白图：说明里没认出字", "没认出" in r, r[:120])
    finally:
        ImageGrab.grabclipboard = real

    def boom():
        raise OSError("剪贴板被占着")

    ImageGrab.grabclipboard = boom
    try:
        im, note = desktop.clipboard_image()
        check("读剪贴板抛异常 → 转成人话不炸", im is None and "失败" in note, note)
    finally:
        ImageGrab.grabclipboard = real

    ImageGrab.grabclipboard = lambda: [str(tmpdir / "a.txt")]
    try:
        im, note = desktop.clipboard_image()
        check("剪贴板是一堆非图片文件 → 明说没图片", im is None and "没有图片文件" in note, note)
    finally:
        ImageGrab.grabclipboard = real

    import shutil
    shutil.rmtree(tmpdir, ignore_errors=True)

    print(f"\n剪贴板认字测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        sys.exit(1)
