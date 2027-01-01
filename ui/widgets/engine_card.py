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

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (QComboBox, QGridLayout, QLabel, QMenu, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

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


def _brief_val(p: dict, v) -> str:
    """摘要里一格值怎么显示：路径只留文件名。

    `vae` / `llm` / `model` 存的是真路径，整条路写进摘要会把一行撑到卡片外
    （2c-10 真件图上 sd 那台就是这样把右上的按钮挤没了）。卡片只负责「一眼认出
    是哪个文件」，全路径去「调整参数」里看。
    """
    s = str(v)
    if p.get("type") in ("model", "text") and ("\\" in s or "/" in s):
        s = os.path.basename(s.replace("\\", "/"))
    if p.get("type") in ("model", "text"):
        # 模型/编码器这类文件名都很长且前缀就够认（minimax_h3_image… / qwen3vl_32b…）。
        # 留 16 个字符：一眼认得出是哪一份，又不会把摘要撑出一行。
        return s if len(s) <= 16 else s[:14] + "…"
    return s if len(s) <= 34 else s[:31] + "…"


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
        bits.append(f"{p.get('label') or p['key']} {_brief_val(p, v)}")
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

        # 这台是不是「要 Python 环境」的那种（S7m-2c-13）：是的话头图的语义
        # 从「装一版引擎」变成「装环境」——它压根没有版本目录可装。
        self.env = b.get("runtime") or None
        self.env_ok = bool((self.env or {}) and (b.get("env") or {}).get("installed"))
        self.ready = self.env_ok if self.env else bool(b.get("installed"))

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

        self.go = kit.button("停止" if self.ready else "启动",
                             "ghost" if self.ready else "primary")
        if self.env and not self.env_ok:
            self.go.setText("安装环境")
            self.go.setEnabled(True)
            self.go.setToolTip("点它会下载并配一套独立环境（torch 等，首次约 3 GB；"
                               f"装在 engines/{b.get('name')}/runtime/，不碰壳自己的 venv）")
            self.go.clicked.connect(lambda: self._call("env_install"))
        elif not self.ready:
            # #37：未装时不摆一颗灰着的「启动」——那看着像坏了。直接说「安装引擎」，
            # 点了和「上游」那一行的按钮是同一回事。
            can_pull = bool(self.brief.get("release") or self.brief.get("manual"))
            self.go.setText("安装引擎")
            self.go.setEnabled(can_pull)
            if can_pull:
                self.go.setToolTip("下载并装好这一台的引擎，装完再点它启动")
            else:
                self.go.setToolTip("这一台没配发布源，得手动放包："
                                   "点下面的「打开目录」，把包解到引擎目录里")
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

        if self.env:
            # 环境型引擎：这一行说「环境」，不说「模型」——它要的不是 gguf，是解释器与包
            g.addWidget(_kv("环境"), 1, 0)
            env_st = (b.get("env") or {})
            if self.env_ok:
                self.env_text = _val("● 已就绪 · Python %s" % (env_st.get("python") or "?"))
                self.env_text.setProperty("tone", "ok")
            else:
                bits = ["未安装"]
                n = len(self.env.get("pip") or ())
                bits.append(f"要跑 {n} 条 pip 安装" if n else "建个空环境即可")
                self.env_text = _val("○ " + " · ".join(bits))
                self.env_text.setProperty("tone", "warn")
            self.env_text.setToolTip(str(env_st.get("path") or ""))
            g.addWidget(self.env_text, 1, 1, 1, 3)
        else:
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

        # —— 预设：清单里写了几套实测最优，一键换档（S7m-2c-10） ——
        #   只在 manifest 有 presets 段时出现；换档就是「存一组值」，不重启。
        self.preset = None
        if b.get("presets"):
            pre = kit.Band(spacing=8)
            pre.add(_kv("预设"))
            self.preset = QComboBox()
            self.preset.setMinimumWidth(280)
            for it in b["presets"]:
                self.preset.addItem(f"{it.get('label') or it.get('key')}", it.get("key"))
            idx = self.preset.findData(b.get("preset") or "")
            if idx < 0:
                self.preset.insertItem(0, "自定义（手调过）", "")
                idx = 0
            self.preset.setCurrentIndex(idx)
            pre.add(self.preset)
            self.preset_note = QLabel(self._preset_note())
            self.preset_note.setObjectName("muted")
            pre.add(self.preset_note)
            pre.stretch()
            self.add(pre)

        # —— 参数摘要 + 两颗入口 ——
        self.add_divider()
        line = kit.Band(spacing=8)
        line.add(_kv("参数"))
        self._sum_text = summary(b.get("params"), self._values())
        pv = _val(self._sum_text)
        pv.setToolTip("这些值在 engines/%s/params.json 里；点「调整参数」改" % b.get("name"))
        pv.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.sum_val = pv
        line.add(pv, 1)
        line.stretch()
        self.params_btn = kit.button("调整参数" if b.get("params") else "没开放参数", "ghost")
        self.params_btn.setEnabled(bool(b.get("params")))
        if not b.get("params"):
            self.params_btn.setToolTip("这台引擎的 manifest 里没写 params 段")
        if self.env:
            # 环境型引擎没有「哪一版」：这颗按钮换成打开源码目录
            self.ver_btn = kit.button("打开源码", "ghost")
            self.ver_btn.setToolTip("源码在 engines/%s/src/（带 .git，升级就是 git pull）"
                                    % b.get("name"))
            self.ver_btn.clicked.connect(lambda: self._call("open_src"))
        else:
            self.ver_btn = kit.button("切换版本…", "ghost")
            self.ver_btn.setEnabled(bool(b.get("versions")))
        line.add(self.params_btn)
        line.add(self.ver_btn)
        # 注（#37）这一行挪到「上游 / 模型」两段之后才 add —— 没装的人先把安装入口
        # 顶上来，装好了再往下找参数。落点在下面 set_models 之后。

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

        # —— 模型：这台要的权重在不在位，缺就地下（S7m-2c-13r） ——
        #   引擎包装好、模型没下，是「装了却出不了图」最常见的那堵墙。账本在
        #   core/infra/engine/model_packs.json，不写进 manifest：同一份权重可能被
        #   两台引擎共用，写进清单会被抄两遍、改的时候漏一份。
        self._models = None
        self._mdl_mode = "install"
        self.mdl = kit.Band(spacing=8)
        self.mdl_kv = _kv("模型")
        self.mdl.add(self.mdl_kv)
        self.mdl_text = _val("—")
        self.mdl.add(self.mdl_text)
        self.mdl.stretch()
        self.mdl_hint = QLabel("")
        self.mdl_hint.setObjectName("muted")
        self.mdl.add(self.mdl_hint)
        self.mdl_btn = kit.button("下载模型", "primary")
        self.mdl.add(self.mdl_btn)
        self.add(self.mdl)
        self.mdl_bar = kit.Progress(0)
        self.mdl_bar.setVisible(False)
        self.add(self.mdl_bar)
        self.set_models(b.get("models"))
        self.add(line)        # 参数 / 版本这行放最后（#37：未装时先把安装入口顶上去）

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
        if getattr(self, "env", None):
            # 环境型引擎：源码在不在、环境装没装，比「哪一版」有用
            bits.append("Python 工程")
            bits.append("环境已就绪" if self.env_ok else "环境未装")
        else:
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
        if self.env:
            return ("环境在 engines/%s/runtime" % b.get("name")) if not self.env_ok \
                else "源码 %s" % ((self.env.get("entry") or "").rsplit("/", 1)[0] or "—")
        if not b.get("installed"):
            return "往 engines/%s/ 里放一版" % b.get("name")
        return f"{len(b.get('versions') or [])} 版 · {b.get('used_text') or '—'}"

    def _values(self) -> dict:
        return dict(self.brief.get("values") or {})

    def resizeEvent(self, e) -> None:           # noqa: N802
        """宽度变了就把摘要重新省一遍——它右边还挂着两颗按钮，不能被它挤出去。

        **延到下一轮事件循环算**：resizeEvent 里读到的是旧宽度，当场 elide 会把
        摘要省成只剩一两项（真件图上就是这样）。`singleShot(0)` 之后布局已经把
        新宽度发下来，再省才准。
        """
        super().resizeEvent(e)
        QTimer.singleShot(0, self._fit_summary)

    def _fit_summary(self) -> None:
        pv = getattr(self, "sum_val", None)
        if pv is None:
            return
        text = getattr(self, "_sum_text", "") or ""
        # 按卡片宽度估可用宽度：左边「参数」标签 46 + 右边两颗按钮约 220 + 间隙。
        # 别用 pv.width()——resizeEvent 那一刻布局还没把新宽度发下来，会读到旧值，
        # 于是摘要被省成只剩两项（真件图上一眼看出来）。
        room = max(140, self.width() - 240)
        fm = QFontMetrics(pv.font())
        pv.setText(fm.elidedText(text, Qt.ElideRight, room) if text else "")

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
        self.mdl_btn.clicked.connect(self._on_models)
        if self.preset is not None:
            self.preset.activated.connect(self._on_preset)

    def _on_preset(self, _idx: int) -> None:
        """人选了另一档：把 key 交给页面（页面存值、必要时说一句要重启）。"""
        key = self.preset.currentData() or ""
        if not key:
            return                      # 「自定义」不是一档，选它什么都不做
        self._call("preset", key)

    def _preset_note(self) -> str:
        key = str(self.brief.get("preset") or "")
        for it in self.brief.get("presets") or []:
            if it.get("key") == key:
                return str(it.get("note") or "")
        return ""

    def _on_go(self) -> None:
        """在跑就停、停着就起；还没装就先把它装上——同一颗按钮按状态说话。"""
        if not self.ready and not self.env:
            self._call("install")
            return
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
        self._sum_text = summary(self.brief.get("params"), self._values())
        QTimer.singleShot(0, self._fit_summary)
        self.set_models(self.brief.get("models"))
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
        if self.env:
            text = "未装环境" if not self.env_ok else _TEXT.get(st, "已停止")
        elif not installed and st == "down":
            text = "未安装"
        self.state.setText(text)
        self.state.setProperty("state", st)
        self.state.style().unpolish(self.state)
        self.state.style().polish(self.state)
        if self.env and not self.env_ok:
            self.go.setText("安装环境")
        else:
            self.go.setText("停止" if st == "ok" else "启动")
        if st == "ok":
            self.uptime.setText(self._uptime)
            # 通了就说「正常」：原先这一格在运行中固定写「—」，看着像没探到（2c-7 真件图里发现的）
            self.probe.setText(detail or "正常")
        else:
            self.uptime.setText("")
            if detail:
                self.probe.setText(detail)
        # 状态刷新（探活每 2s 一次）时顺带把摘要按当前宽度省一遍：
        # 这时布局早已稳定，elide 用的宽度才是对的。
        self._fit_summary()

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
            err = str(info["error"])
            self.up_text.setText("问不到")
            # 48 字硬截会正好截在 `[SSL: CERTIFICATE_VERIFY_FAILED]` 中间，看的人拿不到线索：
            # 行内放到 96 字、悬停看全文（全文里带直连/镜像两条腿各自的失败原因）。
            self.up_hint.setText(err if len(err) <= 96 else err[:96] + "…")
            self.up_hint.setToolTip(err)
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

    # ---------- 模型（S7m-2c-13r） ----------

    def set_models(self, info: dict = None) -> None:
        """这台引擎要的权重：`{items, need, size_text, need_size_text, ok_all}`。

        **清单里没有这台引擎的条目**（#52 之后是常态）不再整段消失——那正是 1.1.4
        新机器上看到的样子：装了引擎、要模型、却什么都不说。改成摆一句话：
        「还没检测到模型」+ 一颗「填仓库下模型」，点了能自己去 HF 拿一份。
        真不需要模型的（环境型 / 没有 `type=model` 参数的）依旧整段不出现。
        """
        if info is not None:
            self._models = dict(info or {})
        info = self._models or {}
        rows = info.get("items") or []
        if not rows:
            if not self._needs_model():
                self.mdl.setVisible(False)
                self.mdl_bar.setVisible(False)
                return
            self.mdl.setVisible(True)
            self.mdl_bar.setVisible(False)
            self._mdl_mode = "pull"
            self.mdl_kv.setText("模型")
            self.mdl_text.setText("还没检测到")
            self.mdl_hint.setText("模型目录里没扫到能用的权重")
            self.mdl_hint.setToolTip("")
            self.mdl_btn.setText("填仓库下模型")
            self.mdl_btn.setEnabled(True)
            self.mdl_btn.setToolTip("填一个 HF 仓库名（如 unsloth/Qwen3-8B-GGUF），"
                                    "列出里面的权重自己挑一份下到模型目录")
            return
        self.mdl.setVisible(True)
        self.mdl_bar.setVisible(False)
        self._mdl_mode = "install"
        self.mdl_kv.setText("模型")
        have = sum(1 for r in rows if r.get("ok"))
        self.mdl_text.setText(f"{have}/{len(rows)} 在位 · {info.get('size_text') or '—'}")
        need = info.get("need") or []
        if need:
            self.mdl_hint.setText(f"缺 {len(need)} 个 · {info.get('need_size_text') or '—'}")
            self.mdl_btn.setText("下载模型")
            self.mdl_btn.setEnabled(True)
            self.mdl_btn.setToolTip("按清单里的地址下缺的那几个（镜像优先），下完按大小与 sha256 校验")
        else:
            self.mdl_hint.setText("都在位")
            self.mdl_btn.setText("都在位")
            self.mdl_btn.setEnabled(False)
            self.mdl_btn.setToolTip("这一台要的权重都找到了；想放别处也行，参数里写文件名即可")

    def _needs_model(self) -> bool:
        """这台是不是「非有模型才能跑」的：清单里有 `type=="model"` 的那一项。

        环境型引擎（ComfyUI 那类）不进这一路——它要的是解释器与包，不是 gguf。
        """
        if getattr(self, "env", None):
            return False
        for p in self.brief.get("params") or ():
            if p.get("type") == "model":
                return True
        return False

    def _on_models(self) -> None:
        """「下载模型」这颗按钮按当前形态分流：清单里有条目就走批量补，没有就走手填仓库。"""
        if getattr(self, "_mdl_mode", "install") == "pull":
            self._call("models_pull")
        else:
            self._call("models_install")

    def set_models_progress(self, done: int, total: int, speed: float = 0,
                            label: str = "") -> None:
        total = int(total or 0)
        done = int(done or 0)
        self.mdl_bar.setVisible(True)
        self.mdl_kv.setText("下载")
        self.mdl_bar.set_value((done / total) if total else 0.0)
        pct = int(done * 100 / total) if total else 0
        self.mdl_text.setText(f"{pct}%")
        bits = []
        if speed:
            bits.append(f"{ov.fmt_size(speed)}/s")
        if done and total:
            bits.append(f"{ov.fmt_size(done)} / {ov.fmt_size(total)}")
        if label:
            bits.append(label)
        self.mdl_hint.setText(" · ".join(bits))
        self.mdl_bar.setToolTip(f"{ov.fmt_size(done)} / {ov.fmt_size(total)}")
        self.mdl_btn.setText("下载中")
        self.mdl_btn.setEnabled(False)

    def set_models_failed(self, detail: str) -> None:
        self.mdl_bar.setVisible(False)
        self.mdl_kv.setText("模型")
        self.mdl_hint.setText(str(detail)[:60])
        self.mdl_btn.setText("重试")
        self.mdl_btn.setEnabled(True)


def _date(mtime) -> str:
    try:
        import datetime
        return datetime.date.fromtimestamp(float(mtime or 0)).isoformat()
    except (OSError, ValueError, OverflowError):
        return "—"


__all__ = ["EngineCard", "hms", "model_arg", "model_of", "summary"]
