"""跑表护栏：死任务 / 时间表看不懂 / 失败播报，都不许把用户耳朵灌爆。

来由（真机事故）：一条 `when.type` 写成 weekly 的任务，next_ts 算出来是 0，
老 tick 把 0 当成「随时可以跑」，于是每秒执行一次、每秒弹一条失败通知，
喇叭连响几分钟、通知中心堆了 102 条。

这一段三件事：
  1. 时间表算不出未来 → 停用 + 只报一次，不许每秒跑；
  2. 流程已经删了 → 停用 + 只报一次，不许每次抛错再刷通知；
  3. 同一句失败 → 5 分钟内只播一次（第二道闸，防别处再出现循环）。

跑法：venv\\Scripts\\python.exe tests\\test_jobs_guard.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 任务账改道到临时目录：这一段会真的造任务、真的跑 tick，绝不能碰用户的 data\jobs.json
os.environ["AGENT_LOG_DIR"] = tempfile.mkdtemp(prefix="jobs-guard-")

from core import jobs                                        # noqa: E402


def run() -> int:
    passed = failed = 0

    def ok(cond, what):
        nonlocal passed, failed
        if cond:
            passed += 1
            print(f"  ✓ {what}")
        else:
            failed += 1
            print(f"  ✗ {what}")

    def fresh():
        jobs.save_all([])
        got = []
        sch = jobs.Scheduler(on_event=lambda *a: got.append(a))
        return sch, got

    print("\n[1] 时间表看不懂（weekly）：停用 + 只报一次，不每秒跑")
    sch, got = fresh()
    jobs.add("flow", flow="随便一个流程", when={"type": "weekly", "day": 0, "at": "10:00"},
             title="每周日备份照片")
    job = jobs.load()[0]
    job["next_ts"] = 0                    # 真机现场就是 0
    jobs.save_all([job])
    for _ in range(5):
        sch.tick()
        time.sleep(0.02)
    after = jobs.load()[0]
    ok(not after.get("enabled"), "任务被停用了，不再反复起跑")
    ok(float(after.get("next_ts") or 0) == 0, "next_ts 归零，不会被当成「马上跑」")
    ok("时间表看不懂" in (after.get("last") or {}).get("text", ""),
       f"账上写清了为什么停：{(after.get('last') or {}).get('text', '')[:30]}")
    ok(len(got) == 1, f"五轮 tick 只播一次通知（实发 {len(got)} 条）")

    print("\n[2] 流程被删了：停用 + 只报一次")
    sch, got = fresh()
    jobs.add("flow", flow="不存在的流程", when={"type": "daily", "at": "09:00"},
             title="每天九点跑它")
    # 到点了才谈得上执行：把下一次排到已经过期，tick 才会真的去跑它
    j2 = jobs.load()[0]
    j2["next_ts"] = time.time() - 1
    jobs.save_all([j2])
    for _ in range(5):
        sch.tick()
        time.sleep(0.02)
    after = jobs.load()[0]
    ok(not after.get("enabled"), "死任务被停用")
    ok("不存在的流程" in (after.get("last") or {}).get("text", ""),
       "账上点名是哪个流程不在了")
    ok(len(got) == 1, f"只播一次（实发 {len(got)} 条）")

    print("\n[3] 同一句失败：5 分钟内只播一次（第二道闸）")
    sch, got = fresh()
    for _ in range(4):
        sch._emit("fail", "任务甲", "同一条错误", jid="j9")
    ok(len(got) == 1, f"连发四次只出去一条（{len(got)} 条）")
    sch._emit("fail", "任务乙", "另一条错误", jid="j10")
    ok(len(got) == 2, "换个任务照常播，别把去重做成静音")
    sch._emit("flow", "任务甲", "同一条错误", jid="j9")
    ok(len(got) == 3, "成功/完成类的播报不去重（它们本来就不重复）")

    print("\n[4] 正常任务：时间没到就不跑")
    sch, got = fresh()
    j = jobs.add("flow", flow="随便", when={"type": "daily", "at": "09:00"}, title="明天九点")
    ok(float(jobs.load()[0].get("next_ts") or 0) > time.time(), "建的时候就把下一次排好了")
    for _ in range(3):
        sch.tick()
        time.sleep(0.02)
    ok(got == [], f"时间没到不跑也不吵（{got}）")
    ok(jobs.load()[0].get("enabled") is True, "还留着，正常等下一次")

    print(f"\n{passed} 通过 / {failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
