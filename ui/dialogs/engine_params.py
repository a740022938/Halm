"""参数表单：照 manifest 的 `params` 段长出控件，一份界面代码伺候所有引擎（S7m-2c-3）。

**为什么不做成一张手写表单。** 手写的话，llama 一页、sd 一页、以后 vLLM 再一页，
每加一台引擎就多抄一遍边距和控件——这正是换皮线在清理的那种事。这里只认
`params` 段的 `type`：int 长数字框、bool 长开关、choice 长下拉、args 长输入框。

改完的值落 `engines/<name>/params.json`（`EngineManager.save_params`），
下次起进程时由 `params.build_args()` 拼进命令行——「保存」就是
「存下值 → 停旧进程 → 按新值起新的」。

`type=="model"` 那几项（S7m-2c-9）长的是「下拉 + ＋目录」：下拉里是各模型根
扫出来的模型，右边按钮能把另一个盘的文件夹加进配置（`model_roots`）。
"""
from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QLabel,
                               QLineEdit, QVBoxLayout)

from core import tokens
from core.infra.engine import params as pm
from ui.widgets import kit


def _lab(text: str, name: str = "", wrap: bool = False) -> QLabel:
    """这一页的标签都走它：省得十几处各写一遍 setObjectName。"""
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    if wrap:
        lab.setWordWrap(True)
    return lab


class ParamsDialog(QDialog):
    """一台引擎的参数页。`params` 是 `[Param, ...]`，`values` 是当前值。"""

    def __init__(self, brief: dict, params: tuple = (), values: dict = None,
                 parent=None, roots=None, on_add_root=None):
        super().__init__(parent)
        brief = dict(brief or {})
        self.brief = brief                  # kind 要留着：模型下拉按它筛后缀
        self.ps = tuple(params or ())
        self._fields = {}
        self._picks = {}                    # key -> 模型下拉（type=="model" 那几项）
        self.roots = list(roots or [])      # 模型根（S7m-2c-9）
        self.on_add_root = on_add_root      # 回调：把一个目录加进配置，返回新的根列表
        self.setWindowTitle(f"调整参数 · {brief.get('label') or brief.get('name')}")
        self.setMinimumWidth(720)

        root = QVBoxLayout(self)
        root.setContentsMargins(tokens.SPACE["md"], tokens.SPACE["md"],
                                tokens.SPACE["md"], tokens.SPACE["md"])
        root.setSpacing(tokens.SPACE["md"])

        head = kit.Band(spacing=10)
        dot = QLabel("●")
        dot.setObjectName("engineDot")
        dot.setProperty("state", "ok")
        dot.setFixedWidth(16)
        head.add(dot)
        col = kit.plain(spacing=2)
        col.box.addWidget(_lab(
            f"调整参数 · {brief.get('label') or brief.get('name')}", "engineName"))
        col.box.addWidget(_lab(self._subtitle(brief), "muted"))
        head.add(col)
        head.stretch()
        root.addWidget(head)
        root.addWidget(_lab(
            "这些行由清单里的 params 段生成——换一台引擎就是另一套，界面代码不用改。"
            "改完点「保存」，壳会先停旧的、再按新值起新的。", "muted", wrap=True))

        card = kit.Card()
        for p in self.ps:
            w = self._field(p, (values or {}).get(p.key, p.default))
            if w is not None:
                self._fields[p.key] = (p, w)
                card.add_row(p.label or p.key, w, hint=p.hint)
        if not self.ps:
            card.add_row("这台没开放参数", _lab("它的清单里没有 params 段", "muted"))
        root.addWidget(card, 1)

        foot = kit.Band(spacing=8)
        back = kit.button("恢复默认", "quiet")
        back.clicked.connect(self._reset)
        foot.add(back)
        foot.stretch()
        cancel = kit.button("取消", "ghost")
        cancel.clicked.connect(self.reject)
        foot.add(cancel)
        save = kit.button("保存", "primary")
        save.clicked.connect(self.accept)
        foot.add(save)
        root.addWidget(foot)

    # ---------- 控件 ----------

    @staticmethod
    def _subtitle(brief: dict) -> str:
        cur = brief.get("current") or {}
        bits = [str(brief.get("name") or "")]
        if cur.get("tag"):
            bits.append(f"{cur['tag']} · {cur['variant']}")
        if brief.get("port"):
            bits.append(f"端口 {brief['port']}")
        return " · ".join(bits)

    def _field(self, p: pm.Param, value):
        """一项参数长什么控件。认不出的类型就不给控件（parse 那关已经拦过了）。"""
        if p.type == "int":
            nf = kit.NumberField(int(value or 0),
                                 int(p.minimum if p.minimum is not None else 0),
                                 int(p.maximum if p.maximum is not None else 999999),
                                 int(p.step or 1), suffix=p.suffix)
            nf.setFixedWidth(kit.NUM_W)
            return nf
        if p.type == "float":
            sp = QDoubleSpinBox()
            sp.setDecimals(2)
            sp.setRange(float(p.minimum if p.minimum is not None else 0.0),
                        float(p.maximum if p.maximum is not None else 999.0))
            sp.setSingleStep(float(p.step or 0.1))
            if p.suffix:
                sp.setSuffix(" " + p.suffix)
            sp.setValue(float(value or 0.0))
            sp.setFixedWidth(kit.NUM_W)
            return sp
        if p.type == "bool":
            return kit.Switch(bool(value))
        if p.type == "choice":
            cb = QComboBox()
            for v, t in p.options:
                cb.addItem(t, v)
            idx = cb.findData(str(value if value is not None else p.default))
            cb.setCurrentIndex(idx if idx >= 0 else 0)
            return cb
        if p.type == "args":
            le = QLineEdit(str(value or ""))
            le.setPlaceholderText("原样追加到命令行末尾，如 --temp 0.7")
            return le
        if p.type == "text":
            return QLineEdit(str(value or ""))
        if p.type == "model":
            return self._model_row(p, value)
        return None

    def _model_row(self, p: pm.Param, value):
        """模型这一行：下拉 + 「＋ 目录」（S7m-2c-9）。

        下拉里是各模型根扫出来的东西，显示「名字 · 大小 · 在哪根」；`data` 存真路径。
        存的仍是人写的那短短一个名字（见 runtime._with_models），换盘换机器还能认得出来。
        """
        box = kit.Band(spacing=8)
        cb = QComboBox()
        cb.setMinimumWidth(360)
        self._picks[p.key] = cb
        self._fill_models(p, str(value or p.default or ""))
        box.add(cb, 1)
        add = kit.button("＋ 目录", "quiet")
        add.setToolTip("把另一个盘的模型文件夹加进来（写进配置的 model_roots，下次开页自动带上）")
        add.clicked.connect(lambda _=False, pp=p: self._add_root(pp))
        box.add(add)
        return box

    def _fill_models(self, p: pm.Param, keep: str = "") -> None:
        from core.infra.engine import models as md
        cb = self._picks.get(p.key)
        if cb is None:
            return
        keep = keep or str(cb.currentData() or "")
        cb.blockSignals(True)
        cb.clear()
        take = md.suffixes_for(self.brief.get("kind"))
        got = md.scan(self.roots, suffixes=take)
        for m in got:
            text = f"{m['stem']}  ·  {m['size_text']}  ·  {m['root']}"
            if m.get("shards", 1) > 1:
                text += f"（共 {m['shards']} 片）"
            cb.addItem(text, m["path"])
        if not got:
            hint = " / ".join(take) if take else "全部后缀"
            cb.addItem(f"（这些目录里没扫到 {hint} 的模型）", "")
        # 存的是短名（IQ2_XS）时，得先解析成路径才跟 data 对得上
        want = md.resolve(keep, self.roots) if keep else ""
        idx = cb.findData(want) if want else -1
        if idx < 0 and keep:
            # 存的那份还没扫到（或不在这些根里）也别丢——原样挂进去，起进程时还会试着解析
            cb.addItem(f"{keep}（当前值，未在扫描结果里）", keep)
            idx = cb.count() - 1
        cb.setCurrentIndex(idx if idx >= 0 else 0)
        cb.blockSignals(False)

    def _add_root(self, p: pm.Param) -> None:
        from PySide6.QtWidgets import QFileDialog
        d = QFileDialog.getExistingDirectory(self, "选一个放模型的文件夹（加进模型根）", "")
        if not d:
            return
        if callable(self.on_add_root):
            got = self.on_add_root(d)
            if got:
                self.roots = list(got)
        elif d not in self.roots:
            self.roots.append(d)
        self._fill_models(p)

    def _read(self, p: pm.Param, w):
        if p.key in self._picks:
            return self._picks[p.key].currentData()
        if isinstance(w, kit.NumberField):
            return w.value()
        if isinstance(w, QDoubleSpinBox):
            return w.value()
        if isinstance(w, kit.Switch):
            return w.isChecked()
        if isinstance(w, QComboBox):
            return w.currentData()
        if isinstance(w, QLineEdit):
            return w.text()
        return p.default

    def _reset(self) -> None:
        """回到 manifest 里的默认（不动磁盘，点保存才落）。"""
        for _key, (p, w) in self._fields.items():
            v = p.default
            if _key in self._picks:
                self._fill_models(p, str(v or ""))
            elif isinstance(w, kit.NumberField):
                w.setValue(int(v or 0))
            elif isinstance(w, QDoubleSpinBox):
                w.setValue(float(v or 0.0))
            elif isinstance(w, kit.Switch):
                w.setChecked(bool(v))
            elif isinstance(w, QComboBox):
                i = w.findData(str(v))
                w.setCurrentIndex(i if i >= 0 else 0)
            elif isinstance(w, QLineEdit):
                w.setText(str(v or ""))

    def values(self) -> dict:
        """规整过的值表（`pm.normalize` 走过一遍，脏值进不了命令行）。"""
        raw = {k: self._read(p, w) for k, (p, w) in self._fields.items()}
        return pm.normalize(self.ps, raw)


__all__ = ["ParamsDialog"]
