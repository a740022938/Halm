"""编排域：core/tools/flow/。

问用户 / 更新计划 / 流程定义与执行 / 后台任务 / 提醒 / 长期记忆。
这一域不碰外部世界，只调度「这一轮怎么走」。

域内约定：
  * 一个文件一组相关工具，文件名说明「做什么」，不按工具名拆碎；
  * 只许 import 标准库、core.infra（L1）、core.tools._framework（L2 机制），
    以及本域兄弟；跨域调用要走 `core.tools.call("工具名", ...)`，不要直接 import 别的域；
  * 域名用英文小写，因为它是路径的一部分，且要被 core/tools/_framework/loader.py 直接遍历。
"""
