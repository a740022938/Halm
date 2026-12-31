"""主题：跟随系统深浅色，并提供全局 QSS。

检测顺序：Qt 的 colorScheme() → Windows 注册表 → 默认浅色。
主窗口监听 colorSchemeChanged，系统一换主题就整体重刷。
"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette

from core import palette

# 本文件在 ui/theme/ 里，上跳三层才是仓库根：theme -> ui -> 根
_ASSETS = Path(__file__).resolve().parent.parent.parent / "assets"
# 图标放在 assets/brand/。以前这里直接拼 assets/arrow-down-dark.svg——那文件不在
# 根上，`image:url()` 加载失败是**静默的**：下拉框于是没有箭头、勾选框没有对勾，
# 看上去只是一个「没有箭头的普通输入框」，没人会怀疑到路径上。
_BRAND = _ASSETS / "brand"
_scheme = "light"
# 用户偏好：auto 才去问系统，dark / light 就是定死。
# 存两件事而不是一件：只存"当前是哪套"的话，系统一换主题用户的选择就被冲掉了，
# 而用户按住深色这件事恰恰是他不想被系统改的。
_pref = "auto"


def detect(app) -> str:
    try:
        s = app.styleHints().colorScheme()
        if s == Qt.ColorScheme.Dark:
            return "dark"
        if s == Qt.ColorScheme.Light:
            return "light"
    except Exception:
        pass

    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as k:
            light, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
        return "light" if light else "dark"
    except Exception:
        return "light"


def apply(app, pref: str = None) -> str:
    """定这次用哪套配色并全局刷一遍 QSS。

    `pref` 给了就一并改偏好（设置里存的 ui.theme.theme 启动时传进来）；
    不给就沿用上次的偏好。auto 才去问系统。
    """
    global _scheme
    if pref is not None:
        set_pref(pref)
    _scheme = detect(app) if _pref == "auto" else _pref
    app.setStyleSheet(qss())
    _apply_selection(app)
    return _scheme


def _apply_selection(app) -> None:
    """拖选高亮：交给调色板，而不是听系统那套默认。

    Qt 的选中底色来自 QPalette.Highlight。QSS 的 selection-background-color
    只认文本类控件，**够不着 QLabel**——而对话里「你说的话」正是 QLabel。
    本应用又从来没设过调色板，于是深色界面沿用了系统的那份：拖选一段字
    看不到底、也分不清选了哪几行。两处都设：调色板兜 QLabel 与原生控件，
    QSS 兜 QTextBrowser/QLineEdit（见 qss() 里那条 selection-*）。
    """
    c = colors()
    pal = app.palette()
    pal.setColor(QPalette.ColorRole.Highlight, QColor(c["sel_bg"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(c["sel_fg"]))
    app.setPalette(pal)


def set_pref(name: str) -> None:
    global _pref
    _pref = name if name in ("auto", "dark", "light") else "auto"


def pref() -> str:
    return _pref


def follow_system() -> bool:
    return _pref == "auto"


def force(name: str) -> None:
    """测试用：强制指定配色，绕过系统检测。只在 auto 档有用。"""
    global _pref
    _pref = "auto"
    global _scheme
    _scheme = name if name in ("light", "dark") else "light"


def scheme() -> str:
    return _scheme


def colors() -> dict:
    return palette.get(_scheme)


def dark_titlebar(win, dark: bool) -> None:
    """把 Windows 那根标题栏也刷成暗的。

    标题栏是系统画的，QSS 够不着，于是深色界面顶着一根白条——比任何
    配色问题都跳。直接叫 DWM 画：属性 20 是新编号，19 是 1809~1903 的老编号，
    两个都试一次，谁先认就用谁。非 Windows / 老系统静默跳过，不影响启动。
    """
    try:
        import ctypes
        import sys
        if sys.platform != "win32":
            return
        hwnd = int(win.winId())
        val = ctypes.c_int(1 if dark else 0)
        dwm = ctypes.windll.dwmapi
        # 参数必须显式声明：不声明时 HWND 按 c_int 传，64 位下会被截断。
        # 低地址的句柄碰巧没事，崩在别人机器上就没法查了。
        dwm.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        # 两个编号都设一遍，不能"成功就 return"：
        # Win10 22H2 上 20 返回 S_OK 但值不落地（最大化后尤其），
        # 只认返回码会把"设了"当成"生效了"。
        for attr in (20, 19):
            try:
                dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd), attr, ctypes.byref(val), 4)
            except Exception:            # noqa: BLE001  单个编号失败不影响另一个
                pass
    except Exception:                    # noqa: BLE001  刷不上就算了，不能因为标题栏启动不了
        return


def qss() -> str:
    c = colors()
    arrow = (_BRAND / f"arrow-down-{_scheme}.svg").as_posix()
    up = (_BRAND / f"chevron-up-{_scheme}.svg").as_posix()
    check = (_BRAND / "check.svg").as_posix()
    return f"""
QWidget {{ background:{c['bg']}; color:{c['fg']};
          font-family:"Microsoft YaHei UI"; font-size:13px; }}
QMainWindow, QDialog {{ background:{c['bg']}; }}
/* 页签：自己画一条下划线。
   系统默认那套在深色下是灰底灰字——设置页顶上「模型/工具/插头/存储」几乎看不见，
   而它恰恰是这一页唯一的入口。 */
QTabWidget::pane {{ border:none; border-top:1px solid {c['hr']}; top:-1px; }}
QTabBar::tab {{ background:transparent; color:{c['muted']};
                padding:7px 12px 6px 12px; margin-right:4px; border:none;
                border-bottom:2px solid transparent; }}
QTabBar::tab:hover {{ color:{c['fg']}; }}
QTabBar::tab:selected {{ color:{c['fg']}; font-weight:600;
                         border-bottom:2px solid {c['accent']}; }}
QLabel {{ background:transparent; color:{c['fg']}; }}
/* 对话框标题：15 号 600。对话框没有顶栏可依，标题得比页面里的小标题重一档，
   否则「新建自治任务」看着像一句说明。 */
QLabel#dlgTitle {{ font-size:15px; font-weight:600; }}
QLabel#panelTitle {{ font-size:13px; font-weight:600; }}
QLabel#statusText {{ color:{c['muted']}; font-size:12px; padding:2px 4px; }}
QLabel#sideTitle {{ color:{c['muted']}; font-size:12px; font-weight:600;
                   padding:2px 4px 6px 4px; }}
QLabel#panelArrow {{ color:{c['muted']}; font-size:11px; }}
QLabel#panelBadge {{ color:{c['muted']}; font-size:11px; }}
QLabel#muted {{ color:{c['muted']}; font-size:12px; }}
/* 规划中占位卡（S7l）：虚线框 + 淡色，一眼看得出「这不是能点进去的东西」 */
QFrame#placeholderCard {{ background:transparent; border:1px dashed {c['border']};
    border-radius:8px; }}
QLabel#placeholderTitle {{ font-size:13px; font-weight:600; color:{c['fg']}; }}
QLabel#plannedChip {{ color:{c['muted']}; background:{c['ghost_bg']};
    border-radius:8px; padding:1px 8px; font-size:11px; }}
QLabel#placeholderNote {{ color:{c['muted']}; font-size:12px; }}
/* 插头页那盏灯：背后那个服务在不在（只对配了 health 的插头出现） */
QLabel#healthOn {{ color:{c['ok']}; font-size:12px; }}
QLabel#healthOff {{ color:{c['muted']}; font-size:12px; }}
/* 启动器那一排点（引擎中心 / 插件页顶）：QLabel 版的「灯」。
   原先只设了 objectName 和 state 属性，theme.py 里却一直没有对应规则 ——
   于是 ok/down 都是同一个 ●、同一个默认色，起了没起看不出来（S7o-20 复检撞到）。
   top_bar 那盏是自绘的 _Lamp，选择器带 QLabel 前缀，不会撞上。 */
QLabel#lamp[state="ok"] {{ color:{c['ok']}; font-size:11px; }}
QLabel#lamp[state="loading"] {{ color:{c['warn']}; font-size:11px; }}
QLabel#lamp[state="error"] {{ color:{c['err']}; font-size:11px; }}
QLabel#lamp[state="down"] {{ color:{c['dot_idle']}; font-size:11px; }}
QLabel#lamp {{ font-size:11px; padding:0; }}
/* 引擎中心那张卡（S7m-2c-3）：灯大一号、名字比卡题更重，值走 12px。
   参数表单和卡片要能一眼分出「这是哪台引擎」，靠的是这一档 15px 的名字；
   值一律 12px，跟 muted 的标签同号，行才对得齐。 */
QLabel#engineName {{ font-size:15px; font-weight:600; }}
QLabel#engineVal {{ font-size:12px; }}
QLabel#engineVer {{ font-size:12px; font-weight:600; }}
QLabel#engineDot {{ font-size:13px; padding:0; }}
QLabel#engineDot[state="ok"] {{ color:{c['ok']}; }}
QLabel#engineDot[state="loading"] {{ color:{c['warn']}; }}
QLabel#engineDot[state="error"] {{ color:{c['err']}; }}
QLabel#engineDot[state="down"] {{ color:{c['dot_idle']}; }}
/* 运行态胶囊：绿=在跑、灰=停着、琥珀=正在起。跟顶栏那盏灯同一套语义。 */
QLabel#engineState {{ font-size:11px; padding:2px 9px; border-radius:9px; }}
QLabel#engineState[state="ok"] {{ color:{c['ok']}; background:{c['ok_bg']}; }}
QLabel#engineState[state="loading"] {{ color:{c['warn']}; background:{c['ghost_bg']}; }}
QLabel#engineState[state="down"] {{ color:{c['muted']}; background:{c['ghost_bg']}; }}
QLabel#engineState[state="error"] {{ color:{c['err']}; background:{c['err_bg']}; }}
/* 当前激活版那格「当前」：蓝底淡蓝，跟操作按钮区分开——它不是按钮。 */
QLabel#engineChip {{ font-size:11px; padding:1px 8px; border-radius:8px;
                     color:{c['accent']}; background:{c['accent_soft']}; }}
QLabel#groupTitle {{ color:{c['muted']}; font-size:11px; font-weight:600;
                    padding:8px 0 1px 2px; }}
/* 右栏「进度」里那两节（定时任务 / 流程）的分节标题：跟正文同色同号的 11px muted
   分不出层级，整块看着像一段灰话；这里给到 12px/主色。别处（观测页表头、
   能力页分组）仍是 muted 小标，靠 [strong="true"] 把口径收窄在这一处。 */
QLabel#groupTitle[strong="true"] {{ color:{c['fg']}; font-size:12px; }}
/* 流程那一行总账：看着像小标题，实际能点开（第七十五刀） */
QPushButton#flowHead {{ background:transparent; border:none; color:{c['ghost_fg']};
                        font-size:12px; font-weight:600; text-align:left;
                        padding:8px 0 1px 2px; }}
QPushButton#flowHead:hover {{ color:{c['accent']}; }}
QLabel#toolsSummary {{ color:{c['muted']}; font-size:11px; padding:2px 2px 4px 2px; }}
QLabel#jobsSummary {{ color:{c['muted']}; font-size:11px; padding:2px 0 6px 0; }}
/* 总账前那颗灯：灰=没事、蓝=在跑、琥珀=有任务败了（红留给「出事了」本身） */
QLabel#jobDot {{ font-size:11px; padding:0; }}
QLabel#jobDot[tone="muted"] {{ color:{c['dot_idle']}; }}
QLabel#jobDot[tone="read"]  {{ color:{c['accent']}; }}
QLabel#jobDot[tone="warn"]  {{ color:{c['warn']}; }}
/* 任务/流程行：成组才看得出「哪几个字是一伙的」，悬停整行亮一档 */
QWidget#jobRow {{ background:transparent; border-radius:6px; }}
QWidget#jobRow:hover {{ background:{c['ghost_bg']}; }}
QLabel#jobWhen {{ color:{c['muted']}; font-size:11px; }}
QLabel#jobWhenBad {{ color:{c['err']}; font-size:11px; }}                        /* 这趟挂了才红 */
QLabel#flowName {{ color:{c['ghost_fg']}; font-size:12px; }}
/* 行里的小动作（看 / 删）：平时不占视觉，指上去才显形 */
QPushButton#jobAct {{ background:transparent; border:1px solid transparent;
                     color:{c['muted']}; font-size:11px; padding:0 6px;
                     border-radius:5px; }}
QPushButton#jobAct:hover {{ background:{c['ghost_hover']}; color:{c['fg']}; }}
QPushButton#jobAct[armed="true"] {{ color:{c['err']}; border-color:{c['err']};
                                   font-weight:600; }}                          /* 「确定删?」第二次问，红一次 */
QLabel#toolZh {{ color:{c['muted']}; font-size:11px; padding-top:1px; }}
/* 工具设置页：左边分类、右边卡片，每张卡一个拨动开关 */
QLabel#capDomainName {{ font-size:12px; padding:1px 0; }}
QLabel#capDomainNum {{ color:{c['muted']}; font-size:11px; }}
QLabel#capWarn {{ color:{c['err']}; font-size:11px; }}
QWidget#capHolder {{ background:transparent; }}
QListWidget#groupNav {{ background:transparent; border:none; outline:none; }}
QListWidget#groupNav::item {{ padding:6px 8px; border-radius:6px; color:{c['fg']}; }}
QListWidget#groupNav::item:hover {{ background:{c['ghost_bg']}; }}
QListWidget#groupNav::item:selected {{ background:{c['ghost_hover']}; color:{c['accent']};
                                      font-weight:600; }}
QWidget#cardHolder {{ background:transparent; }}
QWidget#cardSection {{ background:transparent; }}
QWidget#groupHeadRow {{ background:transparent; }}
QFrame#toolCard {{ background:{c['card_bg']}; border:1px solid {c['card_border']};
                  border-radius:12px; }}
QFrame#toolCard[off="true"] {{ background:{c['ghost_bg']}; border-color:{c['border']}; }}
QFrame#toolCard[off="true"] QLabel {{ color:{c['muted']}; }}
QFrame#toolCard:hover {{ border-color:{c['accent']}; }}
/* 左边那条风险色：85 张卡里「会不会动我的文件」比「它叫什么」更要紧。
   用一条独立的 3px 竖条，不拿卡片的 border-left 充数——圆角一开，
   border-left 的端头会在左上角鼓出一个圆点，像贴了个小圆贴纸。 */
QFrame#riskBar {{ background:{c['card_border']}; border:none; border-radius:1px; }}
QFrame#riskBar[mode="write"] {{ background:{c['accent']}; }}
QFrame#riskBar[mode="exec"] {{ background:{c['warn']}; }}
QFrame#riskBar[mode="read"] {{ background:{c['card_border']}; }}
QFrame#toolCard[off="true"] QFrame#riskBar {{ background:{c['border']}; }}
QLabel#cardZh {{ font-size:13px; font-weight:600; }}
QLabel#cardEn {{ color:{c['muted']}; font-size:11px; }}
QLabel#cardDesc {{ color:{c['muted']}; font-size:11px; }}
QLabel#cardWhy {{ color:{c['err']}; font-size:11px; }}
QLabel#tag_read {{ color:{c['muted']}; background:{c['ghost_bg']}; border-radius:4px;
                  padding:0 5px; font-size:11px; }}
QLabel#tag_write {{ color:{c['accent']}; background:{c['accent_soft']}; border-radius:4px;
                   padding:0 5px; font-size:11px; }}
QLabel#tag_exec {{ color:{c['warn']}; background:{c['ghost_bg']}; border-radius:4px;
                  padding:0 5px; font-size:11px; }}
QLabel#groupTally {{ color:{c['muted']}; font-size:11px; }}
QLabel#groupTally[done="true"] {{ color:{c['ok']}; }}
/* 筛选胶囊：既是筛选器，也是这一页的风险图例 */
QToolButton#filterChip {{ border:1px solid {c['border']}; border-radius:11px;
    padding:2px 10px; color:{c['muted']}; font-size:11px; background:transparent; }}
QToolButton#filterChip:hover {{ color:{c['fg']}; border-color:{c['card_border']}; }}
QToolButton#filterChip:checked {{ color:{c['accent']}; background:{c['accent_soft']};
    border-color:{c['accent']}; }}
QToolButton#groupHead {{ color:{c['muted']}; font-size:11px; font-weight:600;
                        text-align:left; padding:4px 2px 2px 2px; border:none;
                        background:transparent; }}
QToolButton#groupHead:hover {{ color:{c['fg']}; }}
QToolButton#groupHead:checked {{ color:{c['fg']}; }}
QLabel#planItem {{ font-size:12px; color:{c['ghost_fg']}; padding:1px 0; }}
QLabel#planDone {{ font-size:12px; color:{c['muted']}; padding:1px 0; }}
QLabel#planDoing {{ font-size:12px; color:{c['accent']}; font-weight:600; padding:1px 0; }}
QLabel#planHead {{ font-size:12px; color:{c['muted']}; padding:0 0 6px 0; }}
QLabel#planNote {{ font-size:11px; color:{c['muted']}; font-style:italic; padding-left:2px; }}
QLabel#planBad {{ font-size:12px; color:{c['err']}; padding:2px 0; }}          /* 验收未过：出事才红 */
QLabel#planEmpty {{ font-size:11px; color:{c['muted']}; padding:1px 0; }}
QLabel#planCount {{ color:{c['muted']}; font-size:11px; }}
QLabel#planDot {{ font-size:11px; font-weight:600; border-radius:9px; }}
QLabel#planDot[planState="done"] {{ color:{c['on_accent']}; background:{c['ok']}; }}
QLabel#planDot[planState="doing"] {{ color:{c['on_accent']}; background:{c['accent']}; }}
QLabel#planDot[planState="todo"] {{ color:{c['dot_idle']}; background:transparent; }}
QLabel#planDot[planState="skip"] {{ color:{c['muted']}; background:transparent; }}
QWidget#planRow[doing="true"] {{ border:1px solid {c['accent']}; border-radius:6px; background:{c['ghost_bg']}; }}
QLabel#planStateText[state="done"] {{ color:{c['ok']}; }}
QLabel#planStateText[state="doing"] {{ color:{c['accent']}; }}
QLabel#planStateText[state="todo"] {{ color:{c['muted']}; }}
QLabel#planStateText[state="skip"] {{ color:{c['muted']}; }}
QLabel#observerTaskTitle {{ color:{c['fg']}; font-size:13px; font-weight:600; padding:0 10px; }}

QWidget#sidebar {{ background:{c['panel']}; border-right:1px solid {c['border']}; }}
/* 字标：这一栏的身份。字距拉开一点，看着像个字标不像个标题 */
QLabel#brandWord {{ color:{c['fg']}; font-size:15px; font-weight:600;
                    letter-spacing:3px; padding:2px 2px 8px 2px; }}
/* 条数/连接态那种小徽标：11px 灰字，不抢句子 */
QLabel#sideBadge {{ color:{c['muted']}; font-size:11px; padding:2px 2px 8px 2px; }}
/* 浏览页 / 出图页顶上那行状态：正常是灰字（不抢句子），出岔子才红——
   这一行常常是整屏唯一一句「现在到底能不能干活」，颜色得跟它的分量对上。
   以前只 setProperty 没这规则，红字从来没真红过（13n 补）。 */
QLabel#browseHead {{ color:{c['fg']}; font-size:12px; }}
QLabel#browseHead[state="ok"] {{ color:{c['muted']}; }}
QLabel#browseHead[state="bad"] {{ color:{c['err']}; }}
QLabel#sideEmptyText {{ color:{c['muted']}; font-size:12px; }}
QWidget#sideEmpty {{ background:transparent; }}
/* 新会话：这一栏唯一一个「往外走」的动作，用强调色描边标出来，
   但不填实色——一屏唯一的主按钮还是对话区那颗发送 */
QPushButton#sideNew {{ background:transparent; border:1px solid {c['accent']};
                       border-radius:6px; color:{c['accent']}; font-weight:600; }}
QPushButton#sideNew:hover {{ background:{c['accent_soft']}; }}
QListWidget#sessionList {{ background:transparent; border:none; outline:none; }}
/* 条目是自绘 widget，这里只留底色与圆角（内距交给 SessionRow 自己排） */
QListWidget#sessionList::item {{ padding:0; border-radius:8px; color:transparent;
                                 border-left:3px solid transparent; }}
QListWidget#sessionList::item:hover {{ background:{c['ghost_bg']}; }}
/* 选中：淡蓝底 + 左侧 3px 强调条（条目是方内圆，竖条落在内距里不会鼓包）+
   标题换强调色并加粗。加粗比加条更安静也更清楚 */
QListWidget#sessionList::item:selected {{ background:{c['accent_soft']};
                                          border-left:3px solid {c['accent']}; }}
QWidget#sessionRow {{ background:transparent; }}
QLabel#sessTitle {{ color:{c['ghost_fg']}; font-size:13px; }}
QLabel#sessTitle[sel="on"] {{ color:{c['accent']}; font-weight:600; }}
QLabel#sessSub {{ color:{c['muted']}; font-size:11px; }}

QListWidget#mcpList {{ background:{c['card_bg']}; border:1px solid {c['card_border']};
                     border-radius:12px; padding:6px; outline:none; }}
QListWidget#mcpList::item {{ padding:7px 9px; border-radius:8px; color:{c['fg']}; }}
QListWidget#mcpList::item:hover {{ background:{c['ghost_bg']}; }}
QListWidget#mcpList::item:selected {{ background:{c['accent_soft']}; color:{c['accent']}; }}

/* 插件页右半截：上半截「这台怎么跑」装不下时只滚它自己，下半截权限表别跟着滚 */
QScrollArea#mcpScroll {{ background:transparent; border:none; }}
QScrollArea#mcpScroll QWidget#qt_scrollarea_viewport {{ background:transparent; }}
QWidget#mcpScrollBody {{ background:transparent; }}
/* 权限表住在卡片里：再套一层 input_bg 的框会变成「卡里套卡」 */
QFrame#kitCard QTableWidget {{ background:transparent; border:none; border-radius:0; }}
QFrame#kitCard QHeaderView {{ background:transparent; }}
QFrame#kitCard QHeaderView::section {{ background:transparent; }}

QFrame#panel {{ background:{c['panel']}; border:1px solid {c['border']};
               border-radius:8px; }}
QFrame#panelHeader {{ background:transparent; border:none; border-radius:7px; }}
QFrame#panelHeader:hover {{ background:{c['ghost_bg']}; }}

QCheckBox {{ background:transparent; color:{c['fg']}; spacing:7px; padding:1px 0; }}
QCheckBox::indicator {{ width:13px; height:13px; border-radius:3px;
                       border:1px solid {c['input_border']}; background:{c['input_bg']}; }}
QCheckBox::indicator:hover {{ border-color:{c['accent']}; }}
QCheckBox::indicator:checked {{ background:{c['accent']}; border-color:{c['accent']};
                               image:url("{check}"); }}
QCheckBox::indicator:disabled {{ background:{c['ghost_bg']}; border-color:{c['border']}; }}

QTextBrowser {{ background:{c['panel']}; color:{c['fg']};
               border:1px solid {c['border']}; border-radius:8px; padding:10px; }}
/* 拖选高亮：QSS 这条只对文本类控件生效（QLabel 走 QPalette，见 _apply_selection）。
   以前没这一条，深色下拖选一段字和背景同色——选了哪段全靠感觉。 */
QTextBrowser, QTextEdit, QPlainTextEdit, QLineEdit
    {{ selection-background-color:{c['sel_bg']}; selection-color:{c['sel_fg']}; }}
/* 复制成功：被复制的字从白闪成成功色，300ms 后由 ui/widgets/flash.py 撤掉。
   底不动——蓝底是「选中」的语义，不借来当提示，否则下次真选中就分不清了。 */
QTextBrowser[flash="true"], QTextEdit[flash="true"],
QPlainTextEdit[flash="true"], QLineEdit[flash="true"]
    {{ selection-color:{c['ok']}; }}
QScrollArea#chatArea, QWidget#chatHost {{ background:{c['bg']}; border:none; }}
/* 你说的那句话：整颗气泡，不切边。圆角给到 16——12 那档看着像「标签」，不像「我说的话」 */
QLabel#userText {{ background:{c['user_bg']}; color:{c['fg']};
                  border-radius:16px; padding:10px 14px; }}
/* 图片气泡：白边一圈，看着像贴纸，不跟文字气泡抢 */
QLabel#bubbleThumb {{ border:1px solid {c['border']}; border-radius:10px;
                      background:{c['panel']}; }}
QWidget#attBar {{ background:transparent; }}
QWidget#attChip {{ background:{c['ghost_bg']}; border:1px solid {c['border']};
                   border-radius:8px; }}
QLabel#attThumb {{ background:transparent; color:{c['ghost_fg']}; font-size:12px; }}
/* 产物卡：对话流里「写完了，点开看看」的那一张 */
QWidget#artifactCard {{ background:{c['card_bg']}; border:1px solid {c['card_border']};
                        border-radius:8px; }}
QWidget#artifactCard:hover {{ border-color:{c['accent']}; }}
QLabel#artifactBadge {{ background:{c['accent_soft']}; color:{c['accent']}; border-radius:6px;
                        font-size:12px; font-weight:600; }}
QLabel#artifactName {{ font-size:13px; font-weight:600; }}
QLabel#artifactMeta {{ color:{c['muted']}; font-size:11px; }}
QLabel#artThumb {{ background:transparent; border-radius:6px; }}
QPushButton#artPlay {{ background:{c['accent']}; color:{c['on_accent']}; border:none;
                      border-radius:17px; font-size:13px; padding:0; }}
QPushButton#artPlay:hover {{ background:{c['accent']}; border:1px solid {c['fg']}; }}
/* 细轨细柄：0 位置时那个柄只是个点，别做粗了像颗痣。
   柄平时用灰的——蓝柄停在 0 位置会像「第二个按钮」，看图的人会先去点它。 */
QSlider#artBar {{ min-height:14px; }}
QSlider#artBar::groove:horizontal {{ height:4px; background:{c['border']};
                                    border-radius:2px; }}
QSlider#artBar::sub-page:horizontal {{ background:{c['accent']}; border-radius:2px; }}
QSlider#artBar::handle:horizontal {{ width:9px; margin:-3px 0; border-radius:5px;
                                    background:{c['muted']}; }}
QSlider#artBar::handle:horizontal:hover {{ background:{c['accent']}; }}
QLabel#artCover {{ background:{c['cover_bg']}; color:{c['on_accent']}; border:1px solid {c['border']};
                  border-radius:6px; font-size:20px; }}
/* 右栏预览（第七十七刀）：一件东西的主位，样式跟着面板走，不再套一层白盒 */
/* 预览那块跟面板长一个样：右栏换页时不该从「有框的卡」变成「一片裸底」 */
QWidget#previewPane {{ background:{c['panel']}; border:1px solid {c['border']};
                       border-radius:8px; }}
QLabel#previewTitle {{ font-size:13px; font-weight:600; }}
QPushButton#previewClose {{ background:transparent; border:none; color:{c['muted']};
                            font-size:12px; padding:0; border-radius:5px; }}
QPushButton#previewClose:hover {{ background:{c['ghost_bg']}; color:{c['fg']}; }}
/* 音频/视频/压缩包这类只给一个「大字徽标」，按类型写汉字（图/音/影/文/件） */
QLabel#previewBadge {{ background:{c['card_bg']}; border:1px solid {c['border']};
                       border-radius:10px; color:{c['ghost_fg']}; font-size:40px;
                       font-weight:600; }}
QLabel#previewInfo {{ color:{c['muted']}; font-size:11px; }}
QPlainTextEdit#previewText {{ background:{c['input_bg']}; color:{c['fg']};
                              font-size:12px; border:1px solid {c['border']};
                              border-radius:6px; padding:6px; }}
QPushButton#previewBtn {{ background:{c['ghost_bg']}; border:1px solid {c['border']};
                          border-radius:5px; color:{c['fg']}; font-size:12px;
                          padding:0 10px; }}
QPushButton#previewBtn:hover {{ border-color:{c['accent']}; color:{c['accent']}; }}
/* 右栏播放位：音频那张「脸」要小一号（previewBadge 的 40px 是占了整个主位的） */
QLabel#mediaFace {{ background:{c['card_bg']}; border:1px solid {c['border']};
                    border-radius:10px; color:{c['ghost_fg']}; font-size:28px;
                    font-weight:600; }}
/* 进度条：默认那根又细又暗，右栏里看着像没加载 */
QSlider#mediaSeek::groove:horizontal {{ height:4px; background:{c['border']};
                                        border-radius:2px; }}
QSlider#mediaSeek::sub-page:horizontal {{ background:{c['accent']}; border-radius:2px; }}
QSlider#mediaSeek::handle:horizontal {{ width:10px; height:10px; margin:-4px 0;
                                        border-radius:5px; background:{c['accent']}; }}
QSlider#mediaSeek::handle:horizontal:hover {{ background:{c['fg']}; }}
/* 底行那颗角标：预览占着右栏时，进度就剩这么一块地儿 */
QPushButton#planBadge {{ background:{c['ghost_bg']}; border:1px solid {c['border']};
                         border-radius:5px; color:{c['muted']}; font-size:11px;
                         padding:0 8px; }}
QPushButton#planBadge:hover {{ color:{c['accent']}; border-color:{c['accent']}; }}
/* 手机接入角标：和进度角标同属底栏信息行，同款灰底小角标，不抢主按钮的蓝 */
QPushButton#phoneBadge {{ background:{c['ghost_bg']}; border:1px solid {c['border']};
                          border-radius:5px; color:{c['muted']}; font-size:11px;
                          padding:0 8px; }}
QPushButton#phoneBadge:hover {{ color:{c['accent']}; border-color:{c['accent']}; }}
/* 进度页顶上那行「上次看的」：低调，但点得动——它是一条门，不是一句话 */
QPushButton#lastSeen {{ background:transparent; border:none; color:{c['muted']};
                        font-size:11px; text-align:left; padding:2px 2px 0 4px; }}
QPushButton#lastSeen:hover {{ color:{c['accent']}; }}
QLabel#notice {{ color:{c['err']}; font-size:13px; padding:2px; }}
QLabel#noticeOk {{ color:{c['fg']}; font-size:13px; padding:2px;
                   border-left:2px solid {c['accent']}; padding-left:8px; }}
QPlainTextEdit {{ background:{c['input_bg']}; color:{c['fg']}; font-size:13px;
                 border:1px solid {c['input_border']}; border-radius:8px; padding:8px; }}
QLineEdit {{ background:{c['input_bg']}; color:{c['fg']};
            border:1px solid {c['input_border']}; border-radius:6px; padding:6px 8px; }}
QSpinBox {{ background:{c['input_bg']}; color:{c['fg']};
           border:1px solid {c['input_border']}; border-radius:6px; padding:4px 6px; }}
QDoubleSpinBox {{ background:{c['input_bg']}; color:{c['fg']};
                 border:1px solid {c['input_border']}; border-radius:6px; padding:4px 6px; }}
/* 数字框的上下箭头：不重绘就是系统那两块灰疙瘩（用户点名的三个原生控件坑之一）。
   自己画成一条 16px 窄条 + 两个 10px 的 V，hover 才出浅底。 */
QSpinBox, QDoubleSpinBox {{ padding-right:18px; }}
QSpinBox:hover, QDoubleSpinBox:hover {{ border-color:{c['accent']}; }}
QSpinBox:focus, QDoubleSpinBox:focus {{ border-color:{c['accent']}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin:border; subcontrol-position:top right; width:16px;
    height:50%; border:none; background:transparent; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin:border; subcontrol-position:bottom right; width:16px;
    height:50%; border:none; background:transparent; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background:{c['ghost_hover']}; border-radius:3px; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image:url("{up}"); width:10px; height:10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image:url("{arrow}"); width:10px; height:10px; }}
QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled,
QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {{
    image:none; }}
QComboBox {{ background:{c['input_bg']}; color:{c['fg']};
            border:1px solid {c['input_border']}; border-radius:6px; padding:5px 8px; }}
QComboBox:hover {{ border-color:{c['accent']}; }}
QComboBox:focus {{ border-color:{c['accent']}; }}
QComboBox::drop-down {{ border:none; width:22px; }}
/* QSS 一旦接管 QComboBox，自带箭头就不再画了，得自己给一张（QSS 的 border 拼三角会渲染成小方块） */
QComboBox::down-arrow {{ image:url("{arrow}"); width:10px; height:10px; }}
QComboBox QAbstractItemView {{ background:{c['panel']}; color:{c['fg']};
                              border:1px solid {c['border']};
                              selection-background-color:{c['ghost_hover']};
                              selection-color:{c['fg']}; }}
/* 表格：深色下不给表头写死颜色，标题字会糊在背景里看不清 */
QTableWidget {{ background:{c['input_bg']}; color:{c['fg']};
               border:1px solid {c['border']}; border-radius:8px;
               gridline-color:{c['border']}; }}
QTableWidget::item {{ padding:2px 6px; }}
QTableWidget::item:selected {{ background:{c['ghost_hover']}; color:{c['fg']}; }}
QHeaderView {{ background:{c['panel']}; }}
QHeaderView::section {{ background:{c['panel']}; color:{c['muted']};
                       border:none; border-bottom:1px solid {c['border']};
                       padding:5px 6px; font-size:12px; }}
QTableCornerButton::section {{ background:{c['panel']}; border:none; }}

/* 全局按钮：能静就别抢。以前所有按钮都是实心蓝白字，一屏几个按钮就满眼蓝，
   而蓝在这套界面里是「链接、选中、进行中」的信号——按钮全涂蓝，信号就废了。
   主操作只留一颗（输入区右下那颗发送），其余一律幽灵灰，靠 hover 才亮。 */
QPushButton {{ background:{c['ghost_bg']}; color:{c['ghost_fg']}; border:none;
              border-radius:6px; padding:7px 18px; }}
QPushButton:hover {{ background:{c['ghost_hover']}; color:{c['fg']}; }}
QPushButton:disabled {{ background:{c['ghost_bg']}; color:{c['muted']}; }}
QPushButton#ghost {{ background:{c['ghost_bg']}; color:{c['ghost_fg']}; }}
QPushButton#ghost:hover {{ background:{c['ghost_hover']}; }}
/* 小方按钮（设置里服务商的 ＋ －）：窄，常规 18px 内边距会把字挤没 */
QPushButton#tiny {{ background:{c['ghost_bg']}; color:{c['ghost_fg']};
                    padding:0; font-size:13px; border-radius:6px; }}
QPushButton#tiny:hover {{ background:{c['ghost_hover']}; color:{c['accent']}; }}
QPushButton#msgAction {{ background:transparent; border:none; color:{c['muted']};
                        font-size:11px; padding:1px 2px; }}
QPushButton#msgAction:hover {{ color:{c['accent']}; }}
/* MCP 工具权限那一格：点着切档，颜色跟着风险语义走（只读灰 / 标准蓝 / 执行琥珀）。
   执行用琥珀不用红：红色在这套界面里固定是「出事了／危险」，把「能跑命令」
   也刷成红的，会跟真危险抢同一双眼睛（S7o-4 定过的口径）。 */
QPushButton#modeBtn {{ background:{c['ghost_bg']}; color:{c['ghost_fg']};
                       border:none; border-radius:5px; padding:3px 8px;
                       font-size:12px; text-align:left; }}
QPushButton#modeBtn[mode="read"] {{ color:{c['muted']}; }}
QPushButton#modeBtn[mode="write"] {{ background:{c['ghost_bg']}; color:{c['accent']};
                                     font-weight:600; }}
QPushButton#modeBtn[mode="exec"] {{ background:{c['ghost_bg']}; color:{c['warn']};
                                    font-weight:600; }}
QPushButton#jumpBottom {{ background:{c['panel']}; color:{c['fg']};
                         border:1px solid {c['border']}; border-radius:17px;
                         font-size:13px; padding:0px; }}
QPushButton#jumpBottom:hover {{ background:{c['ghost_hover']};
                               border-color:{c['accent']}; color:{c['accent']}; }}

/* 输入区下方的控制条：思考模式 + 访问权限 */
QWidget#composerBar {{ background:transparent; }}
QPushButton#chip {{ background:transparent; color:{c['muted']};
                    border:1px solid {c['border']}; border-radius:13px;
                    padding:4px 12px; font-size:12px; }}
QPushButton#chip:hover {{ border-color:{c['accent']}; color:{c['accent']}; }}
QPushButton#chip:checked {{ background:{c['accent']}; color:{c['on_accent']};
                            border-color:{c['accent']}; }}
QPushButton#chip:checked:hover {{ background:{c['accent_hover']};
                                  border-color:{c['accent_hover']}; }}
/* 底栏能力胶囊（文档助手 / 浏览器自动化 / 操作电脑 / 图片 / 视频 / 邮件）：
   和「思考·自动」「标准」同一副药丸长相，点亮**只换字和浅底**，不填实心蓝——
   实心蓝在这套界面里固定是「主操作 / 正在做」的语义（发送钮、批准按钮、
   计划里 doing 的那行），一排一起实心会把输入区整片压过去。 */
QPushButton#abilityChip {{ background:transparent; color:{c['muted']};
    border:1px solid {c['border']}; border-radius:13px;
    padding:5px 10px; font-size:12px; }}
QPushButton#abilityChip:hover {{ border-color:{c['accent']}; color:{c['accent']}; }}
QPushButton#abilityChip:checked {{ background:{c['accent_soft']}; color:{c['accent']};
    border-color:{c['accent']}; }}
QPushButton#abilityChip:checked:hover {{ background:{c['ghost_hover']};
    color:{c['accent_hover']}; border-color:{c['accent_hover']}; }}
/* dead = 这组工具根本不在注册表里（那台插头没配）：点亮也调不到一件东西，
   所以画虚线、不上色。点了会在提示位说清楚是哪台。 */
QPushButton#abilityChip[dead="true"], QPushButton#abilityChip[dead="true"]:checked {{
    background:transparent; color:{c['muted']};
    border:1px dashed {c['border']}; }}
QPushButton#abilityChip[dead="true"]:hover {{ border-color:{c['warn']};
    color:{c['warn']}; border-style:dashed; }}
/* reserved = 预留位（能力还没接上，比如邮件）：位置占着、样子画出来，
   但点不动。跟 dead 一样走虚线，区别是只读、不给 warn 的「去修一下」暗示
   ——它不是配错了，是还没到时候。 */
QPushButton#abilityChip[reserved="true"], QPushButton#abilityChip[reserved="true"]:checked {{
    background:transparent; color:{c['muted']};
    border:1px dashed {c['border']}; padding:5px 10px; }}
/* 「更多」：长尾能力收在这儿。按钮跟能力胶囊同长相，开着东西时浅底+强调色，
   菜单里每一项自己带勾。 */
QToolButton#moreChip {{ background:transparent; color:{c['muted']};
    border:1px solid {c['border']}; border-radius:13px;
    padding:5px 10px; font-size:12px; }}
QToolButton#moreChip:hover {{ border-color:{c['accent']}; color:{c['accent']}; }}
QToolButton#moreChip[on="true"] {{ background:{c['accent_soft']}; color:{c['accent']};
    border-color:{c['accent']}; }}
/* 角色胶囊（「角色 · 研发工程师 ▾」）：单选菜单，不是开关。
   药丸长相跟能力胶囊一致，但文字用强调色——一眼看出它是「当前档位」，
   不是一个等着被按下去的东西；下拉箭头走文字里的 ▾，原生指示器关掉。 */
QToolButton#personaChip {{ background:transparent; color:{c['accent']};
    border:1px solid {c['border']}; border-radius:13px;
    padding:5px 10px; font-size:12px; }}
QToolButton#personaChip:hover {{ border-color:{c['accent']}; color:{c['accent_hover']}; }}
QToolButton#personaChip::menu-indicator {{ image:none; width:0; }}
/* 三个下拉共用一种「药丸」长相：
   accessBox = 权限，thinkBox = 思考三态，modeBox = 观察窗那个过滤框。
   以前权限和思考都叫 modeBox（谁也没用上 accessBox 那条），观察窗的过滤框
   也借了 modeBox——改名时**不能**把 modeBox 整条删掉，那条现在只剩它在用。 */
QComboBox#accessBox, QComboBox#thinkBox, QComboBox#modeBox {{
    font-size:12px; padding:5px 10px; border-radius:13px; }}
QComboBox#accessBox::drop-down, QComboBox#thinkBox::drop-down,
QComboBox#modeBox::drop-down {{ width:18px; }}
QComboBox#accessBox:disabled, QComboBox#thinkBox:disabled,
QComboBox#modeBox:disabled {{ color:{c['muted']}; }}
QLabel#composerHint {{ color:{c['warn']}; font-size:11px; }}

/* 全屏只留一颗实心主按钮（发送那颗）。但「确认类」弹窗是例外：
   批准执行 / 提交选择，这种「按错了会出事」的地方，主操作必须一眼可辨——
   允许和拒绝长成一个样，等于逼人逐个读字。 */
QPushButton#primary {{ background:{c['accent']}; color:{c['on_accent']};
                       border-radius:6px; padding:7px 18px; }}
QPushButton#primary:hover {{ background:{c['accent_hover']}; }}

/* 输入区外壳：圆角描边的大框，文字在上、发送在右下角。
   以前是「输入框 + 右边一颗 76px 高的蓝按钮」并排，输入区被切成两半。
   现在按钮进框，主操作只有这一处实心色（浅色黑 / 深色白） */
QFrame#composerBox {{ background:{c['input_bg']}; border:1px solid {c['input_border']};
                      border-radius:16px; }}
QFrame#composerBox[active="true"] {{ border-color:{c['ghost_fg']}; }}
QFrame#composerBox QPlainTextEdit {{ background:transparent; border:none;
                                     border-radius:0; padding:0; font-size:15px; }}
QPushButton#runBtn {{ background:{c['send_bg']}; color:{c['send_fg']}; border:none;
                      border-radius:15px; font-size:15px; padding:0; }}
QPushButton#runBtn:hover {{ background:{c['send_bg_hover']}; }}
/* 停止：跑起来时这颗就是「刹车」，红底白字，深浅两套都不许虚。
   hover 不换底色（深色那版 err 是亮粉，白字压上去看不清），
   改成描一圈白边——鼠标在不在上面，一眼就知道。 */
QPushButton#runBtn[mode="stop"] {{ background:{c['err_btn']}; color:{c['on_accent']}; border:none;
                                   font-size:13px; border-radius:15px; }}
QPushButton#runBtn[mode="stop"]:hover {{ background:{c['err_btn']}; color:{c['on_accent']};
                                        border:2px solid rgba(255,255,255,0.70); }}

/* 思考过程：左边一根竖线，灰字，和正文区分开 */
QPushButton#reasonHead {{ background:transparent; border:none; color:{c['muted']};
                          font-size:12px; padding:2px 0; text-align:left; }}
QPushButton#reasonHead:hover {{ color:{c['accent']}; }}
QPushButton#reasonHead[state="run"] {{ color:{c['warn']}; }}
QTextBrowser#reasonBody {{ background:transparent; border:none;
                           border-left:2px solid {c['hr']}; border-radius:0;
                           padding:2px 10px; color:{c['muted']}; font-size:12px; }}

/* 工具时间线：跟着回答往下走的一串步骤，默认收成一行胶囊。
   左边那 22px 是给折叠头自绘的状态点留的位（QSS 画不了圆点）。 */
QPushButton#stepHead {{ background:{c['card_bg']}; border:1px solid {c['border']};
                        border-radius:8px; color:{c['muted']}; font-size:12px;
                        padding:6px 10px; text-align:left; }}
QPushButton#stepHead:hover {{ background:{c['ghost_bg']}; border-color:{c['card_border']};
                              color:{c['fg']}; }}
QPushButton#stepHead[state="run"] {{ color:{c['ghost_fg']}; }}
QPushButton#stepHead[state="done"] {{ color:{c['ghost_fg']}; }}
QPushButton#stepHead[state="fail"] {{ color:{c['err']}; }}
QLabel#stepHead {{ background:transparent; font-size:12px; padding:2px 0; }}
QLabel#stepLine {{ background:transparent; padding:2px 0; font-size:12px; }}
/* 一步一行：悬停给整行一点底色，提示「这一行能点开看详情」 */
QWidget#stepRow {{ background:transparent; border-radius:6px; }}
QWidget#stepRow:hover {{ background:{c['ghost_bg']}; }}

/* 顶上那一条：灯 + 模型 + 本轮进度 + 性能 + 停止。
   原来是 38px 带框面板（panel 底 + 描边 + 圆角），横在窗顶像第二个标题栏；
   也曾退成透明细带，结果字像浮在半空、和下面正文粘在一起。
   S7o-10 定成「状态带」：铺一层面板色 + 底下一道 1px 分界线，34px 高。
   分界线把它和正文切开，视觉上像大厂客户端那道工具栏；铺的是实色不是阴影，
   所以浅色主题下也一样稳（白带 + 极浅灰线）。 */
QWidget#topBar {{ background:{c['panel']}; border:none;
                  border-bottom:1px solid {c['border']}; }}
QPushButton#topModel {{ font-size:12px; background:{c['ghost_bg']}; border:none;
                        color:{c['fg']}; padding:3px 7px; border-radius:6px;
                        text-align:left; }}
QPushButton#topModel:hover {{ background:{c['accent_soft']}; color:{c['accent']}; }}
QLabel#topCaret {{ color:{c['muted']}; font-size:11px; background:transparent;
                   padding:0 0 0 2px; }}
QLabel#topStep {{ color:{c['muted']}; font-size:11px; background:transparent; }}
QFrame#topSep {{ background:{c['border']}; border:none; }}
/* 顶栏的停止是备用入口（主按钮在输入框右侧），所以不做成大红块——
   但也不能淡到看不见：字用红，底留幽灵，扫一眼就知道那儿能点。 */
QPushButton#topStop {{ background:{c['ghost_bg']}; color:{c['err_btn']}; border:none;
                       border-radius:6px; font-size:11px; padding:3px 10px; }}
QPushButton#topStop:hover {{ background:{c['err_btn']}; color:{c['on_accent']}; }}
QPushButton#topPerf {{ font-size:11px; background:transparent; border:none;
                       color:{c['muted']}; padding:3px 8px; border-radius:6px; }}
QPushButton#topPerf:hover {{ background:{c['ghost_bg']}; color:{c['accent']}; }}
/* 环境预警（S8-6）：橙在这套界面里固定是 warn。它不是错误、不是进度，是
   「机器没起来」这一句——所以给个幽灵底让它站住，但不做红块去抢注意力。 */
QPushButton#topWarn {{ font-size:11px; background:{c['ghost_bg']}; color:{c['warn']};
                        border:none; border-radius:6px; padding:3px 8px; }}
QPushButton#topWarn:hover {{ background:{c['warn']}; color:{c['on_accent']}; }}

/* 这一轮的账：模型 · 在哪跑 · 首字 · 速度 · 出多少 · 用时。脚注，小一号 */
QLabel#metricsLine {{ background:transparent; color:{c['muted']}; font-size:11px;
                      padding:4px 0 2px 0; }}

/* 模型提问卡片 */
QWidget#questionCard {{ background:{c['card_bg']}; border:1px solid {c['card_border']};
                        border-radius:10px; }}
QLabel#qaWho {{ color:{c['muted']}; font-size:11px; font-weight:600;
                background:transparent; }}
QLabel#qaQuestion {{ font-size:15px; background:transparent; }}
QPushButton#qaOption {{ background:{c['input_bg']}; color:{c['fg']};
                        border:1px solid {c['input_border']}; border-radius:8px;
                        padding:9px 12px; font-size:13px; text-align:left; }}
QPushButton#qaOption:hover {{ border-color:{c['accent']}; color:{c['accent']}; }}
QPushButton#qaOption:checked {{ border-color:{c['accent']}; background:{c['ghost_bg']}; }}
QPushButton#qaOption:disabled {{ color:{c['muted']}; border-color:{c['border']}; }}
QPushButton#qaOk {{ font-size:13px; padding:6px 16px; background:{c['accent']};
                   color:{c['on_accent']}; border-radius:6px; }}
QPushButton#qaOk:hover {{ background:{c['accent_hover']}; }}
QLabel#qaHint {{ color:{c['muted']}; font-size:12px; background:transparent; }}
QLabel#qaResult {{ color:{c['accent']}; font-size:12px; background:transparent; }}

QScrollArea {{ border:none; background:transparent; }}

/* 性能监视（独立小窗）：一行一指标，左名 - 中值 - 右细条。
   条只做「眼睛能扫到的粗刻度」，精确数字在中间那列，所以条很矮、无文字。
   过载（hot）转 warn 色——不是报错，只是「它在满载」这件事要一眼看见。 */
QWidget#monitorWin {{ background:{c['panel']}; }}
QLabel#monTitle {{ font-size:13px; font-weight:600; background:transparent; }}
QLabel#monHint {{ color:{c['muted']}; font-size:11px; background:transparent; }}
QLabel#monCard {{ color:{c['ghost_fg']}; font-size:11px; background:transparent; }}
QLabel#monKey {{ color:{c['muted']}; font-size:12px; background:transparent; }}
QLabel#monVal {{ color:{c['fg']}; font-size:12px; background:transparent; }}
QLabel#monVal[hot="true"] {{ color:{c['warn']}; }}
QProgressBar#meter {{ background:{c['ghost_bg']}; border:none; border-radius:3px; }}
QProgressBar#meter::chunk {{ background:{c['accent']}; border-radius:3px; }}
QProgressBar#meter[hot="true"]::chunk {{ background:{c['warn']}; }}

/* ======== 拼装件（S7o-2 · ui/widgets/kit.py）========
   新页面共用这一套长相。以前每页各写一段 QSS，同一件事长出三种样子。
   一律按 objectName / 动态属性选样式，不许对单个控件 setStyleSheet。 */
QFrame#kitCard {{ background:{c['card_bg']}; border:1px solid {c['card_border']};
                 border-radius:12px; }}
QLabel#kitCardTitle {{ font-size:13px; font-weight:600; }}
QLabel#kitCardNote {{ color:{c['muted']}; font-size:11px; }}
QWidget#kitRowHolder {{ background:transparent; }}
/* 卡片里的裸 QWidget 会吃全局 QWidget 的 bg，在卡片中间刷出一条页面底色
   （看着像卡片被横切）。容器一律用 kit.Band，它带这个名字，声明透明。 */
QWidget#kitBand {{ background:transparent; }}
/* kit.plain() 造的容器：卡片里装一组控件（勾选组、路径框 + 按钮那一排）。 */
QWidget#kitPlain {{ background:transparent; }}
/* 设置页整页可滚：滚的是这一页，卡片本身不滚。底留页面色，不自带边框。 */
QScrollArea#settingsScroll {{ background:{c['bg']}; border:none; }}
/* 滚动区的视口是 Qt 自己造的 QWidget，不吃上面的透明规则，单独给底色 */
QWidget#qt_scrollarea_viewport {{ background:{c['bg']}; }}
QLabel#kitRowLabel {{ color:{c['ghost_fg']}; font-size:12px; }}
QLabel#kitRowHint {{ color:{c['muted']}; font-size:11px; }}
QFrame#kitDivider {{ background:{c['hr']}; border:none; }}
QFrame#kitEmpty {{ background:transparent; border:1px dashed {c['border']};
                   border-radius:12px; }}
QLabel#kitEmptyGlyph {{ color:{c['dot_idle']}; font-size:20px; }}
QLabel#kitEmptyTitle {{ color:{c['ghost_fg']}; font-size:13px; font-weight:600; }}
QLabel#kitEmptyNote {{ color:{c['muted']}; font-size:11px; }}
/* 胶囊按风险着色：只读灰 / 写蓝 / 执行琥珀 / 危险红。
   橙色在这套界面里固定是 warn，不许借去当「可以写」。 */
QLabel#kitChip {{ background:{c['ghost_bg']}; border-radius:5px; padding:1px 7px;
                 font-size:11px; color:{c['muted']}; }}
QLabel#kitChip[tone="read"] {{ color:{c['ok']}; }}
QLabel#kitChip[tone="write"] {{ color:{c['accent']}; }}
QLabel#kitChip[tone="exec"] {{ color:{c['warn']}; }}
QLabel#kitChip[tone="danger"] {{ color:{c['err']}; }}
QFrame#kitStat {{ background:{c['card_bg']}; border:1px solid {c['card_border']};
                 border-radius:12px; }}
QLabel#kitStatNum {{ font-size:20px; font-weight:600; }}
QLabel#kitStatCap {{ color:{c['muted']}; font-size:11px; }}
/* 数字框：外框画描边，里面的 spin 与两颗步进键都透明，
   原生上下箭头由 setButtonSymbols(NoButtons) 关掉——那两个小方块深色下几乎看不见。 */
QFrame#kitNum {{ background:{c['input_bg']}; border:1px solid {c['input_border']};
                border-radius:6px; }}
QFrame#kitNum:hover {{ border-color:{c['accent']}; }}
QSpinBox#kitSpin {{ background:transparent; border:none; font-size:13px;
                   padding:0 2px; }}
QToolButton#kitStep {{ background:transparent; border:none; color:{c['muted']};
                      font-size:12px; padding:0; border-radius:4px; }}
QToolButton#kitStep:hover {{ background:{c['ghost_hover']}; color:{c['fg']}; }}
QToolButton#kitStep:disabled {{ color:{c['dot_idle']}; }}
QToolButton#kitIconBtn {{ background:transparent; border:none; color:{c['muted']};
                         font-size:12px; border-radius:4px; }}
QToolButton#kitIconBtn:hover {{ background:{c['ghost_bg']}; color:{c['accent']}; }}
/* 按钮四种语义。主操作一屏只许一颗（primary）；会删东西的才用 danger。 */
QPushButton[kitVariant="primary"] {{ background:{c['accent']}; color:{c['on_accent']};
                                    border:none; border-radius:6px; padding:7px 16px;
                                    font-size:13px; }}
QPushButton[kitVariant="primary"]:hover {{ background:{c['accent_hover']}; }}
QPushButton[kitVariant="primary"]:disabled {{ background:{c['accent_disabled']};
                                              color:{c['muted']}; }}
QPushButton[kitVariant="primary"]:focus {{ border:1px solid {c['on_accent']}; }}
QPushButton[kitVariant="ghost"] {{ background:{c['ghost_bg']}; color:{c['ghost_fg']};
                                  border:none; border-radius:6px; padding:7px 14px;
                                  font-size:13px; }}
QPushButton[kitVariant="ghost"]:hover {{ background:{c['ghost_hover']}; color:{c['fg']}; }}
QPushButton[kitVariant="ghost"]:disabled {{ background:{c['ghost_bg']}; color:{c['muted']}; }}
QPushButton[kitVariant="quiet"] {{ background:transparent; color:{c['muted']};
                                  border:none; border-radius:6px; padding:5px 8px;
                                  font-size:12px; }}
QPushButton[kitVariant="quiet"]:hover {{ background:{c['ghost_bg']}; color:{c['accent']}; }}
QPushButton[kitVariant="quiet"]:disabled {{ color:{c['dot_idle']}; }}
QPushButton[kitVariant="tab"] {{ background:{c['ghost_bg']}; color:{c['ghost_fg']};
    border:none; border-radius:6px; padding:5px 2px; font-size:12px; }}
QPushButton[kitVariant="tab"]:hover {{ background:{c['ghost_hover']}; color:{c['fg']}; }}
QPushButton[kitVariant="tab"]:disabled {{ color:{c['muted']}; }}
QPushButton[kitVariant="danger"] {{ background:{c['ghost_bg']}; color:{c['err_fg']};
                                   border:1px solid {c['border']}; border-radius:6px;
                                   padding:7px 14px; font-size:13px; }}
QPushButton[kitVariant="danger"]:hover {{ background:{c['err_btn']};
                                         color:{c['on_accent']}; border-color:{c['err_btn']}; }}
QPushButton[kitVariant="danger"]:disabled {{ background:{c['ghost_bg']};
                                            color:{c['muted']}; border-color:{c['border']}; }}

QStatusBar {{ background:{c['bg']}; }}
QStatusBar::item {{ border:none; }}

QScrollBar:vertical {{ background:transparent; width:10px; margin:0; }}
QScrollBar::handle:vertical {{ background:{c['border']}; border-radius:5px; min-height:24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:transparent; }}
QSplitter::handle {{ background:transparent; }}
QToolTip {{ background:{c['panel']}; color:{c['fg']}; border:1px solid {c['border']}; }}
"""
