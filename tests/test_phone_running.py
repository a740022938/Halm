"""「在跑」那一栏说人话（#64）。

现场（2027-01-02 20:45 手机截图）：顶栏写「1 个在跑」，点开态势带，
「在跑」卡片里却还是 `index.html` 里写死的「手上是空的」；旁边只有一句
「第 14/999 步 · 推理中」——**999 是步数上限，不是任务进度**，看着像刚起步，
而且步号本身不说它在干什么。用户的原话：「他在跑，但不知道在跑什么，
没提示也没进度条」。

三件事分开修：

1. **两处不打架**：`running_count` 与「在跑」明细同一个来源，明细在
   `/api/state.running` 里下发，前端照它画；空着才说「手上是空的」。
2. **说清在干什么**：明细里的 note 取事件缓冲末尾（正在用哪个工具 / 跑到第几步 /
   在想 / 在写回复），顶栏那行在 `tool_call` 时当场变成「第 7 步 · 正在用 X」。
3. **看得出在动**：顶栏底下加一条 2px 动静条（不是进度百分比，是「它还在走」）。

不造网络、不起壳：RemoteAgent 用 `object.__new__` 只装用到的字段。
"""
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.autonomous import task as auto_task  # noqa: E402
from core.phone.remote import RemoteAgent  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


class _Sess:
    title = "把桌面截图整理一下"


class _Agent:
    session = _Sess()


class _Rt:
    def __init__(self, state):
        self.task = ({"id": "t1", "state": state, "title": "整理截图",
                      "goal": "把截图按日期归档", "round": 3} if state else None)


def _remote(events=(), busy=False, auto=None):
    a = object.__new__(RemoteAgent)
    a._lock = threading.Lock()
    a._pending = {}
    a._busy = busy
    a._auto_waiting = False
    a._rt = _Rt(auto)
    a._buffer = list(events)
    a._agent = _Agent()
    return a


def _ev(t, **kw):
    d = {"type": t}
    d.update(kw)
    return d


# ---------- 1) 空着就照实说空着 ----------

idle = _remote()
check("#64 没活时明细是空的（前端才知道该说「手上是空的」）", idle.running_view() == [],
      idle.running_view())
check("#64 没活时计数 0", idle.running_count == 0, idle.running_count)

# ---------- 2) 在跑时说清在干什么 ----------

r = _remote([_ev("status", text="推理中"),
             _ev("step", index=14, of=999),
             _ev("tool_call", name="search_web", args={})], busy=True)
view = r.running_view()
check("#64 在跑时给一条明细", len(view) == 1, len(view))
check("#64 明细说清是哪一路（远程对话）", view[0]["kind"] == "chat" and view[0]["name"] == "远程对话",
      view[0])
check("#64 明细带上会话名（知道是哪一场）", view[0]["title"].startswith("把桌面截图"), view[0]["title"])
check("#64 此刻在干什么：正在用 search_web",
      view[0]["note"] == "正在用 search_web", view[0]["note"])
check("#64 计数与明细同源（1 条 → 1）", r.running_count == len(view), r.running_count)

# 只有步号时，说步数 + 上限（不再写成 14/999 让人误会成 1.4%）
r2 = _remote([_ev("step", index=14, of=999)], busy=True)
check("#64 没工具时给「第 14 步（上限 999）」",
      r2.running_view()[0]["note"] == "第 14 步（上限 999）", r2.running_view()[0]["note"])

# 工具跑完 → 说「跑完了，看结果」，别还挂着「正在用」
r3 = _remote([_ev("tool_call", name="run_python"),
              _ev("tool_result", name="run_python", ok=True)], busy=True)
check("#64 工具跑完改口（不谎称还在用）",
      r3.running_view()[0]["note"] == "run_python 跑完了，看结果",
      r3.running_view()[0]["note"])

# 只有思考/正文流的时候也要有一句话
r4 = _remote([_ev("reasoning", text="嗯…")], busy=True)
check("#64 只在想的时候说「在想」", r4.running_view()[0]["note"] == "在想",
      r4.running_view()[0]["note"])
r5 = _remote([_ev("delta", text="好")], busy=True)
check("#64 在写回复时说「在写回复」", r5.running_view()[0]["note"] == "在写回复",
      r5.running_view()[0]["note"])
r6 = _remote([], busy=True)
check("#64 刚起步也别空着（给一句「刚起步」）", r6.running_view()[0]["note"] == "刚起步",
      r6.running_view()[0]["note"])

# ---------- 3) 两路同时在跑：各说各的，数对得上 ----------

r7 = _remote([_ev("tool_call", name="web_search")], busy=True, auto=auto_task.RUNNING)
v7 = r7.running_view()
check("#64 对话 + 自治同时在跑 → 两条明细", len(v7) == 2, [x["name"] for x in v7])
check("#64 自治那条带轮次", v7[1]["name"] == "自治任务" and "第 3 轮" in v7[1]["note"],
      v7[1])
check("#64 两路时计数 2", r7.running_count == 2, r7.running_count)

r8 = _remote([], busy=False, auto=auto_task.RUNNING)
check("#64 只有自治在跑也算 1", r8.running_count == 1, r8.running_count)
check("#64 终态的任务不算在跑", _remote(auto=auto_task.DONE).running_count == 0)

# ---------- 4) 服务端下发 + 前端照它画 ----------

server_src = (ROOT / "core" / "phone" / "server.py").read_text(encoding="utf-8")
js = (ROOT / "core" / "phone" / "static" / "v2" / "js" / "app.js").read_text(encoding="utf-8")
page = (ROOT / "core" / "phone" / "static" / "v2" / "index.html").read_text(encoding="utf-8")
css = (ROOT / "core" / "phone" / "static" / "v2" / "css" / "app.css").read_text(encoding="utf-8")

check("#64 /api/state 下发 running 明细", '"running": r.running_view()' in server_src)
check("#64 计数不再是另一套算法", "return len(self.running_view())" in
      (ROOT / "core" / "phone" / "remote.py").read_text(encoding="utf-8"))
check("#64 前端照 running 画「在跑」卡", "s.running" in js and 'id="runList"' in page)
check("#64 前端不再只靠死文案（那行会被改写）", "runList.textContent" in js)
check("#64 空着才说「手上是空的」", '"手上是空的"' in js)
check("#64 顶栏有动静条", 'id="actBar"' in page)
check("#64 有活在干才亮（没活就藏）", "bar.hidden = !workText" in js)
check("#64 动静条有动画样式", ".act" in css and "act-sweep" in css)
check("#64 步号不再写成 x/999（误导成进度）",
      '"第 " + ev.index + (ev.of ? "/" + ev.of : "") + " 步"' not in js)
check("#64 步号改说「上限」", "上限 " in js)
check("#64 顶栏当场说在用什么工具", '"正在用 " + (ev.name || "工具")' in js)

# ---------- 5) 跑完了要自己收尾（#65） ----------
# 现场（同日 21:4x）：自治任务早就结束、服务端 busy=False、running 空，
# 手机页头却一直挂着「推理中」。原因是前端只认事件流里的 done，自己记着
# 「还在跑」；手机切后台把 SSE 掐掉，回来补不到那一帧，页头就永久卡住。

check("#65 前端拿服务端快照对账（不是自己记着在跑）",
      "!s.busy" in js and 'setWork("")' in js)
check("#65 对账时步号一起清零", "curStep = 0;" in js and "roundStart = 0;" in js)
check("#65 漏掉的收尾要补画（整段历史重来）", "resyncNext" in js and "histSession = \"\";" in js)
check("#65 SSE 断了也问一次 state（流断≠活没干完）",
      '"重连中…" ); scheduleRefresh();' in js or 'setConn("err", "重连中…"); scheduleRefresh();' in js)
check("#65 切回前台先对账", "visibilitychange" in js and "document.hidden" in js)

print()
if all(checks):
    print(f"「在跑」说人话测试：{len(checks)} 通过 / 0 失败")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
