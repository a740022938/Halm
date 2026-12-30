"""引擎卡：一台自管引擎在「引擎中心」里长什么样（S7m-2c-3）。

**为什么单开一个件。** 引擎卡上有三类东西挤在同一个竖条里：**状态**（灯、胶囊、
跑了多久）、**它的身份**（名字、哪台、哪一版、听哪个口、哪个模型）、**能动它的东西**
（启动/停止、参数、版本）。三样东西各写一段代码拼，页面上就会长出三套边距；
这里把它们按「头 / 元信息 / 参数摘要 / 版本抽屉」四段固定下来。

卡只画，不做事：点按钮一律回调给调用方（`ctl` 那本字典）。这样它能在测试里
不碰进程、不碰网络地被断言（见 `tests/test_engine_center.py`）。

状态灯与胶囊的语义跟顶栏那盏灯同一套：绿=在跑、琥珀=正在起、红=应答不对、
灰=没起/未安装。灯只认颜色，字说了算——所以胶囊里写的是「运行中／已停止」。
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QGridLayout, QLabel, QMenu, QToolButton,
                               QVBoxLayout, QWidget)

from core.infra.engine import overview as ov
from ui.widgets import kit

_LAMP = {"ok": "●", "loading": "●", "error": "●", "down": "○"}
_TEXT = {"ok": "运行中", "loading": "正在起", "error": "应答不对", "down": "已停止"}
# 参数摘要最多摆几项：再多一行就挤成一片，剩下的折成「…」进「调整参数」看
_SUMMARY_MAX = 4


def hms(secs) -> str:
    """跑了多久：02:14:07。不满一小时也补上 00:，看着像在走。"""
    try:
        s = max(0, int(secs or 0))
    except (TypeError, ValueError):
        s = 0
    return f"{s // 3600:02d}:{(s % 3600) // 60:02d}:{s % 60:02d}"


def _kv(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("muted")
    lab.setFixedWidth(46)
    return lab


def _val(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("engineVal")
    return lab


def model_of(b: dict) -> str:
    """这台现在选的是哪个模型：先看 `type=="model"` 的参数值（2c-9 起模型是可选参数），
    没有这种参数才回退到从 args 里认 `-m`（老清单）。"""
    vals = b.get("values") or {}
    for pb in b.get("params") or ():
        if pb.get("type") == "model":
            v = str(vals.get(pb.get("key")) or pb.get("default") or "")
            return v
    return ""


def model_arg(args) -> str:
    """从 args 里认出「这台加载哪个模型」：`-m` / `--model` 后面那个。认不出给空串。"""
    args = list(args or ())
    for i, a in enumerate(args):
        if a in ("-m", "--model", "-md", "--diffusion-model") and i + 1 < len(args):
            return str(args[i + 1])
    return ""


def summary(params, values=None) -> str:
    """参数摘要一句话：「上下文 32768 · GPU 层数 99 · …」。"""
    vals = dict(values or {})
    bits = []
    for p in params or ():
        if p.get("type") == "args":
            continue
        v = vals.get(p["key"], p.get("default"))
        if p.get("type") == "bool":
            if not v:
                continue
            bits.append(p.get("label") or p["key"])
            continue
        if v is None or v == "":
            continue
        bits.append(f"{p.get('label') or p['key']} {v}")
    if not bits:
        return "没开放参数"
    head = " · ".join(bits[:_SUMMARY_MAX])
    return head + (" …" if len(bits) > _SUMMARY_MAX else "")


class EngineCard(kit.Card):
    """一台引擎一张卡。`ctl` 里能有的键：start / stop / params / open_dir /
    versions（切抽屉显隐）/ switch / delete。缺哪个那颗按钮就不接。"""

    def __init__(self, brief: dict, ctl: dict = None, parent=None):
        super().__init__(parent)
        self.brief = dict(brief or {})
        self.ctl = dict(ctl or {})
        self._uptime = ""
        self._rel_info = None            # 上游问回来的那一份：重画后要能放回去
        self._draw()

    # ---------- 画 ----------

    def _draw(self) -> None:
        b = self.brief
        while self.body.count():
            it = self.body.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

        head = kit.Band(spacing=10)
        self.dot = QLabel(_LAMP["down"])
        self.dot.setObjectName("engineDot")
        self.dot.setProperty("state", "down")
        self.dot.setFixedWidth(16)
        head.add(self.dot)

        col = kit.plain(spacing=2)
        self.name = QLabel(b.get("label") or b.get("name") or "")
        self.name.setObjectName("engineName")
        self.sub = QLabel(self._subtitle())
        self.sub.setObjectName("muted")
        col.box.addWidget(self.name)
        col.box.addWidget(self.sub)
        head.add(col)
        head.stretch()

        self.state = QLabel("已停止")
        self.state.setObjectName("engineState")
        self.state.setProperty("state", "down")
        head.add(self.state)
        self.uptime = QLabel("")
        self.uptime.setObjectName("muted")
        head.add(self.uptime)

        self.go = kit.button("停止" if b.get("installed") else "启动",
                             "ghost" if b.get("installed") else "primary")
        if not b.get("installed"):
            self.go.setEnabled(False)
            self.go.setToolTip("还没装这一版：先把引擎包放进 "
                               f"engines/{b.get('name')}/<tag>-<variant>/（S7m-2c-4 接下载）")
        head.add(self.go)

        more = kit.icon_button("⋯", "更多：打开目录 / 看这一台的说明")
        menu = QMenu(more)
        menu.addAction("打开引擎目录").triggered.connect(lambda: self._call("open_dir"))
        menu.addAction("打开它的清单").triggered.connect(self._open_manifest)
        menu.addSeparator()
        menu.addAction("卸载这台…").triggered.connect(lambda: self._call("uninstall"))
        more.clicked.connect(
            lambda: menu.exec(more.mapToGlobal(more.rect().bottomLeft())))
        head.add(more)
        self.add(head)
        self.add_divider()

        # —— 元信息：两列 grid，标签列定宽，行行对齐 ——
        box = kit.plain()
        g = QGridLayout()
        box.box.addLayout(g)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(6)

        g.addWidget(_kv("端口"), 0, 0)
        g.addWidget(_val(str(b.get("port") or "—")), 0, 1)
        g.addWidget(_kv("端点"), 0, 2)
        g.addWidget(_val(b.get("url") or "—"), 0, 3)
        self.probe = QLabel("—")
        self.probe.setObjectName("muted")
        self.probe.setFixedWidth(110)
        if b.get("url"):
            g.addWidget(_kv("探活"), 0, 5)
            g.addWidget(self.probe, 0, 6)

        model = model_of(b) or model_arg(b.get("args"))
        g.addWidget(_kv("模型"), 1, 0)
        mlab = _val(os.path.basename(model) if model else "—")
        if model:
            mlab.setToolTip(model)
        g.addWidget(mlab, 1, 1, 1, 3)
        self.where = QLabel(self._where())
        self.where.setObjectName("muted")
        g.addWidget(self.where, 1, 5, 1, 2)
        g.setColumnStretch(4, 1)
        g.setColumnStretch(7, 1)
        self.add(box)

        # —— 参数摘要 + 两颗入口 ——
        self.add_divider()
        line = kit.Band(spacing=8)
        line.add(_kv("参数"))
        pv = _val(summary(b.get("params"), self._values()))
        pv.setToolTip("这些值在 engines/%s/params.json 里；点「调整参数」改" % b.get("name"))
        line.add(pv)
        line.stretch()
        self.params_btn = kit.button("调整参数" if b.get("params") else "没开放参数", "ghost")
        self.params_btn.setEnabled(bool(b.get("params")))
        if not b.get("params"):
            self.params_btn.setToolTip("这台引擎的 manifest 里没写 params 段")
        self.ver_btn = kit.button("切换版本…", "ghost")
        self.ver_btn.setEnabled(bool(b.get("versions")))
        line.add(self.params_btn)
        line.add(self.ver_btn)
        self.add(line)

        # —— 升级段：上游是哪个版本、要装的话进度在哪（没配发布源就整段不出现） ——
        self.up = kit.Band(spacing=8)
        self.up_kv = _kv("上游")
        self.up.add(self.up_kv)
        self.up_text = _val("正在问…")
        self.up.add(self.up_text)
        self.up.stretch()
        self.up_hint = QLabel("")
        self.up_hint.setObjectName("muted")
        self.up.add(self.up_hint)
        self.up_btn = kit.button("安装", "primary")
        self.up_btn.setEnabled(False)
        self.up.add(self.up_btn)
        self.add(self.up)
        self.up_bar = kit.Progress(0)
        self.up_bar.setVisible(False)
        self.add(self.up_bar)
        self.set_release(self._rel_info)      # 重画之后把「上游那一段」放回原样

        # —— 版本抽屉（默认藏着） ——
        self.drawer = QWidget()
        self.drawer.setObjectName("kitPlain")
        dv = QVBoxLayout(self.drawer)
        dv.setContentsMargins(0, 0, 0, 0)
        dv.setSpacing(6)
        self._fill_drawer(dv)
        self.drawer.setVisible(False)
        self.add(self.drawer)

        self._bind()
        self.refresh(b, keep_state=True)

    def _subtitle(self) -> str:
        b = self.brief
        bits = [str(b.get("name") or "")]
        cur = b.get("current") or {}
        if cur.get("tag"):
            bits.append(f"{cur['tag']} · {cur['variant']}")
        else:
            bits.append("还没选版本" if b.get("installed") else "还没装")
        if b.get("binary") and cur.get("server_ok") is False:
            bits.append("exe 不在")
        return " · ".join(bits)

    def _where(self) -> str:
        """右上那格：装了就说装了几版 / 占多大，没装就说该往哪放。"""
        b = self.brief
        if not b.get("installed"):
            return "往 engines/%s/ 里放一版" % b.get("name")
        return f"{len(b.get('versions') or [])} 版 · {b.get('used_text') or '—'}"

    def _values(self) -> dict:
        return dict(self.brief.get("values") or {})

    def _fill_drawer(self, box) -> None:
        b = self.brief
        rows = b.get("versions") or []
        if not rows:
            tip = QLabel("这台还没装任何版本。装好以后这里会列出「当前 / 旧的」，"
                         "点「切到」换版本、点「删除」清旧的——当前那一版永远删不掉。")
            tip.setObjectName("muted")
            tip.setWordWrap(True)
            box.addWidget(tip)
            return
        for r in rows:
            row = kit.plain(vertical=False, spacing=10)
            ver = QLabel(f"{r['tag']} · {r['variant']}")
            ver.setObjectName("engineVer")
            ver.setFixedWidth(178)
            row.box.addWidget(ver)
            if r.get("current"):
                chip = QLabel("当前")
                chip.setObjectName("engineChip")
                chip.setFixedWidth(46)
                chip.setAlignment(Qt.AlignCenter)
                row.box.addWidget(chip)
            else:
                row.box.addSpacing(46)
            when = QLabel(_date(r.get("mtime")))
            when.setObjectName("muted")
            when.setFixedWidth(96)
            row.box.addWidget(when)
            size = QLabel(str(r.get("size_text") or "—"))
            size.setObjectName("muted")
            size.setFixedWidth(70)
            size.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.box.addWidget(size)
            row.box.addStretch(1)
            if not r.get("exe_ok"):
                miss = QLabel("exe 不在")
                miss.setObjectName("muted")
                row.box.addWidget(miss)
            if r.get("current"):
                ob = kit.button("打开目录", "quiet")
                ob.clicked.connect(lambda: self._call("open_dir"))
                row.box.addWidget(ob)
            else:
                sb = kit.button("切到", "ghost")
                sb.clicked.connect(lambda _=False, d=r["dir"]: self._call("switch", d))
                row.box.addWidget(sb)
                db = kit.button("删除", "quiet")
                db.clicked.connect(lambda _=False, d=r["dir"]: self._call("delete", d))
                row.box.addWidget(db)
            box.addWidget(row)

    def _bind(self) -> None:
        self.go.clicked.connect(self._on_go)
        self.params_btn.clicked.connect(lambda: self._call("params"))
        self.ver_btn.clicked.connect(self._toggle_drawer)
        self.up_btn.clicked.connect(self._on_up)

    def _on_go(self) -> None:
        """在跑就停、停着就起——同一颗按钮，按现在的状态说话。"""
        if self._state == "ok":
            self._call("stop")
        else:
            self._call("start")

    def _toggle_drawer(self) -> None:
        show = not self.drawer.isVisible()
        self.drawer.setVisible(show)
        self.ver_btn.setText("收起版本" if show else "切换版本…")
        self._call("versions", show)

    def _on_up(self) -> None:
        """「安装 / 重试」都走这里：装由页面去下，卡只负责说「开始了」。"""
        self._call("install")

    def _open_manifest(self) -> None:
        p = str(self.brief.get("manifest_path") or "")
        if p and os.path.isfile(p):
            os.startfile(p)                 # noqa: S606 用户自己点开一份 json，不是执行

    def _call(self, key: str, *args) -> None:
        fn = self.ctl.get(key)
        if callable(fn):
            fn(*args)

    # ---------- 刷新 ----------

    _state = "down"

    def refresh(self, brief: dict = None, keep_state: bool = False) -> None:
        """数据变了重画；`keep_state=True` 时不把运行态按回「已停止」。"""
        if brief is not None:
            self.brief = dict(brief)
        state = self._state if keep_state else "down"
        self._draw_state(state, "")

    def _draw_state(self, state: str, detail: str) -> None:
        self._state = state if state in _LAMP else "down"
        st = self._state
        installed = bool(self.brief.get("installed"))
        self.dot.setText(_LAMP.get(st, "○"))
        self.dot.setProperty("state", st)
        self.dot.style().unpolish(self.dot)
        self.dot.style().polish(self.dot)
        text = _TEXT.get(st, "已停止")
        if not installed and st == "down":
            text = "未安装"
        self.state.setText(text)
        self.state.setProperty("state", st)
        self.state.style().unpolish(self.state)
        self.state.style().polish(self.state)
        self.go.setText("停止" if st == "ok" else "启动")
        if st == "ok":
            self.uptime.setText(self._uptime)
            # 通了就说「正常」：原先这一格在运行中固定写「—」，看着像没探到（2c-7 真件图里发现的）
            self.probe.setText(detail or "正常")
        else:
            self.uptime.setText("")
            if detail:
                self.probe.setText(detail)

    def set_state(self, state: str, detail: str = "", uptime: str = "") -> None:
        """外部（探活线程 / 起停回调）告诉它现在什么状态。"""
        if uptime:
            self._uptime = uptime
        elif self._state != state:
            self._uptime = ""
        self._draw_state(state, detail)

    # ---------- 升级（S7m-2c-4b） ----------

    def set_release(self, info: dict = None) -> None:
        """上游问回来了：`{tag, total, newer, error?}`。没配发布源整段不出现。"""
        if info is not None:
            self._rel_info = info
        if not self.brief.get("release"):
            self.up.setVisible(False)
            self.up_bar.setVisible(False)
            return
        self.up.setVisible(True)
        self.up_kv.setText("上游")
        if info is None:
            self.up_text.setText("正在问上游…")
            self.up_hint.setText("")
            self.up_btn.setText("安装")
            self.up_btn.setEnabled(False)
            return
        if info.get("error"):
            self.up_text.setText("问不到")
            self.up_hint.setText(str(info["error"])[:48])
            self.up_btn.setText("重试")
            self.up_btn.setEnabled(True)
            return
        tag = str(info.get("tag") or "—")
        self.up_text.setText(f"{tag} · {ov.fmt_size(info.get('total'))}")
        self.up_bar.setVisible(False)
        if info.get("have_it"):
            self.up_hint.setText("已装过这版")
            self.up_btn.setText("已装")
            self.up_btn.setEnabled(False)
        elif info.get("newer"):
            self.up_hint.setText("有新版本")
            self.up_btn.setText("安装")
            self.up_btn.setEnabled(True)
        else:
            self.up_hint.setText("已是最新")
            self.up_btn.setText("已是这版")
            self.up_btn.setEnabled(False)

    def set_progress(self, done: int, total: int, speed: float = 0, name: str = "") -> None:
        """正在下：条子走动，文案只报百分比与速度（精确读数在 tooltip 里）。"""
        total = int(total or 0)
        done = int(done or 0)
        self.up_bar.setVisible(True)
        self.up_kv.setText("下载")
        self.up_bar.set_value((done / total) if total else 0.0)
        pct = int(done * 100 / total) if total else 0
        bits = [f"{pct}%"]
        if speed:
            bits.append(f"{ov.fmt_size(speed)}/s")
        if name:
            bits.append(name)
        self.up_text.setText(f"{pct}%")
        self.up_hint.setText(" · ".join(bits[1:]) if len(bits) > 1 else "")
        self.up_bar.setToolTip(f"{ov.fmt_size(done)} / {ov.fmt_size(total)}")
        self.up_btn.setText("安装中")
        self.up_btn.setEnabled(False)

    def set_install_done(self, tag: str) -> None:
        self.up_bar.setVisible(False)
        self.up_kv.setText("上游")
        self.up_bar.set_value(1.0)
        self.up_text.setText(f"已装 {tag}")
        self.up_hint.setText("点「切换版本…」切过去")
        self.up_btn.setText("已装")
        self.up_btn.setEnabled(False)

    def set_install_failed(self, detail: str) -> None:
        self.up_bar.setVisible(False)
        self.up_kv.setText("上游")
        self.up_hint.setText(str(detail)[:60])
        self.up_btn.setText("重试")
        self.up_btn.setEnabled(True)


def _date(mtime) -> str:
    try:
        import datetime
        return datetime.date.fromtimestamp(float(mtime or 0)).isoformat()
    except (OSError, ValueError, OverflowError):
        return "—"


__all__ = ["EngineCard", "hms", "model_arg", "model_of", "summary"]
