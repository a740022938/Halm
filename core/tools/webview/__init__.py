"""内置浏览域：core/tools/webview/。

壳自带的浏览器（`engines/webview`，QtWebEngine 独立进程、独立 profile），
这一域把它的遥控指令包成工具，模型才真的能用它，而不只是人在这页上手点。

**和 `browser:*`（外部浏览器）的分界，写在每个工具的说明里**：
  · 内置：随壳起来、不碰你日常浏览器的账号和标签、能读正文/点/填/跑 JS/截图；
    日常「打开这个链接、读一读、点一下、填个表」优先用它。
  · 外部（`mcp:browser` 那台 MCP 插头）：直连本机 Edge/Chrome 的 CDP，
    适合要真浏览器行为、要多标签折腾的活；代价是慢、还要单独管进程。
模型看得见这两句，才会按「优先内置」去挑。

域内约定同 web 域：一个文件一组相关工具；只许 import 标准库、core.infra、
core.tools._framework 与本域兄弟。
"""


# 能力域声明（S7g）：loader 按这份声明校验本域工具，界面按它列能力。
DOMAIN = {
    "name": "webview",
    "label": "内置浏览",
    "caps": ('read', 'write', 'exec'),
    "desc": "壳自带浏览器：开页、读正文、点、填、跑 JS、截图",
    "scopes": ("gui:control", "net:fetch", "fs:write"),
}
