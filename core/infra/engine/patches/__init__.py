# -*- coding: utf-8 -*-
"""引擎的源码补丁。每个引擎一个模块，manifest 的 runtime.patches 写模块名。

为什么放在版本库里、不在 engines/ 下：engines/ 不入版本控制，补丁写在那儿
一重装、一 git pull 就没了，等于把「能起不能出图」这个坑重新埋回去。
"""
