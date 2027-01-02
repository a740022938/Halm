"""手机远程会话：独立 Agent + 独立 Session，单轮串行，事件广播给网页。

为什么单独封一层：
- 桌面 GUI 那份会话不能动，手机端自己 new 一个 Session，两边互不串上下文；
- 一轮没跑完，新的发送请求直接拒绝（单轮串行，不并发两个执行流）；
- 内核事件（流式片段、工具步骤、审批/提问/授权闸门）原样缓冲并推给所有订阅的网页。

这个模块不碰 Qt、不碰 HTTP，只负责「一个后台跑着的 Agent + 事件订阅」，
网页层在 server.py 里接它。
"""
from __future__ import annotations

import threading
import time
from typing import Callable

from core import context, discover, think
from core.infra import config, events, store
from core.infra.logging import problem

# 本地口用的占位密钥：它就是个「不用校验」的记号，不是真钥匙。
LOCAL_PLACEHOLDER = "sk-local"


def key_view(p: dict) -> dict:
    """给前端看的密钥状态：只给「有没有」和尾号，明文不出这台机器。

    手机页面原先直接把当前服务商的明文 key 回填进输入框，切到别家再点保存，
    就会把别家的真 key 覆盖成当前这家的占位（sk-local）——两把 key 就是这么
    丢的。现在表单留空 = 不改，所以明文根本不需要下发给浏览器。
    """
    k = str((p or {}).get("api_key") or "").strip()
    real = bool(k) and k not in (LOCAL_PLACEHOLDER, "ollama")
    return {"has_key": real, "key_tail": k[-4:] if real and len(k) > 8 else ""}


class RemoteAgent:
    """包住一个跑在后台线程里的 Agent；网页经它发消息、收回调事件。"""

    MAX_BUFFER = 500          # 事件缓冲上限：断连重连时回填最近一段，撑爆内存

    # 挂起等人回话的三类事件：来了就记账，答完就销账（态势带那个数字的来源）
    _WAITING = frozenset((events.APPROVAL, events.QUESTION, events.GRANT))
    # 一轮走到头：账上还挂着的那些不会再有人来点了，整本清掉
    _TURN_END = frozenset((events.DONE, events.ERROR))

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._lock = threading.RLock()
        self._busy = False
        self._subs: set[Callable[[dict], None]] = set()
        self._buffer: list[dict] = []
        self._thread: threading.Thread | None = None
        self._agent = self._build_agent(cfg)
        # 自治长程任务：手机端自己一套 Runtime，跑在手机自己这个 agent 上，
        # 不碰桌面主窗的会话与视图（两边各有各的账，互不打断）。
        self._rt = None
        self._auto_thread: threading.Thread | None = None
        self._auto_waiting = False     # 停在 awaiting：等人在手机上确认验收标准
        # 态势带的账：call_id → 事件类型。挂起一批记一条，答完/一轮结束销账。
        # 不去问 agent 内部那个信号量——那是单值变量，问不出"几件"，也容易踩线程。
        self._pending: dict[str, str] = {}

    def _build_agent(self, cfg: dict):
        from core.agent import Agent
        from core import personas
        from core.runtime import BROKER
        # 对齐桌面口径：启动载入最近一条会话，没有就开空会话
        sess = self._load_last_session()
        # 加角色这一栏之前存的会话里没这个字段：按全局那一栏补齐（同桌面 _switch_session 口径）
        if not getattr(sess, "persona", ""):
            sess.persona = personas.normalize(cfg.get("persona"))
        # 桌面正开着这条会话时不要共持：两边各持一个同 id 的 Session 对象、各自整文件
        # 覆盖，手机聊的几轮会被桌面下一次保存抹掉，反之亦然（P1-2）。这里不复制、
        # 也不抢：手机直接开自己的一条新会话（它照样出现在两端的会话列表里）。
        # S7c 之后判据多一条「TurnBroker 里这条 sid 已经有人登记」——那说明
        # 桌面那份 Agent 正活着，同样不能拿过来用。
        if store.owner_of(sess.id) or BROKER.agent(sess.id) is not None:
            from core.session import Session as _S
            sess = _S()
            sess.title = "手机对话"
            sess.persona = personas.normalize(cfg.get("persona"))
        # 事件走总线（S7i）：Agent 那边只往 BUS 发，手机这边是**订阅者**。
        # 这样同一条会话桌面/手机/以后的面板页都能同时看，不必各接一根私有回调。
        agent = Agent(cfg, lambda ev: None, session=sess)
        # 会话即实例：登记进 Broker，之后同一条会话的 turn 一律走它。
        BROKER.register(sess.id, agent)
        self._watch(sess.id)
        return agent

    def _fork_session(self) -> None:
        """把手上这条另存成手机自己的一条（保留已聊内容，换 id + 标题加「（手机）」）。

        只在这一条已被别的主人占着时走：整文件覆盖对方比多一份副本糟得多。
        """
        from core.session import new_id
        s = self._agent.session
        old = s.id
        s.id = new_id()
        base = (s.title or "对话").strip()
        if "（手机）" not in base:
            s.title = base + "（手机）"
        self._agent.use_session(s)
        self._rebind(old, s.id)
        self._buffer.clear()
        self._on_event({"type": events.NOTE,
                        "text": "这条会话电脑上正开着，已在手机上另存一份接着聊",
                        "ok": True})

    @staticmethod
    def _load_last_session():
        from core.session import Session
        try:
            metas = store.list_meta(limit=1)
            if metas:
                return store.load(metas[0]["id"])
        except Exception:
            pass
        return Session()

    def _save_session(self) -> None:
        """把当前会话落盘；空会话不落，免得列表里堆一堆「新会话」。"""
        s = self._agent.session
        if s.is_empty and not s.title:
            return
        # 桌面可能在手机开着这条之后才切进来：落盘前再看一眼占用，被别人占着就先
        # 另存一份，绝不整文件盖掉对方正在聊的内容（P1-2）。
        owner = store.owner_of(s.id)
        if owner and owner != self._agent._owner:
            self._fork_session()
            s = self._agent.session
        try:
            store.save(s)
        except Exception as e:                    # noqa: BLE001
            # 手机上聊的一整轮存不下，用户下次进来只看到旧对话，会以为「丢了」。
            problem("core.phone.remote._save_session", e)

    # ── 事件（S7i：总线订阅）────────────────────────────────────────
    def _watch(self, sid: str) -> None:
        """把这条会话的事件接到本机的 `_on_event`（换会话时先摘旧的）。"""
        from core.runtime import BUS
        old = getattr(self, "_bus_tok", None)
        if old is not None:
            BUS.unsubscribe(old)
        self._bus_tok = BUS.subscribe(lambda ev: self._on_event(ev), sid=str(sid or ""))

    def _unwatch(self) -> None:
        from core.runtime import BUS
        tok = getattr(self, "_bus_tok", None)
        if tok is not None:
            BUS.unsubscribe(tok)
            self._bus_tok = None

    # ── 事件缓冲 ──────────────────────────────────────────────────

    def _on_event(self, ev: dict) -> None:
        t = ev.get("type")
        cid = str(ev.get("call_id") or "")
        with self._lock:
            self._buffer.append(ev)
            if len(self._buffer) > self.MAX_BUFFER:
                self._buffer.pop(0)
            if cid and t in self._WAITING:
                self._pending[cid] = t
            elif t in self._TURN_END:
                self._pending.clear()
            subs = list(self._subs)
        for cb in subs:
            self._safe(cb, ev)

    def subscribe(self, cb: Callable[[dict], None]) -> list[dict]:
        """订阅事件，返回当前缓冲的历史事件（先回填再收后续）。"""
        with self._lock:
            self._subs.add(cb)
            return list(self._buffer)

    def unsubscribe(self, cb: Callable[[dict], None]) -> None:
        with self._lock:
            self._subs.discard(cb)

    def events_history(self) -> list[dict]:
        with self._lock:
            return list(self._buffer)

    @property
    def last_seq(self) -> int:
        """缓冲里最后一个事件的 seq（没有就 0）。

        手机页第一次连 `/events` 时把它当 `since` 传过来，服务端就不必把
        过去几轮的事件再回填一遍——否则每次刷新页面，历史会被画两遍
        （一遍来自 `/api/state.history`，一遍来自回填事件流）。
        """
        with self._lock:
            tail = self._buffer[-1] if self._buffer else None
        # 不吞异常也不猜：seq 不是 int 就当没有（当 0 会让客户端从零回填，多画一遍
        # 总比整段流断掉强）。
        seq = (tail or {}).get("seq")
        return seq if isinstance(seq, int) else 0

    @property
    def busy(self) -> bool:
        # awaiting 也算忙：验收标准没确认，任务还挂在那儿，别让人误以为是空闲会话。
        # 除了线程侧的那个标志位，再认一次账上的 state（#63：旗子漏置也不能说成空闲）。
        return self._busy or self._auto_waiting or bool(self.awaiting_count)

    @property
    def pending_count(self) -> int:
        """几件等着人点：审批 / 提问 / 目录授权，三类都算。

        **不含**「自治任务等你确认判据」——那件事在 `awaiting_count` 里单独数（#63）。
        两件事看着都是「等你」，但动作不一样：一个是点头/拒绝，一个是填判据再确认。
        并成一个数只会让人以为点个「批」就完事。
        """
        with self._lock:
            return len(self._pending)

    @property
    def awaiting_count(self) -> int:
        """几条自治任务停在 awaiting 等你确认验收标准（#63）。

        口径只有这一处：手机顶栏、桌面角标都问这里，谁都不许自己再算一套。
        """
        try:
            from core.autonomous import task as auto_task
            t = self._rt.task if self._rt else None
            # 认账不认标志位：`_auto_waiting` 是线程侧的临时状态，壳/线程换过一轮
            # 就可能漏置；任务账上的 state 才是硬事实。
            return 1 if (t and t.get("state") == auto_task.AWAITING) else 0
        except Exception:            # silent-ok: 自治层读不到就不算「等你」，别把态势带拖挂
            return 0

    @property
    def running_count(self) -> int:
        """几件正在干：远程这一轮 + 自治任务。

        定时任务那种「到点触发」不算在跑——它不是在干活，是在等钟。
        数字与「在跑」那一栏的明细**同一个来源**（`running_view()`），
        别一处数一件、另一处摆死文案（#64）。
        """
        return len(self.running_view())

    def _now_note(self) -> str:
        """这一轮此刻在干什么——从事件缓冲末尾往前找第一条能说明白自己的。

        2027-01-02 晚上用户的原话：「他在跑，但不知道在跑什么，没提示也没进度条」。
        顶栏只有「第 14/999 步」——**999 是步数上限，不是任务进度**，看着像 1%，
        而且步号本身不说人在干什么。所以这里给的是**动作**：正在用哪个工具、
        或者模型此刻是在想还是在写。
        """
        with self._lock:
            tail = list(self._buffer)[-40:]
        for ev in reversed(tail):
            t = ev.get("type")
            if t == "tool_call":
                name = str(ev.get("name") or "").strip()
                if name:
                    return f"正在用 {name}"
            elif t == "tool_result":
                name = str(ev.get("name") or "").strip()
                if name:
                    return f"{name} 跑完了，看结果"
            elif t == "step":
                idx, of = ev.get("index"), ev.get("of")
                if idx:
                    return f"第 {idx} 步（上限 {of}）" if of else f"第 {idx} 步"
            elif t == "progress":
                if ev.get("total") and ev.get("done") is not None:
                    pct = max(0, min(100, round(ev["done"] / ev["total"] * 100)))
                    return f"{ev.get('name') or '进行中'} {pct}%"
            elif t == "status" and str(ev.get("text") or "").strip():
                return str(ev["text"]).strip()
            elif t == "reasoning":
                return "在想"
            elif t == "delta":
                return "在写回复"
        return "刚起步"

    def running_view(self) -> list:
        """「在跑」这一栏的明细：几件在跑，各自叫什么、此刻在干什么。

        顶栏那个数是这里数出来的长度——以前顶栏说「1 个在跑」，卡片里却一直摆着
        HTML 里的死文案「手上是空的」，两句实话凑一起就是谎话（#64）。
        """
        items = []
        if self._busy:
            title = (getattr(self._agent.session, "title", "") or "").strip()
            items.append({"kind": "chat", "name": "远程对话",
                          "title": title[:18], "note": self._now_note()})
        try:
            if self._auto_live():
                t = self._rt.task or {}
                items.append({"kind": "auto", "name": "自治任务",
                              "title": str(t.get("title") or t.get("goal") or "")[:18],
                              "note": f"第 {int(t.get('round') or 0)} 轮 · 干活中"})
        except Exception:            # silent-ok: 自治层读不到就当没在跑，别把整条态势带拖挂
            pass
        return items

    def history(self) -> list:
        return self._agent.session.messages

    # ── 角色（这一场按哪一档的协议干活）────────────────────
    #
    # 会话里记的那一份优先，没记过就跟配置里全局那一栏。**不改模型、不改工具组**，
    # 只是把那一档的硬约束拼到 system 末尾（桌面端 core/personas.block 同一条路）。

    def persona(self) -> str:
        from core import personas
        cur = getattr(self._agent.session, "persona", "")
        return personas.normalize(cur or self.cfg.get("persona"))

    def set_persona(self, key: str) -> dict:
        """切档：写进当前会话，也写进配置（下次开新会话照这档开）。

        正在跑的那一轮 system 已经拼好了，改的是下一句——前端 toast 要说清楚。
        """
        from core import personas
        k = str(key or "").strip()
        if k not in personas.keys():
            raise ValueError("没有这一档角色")
        self._agent.session.persona = k
        self.cfg["persona"] = k
        config.save(self.cfg)
        self._save_session()
        return {"persona": k, "name": personas.name(k), "busy": self._busy}

    # ── 动作 ──────────────────────────────────────────────────

    def send(self, text: str, images: list = None) -> None:
        text = (text or "").strip()
        images = list(images or [])
        if not text and not images:
            raise ValueError("说点什么再发")
        if self._auto_waiting:
            raise RuntimeError("自治任务在等你确认验收标准，先确认或停掉再聊")
        if self._busy:
            raise RuntimeError("这一轮还没说完，等它说完再发")
        self._agent.add_user(text, images or None)
        self._busy = True
        sid = self._agent.session.id
        self._thread = threading.Thread(
            target=self._submit, args=(sid,), daemon=True, name="phone-agent")
        self._thread.start()

    def _submit(self, sid: str) -> None:
        """把这一轮交给 TurnBroker（S7c）：按会话串行、ctx 标成手机来源。

        桌面正占着同一条会话时，Broker 会挡住（这里用 blocking=False：手机不等，
        直接告诉人"电脑正在用这条会话"）——绝不再并排起第二个执行流。
        """
        from core.runtime import BROKER, Busy

        try:
            BROKER.submit(sid, lambda ctx: self._run(ctx), origin="phone",
                          unattended=True, blocking=False)
        except Busy:
            self._busy = False
            self._on_event({"type": events.NOTE,
                            "text": "这条会话电脑上正在用，等它跑完再发（或新建一条）",
                            "ok": True})

    def _run(self, ctx=None) -> None:
        # 导入必须在这里：_submit 里的局部 import 传不到这个方法里，
        # 之前写成模块级名字会 NameError（手机发一句就"线程内部异常"，
        # 页面上却只看到自己的气泡、没有回复）。
        from core.runtime.context import run_agent

        try:
            run_agent(self._agent, ctx)
        except Exception as e:  # 兜底，别让线程静默死掉（与 GUI worker 同口径）
            self._on_event({"type": events.ERROR, "message": f"线程内部异常：{e}"})
            # 兜底也发 DONE：前端只认 DONE 解锁，漏了会一直卡忙。
            self._on_event({"type": events.DONE,
                            "reason": f"线程内部异常：{type(e).__name__}"})
        finally:
            self._busy = False
            self._save_session()

    def _forget(self, call_id: str) -> None:
        """答完就销账：不能等事件流回话，那条路可能已经断了。"""
        with self._lock:
            self._pending.pop(str(call_id or ""), None)

    def resolve_approval(self, call_id: str, allow: bool) -> None:
        self._forget(call_id)
        self._agent.resolve_approval(call_id, bool(allow))

    def resolve_answer(self, call_id: str, picks: list) -> None:
        self._forget(call_id)
        self._agent.resolve_answer(call_id, list(picks or []))

    def resolve_grant(self, call_id: str, allow: bool) -> None:
        self._forget(call_id)
        self._agent.resolve_grant(call_id, bool(allow))

    def stop(self) -> None:
        # 正在跑自治任务时，停止按钮停的是这条任务（置终态 + 发 TASK_DONE 收口），
        # 不是普通一轮对话。
        if self._rt and self._rt.task and self._auto_live():
            self.auto_stop()
            return
        self._agent.stop()

    # ── 自治长程任务（手机端自己一套：账同一份目录，执行流独立）────

    def _auto_live(self) -> bool:
        from core.autonomous import task as auto_task
        t = self._rt.task if self._rt else None
        return bool(t) and t.get("state") not in auto_task.TERMINAL

    @staticmethod
    def _auto_view(task) -> dict | None:
        if not task:
            return None
        res = task.get("result") or {}
        return {
            "id": task.get("id") or "",
            "title": task.get("title") or "",
            "goal": task.get("goal") or "",
            "state": task.get("state") or "",
            "round": task.get("round", 0),
            "rework": task.get("rework", 0),
            "acceptance": task.get("acceptance") or [],
            "accepted": bool(task.get("accepted")),
            "summary": res.get("summary") or "",
            "artifacts": task.get("artifacts") or [],
            "updated": task.get("updated") or 0,
        }

    def auto_snapshot(self) -> dict:
        """当前任务 + 未完成任务 + 最近几条终态，给手机端抽屉用。"""
        from core.autonomous import task as auto_task
        recent = [m for m in auto_task.list_meta(limit=30)
                  if m["state"] in auto_task.TERMINAL][:8]
        return {
            "current": self._auto_view(self._rt.task if self._rt else None),
            "active": auto_task.list_active(limit=50),
            "recent": recent,
            "busy": self.busy,
            "waiting": self._auto_waiting,
        }

    def auto_start(self, goal: str) -> dict:
        """手机上开一条自治任务：新会话 + 新 Runtime，后台线程推进。"""
        goal = (goal or "").strip()
        if not goal:
            raise ValueError("目标不能空着")
        if self.busy:
            raise RuntimeError("手上有活没跑完，等它收工再开新任务")
        from core.autonomous.runtime import Runtime
        from core.session import Session

        self._save_session()
        sess = Session()
        sess.mode = "autonomous"
        sess.persona = self.persona()      # 自治任务按当前这一档的协议跑
        self._agent.use_session(sess)
        self._buffer.clear()
        self._rt = Runtime(self._agent, self._on_event)
        task = self._rt.start(goal, sess.id)
        self._spawn_auto()
        return self._auto_view(task)

    def auto_resume(self, tid: str) -> dict:
        """接着推进一条未完成任务（不重发初始目标，从断点续）。"""
        tid = str(tid or "").strip()
        if not tid:
            raise ValueError("没给任务编号")
        if self.busy:
            raise RuntimeError("手上有活没跑完，等它收工再恢复")
        from core.autonomous import task as auto_task
        from core.autonomous.runtime import Runtime
        from core.session import Session

        try:
            saved = auto_task.load(tid)        # 坏账 / 编号不对在这里抛
        except ValueError:
            raise
        except OSError:
            raise ValueError("找不到这条任务账（可能已经被删了）")
        sess = None
        sid = saved.get("session_id") or ""
        if sid:
            try:
                sess = store.load(sid)
            except Exception:                  # noqa: BLE001  会话丢了就开新的兜底
                sess = None
        self._save_session()
        self._agent.use_session(sess or Session())
        self._buffer.clear()
        self._rt = Runtime(self._agent, self._on_event)
        task = self._rt.load(tid)
        chk = self._rt.resume_check or {}
        self._spawn_auto()
        return {
            **self._auto_view(task),
            "resume_check": {
                "present": len(chk.get("present") or []),
                "missing": len(chk.get("missing") or []),
            },
        }

    def auto_confirm(self, acceptance: list = None) -> dict:
        """确认（或改）验收标准后继续推进。"""
        if not self._rt or not self._rt.task:
            raise RuntimeError("没有在等的任务")
        from core.autonomous import task as auto_task
        if self._rt.task.get("state") != auto_task.AWAITING:
            raise RuntimeError("这条任务现在不在等验收标准")
        acc = acceptance if acceptance is not None else (
            self._rt.task.get("acceptance") or [])
        acc = [a for a in acc if isinstance(a, dict)]
        if not acc:
            # 空判据等于「没有验收标准」，跑起来必然回炉到触顶——先拦住交人补。
            raise ValueError("至少要给一条验收判据：一条命令，或一个产物路径"
                             "（在手机任务详情里填一行再点确认，或桌面弹窗里加一条）")
        self._rt.confirm_acceptance(acc)
        self._auto_waiting = False
        self._spawn_auto()
        return self._auto_view(self._rt.task)

    def auto_stop(self) -> None:
        if not self._rt:
            return
        try:
            self._rt.stop()
        finally:
            self._auto_waiting = False

    def _spawn_auto(self) -> None:
        if self._auto_thread and self._auto_thread.is_alive():
            # 刚停在 awaiting 的线程可能还在收尾：等一下，别让确认后推不动
            if self._auto_thread is not threading.current_thread():
                self._auto_thread.join(timeout=1.0)
            if self._auto_thread.is_alive():
                return
        self._busy = True
        self._auto_thread = threading.Thread(
            target=self._auto_loop, daemon=True, name="phone-auto")
        self._auto_thread.start()

    def _auto_loop(self) -> None:
        """等价桌面 AutonomousWorker：推状态机，awaiting / 终态就退出循环。"""
        from core.autonomous import task as auto_task
        try:
            while True:
                t = self._rt.task if self._rt else None
                if not t or t["state"] in auto_task.TERMINAL:
                    break
                if t["state"] == auto_task.AWAITING:
                    self._auto_waiting = True
                    break
                self._rt.advance()
                t = self._rt.task
                if t["state"] in auto_task.TERMINAL:
                    break
                if t["state"] == auto_task.AWAITING:
                    self._auto_waiting = True
                    break
                time.sleep(float(self._rt.pause_seconds))
        except Exception as e:                 # noqa: BLE001  别让线程静默死掉
            self._on_event({"type": events.ERROR, "message": f"自治线程异常：{e}"})
        finally:
            self._busy = False
            self._save_session()

    # ── 会话持久化（对齐桌面 data/sessions 同一份库）────────────

    def list_sessions(self) -> list:
        return store.list_meta()

    def current_session(self) -> dict:
        s = self._agent.session
        return {
            "id": s.id,
            "title": s.title or s.make_title(),
            "gist": s.gist,
            "updated": s.updated,
            "count": len(s.messages),
        }

    def load_session(self, sid: str) -> None:
        sid = store.safe_id(sid)
        if not sid:
            raise ValueError("会话编号不对")
        if sid == self._agent.session.id:
            return
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再切")
        self._save_session()
        sess = store.load(sid)      # 读失败抛 400
        old = self._agent.session.id
        self._agent.use_session(sess)
        self._rebind(old, sess.id)
        # 电脑上正开着这条：手机上接着聊会跟桌面互相覆盖，另存一份（P1-2）。
        if store.owner_of(sess.id) not in ("", self._agent._owner):
            self._fork_session()
        self._buffer.clear()        # 清掉上一会话的事件流，别回填到新会话

    def _rebind(self, old: str, new: str) -> None:
        """换了会话：Broker 里把旧的这条换到新的 sid 名下（会话即实例）。"""
        from core.runtime import BROKER
        if old and old != new and BROKER.agent(old) is self._agent:
            BROKER.drop(old)
        if new:
            BROKER.register(new, self._agent)
            self._watch(new)                 # 换会话就换订阅（S7i）

    def new_session(self) -> None:
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再开新对话")
        from core import abilities as _ab
        from core import personas
        from core.session import Session
        self._save_session()
        # 能力开关照桌面同一条规矩：新会话继承这一场开着的（S9-7g）。
        # 手机上勾一套要点两下，每开一场都重来一遍，这功能就没人用了；
        # 「切回老会话」仍然是那一场自己那份。
        carry = _ab.normalize(self._agent.session.abilities)
        old = self._agent.session.id
        sess = Session()
        sess.persona = personas.normalize(self.cfg.get("persona"))
        sess.abilities = carry
        self._agent.use_session(sess)
        self._rebind(old, sess.id)
        self._buffer.clear()

    def delete_session(self, sid: str) -> None:
        sid = store.safe_id(sid)
        if not sid:
            raise ValueError("会话编号不对")
        store.delete(sid)
        from core.runtime import BROKER
        if BROKER.agent(sid) is self._agent:
            BROKER.drop(sid)
        if sid == self._agent.session.id:
            from core import personas
            from core.session import Session
            sess = Session()
            sess.persona = personas.normalize(self.cfg.get("persona"))
            self._agent.use_session(sess)
            BROKER.register(sess.id, self._agent)
            self._buffer.clear()

    # ── 运行时设置（草稿：前端选好后一次性保存，取消不发请求）──

    def _sync_runtime(self, active: dict) -> None:
        """切服务商/模型后，把手机 agent 的内部账对齐（同桌面 Controller 口径）。"""
        ag = self._agent
        ag._pname = ag._ratio_key()
        ag._pname_raw = active["name"]
        ag.session.ctx_ratio = context.load_ratio(ag._pname, active["name"])
        ag.cfg = self.cfg
        ag.client.cfg = self.cfg

    def providers(self) -> list[dict]:
        """服务商清单（只读，给前端下拉）。"""
        out = []
        for name, p in (self.cfg.get("providers") or {}).items():
            out.append({
                "name": name,
                "label": p.get("label") or name,
                "models": [m for m in (p.get("models") or []) if m],
                "model": p.get("model") or "",
                "base_url": p.get("base_url") or "",
                "active": name == self.cfg.get("provider"),
                **key_view(p),
            })
        return out

    def current(self) -> dict:
        """当前服务商/模型/地址/Key/思考 + 角色 + 忙碌态，给前端设置面板回填。"""
        act = config.active(self.cfg)
        tier = think.tier_of(self.cfg)
        # 这一家这个模型认不认 `reasoning_effort`（能力位，见 config.CAPS_DEFAULT）。
        # 手机上那颗思考胶囊要靠它决定画三档还是五档——不能自己猜。
        effort = bool(config.model_caps(self.cfg).get("effort"))
        return {
            "provider": act["name"],
            "label": act["label"],
            "model": act["model"],
            "models": act["models"],
            "base_url": act["base_url"],
            # 明文钥匙不下发：输入框留空就是「不改」，要换才现填。
            "api_key": "",
            **key_view(act),
            "temperature": act["temperature"],
            "request_timeout": act["request_timeout"],
            # 档位是新的真相（off/auto/on/low/medium/high），`thinking` 那个三态
            # 保留给还没改的老页：on→True / off→False / 其余→"auto"。
            "think": tier,
            "effort": effort,
            # 这一家该显示哪几档，连中文名一起给——手机不重抄一份对照表，
            # 免得 core/think.py 加一档、手机还画老五档。
            "think_items": [{"key": k, "label": lab}
                            for k, lab in think.items(effort)],
            "thinking": (None if tier == "auto" else think.wants_think(tier)),
            "persona": self.persona(),
            "providers": self.providers(),
            "busy": self._busy,
        }

    def save_settings(self, draft: dict) -> None:
        """一次性应用设置草稿并落盘。只在校验通过后写配置，取消由前端丢弃草稿。"""
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再改设置")
        providers = self.cfg.get("providers") or {}
        name = str(draft.get("provider") or self.cfg.get("provider") or "")
        if name not in providers:
            raise ValueError("没有这个服务商")

        p = providers[name]
        base_url = str(draft.get("base_url") or "").strip().rstrip("/")
        model = str(draft.get("model") or "").strip()
        api_key = str(draft.get("api_key") or "").strip()
        if not base_url:
            raise ValueError("接口地址不能为空")
        if not model:
            raise ValueError("模型名不能为空")

        p["base_url"] = base_url
        p["model"] = model
        if api_key:
            p["api_key"] = api_key
        try:
            p["temperature"] = round(float(draft.get("temperature",
                                                  p.get("temperature", 0.6))), 2)
        except (TypeError, ValueError):
            pass
        try:
            p["request_timeout"] = int(draft.get(
                "request_timeout", p.get("request_timeout", 600)))
        except (TypeError, ValueError):
            pass

        # 前端若带着探测回来的清单（draft["models"]），以它为准；没带就沿用旧清单。
        # 这样「探测线上模型 → 保存」一次入库，不必先切模型再逐个加。
        models = [m for m in (draft.get("models") or []) if isinstance(m, str) and m]
        if not models:
            models = [m for m in (p.get("models") or []) if m]
        if model not in models:
            models.insert(0, model)
        p["models"] = models[:40]

        self.cfg["provider"] = name
        # 手机上那颗思考胶囊传上来的就是一档（off / auto / on / low / medium / high）。
        # 以前这里折成 True/False/"auto" 存进全局 `ui.thinking`，等于把「低」抹成「开」，
        # 而且换服务商还跟着走——现在按档位、按服务商各记一份。
        tv = draft.get("thinking")
        if tv is not None:
            think.set_tier(self.cfg, tv, name)

        act = config.active(self.cfg)
        config.apply_model_ctx(self.cfg, act["name"], act["model"])
        self._sync_runtime(act)
        config.save(self.cfg)

    # ── 旧即时切换接口（保留兼容，前端已改走 save_settings）────

    def switch_provider(self, name: str) -> None:
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再切")
        if name not in (self.cfg.get("providers") or {}):
            raise ValueError("没有这个服务商")
        self.cfg["provider"] = name
        act = config.active(self.cfg)
        config.apply_model_ctx(self.cfg, act["name"], act["model"])
        self._sync_runtime(act)
        config.save(self.cfg)

    def switch_model(self, model: str) -> None:
        act = config.active(self.cfg)
        if model not in act["models"]:
            raise ValueError("这个模型不属于当前服务商")
        if self._busy:
            raise RuntimeError("这一轮还没跑完，等它说完再切")
        (self.cfg.setdefault("providers", {})
            .setdefault(act["name"], {}))["model"] = model
        act2 = config.active(self.cfg)
        config.apply_model_ctx(self.cfg, act2["name"], act2["model"])
        self._sync_runtime(act2)
        config.save(self.cfg)

    def probe_models(self, provider: str = "", base_url: str = "",
                     api_key: str = "") -> dict:
        """替桌面「同步列表」那颗按钮：问一句 GET /models，把线上清单捞回来。

        只返回、不写盘——手机上改的是草稿，探测结果跟着「保存」一起入库，
        取消就等于没探过。参数留空时按当前服务商的实际配置问。
        """
        name = (provider or "").strip() or str(self.cfg.get("provider") or "")
        p = (self.cfg.get("providers") or {}).get(name) or {}
        base = (base_url or "").strip().rstrip("/") \
            or str(p.get("base_url") or "").rstrip("/")
        key = (api_key or "").strip() or str(p.get("api_key") or "")
        if not base:
            raise ValueError("先把接口地址填上，再去问服务端")
        names = discover.safe_list_models(base, key, timeout=8)
        if not names:
            raise RuntimeError(
                "问不到清单：服务没起、地址少了 /v1、Key 不对，或这家压根不实现 /models")
        names = names[:40]
        local = [m for m in (p.get("models") or []) if m]
        merged = discover.merge_models(local, names)[:40]
        return {
            "provider": name,
            "base_url": base,
            "names": names,
            "merged": merged,
            "added": [m for m in names if m not in local],
        }

    def set_thinking(self, value) -> None:
        """手机端那颗思考胶囊：传一档（off / auto / on / low / medium / high）。

        账号口径跟桌面是同一个：按服务商各记一份，存在 `ui.think` 里。
        """
        think.set_tier(self.cfg, value)
        config.save(self.cfg)

    # ── 能力（工具组） ───────────────────────────────────────
    # 手机上原本一颗都没有：桌面底栏有那一排胶囊，手机只能看常驻那几件工具，
    # 躺床上等于砍掉一半手脚。这里把同一份定义（core/abilities.py）摊给它看。

    def abilities_view(self) -> dict:
        """九条能力 + 这一场开着哪几个。

        `ready` 跟着下发：邮件那种预留位手机上也要显示、但点不动——
        跟桌面画虚线是同一个意思，只是手机没有虚线这个语汇，改用灰字。
        """
        from core import abilities
        return {
            "on": abilities.normalize(getattr(self._agent.session, "abilities", None)),
            "items": [{
                "key": c["key"],
                "name": c["name"],
                "hint": c.get("hint") or "",
                "ready": bool(c.get("ready", True)),
                "more": bool(c.get("more")),
            } for c in abilities.items()],
        }

    def set_ability(self, key: str, on: bool) -> dict:
        """手机端一次按开/关一套能力。写当前会话，跟桌面同一处（`session.abilities`）。

        改的是下一轮拼 system 时读的那份；正在跑的那一轮已经拼好了，前端回执写「下一句起」。
        """
        from core import abilities
        k = str(key or "").strip()
        if not abilities.by_key(k):
            raise ValueError("没有这套能力")
        if not abilities.ready(k):
            raise ValueError("这套还没接上")
        cur = [x for x in abilities.normalize(
            getattr(self._agent.session, "abilities", None)) if x != k]
        if on:
            cur.append(k)
        self._agent.session.abilities = cur = abilities.normalize(cur)
        self._save_session()
        # 只回「现在开着哪几个」：九条清单带 hint 一起回太肥，手机下一次 /api/state
        # 自然会拿到完整那份（见 abilities_view）。点一下只关心变没变。
        return {"key": k, "on": bool(on), "on_list": cur}

    # ── 内部 ─────────────────────────────────────────────────

    @staticmethod
    def _safe(cb: Callable[[dict], None], ev: dict) -> None:
        try:
            cb(ev)
        except Exception:
            # 订阅者掉线不影响其它订阅者，也不拖垮执行流
            pass
