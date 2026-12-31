"""媒体域：core/tools/media/。

音视频探测 / 抽帧 / 转码 / 语音识别 / 语音合成 / 图片操作 / 文生图（genimg，13m）。
本域输出的是新文件，输入原文件只读。

域内约定：
  * 一个文件一组相关工具，文件名说明「做什么」，不按工具名拆碎；
  * 只许 import 标准库、core.infra（L1）、core.tools._framework（L2 机制），
    以及本域兄弟；跨域调用要走 `core.tools.call("工具名", ...)`，不要直接 import 别的域；
  * 域名用英文小写，因为它是路径的一部分，且要被 core/tools/_framework/loader.py 直接遍历。
"""


# 能力域声明（S7g）：loader 按这份声明校验本域工具，界面按它列能力。
DOMAIN = {
    "name": "media",
    "label": "媒体",
    "caps": ('read', 'write', 'media'),
    "desc": "音视频转换、图片处理、文生图、播放",
    "scopes": ("media:process", "fs:read", "fs:write"),
}
