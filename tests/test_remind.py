"""提醒：到点只说一句话（core/jobs.py 的 remind 这一类 + remind 工具）。

守四件事：
1. 三种时间说法都能落地（at / in_minutes / daily），说错、给多了当场说清楚；
2. 到点真的响：Scheduler.tick() 发一条 remind 事件，只说一次就自己停；
3. 「只说一次」的口径不能反悔：daily 响完还留着，once 响完停用（但留着能回看）；
4. 提醒不该混进「后台任务有结果了」那段回灌——那是给模型安排下一步用的，
   提醒是给人的。

跑法：venv\\Scripts\\python.exe tests\\test_remind.py
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import jobs                                        # noqa: E402
from core.tools.builtin import remind as rtool               # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}  {extra}")


TMP = Path(tempfile.mkdtemp(prefix="remind-test-"))
jobs.FILE = TMP / "jobs.json"
jobs.PENDING_FILE = TMP / "jobs_pending.json"


print("[1] 时间三种说法")
now = time.time()
d = rtool._parse_when("", 30, "")
ok(abs(d["ts"] - (now + 1800)) < 5, "in_minutes=30 → 半小时后", str(d))

d = rtool._parse_when("2026-12-28 09:00", 0, "")
ok(d["type"] == "once" and "2026-12-28" in time.strftime("%Y-%m-%d %H:%M", time.localtime(d["ts"])),
   "具体日期照给", str(d))

d = rtool._parse_when("", 0, "09:00")
ok(d == {"type": "daily", "at": "09:00"}, "daily 就是每天这个点", str(d))

# 裸 HH:MM：今天这个点已经过了就顺延到明天，不能"排在过去"（排过去等于立刻响）
hhmm = time.strftime("%H:%M", time.localtime(now - 3600))
d = rtool._parse_when(hhmm, 0, "")
ok(d["ts"] > now + 60, f"今天 {hhmm} 已过 → 顺延到明天，不在过去", str(d))
d = rtool._parse_when(time.strftime("%H:%M", time.localtime(now + 3600)), 0, "")
ok(0 < d["ts"] - now < 3700, "未来一小时内 → 就是今天这点", str(d))

print("\n[2] 说错了要说清，不硬猜")
for bad, why in ((("", 0, ""), "什么都没给"),
                 (("15:30", 20, ""), "at 和 in_minutes 一起给"),
                 (("明天下午", 0, ""), "看不懂的写法")):
    try:
        rtool._parse_when(*bad)
        ok(False, f"{why} 应当报错")
    except ValueError as e:
        ok(bool(str(e).strip()), f"{why} → 报错说清：{str(e)[:24]}")

print("\n[3] 建一条提醒：账上有它、说明是人话")
out = rtool.remind("把方案发给我", in_minutes=20)
ok("记下了" in out and "把方案发给我" in out, "回执里有这件事", out[:60])
ok("20 分钟后" in out or "19 分钟后" in out, "回执里说还剩多久", out[:80])
items = jobs.load()
ok(len(items) == 1 and items[0]["kind"] == "remind", "落进任务表，kind=remind", str(items))
ok(items[0]["text"] == "把方案发给我", "原话存着", str(items[0].get("text")))
desc = jobs.describe(items[0])
ok("提醒：把方案发给我" in desc, f"说明是一行「时间 提醒：那句话」：{desc}")

print("\n[4] 到点就响，而且只说一次")
ev = []
sch = jobs.Scheduler(lambda kind, title, text: ev.append((kind, title, text)))
jid = items[0]["id"]
jobs.patch(jid, next_ts=time.time() - 1)          # 把这一条拨到「已经到点」
sch.tick()
ok(len(ev) == 1 and ev[0][0] == "remind", "响了一声 remind", str(ev))
ok("把方案发给我" in ev[0][2], "响出来的就是那句话原文", str(ev))
again = [j for j in jobs.load() if j.get("id") == jid][0]
ok(not again.get("enabled"), "一次性的响完自己停（不会每分钟吵你）", str(again))
ok(again.get("last", {}).get("ok") is True, "账上记了这次响过", str(again.get("last")))

ev.clear()
sch.tick()
ok(not ev, "停了就是停了，再扫也不会响第二次")

print("\n[5] daily 的响完继续留着")
rtool.remind("喝水", daily="09:00")
dj = [j for j in jobs.load() if j.get("text") == "喝水"][0]
jobs.patch(dj["id"], next_ts=time.time() - 1)
sch.tick()
now_d = [j for j in jobs.load() if j.get("id") == dj["id"]][0]
ok(now_d.get("enabled"), "每天的提醒响完还在（明天接着响）", str(now_d))
ok(float(now_d.get("next_ts") or 0) > time.time(), "下一次排在未来", str(now_d.get("next_ts")))

print("\n[6] 看提醒 / 不混进后台任务回灌")
lst = rtool.remind_list()
ok("条提醒" in lst and "把方案发给我" in lst, "列表里能看见", lst[:80])
ok("已经响过" in lst, "响过的标明停了", lst)

from core.agent import jobs_brief                            # noqa: E402
brief = jobs_brief(jobs.take_pending())
ok("把方案发给我" not in brief, "提醒不进「后台任务有结果了」那段（那是给模型派活用）", brief[:80])

print(f"\n提醒测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
sys.exit(1 if FAIL else 0)
