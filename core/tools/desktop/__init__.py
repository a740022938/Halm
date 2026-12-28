"""桌面域：core/tools/desktop/。

窗口枚举与聚焦 / 截图 / 鼠标键盘 / 剪贴板 / UI 元素树读写。
这是「替人操作电脑」的那双手，权限档默认最严。

域内约定：
  * 一个文件一组相关工具，文件名说明「做什么」，不按工具名拆碎；
  * 只许 import 标准库、core.infra（L1）、core.tools._framework（L2 机制），
    以及本域兄弟；跨域调用要走 `core.tools.call("工具名", ...)`，不要直接 import 别的域；
  * 域名用英文小写，因为它是路径的一部分，且要被 core/tools/_framework/loader.py 直接遍历。
"""
