"""文件域：core/tools/fs/。

列目录 / 找文件 / 读写编辑 / 删后恢复 / 批量操作 / 打包压缩 / 全文检索 / 行数统计。
本域只管「盘上的东西」，不解释内容、不做格式转换。

域内约定：
  * 一个文件一组相关工具，文件名说明「做什么」，不按工具名拆碎；
  * 只许 import 标准库、core.infra（L1）、core.tools._framework（L2 机制），
    以及本域兄弟；跨域调用要走 `core.tools.call("工具名", ...)`，不要直接 import 别的域；
  * 域名用英文小写，因为它是路径的一部分，且要被 core/tools/_framework/loader.py 直接遍历。
"""


# 能力域声明（S7g）：loader 按这份声明校验本域工具，界面按它列能力。
DOMAIN = {
    "name": "fs",
    "label": "文件",
    "caps": ('read', 'write', 'delete'),
    "desc": "列目录、读写编辑、批量、打包、检索",
    "scopes": ("fs:read", "fs:write", "fs:delete"),
}
