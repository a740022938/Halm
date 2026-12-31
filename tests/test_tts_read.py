"""朗读功能测试：手机端 v2 的接线 + 桌面端 Qt 本地语音链路。

手机端是纯前端 JS（`static/v2/js/app.js`），这里只核「往后端合成、能停、按文件票取」
三条主轴都在；细口径（截断、二次点击、CSS 类）在 `test_phone_v2.py` 里。
老的内联页 `page.py` 已在 S9-8c 下线，它那套 `speechSynthesis` / 语音抽屉一并没了。
桌面端 offscreen 下构造视图，验文本清洗、按钮挂载与打断钩子不炸。

跑法：venv\\Scripts\\python.exe tests\\test_tts_read.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication                     # noqa: E402

from ui.widgets import chat_view, tts                          # noqa: E402

PASS = FAIL = 0

APPJS = (ROOT / "core" / "phone" / "static" / "v2" / "js" / "app.js").read_text(encoding="utf-8")


def ok(cond, name):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}")


def main():
    app = QApplication.instance() or QApplication([])

    print("— 手机端 v2：朗读接线 —")
    for anchor in ('"/api/tts"', "new Audio(", '"/file/"', "stopTTS", "TTS_MAX",
                   "ttsButton", "speak("):
        ok(anchor in APPJS, f"app.js 含 {anchor}")
    # #26 把「只用后端合成」这条刻意收窄改成了两路：本机合成 + 手机系统朗读。
    # 默认仍走本机（音质稳），系统那路要人自己选，不许悄悄换掉。
    ok("speechSynthesis" in APPJS, "朗读有两路：本机合成 + 手机系统（#26）")
    ok('o.src === "sys" ? "sys" : "local"' in APPJS,
       "默认还是本机合成，没悄悄改成系统念")
    ok("readCfg" in APPJS and "localStorage" in APPJS,
       "语速/念法来源/自动朗读都存在手机本地")
    ok('"自动朗读"' in APPJS or "自动朗读" in APPJS, "自动朗读有开关")
    ok("stopTTS" in APPJS and "speechSynthesis.cancel" in APPJS,
       "「停」两路都掐，不会只停一半")
    ok(APPJS.count("ttsButton(") >= 3, "历史与实时两条路都挂朗读钮")

    print("— 桌面端：文本清洗 —")
    plain = tts.md_to_plain("**你好** 这是一段 `代码` 示例\n- 条目一\n[链接](http://x)")
    ok(plain == "你好 这是一段 代码 示例\n条目一\n链接", f"markdown 洗成纯文本：{plain!r}")
    plain_code = tts.md_to_plain("正文\n```\nprint(1)\n```\n结尾")
    ok("代码略" in plain_code and "print(1)" not in plain_code, "代码块念「代码略」不读源码")
    ok(tts.md_to_plain("") == "", "空文本清洗后为空")

    print("— 桌面端：按钮与打断链路 —")
    ok(isinstance(tts.available(), bool), "available 返回布尔")
    row = chat_view.BotRow("**正文** 一条回复", {"fg": "#fff"})
    if tts.available():
        ok(row._speak_btn is not None, "朗读按钮已挂载")
        ok(row._speak_btn.text() == "朗读", "按钮文案是「朗读」")
        ok(row._speak_btn.isCheckable(), "按钮可勾选（朗读中高亮）")
    else:
        ok(row._speak_btn is None, "缺语音后端时朗读按钮隐藏，不炸")

    chat = chat_view.ChatView()
    ok(callable(chat._deselect_speak), "视图挂了打断钩子")
    chat._deselect_speak()                       # 清高亮，不该炸
    tts.stop()                                   # 离线打断，不该炸
    ok(isinstance(tts.is_speaking(), bool), "is_speaking 返回布尔")

    tts.set_rate_level("slow")
    ok(tts.rate_level() == "slow", "慢档可回读")
    tts.set_rate_level("fast")
    ok(tts.rate_level() == "fast", "快档可回读")
    tts.set_rate_level("bogus")
    ok(tts.rate_level() == "normal", "非法档位回落正常")
    # Qt rate 范围 -1~1，0.0 为正常；正常档必须锚 0.0，慢负快正，不能再锚到 0.5 一类偏快值
    ok(tts._QT_RATE["normal"] == 0.0, "正常档对齐 Qt 0.0 语速")
    ok(tts._QT_RATE["slow"] < 0.0 < tts._QT_RATE["fast"], "慢档为负、快档为正")
    tts.set_rate_level("normal")

    print(f"\n朗读测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
