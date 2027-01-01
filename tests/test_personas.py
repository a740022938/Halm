"""角色（专家档）：五档定义完整、脏值归一、能拼进 system、手册真的在。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_personas.py
"""
import os
import sys
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication         # noqa: E402

from core import personas                       # noqa: E402
from core.session import Session                # noqa: E402
from core.agent.turn_prompt import TurnScaffold       # noqa: E402

app = QApplication.instance() or QApplication([])

ok = 0
bad = []


def chk(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print(f"  ok  {name}")
    else:
        bad.append(name)
        print(f" FAIL {name}  {extra}")


print("— 角色清单 —")
items = personas.items()
chk("八档有协议 + 无角色 = 九项", len(items) == 9, len(items))
chk("key 不重复", len({p["key"] for p in items}) == len(items))
chk("每档都有名字和一句话", all(p["name"] and p["hint"] for p in items))
chk("默认是通用助理", personas.DEFAULT == "general")
chk("通用助理在第一位", items[0]["key"] == "general")
chk("无角色在最后一位", items[-1]["key"] == personas.NONE)
# #47：菜单九项必须等宽对齐——胶囊上不再有「角色 · 」前缀，名字长短就直接
# 体现在视觉上，来一个三字的就整列歪。这档因此从「无角色」改成「不设角色」。
_long = [p["name"] for p in items if len(p["name"]) != 4]
chk("九个名字一律四个字", not _long, _long)

print("— 铁律条数：够用但不写成手 —")
for p in items:
    n = personas.count(p["key"])
    if p["key"] == personas.NONE:
        chk("无角色没有铁律（就是裸跑）", n == 0, n)
        continue
    chk(f"{p['name']} {n} 条（5–15）", 5 <= n <= 15, n)

print("— 铁律必须是可判定的动作，不是形容词 —")
# 每档都得有「动词 + 具体条件」型的条目，光有「要专业」「要严谨」等于没写
_vague = ("要专业", "要严谨", "要仔细", "认真对待", "保持高质量")
for p in items:
    txt = "\n".join(p["rules"])
    chk(f"{p['name']} 没写空话", not any(v in txt for v in _vague),
        [v for v in _vague if v in txt])

print("— 归一：脏值一律回默认 —")
chk("空串 → general", personas.normalize("") == "general")
chk("None → general", personas.normalize(None) == "general")
chk("乱写的 → general", personas.normalize("第六档") == "general")
chk("合法 key 原样", personas.normalize("office") == "office")
chk("首尾空格能忍", personas.normalize("  project ") == "project")
chk("none 原样保留（不许被吞回 general）", personas.normalize("none") == "none")

print("— block：拼进提示词的那一段 —")
blk = personas.block("engineer")
chk("开头点明角色", "## 这一场的角色：编程专家" in blk)
chk("说明冲突时以它为准", "以这里为准" in blk)
chk("每条铁律都出现", all(r in blk for r in
                          personas.by_key("engineer")["rules"]))
chk("带上了手册路径", "docs" in blk and "engineer.md" in blk)
chk("未知 key 退回通用助理", "通用助理" in personas.block("nonsense"))
chk("空 key 也退回通用助理", "通用助理" in personas.block(""))
chk("无角色不拼协议段（等于没这个功能之前）", personas.block(personas.NONE) == "",
    repr(personas.block(personas.NONE))[:30])

print("— 手册真的在盘上，且不是空壳（无角色例外，它没有手册）—")
for p in items:
    mp = personas.manual_path(p["key"])
    if p["key"] == personas.NONE:
        chk("无角色不挂手册", mp == "", mp)
        continue
    chk(f"{p['key']} 手册存在", bool(mp), mp or "缺")
    if mp:
        size = os.path.getsize(mp)
        chk(f"{p['key']} 手册有内容（>800 字节）", size > 800, size)

print("— 会话存取：persona 跟着走 —")
s = Session()
s.persona = "office"
d = s.to_dict()
chk("序列化带 persona", d.get("persona") == "office", d.get("persona"))
chk("读回来还在", Session.from_dict(d).persona == "office")
old = Session.from_dict({"id": "old-1"})
chk("老会话缺字段不炸、留空", old.persona == "", old.persona)

print("— 真拼一遍 system：角色落在最末尾那段 —")


def _sess(persona="", mode="chat"):
    return types.SimpleNamespace(id="t-1", persona=persona, mode=mode,
                                 abilities=[], ctx_ratio=1.0, messages=[])


def _sys(sess, small=False, has_tools=False):
    sc = TurnScaffold(emit=lambda e: None, session=sess, small=small,
                      has_tools=has_tools, tool_allow=None, max_steps=999,
                      mem_txt="", cs={"budget": 50000, "min_keep": 2},
                      nothink=False, lvl="standard")
    return sc.system_now(max_steps=999, open_=None)["content"]


txt = _sys(_sess("engineer"))
chk("选了编程专家就写进去", "## 这一场的角色：编程专家" in txt)
chk("铁律跟着进 system", "改完必须跑对应测试" in txt)
chk("角色段在通用规则之后", txt.find("## 这一场的角色") > txt.find("规则："))
chk("通用助理的铁律不串场", "能一句话答完的" not in txt, )

txt2 = _sys(_sess(""))
chk("没选角色时按通用助理走", "## 这一场的角色：通用助理" in txt2)

txt3 = _sys(_sess("engineer"), small=True)
chk("寒暄那一档不挂工作协议", "这一场的角色" not in txt3, txt3[:60])

txt4 = _sys(_sess("engineer"), has_tools=True)
chk("带工具那一版也挂上", "## 这一场的角色：编程专家" in txt4)
chk("带工具那版仍然完整（没把模板拼坏）", "单次任务最多" in txt4)

print("— 底栏那颗按钮：单选、记住上次 —")
from ui.shell.personabar import PersonaMixin   # noqa: E402


class _Fake(PersonaMixin):
    """只接三条外部依赖：cfg / ctl.session / 存盘与提示。"""

    def __init__(self):
        self.cfg = {"persona": ""}
        self.ctl = types.SimpleNamespace(session=Session())
        self.notes = []
        self.saved = 0

    def _save_session(self):
        self.saved += 1

    def _save_cfg(self, quiet=False):
        self.saved += 1
        return True

    def _note(self, text, hold=6000):
        self.notes.append(text)


f = _Fake()
btn = f._make_persona_btn()
chk("按钮文字带当前档", "通用助理" in btn.text(), btn.text())
acts = [a for a in btn.menu().actions() if a.isCheckable()]
chk("菜单里九项（八档 + 无角色）", len(acts) == 9, len(acts))
chk("当前档打了勾", sum(1 for a in acts if a.isChecked()) == 1)

f._on_persona("engineer")
chk("会话记住了这一场", f.ctl.session.persona == "engineer", f.ctl.session.persona)
chk("全局也记住（新会话继承它）", f.cfg["persona"] == "engineer", f.cfg["persona"])
chk("按钮跟着换字", "编程专家" in btn.text(), btn.text())
chk("两个都落盘了（会话 + 配置）", f.saved >= 2, f.saved)
chk("提示位说了一句", any("编程专家" in t for t in f.notes), f.notes)
chk("菜单勾跟着挪", [a.text() for a in btn.menu().actions()
                    if a.isCheckable() and a.isChecked()] == ["编程专家"])

f._on_persona("乱七八糟")
chk("脏值落回通用助理", f.ctl.session.persona == "general", f.ctl.session.persona)

print()
if bad:
    print(f"{ok} 通过 / {len(bad)} 失败")
    for b in bad:
        print("  -", b)
    sys.exit(1)
print(f"{ok} 通过 / 0 失败")
