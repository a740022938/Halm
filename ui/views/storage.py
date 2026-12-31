"""存储页：数据有多大、哪些是可以清的。

用户不是程序员，这一页只回答两个问题——**占了多少**、**能不能清**。
所以只有两块：一块「附件」，一块「浏览器档案」，各自三行数字、一颗按钮。

两块清的东西性质不一样，说法也不一样：
  · 附件——删会话留下的孤儿图，**删了就真没了**（旧对话里那块变成「这张图已经找不到了」）
  · 浏览器缓存——网页缓存/组件包/崩溃现场，**删了浏览器自己重建**，登录态和扩展一个不动

都不自动清、不后台清：这两下都会真删磁盘上的东西，必须本人看过数字再按。

算得慢（附件 0.6 秒、档案 0.6 秒、整个 data 0.3 秒），所以分三步算、算一步画一步，
不然点进这一页会愣住一两秒像卡死。切到这一页才开始算，不预扫。
"""
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QVBoxLayout, QWidget

from core import attach, profile
from core.infra import config, diag, store
from core.infra import logging as runlog
from ui.widgets import kit


def _size(n: int) -> str:
    n = max(0, int(n or 0))
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} GB"
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"


def _dir_bytes(p: Path) -> int:
    total = 0
    try:
        for f in p.rglob("*"):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                continue
    except OSError:
        return total
    return total


def _label(text: str, name: str = "muted") -> QLabel:
    lb = QLabel(text)
    lb.setObjectName(name)
    lb.setWordWrap(True)
    return lb


class StoragePanel(QWidget):
    """设置页第四页「存储」。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._info = {"total": 0, "total_bytes": 0, "orphans": 0,
                      "orphan_bytes": 0, "files": []}
        self._prof = {}
        self._n_sess = 0
        self._total_data = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)   # 与设置里另外三页同一个页边
        lay.setSpacing(12)

        # ---------- 附件 ----------
        # 三颗 KPI 排一行：占了多少 / 能清多少 / 整盘多少。数字先给，句子后说——
        # 这一页的问题只有两个（占了多少、能不能清），用大数字回比用一句话回快。
        c1 = kit.Card("附件", "删对话只删聊天记录，图还留在盘上；这里清的就是「对话已经没了、"
                            "却还占着地方」的图。刚存 24 小时内的不动，清掉后旧对话里会显示"
                            "「这张图已经找不到了」，删了找不回来。")
        self.k_attach = kit.StatCard("正在统计…", "正在统计…")
        self.k_orphan = kit.StatCard("—", "正在统计…")
        self.k_data = kit.StatCard("—", "整个 data 目录（含日志、浏览器档案）")
        kpi = kit.Band()
        kpi.add(self.k_attach, 1)
        kpi.add(self.k_orphan, 1)
        kpi.add(self.k_data, 1)
        c1.add(kpi)

        self.where = _label("", "muted")
        self.where.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.dead = _label("", "muted")
        c1.add(self.where)
        c1.add(self.dead)

        row = kit.Band()
        self.rescan = kit.button("重新统计", "ghost")
        self.rescan.clicked.connect(self.refresh)
        # 会真删盘上的东西 → danger。这一页只有这一颗红的，缓存那颗留给 ghost：
        # 缓存删了自己重建，跟「删了找不回来」不是一个量级，一颗红就够吓人了。
        self.clean = kit.button("清掉没人用的", "danger")
        self.clean.setToolTip("只删「会话都删了、却还占着地方」的附件；在用的一个不动")
        self.clean.clicked.connect(self._clean)
        row.add(self.rescan)
        row.add(self.clean)
        row.stretch()
        c1.add(row)

        self.verdict = _label("", "noticeOk")
        self.verdict.hide()      # 空着也是一条 2px 蓝边（noticeOk 自带左边框），先藏
        c1.add(self.verdict)
        lay.addWidget(c1)

        # ---------- 浏览器档案 ----------
        c2 = kit.Card("浏览器档案", "这是本程序自己那份（不是你的 Edge）。清的只有缓存，"
                                "登录态 / 装过的扩展 / 历史一个不碰；代价只是下次打开网页慢一点。")
        self.k_prof = kit.StatCard("正在统计…", "本程序自己那份，不是你的 Edge")
        self.k_pclear = kit.StatCard("—", "能清的部分：删了它自己重建")
        kpi2 = kit.Band()
        kpi2.add(self.k_prof, 1)
        kpi2.add(self.k_pclear, 1)
        c2.add(kpi2)

        self.pkeep = _label("", "muted")
        self.pstate = _label("", "muted")
        c2.add(self.pkeep)
        c2.add(self.pstate)

        prow = kit.Band()
        self.pclean = kit.button("清浏览器缓存", "ghost")
        self.pclean.setToolTip("只清网页缓存 / 组件包 / 崩溃现场；登录态和扩展一个不动")
        self.pclean.clicked.connect(self._clean_profile)
        prow.add(self.pclean)
        prow.stretch()
        c2.add(prow)

        self.pverdict = _label("", "noticeOk")
        self.pverdict.hide()
        c2.add(self.pverdict)
        lay.addWidget(c2)

        # ---------- 日志与诊断 ----------
        # 这一块只回答一个问题：**出了问题，该给你什么**。所以没有「清日志」——
        # 日志就是证据，删了等于把现场擦了；也没有「自动上报」，那是要联网的事。
        # 只放两颗按钮：自己去看（打开目录）、收成一个包发过去（导出诊断包）。
        c3 = kit.Card("日志与诊断",
                      "程序自己会留痕：启动横幅、崩溃栈、Qt 告警、工具账、引擎与插头的日志。"
                      "出问题时按「导出诊断包」，把那一包发过去就行——比来回问「哪一版、"
                      "什么卡、装了几台引擎」快得多。包里的密钥、令牌、密码一律打成 ***，"
                      "日志只带尾部，不会把整个盘的东西打包带走。")
        self.k_logs = kit.StatCard("—", "程序级日志占多少")
        self.k_crash = kit.StatCard("—", "这轮记下的内部故障")
        kpi3 = kit.Band()
        kpi3.add(self.k_logs, 1)
        kpi3.add(self.k_crash, 1)
        c3.add(kpi3)

        self.lwhere = _label("", "muted")
        self.lwhere.setTextInteractionFlags(Qt.TextSelectableByMouse)
        c3.add(self.lwhere)

        lrow = kit.Band()
        self.opendir = kit.button("打开日志目录", "ghost")
        self.opendir.setToolTip("把 data/logs 用系统文件管理器打开，想自己翻也行")
        self.opendir.clicked.connect(self._open_logdir)
        self.export = kit.button("导出诊断包", "primary")
        self.export.setToolTip("日志 + 环境快照 + 配置（密钥打码）+ 最近的故障，收成一个 zip")
        self.export.clicked.connect(self._export_diag)
        lrow.add(self.opendir)
        lrow.add(self.export)
        lrow.stretch()
        c3.add(lrow)

        self.lverdict = _label("", "noticeOk")
        self.lverdict.hide()          # 空着也是一条带边框的条，先藏
        c3.add(self.lverdict)
        lay.addWidget(c3)

        lay.addStretch(1)

        self._loaded = False

    def showEvent(self, ev):
        super().showEvent(ev)
        if not self._loaded:
            self._loaded = True
            self.refresh()

    # ---------- 算（分三步，算一步画一步，别让界面愣住）----------

    def refresh(self) -> None:
        self.where.setText(f"数据都在这里：{config.data_dir()}")
        self.k_attach.set_value("正在统计…")
        self.k_attach.cap.setText("正在统计…")
        self.k_prof.set_value("正在统计…")
        QTimer.singleShot(0, self._async1)

    def refresh_now(self) -> None:
        """一口气算完（测试与排查用；正常界面走分步，每步之间让界面画一帧）。"""
        self._step1()
        self._step2()
        self._step3()

    def _async1(self) -> None:
        self._step1()
        QTimer.singleShot(0, self._async2)

    def _async2(self) -> None:
        self._step2()
        QTimer.singleShot(0, self._step3)

    def _step1(self) -> None:
        self._info = attach.inventory()
        try:
            self._n_sess = len(store.list_meta(limit=10000))
        except Exception:
            self._n_sess = 0
        self._render_attach()

    def _step2(self) -> None:
        self._prof = profile.stats()
        self._render_profile()

    def _step3(self) -> None:
        self._total_data = _dir_bytes(config.data_dir())
        self._render_total()
        self._render_logs()

    # ---------- 画 ----------

    def _render_attach(self) -> None:
        info = self._info
        self.k_attach.set_value(_size(info["total_bytes"]))
        self.k_attach.cap.setText(f"{info['total']} 张附件　·　会话 {self._n_sess} 个")
        self.k_orphan.set_value(_size(info["orphan_bytes"]) if info["orphans"] else "0 B")
        self.k_orphan.cap.setText(
            f"{info['orphans']} 张没有任何会话在用" if info["orphans"] else "没有可以清的")
        if info["orphans"]:
            extra = (f"；另有 {info['young']} 张是最近一天的，先留着"
                     if info.get("young") else "")
            self.dead.setText(
                f"其中 {info['orphans']} 张没有任何会话在用了，"
                f"白占 {_size(info['orphan_bytes'])}{extra}"
            )
        elif info.get("young"):
            # 「没人引用」和「在用」不是一回事：宽限期里的图不敢删，但也别假装它在用
            self.dead.setText(
                f"眼下没有能清的：{info['young']} 张（{_size(info['young_bytes'])}）"
                "是最近 24 小时内生成的，先留着——怕误删正在对话里的图，过一天再来看"
            )
        else:
            self.dead.setText("附件都在用，没有可以清的")
        self.clean.setEnabled(bool(info["orphans"]))
        self.clean.setText(f"清掉没人用的（{info['orphans']} 张）"
                           if info["orphans"] else "清掉没人用的")

    def _render_total(self) -> None:
        self.k_data.set_value(_size(self._total_data))

    def _render_logs(self) -> None:
        """日志那一块：占多少、这轮记到几条内部故障。都是 glob 几下的便宜活。"""
        info = runlog.for_diag()
        total = sum(f["bytes"] for f in info["files"])
        self.k_logs.set_value(_size(total))
        self.k_logs.cap.setText(f"{len(info['files'])} 天的日志，在 data/logs/")
        n = len(info["recent"])
        self.k_crash.set_value(str(n) if n else "0")
        self.k_crash.cap.setText("最近 50 条内部故障，都带错误码"
                                 if n else "这轮没记到内部故障")
        self.lwhere.setText(f"程序日志：{info['dir']}")

    def _render_profile(self) -> None:
        p = self._prof
        if not p.get("exists"):
            self.k_prof.set_value("—")
            self.k_prof.cap.setText("还没有浏览器档案：第一次开浏览器才有")
            self.k_pclear.set_value("—")
            self.k_pclear.cap.setText("")
            self.pkeep.setText("")
            self.pstate.setText("")
            self.pclean.setEnabled(False)
            return

        self.k_prof.set_value(_size(p["total_bytes"]))
        self.k_prof.cap.setText("本程序自己那份，不是你的 Edge")
        self.k_pclear.set_value(_size(p["clear_bytes"]) if p["clear_bytes"] else "0 B")
        if p["clear_bytes"]:
            self.k_pclear.cap.setText(
                f"{p['clear_dirs']} 处：网页缓存、脚本编译缓存、组件包、崩溃现场——删了它自己重建")
        else:
            self.k_pclear.cap.setText("缓存已经是空的了，没什么可清")
        if p["keeps"]:
            names = "、".join(f"{k} {_size(v)}" for k, v in p["keeps"][:2])
            self.pkeep.setText(
                f"不敢动的 {_size(p['keep_bytes'])}：{names} 等"
                "（登录态 / 扩展 / 历史在里面）")
        else:
            self.pkeep.setText(f"不敢动的 {_size(p['keep_bytes'])}：登录态、扩展、历史")
        if p["state"]:
            self.pstate.setText("登录态还在：" + " / ".join(p["state"]))
        else:
            self.pstate.setText("档案里没找到登录态标志物——可能还没登过，也可能被清过")
        self.pclean.setEnabled(bool(p["clear_bytes"]))

    # ---------- 清 ----------

    def _clean(self) -> None:
        info = attach.inventory()          # 按下去那一刻现算，别拿几分钟前的数删
        n, mb = info["orphans"], _size(info["orphan_bytes"])
        if not n:
            self.refresh()
            return
        ans = QMessageBox.question(
            self, "清掉没人用的附件",
            f"这 {n} 张图（{mb}）没有任何会话在用了。\n\n"
            "删掉之后它们就回不来了——旧对话里提到它们的位置会显示"
            "「这张图已经找不到了」。\n\n要我删吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        got = attach.sweep(dry_run=False)
        self._info = attach.inventory()
        self._render_attach()
        self._render_total()
        self.verdict.show()
        if got["removed"]:
            self.verdict.setText(
                f"✓ 清掉 {got['removed']} 张，腾出 {_size(got['orphan_bytes'])}")
        else:
            self.verdict.setText("没删成——文件可能正被别的程序占着，稍后再试")

    def _clean_profile(self) -> None:
        p = profile.stats()
        if not p.get("clear_bytes"):
            self.refresh()
            return
        ans = QMessageBox.question(
            self, "清浏览器缓存",
            f"能清的是 {_size(p['clear_bytes'])}（{p['clear_dirs']} 处）的网页缓存、"
            "组件包和崩溃现场。\n\n"
            "登录态、装过的扩展、历史记录一个都不动；代价只是下次打开网页慢一点。\n\n"
            "要我清吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        got = profile.clear(dry_run=False)
        self._prof = profile.stats()
        self._render_profile()
        self._render_total()
        self.pverdict.show()
        if not got["state"]:
            self.pverdict.setObjectName("notice")     # 红字：登录态真没了就别装作没事
            self.pverdict.style().unpolish(self.pverdict)
            self.pverdict.style().polish(self.pverdict)
            self.pverdict.setText("⚠ 清完没找到登录态标志物——下次用浏览器可能要重新登")
        else:
            self.pverdict.setText(
                f"✓ 清掉 {_size(got['freed'])}，登录态还在（{' / '.join(got['state'])}）")

    # ---------- 日志与诊断 ----------

    def _say(self, lb, text: str, ok: bool = True) -> None:
        """提示行：成功走 noticeOk（蓝边），失败走 notice（红边）。换 objectName 要 repolish。"""
        lb.setObjectName("noticeOk" if ok else "notice")
        lb.style().unpolish(lb)
        lb.style().polish(lb)
        lb.setText(text)
        lb.show()

    def _open_logdir(self) -> None:
        """用系统文件管理器打开日志目录——不自己再造一个浏览窗。"""
        import subprocess
        import sys
        folder = runlog.log_dir()
        try:
            if sys.platform.startswith("win"):
                subprocess.Popen(["explorer", str(folder)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError as e:
            self._say(self.lverdict, f"打不开：{e}", ok=False)
        else:
            self._say(self.lverdict, f"已打开：{folder}")

    def _export_diag(self) -> None:
        """打诊断包。几 MB 的 zip 一秒内完事，同步做；打的时候把按钮按住防连点。"""
        self.export.setEnabled(False)
        self.export.setText("正在打包…")
        try:
            try:
                out = diag.export()
            except OSError as e:
                self._say(self.lverdict, f"没打成：{e}", ok=False)
                return
            size = out.stat().st_size if out.exists() else 0
            QApplication.clipboard().setText(str(out))
            self._say(self.lverdict,
                      f"✓ 打好了：{out.name}（{diag.size_text(size)}）"
                      f"　路径已复制，可以直接发过去")
        finally:
            self.export.setEnabled(True)
            self.export.setText("导出诊断包")
