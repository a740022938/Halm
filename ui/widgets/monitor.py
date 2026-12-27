"""性能监视：一块独立的小窗，看 CPU / 内存 / 显卡。

**为什么是独立窗口**：监控是「想看时瞄一眼」的东西。常驻主窗就是一个永远在跑的计时器
外加一条永远占着版面的横条；独立窗口能做到 **不开 = 零开销**——timer 只在显示时启动，
一关就停（`hideEvent`/`closeEvent` 都收）。

**为什么 1.5 秒一档**：再快人眼跟不上，还会把显卡从低功耗状态反复叫醒；再慢（3 秒）
就抓不到编译、导出这类几秒钟的尖峰。

**读数一律来自 `core.metrics`**：这里只负责把数字排版成人能读的样子，不做任何
「读不到就画个 0」的事——读不到显示「—」，并带原因（tooltip）。

**只报显卡功耗，不报整机**：Windows 台式机拿不到整机瓦数（没有电池、没有系统级功率表），
`nvml` 的 power 是**显卡自己**的。脚注写清楚，免得这块面板被当成整机电表。
"""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QProgressBar,
                               QVBoxLayout, QWidget)

from core import metrics

INTERVAL_MS = 1500

# 超过这个百分比，条和数字转成 warn 色（「它在满载」这件事要一眼看见）
HOT = 85.0
BAR_W = 88          # 进度条定宽（px）
VAL_MIN_W = 172     # 值列定宽：按最长的「12288 / 12288 MB（100%）」留的
                    # 不定宽的话，QLabel 的宽度按初始那个「—」算出来，
                    # 之后数字一变长就被裁成「16」——第一次渲染就是这么翻的。


def pct_text(v) -> str:
    return "—" if v is None else f"{v:.0f}%"


def pair_text(used, total, unit="GB", digits=1) -> str:
    if used is None or total is None or total <= 0:
        return "—"
    return f"{used:.{digits}f} / {total:.{digits}f} {unit}（{100 * used / total:.0f}%）"


class MonitorWindow(QWidget):
    """独立顶窗。关掉只是 hide，对象留着——下次打开立刻有数，不必重新建。"""

    moved = Signal()          # 挪过位置（交给 monitors.MonitorMixin 记进 config）

    def __init__(self, sampler=None, parent=None):
        super().__init__(parent, Qt.Window)
        self.setObjectName("monitorWin")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setWindowTitle("性能监视")
        self.setMinimumWidth(340)
        self._sampler = sampler or metrics.Sampler()
        self._timer = QTimer(self)
        self._timer.setInterval(INTERVAL_MS)
        self._timer.timeout.connect(self.refresh)
        self._build()

    # ---------- 搭界面 ----------

    def _build(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(2)

        # 第一行：左边是「这是什么」，右边是「多久动一次」——两件事合成一行，省一块地方
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        head = QLabel("本机负载")
        head.setObjectName("monTitle")
        top.addWidget(head)
        top.addStretch(1)
        tick = QLabel(f"{INTERVAL_MS / 1000:.1f} 秒")
        tick.setObjectName("monHint")
        tick.setToolTip(f"每 {INTERVAL_MS / 1000:.1f} 秒采一次；关掉窗口就不再采样（不收后台开销）")
        top.addWidget(tick)
        v.addLayout(top)
        # 显卡全名单独一行：'NVIDIA GeForce RTX 3060 · 47% · 64°C' 塞进指标行会把
        # 别的数字挤没（第一版就是这么把 16.4 GB 截成 16 的）。名字常驻，读数走下面那行。
        self.card = QLabel("")
        self.card.setObjectName("monCard")
        self.card.hide()
        v.addWidget(self.card)
        v.addSpacing(8)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(9)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 1)

        self.rows = {}
        specs = [("cpu", "CPU", True), ("mem", "内存", True),
                 ("gpu", "显卡", True), ("vram", "显存", True),
                 ("power", "功耗", False)]
        r = 0
        for key, label, bar in specs:
            cap = QLabel(label)
            cap.setObjectName("monKey")
            grid.addWidget(cap, r, 0, Qt.AlignLeft | Qt.AlignVCenter)

            val = QLabel("—")
            val.setObjectName("monVal")
            val.setProperty("hot", False)   # 属性先立着：QSS 的 [hot="true"] 才切得动
            val.setMinimumWidth(VAL_MIN_W)
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(val, r, 1, Qt.AlignLeft | Qt.AlignVCenter)
            self.rows[key] = {"val": val, "bar": None}

            if bar:
                bar_w = QProgressBar()
                bar_w.setObjectName("meter")
                bar_w.setRange(0, 100)
                bar_w.setValue(0)
                bar_w.setTextVisible(False)
                bar_w.setFixedHeight(6)
                bar_w.setFixedWidth(BAR_W)     # 定宽：条是粗刻度，不该和数字抢地方
                bar_w.setProperty("hot", False)
                grid.addWidget(bar_w, r, 2)
                self.rows[key]["bar"] = bar_w
            r += 1

        grid.setColumnStretch(1, 1)             # 值这列吃余量、左对齐，绝不裁字
        v.addLayout(grid)

        v.addSpacing(6)
        self.note = QLabel("功耗只算显卡本身，不含整机")
        self.note.setToolTip("Windows 台式机读不到整机瓦数（没有电池、也没有系统级功率表）；\n"
                             "这块面板上的「功耗」是显卡自己报的数。要看整机得上 HWiNFO 或墙插功率计。")
        self.note.setObjectName("monHint")
        self.note.setWordWrap(True)
        v.addWidget(self.note)

    # ---------- 采样与写入 ----------

    def refresh(self) -> None:
        snap = self._sampler.snapshot()
        self._paint_cpu(snap.get("cpu"))
        self._paint_mem(snap.get("mem") or {})
        self._paint_gpu(snap.get("gpu") or {})

    def _set(self, key: str, text: str, value=None, hot: bool = False) -> None:
        row = self.rows.get(key)
        if not row:
            return
        row["val"].setText(text)
        row["val"].setToolTip(text)
        if row["bar"] is not None:
            row["bar"].setValue(int(max(0, min(100, value or 0))))
            for w in (row["val"], row["bar"]):
                if bool(w.property("hot")) != hot:
                    w.setProperty("hot", hot)
                    w.style().unpolish(w)
                    w.style().polish(w)
        elif bool(row["val"].property("hot")) != hot:
            row["val"].setProperty("hot", hot)
            row["val"].style().unpolish(row["val"])
            row["val"].style().polish(row["val"])

    def _paint_cpu(self, cpu) -> None:
        text = pct_text(cpu)
        if cpu is None:
            text = "—（刚打开，等第二次采样）"
        self._set("cpu", text, cpu, hot=(cpu or 0) >= HOT)

    def _paint_mem(self, m: dict) -> None:
        if not m.get("ok"):
            self._set("mem", m.get("why") or "读不到")
            return
        self._set("mem", pair_text(m["used_gb"], m["total_gb"]),
                  m["percent"], hot=m["percent"] >= HOT)

    def _paint_gpu(self, g: dict) -> None:
        if not g.get("ok"):
            why = g.get("why") or "读不到显卡"
            self.card.hide()
            self._set("gpu", why)
            self._set("vram", "—")
            self._set("power", "—")
            for k in ("gpu", "vram"):
                if self.rows[k]["bar"] is not None:
                    self.rows[k]["bar"].setValue(0)
            return

        name = (g.get("name") or "").strip()
        if name:
            extra = f" · 共 {g['count']} 张，只看卡 0" if g.get("count", 1) > 1 else ""
            self.card.setText(name + extra)
            self.card.show()
        else:
            self.card.hide()

        bits = [pct_text(g.get("util"))]
        if g.get("temp_c") is not None:
            bits.append(f"{g['temp_c']}°C")
        self._set("gpu", " · ".join(bits), g.get("util"),
                  hot=(g.get("util") or 0) >= HOT or (g.get("temp_c") or 0) >= 85)

        self._set("vram",
                  pair_text(g.get("vram_used_mb"), g.get("vram_total_mb"), "MB", 0),
                  100.0 * (g.get("vram_used_mb") or 0) / (g.get("vram_total_mb") or 1),
                  hot=(100.0 * (g.get("vram_used_mb") or 0) / (g.get("vram_total_mb") or 1)) >= HOT)

        if g.get("power_w") is None:
            self._set("power", "这张卡不报功耗")
        elif g.get("power_limit_w"):
            self._set("power", f"{g['power_w']:.1f} W / 上限 {g['power_limit_w']:.0f} W")
        else:
            self._set("power", f"{g['power_w']:.1f} W")

    def moveEvent(self, ev) -> None:
        super().moveEvent(ev)
        self.moved.emit()

    # ---------- 开关 ----------

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        self.refresh()                    # 立刻刷一次（CPU 这一次只建基线）
        QTimer.singleShot(180, self.refresh)   # 180ms 后再补一次，打开即有两个点可差分
        self._timer.start()

    def hideEvent(self, ev) -> None:
        self._timer.stop()
        super().hideEvent(ev)

    def closeEvent(self, ev) -> None:
        self._timer.stop()
        super().closeEvent(ev)

    def restyle(self) -> None:
        """主题切换后重刷（条的颜色走 QSS，切换时要重新 polish）。"""
        for row in self.rows.values():
            for w in (row["val"], row["bar"]):
                if w is not None:
                    w.style().unpolish(w)
                    w.style().polish(w)
                    w.update()
