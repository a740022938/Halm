"""设计 token：颜色、字阶、间距、圆角、动效时长的唯一来源。

为什么放在 core：配色一直是 core 里的纯数据（`core/palette.py`），因为
markdown 渲染器在 core 里也要取色。token 跟着它一起待在 core，`ui/` 只负责用——
这样「改一个颜色」永远只改这一个文件，也不会让 core 反过来依赖 ui。

值不是随手挑的，按这套规矩定的：

* 三级灰面（底 / 面板 / 卡片）加一档弹窗，靠亮度差分层，不靠描边堆；
* 描边只做 1px 发丝线，值是「白 8%~22% 压到对应底色上」的**不透明等效值**——
  QColor 认不了 CSS 的 rgba()，时间轴那些自绘控件要能直接吃；
* 文字四档（正文 / 次级 / 说明 / 禁用）是同一条白的不同透明度；
* 彩色预算：1 支强调 + 4 种状态 + 4 个域色循环，其余全是灰。
  一屏彩色面积不该超过 5%——把界面截成灰度图还能看清结构，就是对的。
"""
from __future__ import annotations

# —— 深色（默认）——
# 底色比面板暗一档、卡片再亮一档；三档之间的差只有 3~4% 亮度，
# 但正是这点差让「一张卡片」能被看出来，而不是靠边框喊。
DARK = {
    "bg": "#0f1115",
    "fg": "#e7eaef",
    "panel": "#171a1f",
    "border": "#2b3038",
    "muted": "#96a0ae",
    "accent": "#4c8dff",
    "accent_hover": "#6ba1ff",
    "accent_disabled": "#39414e",
    # 浅底蓝在深色下要压住不要发光：比 panel 亮一档、比 ghost_bg 更冷一点
    "accent_soft": "#1e2b44",
    "ghost_bg": "#23272d",
    "ghost_fg": "#c4cad3",
    "ghost_hover": "#2e333a",
    # 深色下主操作反过来：实心白钮 + 黑字，同一套语义，明暗对调
    "send_bg": "#f2f3f5",
    "send_bg_hover": "#ffffff",
    "send_fg": "#16171a",
    # 你说的话那口气泡：深色下 ghost_bg 和页面底几乎一样，单独再提亮一档
    "user_bg": "#2b3038",
    "input_bg": "#1b1f24",
    "input_border": "#32373f",
    "ok": "#3ecf8e",
    "err": "#f2555a",
    "warn": "#f5a524",
    # 实心红按钮的底色：err 是给点、线用的饱和色，铺满会晃眼
    "err_btn": "#c0392b",
    "code_bg": "#21262c",
    "code_fg": "#ff9db5",
    "pre_bg": "#1b1f24",
    "pre_fg": "#dfe3e9",
    # 语法高亮：一套 One Dark 血统，底色偏冷别太艳
    "hl_kw": "#c678dd",
    "hl_str": "#98c379",
    "hl_com": "#6b7280",
    "hl_num": "#d19a66",
    "hl_fn": "#61afef",
    "hl_builtin": "#e5c07b",
    "hr": "#2b3038",
    "card_bg": "#1c2025",
    "card_border": "#343942",
    "dot_idle": "#4a5058",
    "args": "#96a0ae",
    # 拖选底色：强调色压到约 40% 混进面板色之后的那个蓝
    "sel_bg": "#2c4777",
    "sel_fg": "#ffffff",
    "ok_bg": "#182420",
    "ok_fg": "#cfe6d8",
    "err_bg": "#2a1d1e",
    "err_fg": "#ffb4b4",
    "empty": "#6b7280",
    # 强调底上的字（按钮、角标）。以前各处硬写 #ffffff，现在收成一支
    "on_accent": "#ffffff",
    # 视频封面这类「画面之外」的底：要黑到底，不能带界面的灰
    "cover_bg": "#0b0d0f",
}

# —— 浅色 ——
# 键必须和 DARK 完全一致：组件只认键，不认颜色值。少一个键，切到浅色就露底。
LIGHT = {
    "bg": "#f6f7f9",
    "fg": "#1b1f24",
    "panel": "#ffffff",
    "border": "#e3e7ed",
    "muted": "#7c8794",
    "accent": "#2b6fff",
    "accent_hover": "#1f5fe0",
    "accent_disabled": "#b9c6dd",
    "accent_soft": "#e7efff",
    "ghost_bg": "#eef1f6",
    "ghost_fg": "#4a5262",
    "ghost_hover": "#e2e7ef",
    "send_bg": "#1b1d21",
    "send_bg_hover": "#33363c",
    "send_fg": "#ffffff",
    "user_bg": "#eef1f6",
    "input_bg": "#ffffff",
    "input_border": "#dde2e9",
    "ok": "#16a34a",
    "err": "#dc2626",
    "warn": "#b45309",
    "err_btn": "#d92d20",
    "code_bg": "#eef1f6",
    "code_fg": "#b3355b",
    "pre_bg": "#f5f7fa",
    "pre_fg": "#1b1f24",
    "hl_kw": "#a626a4",
    "hl_str": "#3a8a3a",
    "hl_com": "#9aa0a8",
    "hl_num": "#986801",
    "hl_fn": "#3b6fd4",
    "hl_builtin": "#b06a00",
    "hr": "#e3e7ed",
    "card_bg": "#ffffff",
    "card_border": "#e8ecf1",
    "dot_idle": "#c2c8d2",
    "args": "#6b7280",
    "sel_bg": "#cfe2ff",
    "sel_fg": "#1b1f24",
    "ok_bg": "#f2f8f4",
    "ok_fg": "#1f5136",
    "err_bg": "#fff5f5",
    "err_fg": "#b91c1c",
    "empty": "#a6adba",
    "on_accent": "#ffffff",
    "cover_bg": "#0d0d0f",
}

# 字阶：五档，没有第六档。想加一档先想清楚它替换谁——字阶是最难改的东西，
# 因为改字号会破布局，所以宁少不多。
TYPE = {"h1": 20, "h2": 15, "body": 13, "label": 12, "note": 11}

# 间距：8 网格，4 只用于微调
SPACE = {"xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "xxl": 32}

# 圆角：四档。再多的档位没人分得清，只会让界面看起来「每块都不一样」
RADIUS = {"chip": 5, "input": 6, "card": 12, "dialog": 14}

# 动效时长（毫秒）。三段：手感（悬停/按下）、结构（切页/折叠）、结算（数字滚动）
MS = {"press": 80, "hover": 120, "switch": 180, "enter": 240, "flash": 300,
      "count": 400}

# 字体族：中文界面字 + 拉丁字 + 等宽。等宽那支要能一眼和正文分开，
# 但也不能太花——它出镜最多的地方是工具名和路径。
FONT = {
    "ui": "Microsoft YaHei UI",
    "latin": "Segoe UI",
    "mono": "Cascadia Mono",
    "mono_fallback": "Consolas",
}


def get(scheme: str) -> dict:
    return DARK if scheme == "dark" else LIGHT
