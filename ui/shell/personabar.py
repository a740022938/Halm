"""底栏角色（专家档）单选：点开一个菜单，换这一场按哪套流程干活。

跟旁边的能力胶囊是两种东西，别混：
  胶囊  这一场**要干什么**（多选开关，存会话，「这次要开浏览器」）
  角色  我**习惯怎么干活**（单选菜单，记住上次，「我平时就按工程师那套」）

记忆策略故意相反：胶囊怕「上一场开过浏览器，这一场它上来就开」，所以只存会话；
角色要反过来——每开一个新会话都得重选一次角色，这功能三天就没人用了。
所以切换时同时写全局 cfg["persona"]，新建会话沿用它；会话里仍保留自己那一份，
老会话翻出来还是它当时的角色。

为什么不写成人设描写（「你是一位从业十五年的资深工程师」）：模型对这类话几乎
免疫。具体规则和手册见 core/personas.py 的模块说明。
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu, QToolButton

from core import personas


class PersonaMixin:
    # ---------- 构建 ----------

    def _make_persona_btn(self) -> QToolButton:
        """底栏那颗「角色 · XX」。带下拉箭头（文字里的 ▾），

        和能力胶囊长得像，但要一眼看出它不是开关——所以是 QToolButton + menu，
        点一下弹菜单而不是切换状态。样式见 theme.py 的 QToolButton#personaChip。
        """
        b = QToolButton()
        b.setObjectName("personaChip")
        b.setCursor(Qt.PointingHandCursor)
        b.setPopupMode(QToolButton.InstantPopup)
        b.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self._persona_menu = QMenu(b)
        b.setMenu(self._persona_menu)
        self.persona_btn = b
        self._fill_persona_menu()
        self._sync_persona()
        return b

    # ---------- 菜单 ----------

    def _fill_persona_menu(self, cur: str = "") -> None:
        m = getattr(self, "_persona_menu", None)
        if m is None:
            return
        m.clear()
        now = personas.normalize(cur or self._persona_key())
        for p in personas.items():
            a = m.addAction(p["name"])
            a.setCheckable(True)
            a.setChecked(p["key"] == now)
            a.setToolTip(p["hint"])
            a.triggered.connect(
                lambda _checked=False, k=p["key"]: self._on_persona(k))

    def _persona_key(self) -> str:
        """当前该用哪一档：会话里有就认会话的，没有退回全局记住的那个。"""
        s = getattr(self, "ctl", None)
        sess = getattr(s, "session", None) if s else None
        own = str(getattr(sess, "persona", "") or "").strip()
        return personas.normalize(own or self.cfg.get("persona"))

    # ---------- 动作 ----------

    def _on_persona(self, key: str) -> None:
        k = personas.normalize(key)
        s = self.ctl.session
        s.persona = k
        self.cfg["persona"] = k          # 记住上次：新会话继承这一档
        self._save_session()
        self._save_cfg(quiet=True)
        self._sync_persona()
        self._note(f"角色已换：{personas.name(k)}——下一轮起按这套流程走")

    # ---------- 刷新 ----------

    def _sync_persona(self) -> None:
        b = getattr(self, "persona_btn", None)
        if b is None:
            return
        k = self._persona_key()
        # #47：不再带「角色 · 」前缀。胶囊本来就坐在角色位，点开的菜单标题也写着，
        # 前缀只是把四个字的名字挤成「角色 …色」——截断的正是唯一的有效信息。
        b.setText(f"{personas.name(k)} ▾")
        b.setToolTip(personas.hint(k)
                     + "\n\n点开可换。换的是这一场怎么干活（语气、流程、验收习惯），"
                       "不会收走任何工具；工具归旁边的能力胶囊和场景判断。")
        self._fill_persona_menu(k)
