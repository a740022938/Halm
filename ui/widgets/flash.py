"""复制成功的那一下：让「被复制的字」自己变一下色。

用户的原话是「复制的时候，直接让字变颜色」——他要的是发生在字上的确认，
既不是弹窗，也不是一声响。所以这里只做一件事：给控件打一个 flash 属性，
QSS 里那条规则把选中文字从白换成成功色，300ms 后撤掉。

两条路，缺一条就有一半控件没反应：

* `QTextBrowser` / `QTextEdit` 这类走上层 QSS（`selection-color`）：
  属性 + `unpolish/polish` 切一次。**不能对单个控件 `setStyleSheet`**——
  那会把它从全局样式体系里切出去，背景、边框、圆角一起丢。
* `QLabel`（对话里「你说的话」就是 QLabel）不认 QSS 的 `selection-*`，
  只能改这个控件自己的 `QPalette.HighlightedText`，300ms 后还原。
"""
from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QLabel

from ui.theme import theme

# 300ms：一个「嗯，复制到了」的量级。再长就会在连着复制时显得黏手。
FLASH_MS = 300


def _repolish(w) -> None:
    """让 QSS 重新看一遍这个控件的属性选择器。"""
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def flash_copied(widget, ms: int = FLASH_MS) -> None:
    """复制成功：字变成功色，ms 后复原。重复调用只让最后一次收尾，不叠定时器。"""
    if widget is None:
        return
    gen = getattr(widget, "_flash_gen", 0) + 1
    widget._flash_gen = gen

    if isinstance(widget, QLabel):
        # 原色只记一次：连着复制两次时，第二次读到的已经是被我们换成成功色的那份，
        # 拿它当「原色」收尾，字就永远绿着。所以第一次进来时把它钉在控件上。
        old = getattr(widget, "_flash_old", None)
        if old is None:
            old = widget.palette().color(QPalette.ColorRole.HighlightedText)
            widget._flash_old = old
        pal = widget.palette()
        pal.setColor(QPalette.ColorRole.HighlightedText,
                     QColor(theme.colors()["ok"]))
        widget.setPalette(pal)
        widget.update()

        def _back() -> None:
            if getattr(widget, "_flash_gen", 0) != gen:
                return                      # 期间又复制了一次，让新的那班收尾
            p = widget.palette()
            p.setColor(QPalette.ColorRole.HighlightedText, old)
            widget.setPalette(p)
            widget._flash_old = None
            widget.update()

        QTimer.singleShot(ms, _back)
        return

    widget.setProperty("flash", True)
    _repolish(widget)

    def _clear() -> None:
        if getattr(widget, "_flash_gen", 0) != gen:
            return
        widget.setProperty("flash", False)
        _repolish(widget)

    QTimer.singleShot(ms, _clear)
