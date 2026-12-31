"""办公域：core/tools/office/。

Word / PDF / PPT 的写与改、图表生成、文档翻译、邮件起草收发。
原则：改动走「补丁式」局部替换，不整篇重写（不破坏用户的排版与样式）。

域内约定：
  * 一个文件一组相关工具，文件名说明「做什么」，不按工具名拆碎；
  * 只许 import 标准库、core.infra（L1）、core.tools._framework（L2 机制），
    以及本域兄弟；跨域调用要走 `core.tools.call("工具名", ...)`，不要直接 import 别的域；
  * 域名用英文小写，因为它是路径的一部分，且要被 core/tools/_framework/loader.py 直接遍历。
"""


# 能力域声明（S7g）：loader 按这份声明校验本域工具，界面按它列能力。
DOMAIN = {
    "name": "office",
    "label": "办公",
    "caps": ('read', 'write', 'exec', 'office'),
    "desc": "Word/Excel/PPT/PDF、图表、邮件、翻译",
    "scopes": ("office:edit", "fs:read", "fs:write"),
}
