"""底栏是活动行，不是配置快照（#45）。

用户口径（2027-01-01）：「图1，这里要去除，没任何作用，可以改成别的显示，比如:
状态显示(当前模型在做什么)(程序在做什么)」。他指的现场是
`D:\\agent-work · 标准权限 · 可用工具 104`。

那三样东西的共同点是**打开那一刻就定了**：占着屏幕上最贵的一行，却从不随时间动一下。
所以这一行改成五段活动：
    待命 / 思考中 1.2s / 正在调用 read_file / 生成中 128 tok · 12 tok/s / 出错 · 上下文不够
工作目录、权限、工具数收进 tooltip（要查的人悬停就看得到）。

验这些：
    1. 待命那一句就是「待命」，不是路径；
    2. 「思考中」的秒数真的在走（不是一句话挂着）；
    3. 生成中带 tok 与 tok/s；还没数到字时至少秒表在走；
    4. 出错只写半句，上下文不够那种要说「上下文不够」，不能写成「出错 · Bad Request」；
    5. tooltip 里三样静态值都还在；底栏主文本里一个都不许有；
    6. `_refresh_status()` 不会把活动行又刷回配置快照。
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import tools                                          # noqa: E402
from core.infra import config                                   # noqa: E402

CFG = config.load()
tools.configure(CFG)
tools.load_all()

from PySide6.QtWidgets import QApplication                       # noqa: E402

app = QApplication([])

from ui.shell.main_window import MainWindow                      # noqa: E402
from ui.shell.status import brief_error                          # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


print("— 1. 报错压成半句 —")
chk("上下文不够", brief_error("本地 llama.cpp 的上下文窗口不够：这一轮要 4231 tokens") == "上下文不够",
    brief_error("本地 llama.cpp 的上下文窗口不够：这一轮要 4231 tokens"))
chk("llama.cpp 英文写法也认",
    brief_error("400 exceed_context_size_error") == "上下文不够")
chk("Key 不对", brief_error("返回 HTTP 401（API Key 无效或未填）") == "Key 不对")
chk("余额不足", brief_error("HTTP 402") == "余额不足")
chk("超时", brief_error("读取超时（空闲 180s 无数据）") == "超时，模型没回话")
chk("没起服务", brief_error("连接被拒绝：connection refused") == "那头没起服务")
chk("认不出来的截前 26 字", brief_error("x" * 60).endswith("…") and len(brief_error("x" * 60)) <= 27,
    brief_error("x" * 60))
chk("空报错兜一句", brief_error("") == "原因见对话")

print("\n— 2. 五段活动行 —")
w = MainWindow()
bar = w.status

w._set_activity("idle")
chk("待命", bar.text() == "待命", bar.text())

w._set_activity("thinking")
t1 = bar.text()
chk("思考中带秒表", t1.startswith("思考中 ") and t1.endswith("s"), t1)
time.sleep(0.35)
w._paint_activity()
t2 = bar.text()
chk("秒数真的在走（不是一句话挂着）", t1 != t2, f"{t1} → {t2}")
chk("秒数只涨不减", float(t2[4:-1]) > float(t1[4:-1]), f"{t1} → {t2}")

w._set_activity("tool", name="read_file")
chk("正在调用工具", bar.text() == "正在调用 read_file", bar.text())

w._set_activity("gen", tok=128, tps=12.4)
chk("生成中带 tok 与速度", bar.text() == "生成中 128 tok · 12 tok/s", bar.text())
w._set_activity("gen", tok=0, tps=0)
chk("还没数到字时秒表在走", bar.text().startswith("生成中 ") and bar.text().endswith("s"),
    bar.text())

w._set_activity("error", why=brief_error("本地 llama.cpp 的上下文窗口不够：这一轮要 4231 tokens"))
chk("出错只写半句", bar.text() == "出错 · 上下文不够", bar.text())
chk("出错里不许出现 HTTP 状态码", "400" not in bar.text() and "Bad Request" not in bar.text(),
    bar.text())

print("\n— 3. 静态值只进 tooltip —")
w._refresh_status()
tip = bar.toolTip()
chk("tooltip 有工作目录", "工作目录" in tip, tip.replace("\n", " | "))
chk("tooltip 有权限档", "权限档" in tip, tip.replace("\n", " | "))
chk("tooltip 有可用工具数", "可用工具" in tip, tip.replace("\n", " | "))
chk("底栏主文本里不许再出现工作目录", str(tools.WORK_DIR) not in bar.text(), bar.text())
chk("底栏主文本里不许再出现「可用工具」", "可用工具" not in bar.text(), bar.text())
chk("底栏主文本里不许再出现「权限」", "权限" not in bar.text(), bar.text())
chk("_refresh_status 不会把活动行刷回配置快照",
    bar.text() == "出错 · 上下文不够", bar.text())

print("\n— 4. 旧写法别又冒出来 —")
_src = (ROOT / "ui" / "shell" / "status.py").read_text(encoding="utf-8")
_body = _src[_src.find("def _refresh_status"):_src.find("def _update_info")]
chk("_refresh_status 里不再拼「可用工具 N」", "可用工具 {" not in _body, _body[:160])
chk("底栏文字由 _paint_activity 出（一处收口）", "_paint_activity()" in _body)
_ev = (ROOT / "ui" / "shell" / "events.py").read_text(encoding="utf-8")
chk("工具调用时换成「正在调用」", '_set_activity("tool", name=' in _ev)
chk("出错走活动行（不再一句「出错了」）", '_set_activity("error"' in _ev,
    "status.setText(\"出错了\")" + (" 仍在" if 'status.setText("出错了")' in _ev else " 已去掉"))

w._quitting = True
w.close()

fails = checks.count(False)
print(f"\n{len(checks) - fails}/{len(checks)} 通过")
sys.exit(1 if fails else 0)
