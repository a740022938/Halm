"""性能监视：数据层读得对，窗口画得对，关掉就真的不采了。

卡六件事：
  1. CPU 是差分——第一次只建基线（None），第二次起才有 0～100 的数；
  2. 内存读到的总量是真的（> 8GB 量级），不是编的；
  3. 显卡：有卡的机器上 nvml 直调能读到显存/占用/功耗，单位是 W 不是 mW；
     **读不到卡的时候返回 why，而不是 0 和 50%**（不许拿假数字充数）；
  4. 窗口五行的 key 都在，值按单位排版（GB / MB / W / %）；
  5. 打开才刷新、关掉就停 timer——「不开 = 零开销」这条是真的；
  6. 过载（>=85%）转 hot，低负载不 hot（颜色语义别反了）。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core import metrics  # noqa: E402
from ui.widgets.monitor import MonitorWindow, pair_text, pct_text  # noqa: E402

PASS = 0
FAIL = 0
APP = QApplication.instance() or QApplication([])


def chk(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}" + (f"：{extra}" if extra else ""))


GOOD_GPU = {"ok": True, "name": "NVIDIA GeForce RTX 3060", "count": 1,
            "vram_total_mb": 12288.0, "vram_used_mb": 9600.0, "util": 42.0,
            "power_w": 88.0, "power_limit_w": 170.0, "temp_c": 61, "source": "nvml"}
GOOD_MEM = {"ok": True, "total_gb": 32.0, "avail_gb": 12.0, "used_gb": 20.0,
            "percent": 62.5}


def fake_sampler(cpu=12.5, mem=None, gpu=None):
    class S:
        def snapshot(self):
            return {"cpu": cpu, "mem": mem if mem is not None else GOOD_MEM,
                    "gpu": gpu if gpu is not None else GOOD_GPU, "at": 0.0}
    return S()


print("== 纯函数 ==")
chk("pct_text(None) 是破折号不是 0%", pct_text(None) == "—")
chk("pct_text(42.4) → 42%", pct_text(42.4) == "42%")
chk("pair_text 带百分比", pair_text(9.6, 12.0) == "9.6 / 12.0 GB（80%）", pair_text(9.6, 12.0))
chk("pair_text 除零不出异常", pair_text(1, 0) == "—")

print("== CPU 差分 ==")
s = metrics.Sampler()
first = s.cpu()
chk("第一次采样只建基线（None）", first is None, repr(first))
import time  # noqa: E402
time.sleep(0.25)
second = s.cpu()
chk("第二次给百分比且在 0～100", second is not None and 0 <= second <= 100, repr(second))
chk("同一毫秒连调不炸（沿用上一次）", (s.cpu() or 0) <= 100)

print("== 内存 ==")
m = metrics.mem()
chk("内存读得到", m.get("ok") is True, repr(m))
if m.get("ok"):
    chk("总量是 GB 量级（>8GB）", m["total_gb"] > 8, repr(m["total_gb"]))
    chk("已用 + 可用 ≈ 总量", abs((m["used_gb"] + m["avail_gb"]) - m["total_gb"]) < 0.05)
    chk("占用百分比 0～100", 0 <= m["percent"] <= 100, repr(m["percent"]))

print("== 显卡 ==")
g = metrics.gpu()
if g.get("ok"):
    chk("有卡：名字里有 NVIDIA/RTX", "NVIDIA" in g["name"] or "RTX" in g["name"], g["name"])
    chk("显存总量是 MB 量级（>1GB）", g["vram_total_mb"] > 1024, repr(g["vram_total_mb"]))
    chk("已用显存不超过总量", g["vram_used_mb"] <= g["vram_total_mb"])
    chk("占用 0～100", 0 <= g["util"] <= 100, repr(g["util"]))
    if g.get("power_w") is not None:
        chk("功耗是 W 不是 mW（<400）", g["power_w"] < 400, repr(g["power_w"]))
        chk("功耗不超过上限", g["power_w"] <= (g["power_limit_w"] or 999) + 1)
    chk("走的是 nvml 而不是起进程", g.get("source") == "nvml", str(g.get("source")))
    chk("nvml_reason 空 = 读得到", metrics.nvml_reason() == "", metrics.nvml_reason())
else:
    print(f"  -- 本机没卡或驱动没装：{g.get('why')}（不判红，只核对它说了原因）")
    chk("没卡时必须给出原因，而不是空字符串", bool(g.get("why")), repr(g.get("why")))


print("== 窗口：有卡 ==")
w = MonitorWindow(sampler=fake_sampler())
chk("五行 key 都在", set(w.rows) == {"cpu", "mem", "gpu", "vram", "power"}, str(list(w.rows)))
w.refresh()
chk("CPU 行有百分号", "%" in w.rows["cpu"]["val"].text(), w.rows["cpu"]["val"].text())
chk("内存行有 GB", "GB" in w.rows["mem"]["val"].text(), w.rows["mem"]["val"].text())
chk("显卡行有占用和温度", "42%" in w.rows["gpu"]["val"].text()
    and "61°C" in w.rows["gpu"]["val"].text(), w.rows["gpu"]["val"].text())
chk("显存行是 MB 单位", "MB" in w.rows["vram"]["val"].text(), w.rows["vram"]["val"].text())
chk("功耗行写 W 且带上限", "88.0 W" in w.rows["power"]["val"].text()
    and "170" in w.rows["power"]["val"].text(), w.rows["power"]["val"].text())
chk("脚注说清「不含整机」", "不含整机" in w.note.text(), w.note.text())
chk("脚注 tooltip 给出整机该怎么看", "HWiNFO" in w.note.toolTip(), w.note.toolTip())
chk("12% 不 hot", w.rows["cpu"]["val"].property("hot") is False)

w2 = MonitorWindow(sampler=fake_sampler(cpu=97.0))
w2.refresh()
chk("97% 转 hot", w2.rows["cpu"]["val"].property("hot") is True)
chk("97% 那条也 hot", w2.rows["cpu"]["bar"].property("hot") is True)

print("== 窗口：没卡 ==")
w3 = MonitorWindow(sampler=fake_sampler(gpu={"ok": False, "why": "读不到显卡（nvml 和 nvidia-smi 都没给数据）"}))
w3.refresh()
chk("显卡行把原因写出来", "读不到显卡" in w3.rows["gpu"]["val"].text(), w3.rows["gpu"]["val"].text())
chk("显存取不到时是破折号", w3.rows["vram"]["val"].text() == "—", w3.rows["vram"]["val"].text())
chk("功耗那行也不编数字", w3.rows["power"]["val"].text() in ("—", ""), w3.rows["power"]["val"].text())

print("== 开关：不开就不采 ==")
w4 = MonitorWindow(sampler=fake_sampler())
chk("刚建好 timer 没跑", not w4._timer.isActive())
w4.move(40, 40)
w4.show()
chk("打开后 timer 跑起来", w4._timer.isActive())
w4.hide()
chk("收起后 timer 停了", not w4._timer.isActive())

print("== 挪窗会通知（位置记忆靠它） ==")
hits = []
w4.moved.connect(lambda: hits.append(1))
# 隐藏的窗口 move 不发事件（Qt 会推到 show 时才发），所以先摆出来再挪
w4.show()
w4.move(QPoint(80, 90))
chk("move 后 emit 了一次", len(hits) == 1, str(len(hits)))

print(f"\n{'=' * 40}\n通过 {PASS} · 失败 {FAIL}")
sys.exit(1 if FAIL else 0)
