"""断点账、会话切换、能力校正：Agent 记住的东西。

`_pickup` / `_save` / `_save_open` 管「被打断了从哪接着做」，`use_session` 与
`_ratio_key` 管「换会话时上下文怎么折」，`_reconcile_vision` 与 `thinking_on`
管「这模型到底能不能看图、能不能想」。都不参与一轮的决策，只维护状态。

本文件不得 import core.agent（会成环）。
"""
import time

from core import context, discover, memory, tools
from core.infra import config, events, journal, store
from core.agent.prompt import _is_local_endpoint
from core.infra.logging import log
from core.session import Session


class StateMixin:
    def _pickup(self) -> dict:
        """这一轮是不是从断点接上的。

        能接的前提都在 journal.usable 里：会话没变长、最后一条还是当初那句 user。
        对不上就说明那一轮其实已经答完了（或者用户改了问题、点了重试），
        旧账直接扔——串线的危害比不续大得多。

        自动接是有上限的（journal.MAX_AUTO）：接不动多半是模型自己卡死，
        无限自动续只会把电费烧在一个坏循环上。
        """
        # 先看待续账：上一轮是跑到步数上限停的，这一轮用户说的是「继续」。
        # 它跟"断点"不是一回事——那一轮的工具往返已经在历史里了，再接一遍就是重复；
        # 这里要补的只是"从哪儿接"，所以不进 turn，只挂进提示词。
        op = journal.load_open(self.session.id)
        if op:
            if journal.usable_open(op, self.session):
                self._open = op
                log(f"接上待续的账：{journal.open_brief(op)}")
                rec = dict(op)
                rec.pop("turn", None)               # 往返在历史里，别重放
                rec["open_step"] = int(rec.get("step") or 0)
                rec["step"] = 0                     # 新一轮从 0 数步，别一上来就剩两步
                rec["resumes"] = 0
                return rec
            journal.clear(self.session.id)          # 换了话题：作废，别拿旧账套新问题

        rec = journal.load(self.session.id)
        if not rec:
            return {}
        if not journal.usable(rec, self.session):
            journal.clear(self.session.id)
            return {}
        n = int(rec.get("resumes") or 0)
        if n >= journal.MAX_AUTO:
            journal.clear(self.session.id)
            log(f"这一轮已经自动接过 {n} 次，不再硬接")
            self.emit({"type": events.STATUS,
                       "text": f"上次那轮接过 {n} 次还没跑完，不再自动接（可以重新发一次）"})
            return {}
        rec["resumes"] = n + 1
        log(f"接着上次的断点跑：{journal.summary(rec)}")
        self.emit({"type": events.STATUS,
                   "text": f"接着上次的断点 · {journal.summary(rec)}"})
        return rec

    def _save(self, step: int, of: int, turn: list) -> None:
        """把"走到哪了"落到盘上。正常收工由 _finish 删掉。"""
        try:
            msgs = self.session.messages
            last_user = ""
            for m in reversed(msgs):
                if m.get("role") == "user":
                    last_user = (m.get("content") or "").strip()
                    break
            journal.save(self.session.id, {
                "step": step,
                "of": of,
                "turn": turn,
                "artifacts": self._artifacts,
                "fails": self._fails,
                "verifies": self._verifies,
                "tool_steps": self._tool_steps,
                **self._face_fields(),
                # 只数真正发言的（user / assistant）：note 是系统留的证据，
                # 什么时候落的都有可能，算进条数会让续跑对不上账。
                "answered": len([m for m in msgs if m.get("role") != "note"]),
                "user_text": last_user,
                "resumes": int(getattr(self, "_resumes", 0)),
                "started": getattr(self, "_started", time.time()),
            })
        except Exception as e:      # 记进度失败不该把任务带下水
            log(f"断点落盘失败：{e}")

    def _save_open(self) -> None:
        """走满收工，但账不销：记成"待续"，等用户那句「继续」。

        为什么不能照常删：`_finish` 平时删的是"这一轮有结论"的账，而跑满
        恰恰是**没结论**。删了之后用户说「继续」，模型手上连"停在第几步、
        落了哪几个文件、临走时交代了什么"都没有，只能从头猜一遍——
        兜底那句「说继续我从这儿接」就成了空话。

        `answered` 记的是**收尾落盘之后**的条数：下一轮如果用户只多发一句话，
        条数正好 +1，`usable_open` 就认得出这是"接着说的"。
        """
        try:
            msgs = [m for m in self.session.messages if m.get("role") != "note"]
            journal.save(self.session.id, {
                "open": True,
                "step": int(getattr(self, "_open_step", 0) or 0),
                "of": int(getattr(self, "_open_step", 0) or 0),
                "artifacts": self._artifacts,
                "fails": self._fails,
                "verifies": self._verifies,
                "tool_steps": self._tool_steps,
                **self._face_fields(),
                "wrap": (getattr(self, "_said", "") or "")[:400],
                "answered": len(msgs),
                "started": getattr(self, "_started", time.time()),
            })
            log(f"断点不销账：{journal.open_brief(journal.load_open(self.session.id))}，"
                f"等下一条「继续」")
        except Exception as e:      # 记进度失败不该把任务带下水
            log(f"待续账落盘失败：{e}")

    def _face_fields(self) -> dict:
        """断点账要补的工作面字段：工作目录 / 阻塞问题 / 临时结论。

        只留短摘要、路径与状态，不存完整工具输出；老账缺字段按空兜底。
        """
        # 阻塞：硬停那一组（_wall），截断回执，避免长错误现场进账。
        blockers = []
        w = getattr(self, "_wall", None) or {}
        if w.get("name"):
            blockers.append({
                "name": w.get("name"),
                "out": (w.get("out") or "")[:200],
                "n": w.get("n"),
                "src": w.get("src"),
            })
        # 临时结论：最近计划里进行中 / 待办的短要点，再补最后正文一句。
        pts = []
        for st in getattr(self, "_plan_steps", []) or []:
            if not isinstance(st, dict):
                continue
            state = st.get("state") or ""
            if state in ("doing", "todo", ""):
                txt = str(st.get("text") or "").strip()
                if txt:
                    pts.append(txt)
        tail = (getattr(self, "_said", "") or "").strip()
        scratch = "；".join(pts[:4])
        if tail and tail not in scratch:
            scratch = (scratch + "；" + tail) if scratch else tail
        return {
            "cwd": str(getattr(tools, "WORK_DIR", "") or ""),
            "blockers": blockers,
            "scratch": scratch[:300],
            "trace": list(getattr(self, "_trace", []) or []),
        }

    def use_session(self, session: Session) -> None:
        """切到一个会话。空会话先接上次学到的衡量比例，别从 1.0 重新试错。

        顺手把「这条会话现在归我写」记进 store 的占用表：桌面与手机同在一个进程、
        各有一套 Agent，两边持着同一个 id 时谁后保存谁覆盖对方的几轮话（P1-2）。
        先到的一方占住，后到的一方被 store.claim 拒掉后自己另存一条（见手机端）。
        """
        old = getattr(self, "_claim_sid", "")
        if old and old != session.id:
            store.release(old, getattr(self, "_owner", ""))
        self.session = session
        if store.claim(session.id, getattr(self, "_owner", "")):
            self._claim_sid = session.id
        else:
            # 别人正占着：不改自己手里这份（读照读），但把「没占到」记下来，
            # 落盘前由调用方决定另存（手机端 _save_session/_fork_session 就是这么做的）。
            self._claim_sid = ""
        if not session.messages and abs(session.ctx_ratio - 1.0) < 1e-6:
            session.ctx_ratio = context.load_ratio(self._pname, self._pname_raw)

    def _ratio_key(self) -> str:
        p = config.active(self.cfg)
        return f"{p['name']}/{p['model']}" if p.get("model") else p["name"]

    def _reconcile_vision(self) -> None:
        """能不能看图，以服务端自述为准，不以配置里那条账为准。

        为什么非问不可：`model_caps` 是两本账——扫描写的是服务端真实 id（gguf
        全路径），运行时查的是配置里那个名字（`qwen4` 这种别名）。别名那条多半
        是旧账：上一档没带 mmproj 时记成"不能看图"，换回带视觉塔的档也不会自己
        改。于是图贴进来只回一句「这个模型不能看图」，模型对着纯画面干瞪眼——
        它明明带着眼睛。

        反方向也要收：配置写 true、引擎这次没带视觉塔，塞图会被 llama.cpp 500
        （见架构 #198），那条报错长得像网络问题，最费时间。

        只认服务端明说的话：/props 里没报 `modalities` 就沿用配置，不猜。
        """
        p = config.active(self.cfg)
        base = str(p.get("base_url") or "").rstrip("/")
        if not base or not _is_local_endpoint(base):
            return
        # 引擎可能刚换过档：缓存里的旧账会让两个方向都错，先忘掉再问
        discover.forget_props(base)
        seen, src = discover.server_vision(base, p.get("api_key") or "", 2.0)
        if seen is None:
            return
        cur = bool(self.caps.get("vision", False))
        if seen == cur:
            return
        self.caps["vision"] = seen
        # 写回当前模型名那条（别名也算一条账），下次开壳不用再问。
        # 只并这一个键到磁盘上的配置里：内存里的 cfg 可能是测试拼的副本，
        # 整份 dump 回去会把用户真配置盖掉。
        name = self.cfg.get("provider") or "local"
        model = p.get("model") or ""
        if model:
            config.set_model_caps(self.cfg, name, model, {"vision": seen})
            if not config.remember_caps(name, model, {"vision": seen}):
                log("看图能力没能写回磁盘配置，下次开壳还会再问一次")
        log(f"看图能力按{src or '服务端'}校正：{cur} → {seen}")
        self.emit({"type": events.STATUS,
                   "text": ("服务端报了视觉塔，这轮按能看图走" if seen
                            else "服务端没带视觉塔，这轮不塞图")
                           + f"（配置里原本写的是{'能看图' if cur else '不能看图'}，"
                             f"已按{src or '服务端自述'}校正）"})

    def thinking_mode(self) -> str:
        """界面那个下拉现在是哪一档：off / auto / on / low / medium / high。

        档位按服务商各记一份（`ui.think`），老配置的全局 `ui.thinking` 在读的时候
        就地换算——见 `core/think.py`。这里只回答「这一档是什么」，不回答「发不发」。
        """
        from core import think
        return think.tier_of(self.cfg)

    def thinking_on(self):
        """把档位折成请求层要的三态：开 / 关 / 自动。返回 True / False / None。

        - 开（含低 / 中 / 高）→ True，显式发 enabled
        - 关 → False，显式发 disabled（DeepSeek 默认是开，不说它就会偷偷想）
        - 自动 → None，这个字段整个不提，交给服务端自己的默认。
          「自动」不等于「开」：认这个问题的服务（Qwen 官方）自有判断，
          我们硬塞一个 enabled 反而是替它做主。

        低 / 中 / 高 的差别（`reasoning_effort`）在 client 那侧按模型能力补，
        这里折成 True 是因为它们都属于「要思考」。
        """
        from core import think
        tier = think.tier_of(self.cfg)
        if tier == "auto":
            return None
        return think.wants_think(tier)

    def add_user(self, text: str, images: list = None) -> None:
        self.session.add_user(text, images)

    def reset(self) -> None:
        self.session.clear()

    def _memory_candidates(self) -> list[str]:
        """本轮收口时规则化出「可沉淀候选」，仅供留痕与提示，不自动写 L3。

        壳侧只把本轮结论要点和落盘产物摆出来；落不落长期记忆仍由模型按
        remember 规矩判断——临时输出、随口一说的过程不进记忆。防脏优先于兜底。
        """
        out: list[str] = []
        said = (getattr(self, "_said", "") or "").strip()
        if said:
            head = memory.tighten_summary(said, memory.CAND_CHARS)
            if head:
                out.append(head)
        arts = [a for a in (getattr(self, "_artifacts", None) or [])
                if isinstance(a, dict) and a.get("path")]
        for a in arts[:5]:
            out.append(f"产物：{a['path']}")
        return out
