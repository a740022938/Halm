"""开发域：core/tools/dev/。

跑 Python / 跑命令 / Git 查询与提交 / 打包 exe。
会改文件系统的执行类工具都在这里，审计最该盯的就是这一域。

域内约定：
  * 一个文件一组相关工具，文件名说明「做什么」，不按工具名拆碎；
  * 只许 import 标准库、core.infra（L1）、core.tools._framework（L2 机制），
    以及本域兄弟；跨域调用要走 `core.tools.call("工具名", ...)`，不要直接 import 别的域；
  * 域名用英文小写，因为它是路径的一部分，且要被 core/tools/_framework/loader.py 直接遍历。
"""


# 能力域声明（S7g）：loader 按这份声明校验本域工具，界面按它列能力。
DOMAIN = {
    "name": "dev",
    "label": "开发",
    "caps": ('read', 'write', 'exec'),
    "desc": "跑 Python 片段、git、命令行、打包 exe",
    "scopes": ("shell:run", "fs:read", "fs:write", "dev:build"),
}
