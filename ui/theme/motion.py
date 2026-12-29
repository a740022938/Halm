"""动效基座：时长 token 与总开关。

三条规矩写在这儿，免得以后忘：

1. 时长一律取自 `core.tokens.MS`，不许在控件里写 `200` 这种字面量——
   散落的数字最后一定会打架；
2. 关掉时 `ms()` 返 0，动画**直接跳到终态**，不是「不播但要等」；
3. 跟随系统「显示动画」开关（Windows `SPI_GETCLIENTAREAANIMATION`）：
   用户在系统里关了动画，我们别自作多情。

为什么要有总开关：截图比对和回归测试一旦截到动画中间帧，就会变成偶发红。
测试里 `MOTION.off()`，画面永远是终态。
"""
from __future__ import annotations

from core import tokens

_SPI_GETCLIENTAREAANIMATION = 0x1042


class Motion:
    """全局动效状态。进程里只该有一份，见文件末尾的 MOTION。"""

    def __init__(self) -> None:
        self._on = True
        self._probed = False

    # —— 开关 ——
    def on(self) -> None:
        self._on = True

    def off(self) -> None:
        self._on = False

    def enabled(self) -> bool:
        return self._on

    # —— 时长 ——
    def ms(self, name: str) -> int:
        """按 token 名取时长；关掉时返 0（代表「不做动画，直接到位」）。"""
        if not self._on:
            return 0
        return int(tokens.MS[name])

    # —— 跟随系统 ——
    def follow_system(self) -> bool:
        """读一次系统的「显示动画」。读不到就当真（默认放动画）。

        只在启动时探一次：这个设置没人会在运行中来回拨，
        而每次动画都去问一遍系统是浪费。
        """
        if self._probed:
            return self._on
        self._probed = True
        try:
            import ctypes

            val = ctypes.c_int(1)
            ok = ctypes.windll.user32.SystemParametersInfoW(
                _SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(val), 0)
            if ok and not val.value:
                self._on = False
        except Exception:   # noqa: BLE001  silent-ok: 读不到系统设置就当作要动画
            pass
        return self._on


MOTION = Motion()
