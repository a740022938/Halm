"""顶栏「等你确认」不再撒谎（#63）。

现场（2027-01-02 18:00 实测）：自治任务停在 `awaiting`，`/api/state` 却回
`pending_count=0`、`busy=True`。手机顶栏照 `pending_count` 写「0 件待你批」——
**实打实有一条在等人确认判据，人却看不见**，只有主动点进任务卡才知道。

修法口径（刻意不把两件事并成一个数）：

    「批」= 工具许可 / 提问 / 目录授权，点头或拒绝就完事  → `pending_count`
    「等你确认」= 自治任务要你填判据再确认，动作完全不同  → `awaiting_count`

并成一个数会让人以为点一下「批」就完事，所以顶栏给两句、各说各的；两个数
**只在 RemoteAgent 算一处**，手机顶栏与桌面角标都问它，谁都不许自己再算一套。

这个测试不造网络、不起壳：RemoteAgent 用 `object.__new__` 只装计数要的那几个
字段，判的是口径本身；前端形状用源文件断言。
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


class _FakeRuntime:
    def __init__(self, state):
        self.task = {"id": "t1", "state": state} if state else None


def _agent(state):
    """只装计数用的字段：不走 RemoteAgent.__init__（那要真 Agent + 真配置）。"""
    a = object.__new__(RemoteAgent)
    a._lock = threading.Lock()
    a._pending = {}
    a._busy = False
    a._auto_waiting = False
    a._rt = _FakeRuntime(state)
    return a


# ---------- 口径：两件事分开数 ----------

a = _agent(auto_task.AWAITING)
check("#63 awaiting 时 awaiting_count=1", a.awaiting_count == 1, a.awaiting_count)
check("#63 awaiting 不算进「待你批」（动作不一样，不许并）", a.pending_count == 0,
      a.pending_count)
check("#63 awaiting 仍算忙（别让人以为是空闲）", a.busy is True)

a2 = _agent(auto_task.RUNNING)
check("#63 跑着不算「等你确认」", a2.awaiting_count == 0, a2.awaiting_count)

a3 = _agent(auto_task.DONE)
check("#63 已通过不算「等你确认」", a3.awaiting_count == 0, a3.awaiting_count)

a4 = object.__new__(RemoteAgent)
a4._lock = threading.Lock()
a4._pending = {}
a4._busy = False
a4._auto_waiting = False
a4._rt = None
check("#63 没有任务时不炸、也不虚报", a4.awaiting_count == 0, a4.awaiting_count)

# 认账不认标志位：线程侧漏置 `_auto_waiting` 也要照账说话
a5 = _agent(auto_task.AWAITING)
a5._auto_waiting = False
check("#63 标志位漏置也照样数出来（认账不认旗子）", a5.awaiting_count == 1,
      a5.awaiting_count)

# 工具许可照旧走 pending_count，两件事各数各的
a6 = _agent(auto_task.AWAITING)
a6._pending = {"call1": "approval"}
check("#63 两件同时发生：批 1 件 + 等你确认 1 条",
      a6.pending_count == 1 and a6.awaiting_count == 1,
      f"{a6.pending_count}/{a6.awaiting_count}")

# ---------- 服务端把数发下去 ----------

server_src = (ROOT / "core" / "phone" / "server.py").read_text(encoding="utf-8")
check("#63 /api/state 下发 awaiting_count",
      '"awaiting_count": r.awaiting_count' in server_src)

# ---------- 手机顶栏：两句分开显示 + 点了落到那条 ----------

js = (ROOT / "core" / "phone" / "static" / "v2" / "js" / "app.js").read_text(encoding="utf-8")
page = (ROOT / "core" / "phone" / "static" / "v2" / "index.html").read_text(encoding="utf-8")
css = (ROOT / "core" / "phone" / "static" / "v2" / "css" / "app.css").read_text(encoding="utf-8")

check("#63 顶栏有单独的「等你确认」位", 'id="stripAuto"' in page)
check("#63 这一位默认藏着（0 条时不留空壳）", 'id="stripAuto"' in page and "hidden" in page)
check("#63 前端只认服务端给的 awaiting_count", "s.awaiting_count" in js)
check("#63 文案与「待你批」分开写", "条任务等你确认" in js and "件待你批" in js)
check("#63 这行自己可点（不被态势带的折叠吃掉）",
      'autoEl.addEventListener("click"' in js and "stopPropagation" in js)
check("#63 点了去任务页", "function openTask" in js and 'showTab("tasks")' in js)
check("#63 落到具体那条（不是只给个数字让人自己找）",
      "function jumpToAwaiting" in js and "function landTask" in js)
check("#63 哪条在等问服务端，前端不猜",
      'API.get("/api/auto")' in js and 't.state === "awaiting"' in js)
check("#63 画出来之后自动展开那条", ".tcard[data-id=" in js and "landTask()" in js)
check("#63 有样式且不写死颜色", ".strip-auto" in css and "#" not in css.split(".strip-auto")[1][:200])

print()
if all(checks):
    print(f"顶栏等待口径测试：{len(checks)} 通过 / 0 失败")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
