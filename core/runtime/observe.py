"""可观测性：事件流落盘 + 每轮指标 + 错误码检索（S7j / D11 / E02）。

三件事，各管一层：

1. **事件流**（`var/log/trace/<sid>.jsonl`）：总线上的每个事件留一行，
   回答「这一轮到底按什么顺序发生了什么」。流式的 `delta` / `reasoning`
   只记**长度**不记正文——否则一个长回答就把轨迹写成几兆，翻的时候先卡死；
   真要正文，会话的 transcript.jsonl 里本来就有。
2. **每轮指标**（`var/log/metrics.jsonl`）：一轮一行（步数、工具调用、失败数、
   token、耗时、是否出错）。回答「最近是不是变慢了 / 哪个环节老失败」，
   不用去扒几千行事件。
3. **错误码**（`var/log/errors.jsonl`）：内部故障一处一行，带 `errcode` 算的稳定码。
   回答「这个码是什么、什么时候出的、哪条会话哪一轮」，`grep(code)` 直接翻日志原文。

**为什么挂在总线上而不是改内核各处**：S7i 之后内核只往总线发一次事件，
这里当一个普通订阅者，内核一行都不用动；观测层自己出错也不会带崩对话
（订阅方的异常由 `Bus.errors()` 记账）。
"""
import json
import threading
import time
from collections import deque
from pathlib import Path

from core.infra import errcode, logging
from core.infra import events as ev
from core.infra.home import ROOT as _SHELL_ROOT
from core.infra.logging import log

ROOT = Path(_SHELL_ROOT)

# 每类事件留哪几个字段（其余丢掉）。留的都是「事后能解释发生了什么」的最小集合：
# 时间顺序靠 ts/seq，定位靠 name/turn_id，判成败靠 ok/kind，规模靠长度。
_KEEP = {
    ev.STEP: ("index", "of"),
    ev.STATUS: ("text",),
    ev.TOOL_CALL: ("name", "call_id"),
    ev.TOOL_RESULT: ("name", "call_id", "ok", "elapsed", "kind"),
    ev.ERROR: ("message",),
    ev.USAGE: ("usage",),
    ev.METRICS: ("ttft", "tps", "elapsed", "completion", "final", "estimated", "model"),
    ev.CONTEXT: ("tokens", "budget", "dropped", "total"),
    ev.PLAN: ("progress",),
    ev.NOTE: ("text", "ok"),
    ev.PROGRESS: ("name", "done", "total"),
    ev.ARTIFACT: ("path", "name"),
    ev.APPROVAL: ("name",),
    ev.DENY: ("name", "what"),
    ev.QUESTION: ("question",),
    ev.TASK_PHASE: ("tid", "state", "round"),
    ev.ACCEPTANCE: ("tid", "ok"),
}

# 只记长度的：正文型事件，写全文会把轨迹淹掉
_LEN_ONLY = (ev.DELTA, ev.REASONING)

_MAXLINE = 1500          # 单行上限：参数里偶尔有长文本，别让一行占满一屏


class Tracer:
    """总线订阅者。`install()` 挂上、`stop()` 摘下；不装就是零开销。"""

    def __init__(self, bus=None, root=None, keep: int = 200):
        self._bus = bus
        self.root = Path(root) if root else ROOT / "var" / "log"
        self.keep = int(keep)
        self._tok = None
        self._lock = threading.RLock()
        self._turns: dict[tuple[str, str], dict] = {}
        self._rows: list[dict] = []
        self._errs: list[dict] = []
        self._rows_out = 0
        self._on = False

    # ---------- 生命周期 ----------

    def install(self, bus=None) -> "Tracer":
        """挂到总线上。重复调用不重复订阅（幂等），免得一个事件写两行。"""
        if self._on:
            return self
        if bus is not None:
            self._bus = bus
        if self._bus is None:
            from core.runtime import BUS
            self._bus = BUS
        self._tok = self._bus.subscribe(self._on_event)
        logging.ON_PROBLEM = self._on_problem
        self._on = True
        log("可观测已挂上：事件流 + 每轮指标 + 错误码")
        return self

    def stop(self) -> None:
        if not self._on:
            return
        try:
            if self._tok is not None:
                self._bus.unsubscribe(self._tok)
        finally:
            self._tok = None
            logging.ON_PROBLEM = None
            self._on = False

    @property
    def installed(self) -> bool:
        return self._on

    # ---------- 落盘 ----------

    def _dir(self) -> Path:
        p = self.root
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _append(self, name: str, row: dict) -> None:
        """追加一行 JSON。写不成只记账不抛——观测层不许影响业务。"""
        try:
            p = self._dir() / name
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as e:      # silent-ok: 盘满/权限这类事记一条内部故障就够，不许把对话带停
            logging.problem("core.runtime.observe.append", e)

    def trace_path(self, sid: str) -> Path:
        return self._dir() / "trace" / f"{(sid or 'no-sid')}.jsonl"

    # ---------- 事件 ----------

    def _row(self, e: dict) -> dict:
        t = str(e.get("type") or "")
        row = {"ts": round(float(e.get("ts") or time.time()), 3),
               "seq": e.get("seq"), "type": t,
               "sid": e.get("sid") or "", "turn_id": e.get("turn_id") or ""}
        if t in _LEN_ONLY:
            row["len"] = len(str(e.get("text") or ""))
            return row
        for k in _KEEP.get(t, ()):
            if k in e:
                v = e[k]
                if isinstance(v, str) and len(v) > _MAXLINE:
                    v = v[:_MAXLINE] + "…"
                row[k] = v
        return row

    def _on_event(self, e: dict) -> None:
        try:
            row = self._row(e)
            with self._lock:
                self._append(Path("trace") / f"{(row['sid'] or 'no-sid')}.jsonl", row)
                self._count(e)
        except Exception:        # noqa: BLE001  silent-ok: 观测是旁路，任何故障都不能让这一轮对话停下来；真出事靠 Bus.errors() 与日志
            pass

    # ---------- 指标 ----------

    def _bucket(self, sid: str, turn_id: str) -> dict:
        k = (sid, turn_id)
        b = self._turns.get(k)
        if b is None:
            b = self._turns[k] = {"sid": sid, "turn_id": turn_id, "t0": time.time(),
                                  "steps": 0, "tool_calls": 0, "tool_fails": 0,
                                  "prompt": 0, "completion": 0, "elapsed": 0.0,
                                  "model": "", "error": ""}
        return b

    def _count(self, e: dict) -> None:
        t = str(e.get("type") or "")
        sid, tid = str(e.get("sid") or ""), str(e.get("turn_id") or "")
        b = self._bucket(sid, tid)
        if t == ev.STEP:
            b["steps"] = max(int(b["steps"]), int(e.get("index") or 0))
        elif t == ev.TOOL_CALL:
            b["tool_calls"] += 1
        elif t == ev.TOOL_RESULT:
            if not e.get("ok"):
                b["tool_fails"] += 1
                self.note_error(f"tool.{e.get('name') or '?'}", f"kind={e.get('kind') or '失败'}",
                                sid=sid, turn_id=tid)
        elif t == ev.USAGE:
            u = e.get("usage") or {}
            b["prompt"] += int(u.get("prompt_tokens") or 0)
            b["completion"] += int(u.get("completion_tokens") or 0)
        elif t == ev.METRICS:
            if e.get("final") or not b["elapsed"]:
                b["elapsed"] = float(e.get("elapsed") or b["elapsed"] or 0.0)
            if e.get("model"):
                b["model"] = str(e.get("model"))
        elif t == ev.ERROR:
            b["error"] = str(e.get("message") or "")[:200]
        elif t in ("turn_finished", "turn_started"):
            if t == "turn_started":
                b["t0"] = float(e.get("ts") or b["t0"])
            else:
                if e.get("error"):
                    # broker 发的结束带 `error=True` 与 `error_text`；只有布尔时别把 "True" 当原因写进账
                    b["error"] = str(e.get("error_text") or b.get("error")
                                     or "出错（没留原话）")[:200]
                if e.get("elapsed"):
                    b["elapsed"] = float(e.get("elapsed"))
                self._finish(b)

    def _finish(self, b: dict) -> None:
        row = {"ts": round(time.time(), 3), "sid": b["sid"], "turn_id": b["turn_id"],
               "steps": b["steps"], "tool_calls": b["tool_calls"],
               "tool_fails": b["tool_fails"], "prompt": b["prompt"],
               "completion": b["completion"], "elapsed": round(float(b["elapsed"]), 2),
               "model": b["model"], "error": b["error"]}
        self._rows.append(row)
        del self._rows[:-(self.keep)]
        self._rows_out += 1
        self._append("metrics.jsonl", row)
        self._turns.pop((b["sid"], b["turn_id"]), None)
        if b["error"]:
            self.note_error("core.runtime.turn", b["error"], sid=b["sid"], turn_id=b["turn_id"])
        try:
            log(f"[turn] {b['sid']} {b['turn_id']} 步={b['steps']} 工具={b['tool_calls']}"
                f" 失败={b['tool_fails']} 耗时={row['elapsed']}s"
                + (f" 错={b['error'][:80]}" if b["error"] else ""))
        except OSError:          # silent-ok: 日志写不成时上面那行已经落盘到 metrics.jsonl，无需重复报
            pass

    def metrics(self, limit: int = 20) -> list[dict]:
        """最近几轮的指标（新的在后）。界面 / 自检 / 排障共用这一个出口。"""
        return list(self._rows[-max(1, int(limit)):])

    def summary(self) -> dict:
        """累计读数。回答「一共跑了多少轮、工具失败率多少、平均耗时」。"""
        rows = self._rows
        turns = len(rows)
        calls = sum(r["tool_calls"] for r in rows)
        fails = sum(r["tool_fails"] for r in rows)
        secs = sum(r["elapsed"] for r in rows)
        return {"turns": turns, "tool_calls": calls, "tool_fails": fails,
                "avg_elapsed": round(secs / turns, 2) if turns else 0.0,
                "prompt": sum(r["prompt"] for r in rows),
                "completion": sum(r["completion"] for r in rows),
                "errors": len(self._errs), "written": self._rows_out}

    # ---------- 错误码 ----------

    def note_error(self, where: str, detail: object, sid: str = "", turn_id: str = "") -> str:
        """记一条要按码检索的故障，返回码。`where` 决定码，`detail` 决定这一条的具体内容。"""
        code = errcode.code_for(where)
        txt = detail if isinstance(detail, str) else f"{type(detail).__name__}: {detail}"
        row = {"ts": round(time.time(), 3), "code": code, "where": where,
               "detail": " ".join(str(txt).split())[:300] or "-",
               "sid": sid, "turn_id": turn_id}
        with self._lock:
            self._errs.append(row)
            del self._errs[:-self.keep]
            self._append("errors.jsonl", row)
        # 也往当天日志写一行：`find(code)` 翻的是日志原文，错误账是自己的账本，
        # 两边都留一份才叫「按码检索全链路」（缺一边就只能看到半条线索）。
        try:
            log(f"[error] {where} —— {row['detail']} · {code}")
        except OSError:          # silent-ok: 日志写不成时 errors.jsonl 已经落过同一行，不重复报
            pass
        return code

    def _on_problem(self, where: str, detail: str, code: str) -> None:
        """日志层每记一条内部故障就叫我一声（它自己已经落过当天日志）。"""
        row = {"ts": round(time.time(), 3), "code": code, "where": where,
               "detail": detail, "sid": "", "turn_id": ""}
        with self._lock:
            self._errs.append(row)
            del self._errs[:-self.keep]
            self._append("errors.jsonl", row)

    def errors(self, limit: int = 20) -> list[dict]:
        return list(self._errs[-max(1, int(limit)):])

    def slow_steps(self, limit: int = 6, scan: int = 3000) -> list[dict]:
        """最近一份轨迹里最慢的几步。回答「刚才那轮慢在哪」。

        读**最新**那份 trace 的尾巴（按 mtime 挑），只认 `tool_result` 行的
        `elapsed`——工具步耗时只存在轨迹里，metrics 只有整轮耗时。
        挑最新那份而不是按 sid 拼：换会话就换账，看的是手上这一摊。
        """
        d = self.root / "trace"
        try:
            files = sorted(d.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
        except OSError:          # silent-ok: 目录还没建/权限不够时就是「没有轨迹」，页面自己给空态
            return []
        if not files:
            return []
        tail = deque(maxlen=max(50, int(scan)))
        try:
            with files[-1].open("r", encoding="utf-8", errors="replace") as f:
                tail.extend(f)
        except OSError as e:      # silent-ok: 轨迹正被别的线程写、被转走时，页面给空态比抛异常有用
            logging.problem("core.runtime.observe.slow", e, code="")
            return []
        rows = []
        for line in tail:
            try:
                r = json.loads(line)
            except ValueError:    # silent-ok: 轨迹是追加写的，尾巴上偶尔有半行；跳过它继续扫
                continue
            if r.get("type") != ev.TOOL_RESULT:
                continue
            try:
                sec = float(r.get("elapsed") or 0.0)
            except (TypeError, ValueError):   # silent-ok: 老轨迹里 elapsed 可能不是数，按 0 算
                sec = 0.0
            rows.append({"name": r.get("name") or "?", "elapsed": sec,
                         "ok": bool(r.get("ok")), "sid": r.get("sid") or "",
                         "turn_id": r.get("turn_id") or "", "ts": r.get("ts") or 0})
        rows.sort(key=lambda r: r["elapsed"], reverse=True)
        return rows[:max(1, int(limit))]

    def find(self, code: str, limit: int = 20) -> dict:
        """按码把全链路翻出来：码是谁的、什么时候出过、日志原文在哪几行。

        读的是**当天**日志（`log_dir()`，测试期自动指到临时目录），
        不扫全历史——历史日志按天分文件，真要全量翻用 grep 更快。
        """
        code = str(code or "").strip()
        out = {"code": code, "where": errcode.where_of(code), "hits": [],
               "lines": [], "known": errcode.is_code(code)}
        if not out["known"]:
            return out
        with self._lock:
            out["hits"] = [r for r in self._errs if r["code"] == code][-limit:]
        d = logging.log_dir()
        day = d / f"agent-{time.strftime('%Y%m%d')}.log"
        try:
            with day.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if code in line:
                        out["lines"].append(line.rstrip("\n")[:300])
                        if len(out["lines"]) >= limit:
                            break
        except OSError as e:      # silent-ok: 日志还没写/被转走时，hits 里已有内存账，返回空 lines 比抛异常有用
            out["why"] = f"日志读不到：{e}"
        return out


# 进程内唯一实例。不 install() 就完全不工作（脚本 / 测试里不装即为零开销）。
OBSERVE = Tracer()
