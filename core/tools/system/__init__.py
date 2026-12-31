"""系统域：core/tools/system/。

系统信息 / 装卸应用 / 路径授权 / 工具组开关 / 工具清单 / 项目存档 / 会话检索。
管的是「这套壳自己的状态」，不是用户的数据。

域内约定：
  * 一个文件一组相关工具，文件名说明「做什么」，不按工具名拆碎；
  * 只许 import 标准库、core.infra（L1）、core.tools._framework（L2 机制），
    以及本域兄弟；跨域调用要走 `core.tools.call("工具名", ...)`，不要直接 import 别的域；
  * 域名用英文小写，因为它是路径的一部分，且要被 core/tools/_framework/loader.py 直接遍历。
"""


# 能力域声明（S7g）：loader 按这份声明校验本域工具，界面按它列能力。
DOMAIN = {
    "name": "system",
    "label": "系统",
    "caps": ('read', 'write', 'exec', 'system'),
    "desc": "权限、工具目录、历史、项目、安装卸载",
    "scopes": ("system:admin", "shell:run", "fs:read", "fs:write"),
}
