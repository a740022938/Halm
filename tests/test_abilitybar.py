"""底栏能力胶囊：人按开的那几组，压过场景猜出来的厂房锁。

卡五件事：
  1. 五颗按钮按顺序都在，且平时是灰的；
  2. 点一下亮、再点一下灭，状态写进会话（存档吃得回去）；
  3. 会话说「切会话」时按钮跟着回去，新会话回到全关；
  4. 酿酒场景 + 按开「文档助手」→ fs / doc 真的能调（锁被摘掉），
     没按开的（命令行）照样锁着——不能顺手把整把锁都解了；
  5. 那组工具根本没注册（插头没配）时，按钮画虚线，不装作能用。
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from core import abilities, presets
from core.agent import prompt as agent_prompt
from core.infra import config
from core.session import Session  # noqa: E402
from core.tools._framework import registry as treg  # noqa: E402
from core.tools._framework.loader import load_builtin  # noqa: E402

# 别动用户真正的 config.json
_tmp = Path(tempfile.mkdtemp(prefix="agent-abil-"))
config.CONFIG_FILE = _tmp / "config.json"
config.DATA_DIR = _tmp / "data"

from ui.shell.main_window import MainWindow  # noqa: E402

PASS = 0
FAIL = 0


def chk(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}" + (f"：{extra}" if extra else ""))


class FakeSession:
    """装配层只认两样东西：messages 和 abilities。"""

    def __init__(self, text: str, caps=None):
        self.messages = [{"role": "user", "content": text}]
        self.abilities = list(caps or [])


def main() -> int:
    load_builtin()
    app = QApplication.instance() or QApplication([])     # noqa: F841

    print("— 定义与合并规则 —")
    chk("底栏六颗，顺序固定", [c["key"] for c in abilities.bar_items()]
        == ["docs", "browser", "desktop", "image", "video", "mail"])
    chk("长尾三套收在「更多」里",
        [c["key"] for c in abilities.more_items()] == ["memory", "job", "flow"],
        str([c["key"] for c in abilities.more_items()]))
    chk("全部能力 = 底栏 + 更多", len(abilities.items())
        == len(abilities.bar_items()) + len(abilities.more_items()))
    chk("标签就是界面上的字", [c["name"] for c in abilities.bar_items()]
        == ["文档助手", "浏览器自动化", "操作电脑", "图片", "视频", "邮件"])
    chk("文档助手 = 文件 + 文档 + 文本 + 数据",
        set(abilities.groups_of("docs")) == {"fs", "doc", "text", "data"})
    chk("操作电脑 = 桌面 + 控件", set(abilities.groups_of("desktop")) == {"desktop", "ui"})
    chk("图片 = 出图那组 + 工具箱", set(abilities.groups_of("image")) == {"image", "mcp:media"})
    chk("视频 = 音视频那组 + 工具箱", set(abilities.groups_of("video")) == {"av", "mcp:media"})
    chk("浏览器 = 抓网页 + 内置 + 外部",
        set(abilities.groups_of("browser")) == {"web", "webview", "mcp:browser"},
        str(abilities.groups_of("browser")))
    chk("不认识的键被丢掉", abilities.normalize(["docs", "不存在", "docs", ""]) == ["docs"])
    chk("排回底栏顺序", abilities.normalize(["video", "docs"]) == ["docs", "video"])
    chk("老 media 展开成图片 + 视频", abilities.normalize(["media"]) == ["image", "video"],
        str(abilities.normalize(["media"])))
    chk("老 freedl 静默退场", abilities.normalize(["freedl", "docs"]) == ["docs"],
        str(abilities.normalize(["freedl", "docs"])))
    # 预留位：摆着、点不动、也不许下发（手改会话文件塞进来也一样滤掉）
    chk("邮件是预留位", abilities.ready("mail") is False and abilities.ready("docs") is True)
    chk("预留位不进开关表", abilities.normalize(["mail", "docs"]) == ["docs"],
        str(abilities.normalize(["mail", "docs"])))
    chk("预留位不下发工具组", "mail" not in abilities.opened(["mail", "docs"]),
        str(abilities.opened(["mail", "docs"])))

    g, d = abilities.apply({"ask", "plan"}, {"fs", "shell", "doc"}, ["docs"])
    chk("开的组并进工具组", {"fs", "doc"} <= g, str(g))
    chk("开的组从锁里摘掉", d == {"shell"}, str(d))
    g, d = abilities.apply(None, {"fs"}, ["docs"])
    chk("关着懒加载时 groups 仍为 None", g is None)
    chk("关着懒加载也摘锁", d == set(), str(d))

    print("— 装配层：酿酒场景 + 人按开文档助手 —")
    cfg = config.load()
    s = FakeSession("看一眼酿酒车间那锅现在怎么样，顺便读一下这个 PDF")
    groups = agent_prompt._groups_for(cfg, s)
    chk("没按开时：文件组被锁", "fs" in treg.deny_groups(), str(treg.deny_groups()))
    chk("没按开时：命令行也锁着", "shell" in treg.deny_groups())

    s.abilities = ["docs"]
    groups = agent_prompt._groups_for(cfg, s)
    chk("按开后：文件组进工具表", "fs" in groups, str(groups))
    chk("按开后：文件组不再锁", "fs" not in treg.deny_groups(), str(treg.deny_groups()))
    chk("按开后：命令行照样锁着", "shell" in treg.deny_groups(), str(treg.deny_groups()))
    chk("按开后：read_file 真能调上",
        "read_file" in {t.name for t in treg.REGISTRY.values()
                        if t.group == "fs" and treg.is_active("fs")})
    treg.set_deny(())
    treg.set_active(None)

    print("— 会话存取 —")
    sess = Session()
    sess.abilities = ["docs", "image"]
    back = Session.from_dict(sess.to_dict())
    chk("存档带得回去", back.abilities == ["docs", "image"], str(back.abilities))
    chk("老存档 media 洗成图片 + 视频",
        abilities.normalize(Session.from_dict(
            {"id": "y", "abilities": ["media"]}).abilities) == ["image", "video"])
    old = Session.from_dict({"id": "x", "messages": []})
    chk("老会话没有这个字段 = 全关", old.abilities == [])
    chk("手改坏了也不长出第六颗",
        Session.from_dict({"abilities": ["docs", "乱写"]}).abilities == ["docs", "乱写"]
        and abilities.normalize(["docs", "乱写"]) == ["docs"])

    print("— 界面 —")
    w = MainWindow()
    w.show()
    chips = w.ability_chips
    chk("六颗都在", list(chips) == [c["key"] for c in abilities.bar_items()], str(list(chips)))
    chk("起手全灰", not any(b.isChecked() for b in chips.values()))
    chk("和下拉一样高",
        {b.height() for b in chips.values()} == {w.think_box.sizeHint().height()},
        f"{[b.height() for b in chips.values()]} vs {w.think_box.sizeHint().height()}")
    chk("「更多」和下拉一样高",
        w.more_btn is not None and w.more_btn.height() == w.think_box.sizeHint().height(),
        str(getattr(w.more_btn, "height", lambda: None)()))
    chk("邮件是虚线、点不动",
        chips["mail"].property("reserved") is True and not chips["mail"].isEnabled())
    chk("其余胶囊点得动",
        all(b.isEnabled() for k, b in chips.items() if k != "mail"))

    chips["docs"].click()
    chk("点一下亮", chips["docs"].isChecked())
    chk("会话里记下了", w.ctl.session.abilities == ["docs"], str(w.ctl.session.abilities))
    chk("提示位说了一句话", "文档助手" in w.composer_hint.text(), w.composer_hint.text())

    # 「更多」：长尾三套在菜单里，勾上就等于按开，按钮文字跟着数
    chk("「更多」菜单三项全在",
        list(w.ability_more) == [c["key"] for c in abilities.more_items()],
        str(list(w.ability_more)))
    chk("起手菜单没勾上 + 按钮不显数", not w.ability_more["memory"].isChecked()
        and w.more_btn.text() == "更多 ▾", w.more_btn.text())
    w.ability_more["memory"].trigger()
    chk("勾菜单 = 按开", "memory" in w.ctl.session.abilities,
        str(w.ctl.session.abilities))
    chk("菜单项自己带勾", w.ability_more["memory"].isChecked())
    chk("按钮上显示开了几个", w.more_btn.text() == "更多 · 1 ▾", w.more_btn.text())
    chk("按钮场合上亮起", w.more_btn.property("on") is True)
    w.ability_more["memory"].trigger()
    chk("再点一下收回去", "memory" not in w.ctl.session.abilities
        and w.more_btn.text() == "更多 ▾", str(w.ctl.session.abilities))
    w.ability_more["memory"].trigger()
    w.ability_more["job"].trigger()
    chk("勾上就下发工具组", {"memory", "job"} <= abilities.opened(w.ctl.session.abilities),
        str(abilities.opened(w.ctl.session.abilities)))

    chips["docs"].click()
    chk("再点一下灭", not chips["docs"].isChecked())
    chk("会话里也清掉了", set(w.ctl.session.abilities) == {"memory", "job"},
        str(w.ctl.session.abilities))

    chips["docs"].click()
    w._new_session()
    # 新会话照上一场那份带过去（S9-7g）：每开一场都重勾一遍，这功能就没人用了。
    # 这一步之前开着 docs（点出来的）+ memory/job（菜单里勾的），三套都该跟过来。
    chk("新会话继承上一场", {"docs", "memory", "job"} <= set(w.ctl.session.abilities)
        and w.ability_chips["docs"].isChecked()
        and w.ability_more["memory"].isChecked()
        and w.more_btn.text() == "更多 · 2 ▾",
        str((w.ctl.session.abilities, w.more_btn.text())))

    # 切回那场：按钮要跟着回去（存过档的那一场）
    w.ctl.session.abilities = ["desktop", "memory"]
    w._sync_abilities()
    chk("同步回按钮上", w.ability_chips["desktop"].isChecked()
        and not w.ability_chips["docs"].isChecked())
    chk("同步回菜单上", w.ability_more["memory"].isChecked()
        and w.more_btn.text() == "更多 · 1 ▾", w.more_btn.text())

    # 插头那几颗：工具没注册的画虚线，且和 abilities.available 的说法一致
    for key in ("browser", "image", "video", "docs", "desktop"):
        caps = abilities.groups_of(key)
        miss = [g for g in caps if not abilities.available(g)]
        dead = bool(caps) and len(miss) == len(caps)      # 全缺才算死，缺一块不算
        chk(f"{abilities.label(key)} 虚线=工具真在不在",
            bool(w.ability_chips[key].property("dead")) == dead,
            f"{caps} dead={w.ability_chips[key].property('dead')} 应有={dead}")

    w.close()
    print()
    print(f"{PASS} 通过 / {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
