"""截两张设置页的图：第三方插件应用（第 3 页）和内嵌能力小窗。

用来核对「壳自带」已经从插件页挪走、工具页有了内置入口，免得只靠断言看不到长相。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import config  # noqa: E402
from ui import theme  # noqa: E402
from ui.dialogs.mcp_manage import McpDialog  # noqa: E402
from ui.dialogs.settings import SettingsDialog  # noqa: E402


def main():
    app = QApplication(sys.argv)
    theme.apply(app)
    out_dir = ROOT / "work"
    out_dir.mkdir(parents=True, exist_ok=True)

    sd = SettingsDialog(config.load())
    sd.resize(1200, 880)
    sd.tabs.setCurrentIndex(2)                  # 第三方插件应用
    sd.show()
    for _ in range(30):
        app.processEvents()
    p1 = out_dir / "plug-1-third.png"
    sd.grab().save(str(p1))
    print("saved", p1, "| 页签:", [sd.tabs.tabText(i) for i in range(sd.tabs.count())],
          "| 台的名单:", sd.plug_page.names())

    sd.tabs.setCurrentIndex(1)                  # 工具页：看「内置服务」入口在不在
    for _ in range(20):
        app.processEvents()
    p2 = out_dir / "plug-2-tools.png"
    sd.grab().save(str(p2))
    print("saved", p2)

    d2 = McpDialog(config.load(), None, scope="builtin")
    d2.resize(960, 700)
    d2.show()
    for _ in range(30):
        app.processEvents()
    p3 = out_dir / "plug-3-builtin.png"
    d2.grab().save(str(p3))
    print("saved", p3, "| 台的名单:", d2.names())
    return 0


if __name__ == "__main__":
    sys.exit(main())
