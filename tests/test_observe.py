"""可观测测试（S7j / D11）：事件流、每轮指标、错误码检索。

验六件事：
    1. 错误码是**稳定码**：同一个出错点永远同一个码、不同点不同码、格式固定；
    2. `logging.problem()` 那一行里带码，`recent_problems()` 也带——老格式不被动；
    3. 事件流按会话落盘，顺序与 `seq` 一致；流式正文只记长度，不写全文；
    4. 每轮指标一轮一行：步数 / 工具调用 / 失败数 / token / 耗时 / 出错原因；
    5. 出错（工具失败、整轮崩）自动进错误账，能按码查回「哪条会话哪一轮」；
    6. `stop()` 之后不再写盘——观测是旁路，能装能摘。
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


tmp = Path(tempfile.mkdtemp(prefix="observe-"))
os.environ["AGENT_LOG_DIR"] = str(tmp / "logs")      # 日志改道，别污染真日志

from core.infra import errcode, logging  # noqa: E402
from core.infra import events as ev  # noqa: E402
from core.runtime.bus import Bus  # noqa: E402
from core.runtime.observe import Tracer  # noqa: E402


def lines(p: Path):
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


# ---------- 1. 错误码 ----------
a1 = errcode.code_for("core.demo.step")
a2 = errcode.code_for("core.demo.step")
b = errcode.code_for("core.demo.other")
check("同一个点同一个码", a1 == a2, a1)
check("不同点不同码", a1 != b, f"{a1} vs {b}")
check("格式固定", re.fullmatch(r"HALM-E-[0-9a-f]{8}", a1) is not None, a1)
check("能反查是哪一层", errcode.where_of(a1) == "core.demo.step")
check("瞎写的串不认", errcode.is_code("HALM-E-zzzzzzzz") is False and errcode.is_code("") is False)
check("见过的码能列出来", any(x["code"] == a1 for x in errcode.seen()))
check("空 where 也给得出码", errcode.is_code(errcode.code_for("")))

# ---------- 2. problem 带码 ----------
check("problem 返回码", errcode.is_code(logging.problem("core.demo.boom", RuntimeError("坏了"))))
items = logging.recent_problems(1)
check("内存账里带码", errcode.is_code(items[-1].get("code", "")), str(items[-1]))
day = logging.log_dir() / f"agent-{__import__('time').strftime('%Y%m%d')}.log"
check("日志行仍以老格式开头且行尾带码",
      any("[problem] core.demo.boom —— RuntimeError: 坏了 · HALM-E-" in x
          for x in day.read_text(encoding="utf-8").splitlines()))

got_hook = []
logging.ON_PROBLEM = lambda w, d, c: got_hook.append((w, c))
logging.problem("core.demo.hooked", "一句话")
logging.ON_PROBLEM = None
check("观测钩子能收到 problem", got_hook and got_hook[-1][0] == "core.demo.hooked"
      and errcode.is_code(got_hook[-1][1]), str(got_hook))

# ---------- 3~5. Tracer ----------
bus = Bus()
tr = Tracer(bus=bus, root=tmp / "obs", keep=10).install()
sid, tid = "s-observe", "t-1"


def send(t, **kw):
    bus.publish({"type": t, "sid": sid, "turn_id": tid, **kw})


send("turn_started")
send(ev.STEP, index=1, of=8)
send(ev.DELTA, text="这是一段很长的流式正文" * 20)
send(ev.REASONING, text="想一想")
send(ev.TOOL_CALL, name="read_file", args={"path": "x" * 500}, call_id="c1")
send(ev.TOOL_RESULT, name="read_file", call_id="c1", ok=True, elapsed=0.12, kind="ok")
send(ev.TOOL_CALL, name="run_shell", args={}, call_id="c2")
send(ev.TOOL_RESULT, name="run_shell", call_id="c2", ok=False, elapsed=2.5, kind="timeout")
send(ev.USAGE, usage={"prompt_tokens": 120, "completion_tokens": 30})
send(ev.METRICS, elapsed=3.4, final=True, model="mock", tps=12.5, ttft=0.4)
send(ev.STEP, index=2, of=8)
send(ev.NOTE, text="收尾自检通过", ok=True)
send("turn_finished", elapsed=3.9)

rows = lines(tr.trace_path(sid))
check("轨迹按会话落盘", len(rows) == 13, f"{len(rows)} 行")
check("顺序与 seq 一致", [r["seq"] for r in rows] == sorted(r["seq"] for r in rows))
check("流式正文只记长度", all("text" not in r and r.get("len", 0) > 0
                              for r in rows if r["type"] in (ev.DELTA, ev.REASONING)))
check("工具行保留成败与类别",
      any(r["type"] == ev.TOOL_RESULT and r["name"] == "run_shell"
          and r["ok"] is False and r["kind"] == "timeout" for r in rows))
check("工具参数不整段入轨迹", all("args" not in r for r in rows))
check("轨迹行都带 turn_id", all(r["turn_id"] == tid for r in rows))

m = lines(tmp / "obs" / "metrics.jsonl")
check("一轮一行指标", len(m) == 1, f"{len(m)} 行")
row = m[-1]
check("指标含步数/工具/失败/耗时",
      row["steps"] == 2 and row["tool_calls"] == 2 and row["tool_fails"] == 1
      and row["elapsed"] == 3.9, str(row))
check("指标含 token 与模型", row["prompt"] == 120 and row["completion"] == 30
      and row["model"] == "mock", str(row))

errs = lines(tmp / "obs" / "errors.jsonl")
check("工具失败进错误账", any(e["where"] == "tool.run_shell" for e in errs), str(errs[:1]))
code = [e["code"] for e in errs if e["where"] == "tool.run_shell"][0]
check("错误账的码可反查", errcode.where_of(code) == "tool.run_shell")
check("错误账记到会话与轮次",
      all(e["sid"] == sid and e["turn_id"] == tid for e in errs if e["where"] == "tool.run_shell"))
found = tr.find(code)
check("按码能翻回这一条", found["where"] == "tool.run_shell" and found["hits"], str(found["hits"][:1]))
check("按码能翻日志原文", any("tool.run_shell" in x for x in found["lines"]), str(found["lines"][:1]))

summ = tr.summary()
check("汇总读数对得上", summ["turns"] == 1 and summ["tool_calls"] == 2
      and summ["tool_fails"] == 1 and summ["prompt"] == 120, str(summ))

slow = tr.slow_steps(limit=5)
check("慢步按耗时倒序", [r["name"] for r in slow][:2] == ["run_shell", "read_file"]
      and slow[0]["elapsed"] == 2.5 and slow[0]["ok"] is False, str(slow))
check("慢步带会话与轮次", slow[0]["sid"] == sid and slow[0]["turn_id"] == tid,
      str(slow[0]))
check("慢步只取前 N 条", len(Tracer(bus=bus, root=tmp / "obs").slow_steps(limit=1)) == 1)
check("没有轨迹的目录不炸", Tracer(bus=bus, root=tmp / "空").slow_steps() == [])

# 整轮崩：带 error 的结束也要进账
send("turn_started")
tid2 = "t-2"


def send2(t, **kw):
    bus.publish({"type": t, "sid": sid, "turn_id": tid2, **kw})


send2("turn_started")
send2("turn_finished", elapsed=0.5, error=True, error_text="RuntimeError: 炸了",
      code=errcode.code_for("core.runtime.broker.submit"))
m2 = lines(tmp / "obs" / "metrics.jsonl")
check("崩了的一轮也有指标行", len(m2) == 2 and "炸了" in m2[-1]["error"], str(m2[-1]))
errs2 = lines(tmp / "obs" / "errors.jsonl")
check("整轮崩进错误账并带码",
      any(e["where"] == "core.runtime.turn" and errcode.is_code(e["code"]) for e in errs2),
      str(errs2[-1:]))

# 6. 摘掉之后不再写
tr.stop()
before = len(lines(tr.trace_path(sid)))
bus.publish({"type": ev.STEP, "sid": sid, "turn_id": "t-3", "index": 1})
check("stop 之后不再写盘", len(lines(tr.trace_path(sid))) == before, f"{before} 行")
check("installed 反映状态", tr.installed is False)

# 未安装的实例是零开销
quiet = Tracer(bus=bus, root=tmp / "quiet")
bus.publish({"type": ev.STEP, "sid": "s-quiet", "turn_id": "t", "index": 1})
check("没 install 就不落盘", not (tmp / "quiet").exists())

ok = all(checks)
print(f"\n可观测测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
sys.exit(0 if ok else 1)
