"""一轮里「把工具喊出去、等回执、判成败」的那段接缝。

`_exec_one` 是这个仓库最挤的一个函数（181 行）：审批 → 复用缓存 → 并行跑 →
收失败账 → 喂图 → 回执。`_guard` / `_par_ok` / `_batches` / `_run_group` 是它
周围的调度与护栏，`_hide_secrets` / `_trace_tool` / `_call_key` 是它顺手做的小事。

搬出来是为了让 `agent.py` 的 `run()` 只看得见「这一步要跑哪几个工具」，
不必和审批、打码、并行度混在一起读。

注：本文件与 `core/tools/` 同名但完全不同层——函数级工具的定义、注册、
校验、执行在 `core/tools/_framework/` 与 `core/tools/<domain>/`，
这里只是编排侧的「调用接缝」（谁去喊、怎么记账）。

**不变量**（改动前请先看 `docs/施工方案-agent拆分.md` 刀 3）：
`treg.ASK_HANDLER` / `treg.PROGRESS` 的赋值留在 `run()` 的 try 里，不搬进来。

本文件不得 import core.agent（会成环）。
"""
import concurrent.futures
import json
import threading
import time

from core import artifacts, handoff, nudge, secret, tools, verify, watchdog
from core.infra import events
from core.agent.prompt import ATTACH_RE, _ui_args
from core.infra.logging import log, log_exec
from core.tools._framework import dispatch
from core.tools._framework import registry as treg


class LoopToolsMixin:
    @property
    def _guard(self):
        """并发跑只读工具时要护住的那把锁（撞墙账、看门狗、产物账、界面底账）。

        测试里拿 __new__ 造的壳没走过 __init__，所以现取现建，
        不去改每个测试——和 _dog 那里同一套写法。
        """
        lk = self.__dict__.get("_lock")
        if lk is None:
            lk = threading.RLock()
            self.__dict__["_lock"] = lk
        return lk

    def _par_ok(self, call: dict) -> bool:
        """这一个调用能不能跟同一条消息里的别的调用并发跑。

        四条全满足才放行：工具自己声明了 par、当前权限下真能跑、
        不需要人工审批、确实是只读档。写类和 exec 一律排队——
        并发写同一个文件、并发敲键盘不是省时间，是造事故。
        """
        t = treg.REGISTRY.get(call["function"]["name"])
        if t is None or not t.par or t.mode != "read":
            return False
        if t.blocked_reason(self._perm_now()):   # 禁用 / 权限不够：交回单跑那条路原样报错
            return False
        return not self._need_confirm(t.name)

    def _batches(self, calls: list):
        """把这一条消息里的调用切批：相邻的只读调用归一批，其余一个一批。

        为什么按相邻切、不整体重排：模型写的顺序就是它心里的顺序。
        把后面的只读活提到前面的写操作之前跑，等于替它改了执行顺序——
        而它排顺序的依据（"先备份再改"这类）恰恰不在我们这边。
        """
        buf = []
        for c in calls:
            if self._par_ok(c):
                buf.append(c)
                if len(buf) >= self.MAX_PAR:
                    yield buf
                    buf = []
                continue
            if buf:
                yield buf
                buf = []
            yield [c]
        if buf:
            yield buf

    def _run_group(self, group: list, messages: list) -> list:
        """跑一批工具，返回 [(call, 回灌文本, 图片 id)]，顺序照模型给的。

        一件就单跑（和以前一模一样）；多件只读就并发，但结果按原顺序排回来，
        回灌给模型的 tool 消息因此永远对得上它自己写的 tool_call_id。

        进批先钉一份权限快照（S7b-5）：这一批里无论几个并发线程，看的都是同一份，
        中途界面切档只影响下一批。
        """
        self.__dict__["_turn_perm"] = treg.perm()
        if len(group) < 2:
            c = group[0]
            out, imgs = self._exec_one(c, messages)
            return [(c, self._hide_secrets(out, c["function"]["name"]), imgs)]

        names = "、".join(c["function"]["name"] for c in group)
        log(f"并发跑 {len(group)} 个只读工具：{names}")
        self.emit({"type": events.STATUS,
                   "text": f"{len(group)} 个只读调用并发跑：{names}"})
        got = [None] * len(group)
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(len(group), self.MAX_PAR),
                thread_name_prefix="par") as pool:
            jobs = {pool.submit(self._exec_one, c, messages): i
                    for i, c in enumerate(group)}
            for job in concurrent.futures.as_completed(jobs):
                i = jobs[job]
                try:
                    got[i] = (group[i],) + tuple(job.result())
                except Exception as e:      # noqa: BLE001
                    # 单条炸了不许把整批带下水：照样回一条错误给它，其余照收
                    log(f"并发组里一条炸了：{group[i]['function']['name']} {e}")
                    got[i] = (group[i], f"{type(e).__name__}: {e}", [])
        return [(c, self._hide_secrets(out, c["function"]["name"]), imgs)
                for c, out, imgs in got]

    def _perm_now(self):
        """这一条消息的权限快照（S7b-5）。

        一批工具调用共用同一份快照：用户在界面中途切档，不会让同一批里前一条
        按「完全」跑、后一条按「只读」被拒——要么整批按旧档走完，要么下一批新档。
        """
        return self.__dict__.get("_turn_perm") or treg.perm()

    def _exec_one(self, call: dict, messages: list) -> tuple:
        """执行一个工具调用，返回 (回灌给模型的文本, 要给它看的图片附件 id)。"""
        name = call["function"]["name"]
        raw = call["function"]["arguments"] or "{}"
        try:
            args = json.loads(raw)
            if not isinstance(args, dict):
                raise ValueError("arguments 必须是 JSON 对象")
        except Exception as e:
            out = f"工具参数解析失败（收到 {raw[:200]!r}）：{e}"
            log(f"工具参数错误 {name}: {out}")
            self.emit({"type": events.TOOL_RESULT, "name": name,
                       "call_id": call["id"], "ok": False, "output": out,
                       "elapsed": 0.0, "args": {}})
            self._ui_tool(name, {}, False, 0.0)
            return out, []

        self.emit({"type": events.TOOL_CALL, "name": name, "args": args,
                   "call_id": call["id"]})

        # 看门狗：这个工具这一轮已经失败太多次（参数怎么变都算），不再执行。
        # 挡在审批之前——拦下来的活本来就不该拿去问用户放不放行。
        dog = getattr(self, "_dog", None)
        if dog is None:                  # 测试壳用 __new__ 造的，没走过 __init__
            dog = self._dog = watchdog.Watchdog()
        if getattr(self, "_nudge", None) is None:   # 测试壳用 __new__ 造的，同上
            self._nudge = nudge.Nudge()
        gate = None
        with self._guard:                # 并发跑时多个线程同时到达这儿
            gate = dog.allow(name)
        if not gate["ok"]:
            out = gate["why"]
            log(f"看门狗拦截 {name}：本轮已失败 {gate['n']} 次")
            self.emit({"type": events.TOOL_RESULT, "name": name,
                       "call_id": call["id"], "ok": False, "output": out,
                       "elapsed": 0.0, "args": args})
            self._ui_tool(name, args, False, 0.0)
            # 拦到第二次就别再喂步数了：这条道它转不出来，收工把话说清楚
            if gate.get("hard") and not self._wall:
                with self._guard:
                    self._wall = {"name": name, "args": _ui_args(args),
                                  "out": out[:400], "n": gate["n"], "src": "dog"}
                log(f"看门狗硬停：{name} 已被拦 {self._dog.blocks} 次")
            return out, []

        # 尾程预算：只剩两步时，看与自证让路——把最后几步留给"把话说完"。
        # 真机上见过：活干对了，最后一步停在 read_clipboard 上，答案没来得及说。
        tail = nudge.budget_block(getattr(self, "_left_steps", None), name, args)
        if tail:
            log(f"尾程拦截 {name}：只剩 {self._left_steps} 步")
            self.emit({"type": events.TOOL_RESULT, "name": name,
                       "call_id": call["id"], "ok": False, "output": tail,
                       "elapsed": 0.0, "args": args})
            self._ui_tool(name, args, False, 0.0)
            return tail, []

        # 连着看太多刀：这一刀（还是看）就别执行了。提醒它三次不听，只能关掉这条道。
        gate2 = self._nudge.allow(name, args)
        if not gate2["ok"]:
            out = gate2["why"]
            if gate2.get("kind") == "shell":
                log(f"只读命令节流 {name}：连着跑了 {gate2['n']} 条只读命令")
            else:
                log(f"劝退手拦截 {name}：连着看了 {gate2['n']} 刀")
            self.emit({"type": events.TOOL_RESULT, "name": name,
                       "call_id": call["id"], "ok": False, "output": out,
                       "elapsed": 0.0, "args": args})
            self._ui_tool(name, args, False, 0.0)
            return out, []

        if self._need_confirm(name):
            # 两条路分开写：有人可问就去问；没人可问（后台自治轮）就按 G2 一律拒绝。
            # 合成一句"用户拒绝了"会骗模型——没人拒绝过它，是规则拦的，它该换个做法
            # 或者把这件事写进摘要交回人手，而不是以为用户嫌它烦。
            if self._unattended():
                self._deny_unattended("危险操作", name, call["id"], name)
                out = ("这一轮是无人值守在跑（后台自治任务），屏幕前没有人能确认这类"
                       "需要放行的操作，按规则一律拒绝，命令没有执行。"
                       "这不是失败、也不要重试同一件事：请改用不需要人工放行的做法，"
                       "或者把「需要用户手动执行什么」写进最终说明里交回给用户。")
                self.emit({"type": events.TOOL_RESULT, "name": name,
                           "call_id": call["id"], "ok": False, "output": out,
                           "elapsed": 0.0, "args": args, "kind": "permission"})
                self._ui_tool(name, args, False, 0.0)
                log(f"无人值守拒绝 {name}：{json.dumps(args, ensure_ascii=False)[:200]}")
                return out, []
            if not self._ask(name, args, call["id"]):
                out = ("用户拒绝了这次操作，命令没有执行。"
                       "如果你还有别的办法，可以换个不动用危险权限的做法。")
                self.emit({"type": events.TOOL_RESULT, "name": name,
                           "call_id": call["id"], "ok": False, "output": out,
                           "elapsed": 0.0, "args": args})
                self._ui_tool(name, args, False, 0.0)
                log(f"审批拒绝 {name}：{json.dumps(args, ensure_ascii=False)[:200]}")
                return out, []

        t0 = time.time()
        kind = "runtime"
        cached = False
        try:
            # 目录授权类工具：grant/revoke 先挂起等用户确认，通过后再真正改名单
            if name == "authorize_path":
                act = str(args.get("action") or "list").lower()
                if act in ("grant", "revoke"):
                    if self._unattended():
                        self._deny_unattended("授权目录", name, call["id"],
                                              f"{act} {args.get('path') or ''}")
                        out = ("这一轮是无人值守在跑（后台自治任务），扩权类操作"
                               "（加/删目录授权）一律拒绝，名单没有改动。"
                               "不要重试：把它写进最终说明，交回用户在设置里手动放行。")
                        self.emit({"type": events.TOOL_RESULT, "name": name,
                                   "call_id": call["id"], "ok": False, "output": out,
                                   "elapsed": 0.0, "args": args, "kind": "permission"})
                        self._ui_tool(name, args, False, 0.0)
                        return out, []
                    if not self._confirm_grant(act, str(args.get("path") or ""), call["id"]):
                        out = ("用户拒绝了这次目录授权，名单没有改动。"
                               "可以换个不需要该目录的做法，或等用户在设置里手动放行。")
                        self.emit({"type": events.TOOL_RESULT, "name": name,
                                   "call_id": call["id"], "ok": False, "output": out,
                                   "elapsed": 0.0, "args": args, "kind": "permission"})
                        self._ui_tool(name, args, False, 0.0)
                        return out, []
            # 权限快照显式往下传：这一刀按哪份判，就一路带到 dispatch 那个新线程
            # ctx 也一起带（S7h）：组/停用/回调按这一轮算，不靠线程隐式传播
            res = dispatch.run(name, args, backend=tools.call, perm=self._perm_now(),
                               ctx=self.__dict__.get("_ctx"))
            out = res["output"]
            ok = res["ok"]
            kind = res.get("kind", "runtime")
            cached = bool(res.get("cached"))
        except Exception as e:
            out = f"{type(e).__name__}: {e}"
            ok = False
        elapsed = time.time() - t0
        with self._guard:                    # 成功清零，失败加一（参数不参与）
            self._dog.feed(name, ok)

        if ok:
            out = self._unwrap_plan(out)
            with self._guard:                # 产物账、界面卡都要一起改
                self._fails.pop(self._call_key(name, args), None)   # 通了，账清掉
                # 记下产物，收尾时核；跑命令的连退出码与输出末几行一起记（#59）
                verify.note(self._artifacts, name, args, out=out)
                # 成功步数 +1（只读也算）；__new__ 造壳没走 __init__，先兜底
                self._tool_steps = getattr(self, "_tool_steps", 0) + 1
                self._emit_artifact(name, args)                     # 界面上出一张能点的卡
                # 工具自己在回执里报的产物（配音/音乐/视频超分这些，文件名它自己定）。
                # 标记行不能回灌给模型——那是给界面的，留在正文里只是噪音。
                self._emit_marked(out)
            out = artifacts.strip(out)
        else:
            # 错误现场贴一句"该换哪只手"：小模型的注意力全在这一条结果上，
            # 比在 system 里写十条规则都管用（见 core/handoff.py）
            k = self._call_key(name, args)
            with self._guard:
                self._fails[k] = self._fails.get(k, 0) + 1
                n = self._fails[k]
            tip = handoff.hint(out, n)
            if tip:
                out = f"{out}\n\n{tip}"
                log(f"撞墙换手：{name} 第 {n} 次失败，已给换手提示")
            # 第三面墙：前两次只给建议，第三次不再把结果丢回去让它接着撞。
            # 到这一步它已经不是"没看见建议"，是这条道它自己转不出来——
            # 再喂十步也是原地烧钱。先把墙记下，等这一批工具配齐了再停。
            if n >= handoff.HARD_AT and not self._wall:
                with self._guard:
                    self._wall = {"name": name, "args": _ui_args(args),
                                  "out": (out or "")[:400], "n": n}
                log(f"撞墙硬停：{name} 连续 {n} 次同一错")

        # 没报错却在原地踏步的，就地提醒一句（见 core/nudge.py）。
        # 贴在结果后面，是因为模型下一步的注意力全在这一条上。
        try:
            keep = self._nudge.feed(name, args, out, ok)
        except Exception as e:                  # noqa: BLE001  劝退手坏了不能带崩整轮
            keep = ""
            log(f"劝退手出错（忽略）：{type(e).__name__}: {e}")
        if keep:
            out = f"{out}\n\n{keep}"
            log(f"原地踏步：{name} → 已提醒")

        # 尾程：在回执尾巴上告诉它还剩几步。模型不会自己数步数，这一步不提醒，
        # 它就会把最后一步花在"再核一遍"上，然后整轮结束、什么都没说。
        tail_tip = nudge.tail_note(getattr(self, "_left_steps", None))
        if tail_tip:
            out = f"{out}{tail_tip}"

        raw_imgs = ATTACH_RE.findall(out or "")
        imgs = raw_imgs
        if imgs:
            out = ATTACH_RE.sub("", out).strip()
            if not self.can_see:                 # 塞给睁眼瞎的模型只烧 token
                out += f"\n（工具回传了 {len(imgs)} 张图，当前模型不能看图，内容未知）"
                imgs = []

        log_exec(name, ok, kind, elapsed, len(out or ""), cached, args)
        if imgs:
            log(f"工具 {name} 回传 {len(imgs)} 张图")
        self.emit({"type": events.TOOL_RESULT, "name": name, "call_id": call["id"],
                   "ok": ok, "output": out, "elapsed": elapsed, "args": args,
                   "kind": kind})
        if raw_imgs:
            # 回传图推给界面（出图/截图/抽帧）；不管模型看不看图，人在界面都要见着。
            for i in raw_imgs:
                if i not in self._turn_imgs:
                    self._turn_imgs.append(i)
            self.emit({"type": events.IMAGE, "images": list(raw_imgs)})
        self._ui_tool(name, args, ok, elapsed)
        self._trace_tool(name, ok, kind, out, elapsed)
        return out, imgs

    def _hide_secrets(self, out: str, name: str = "") -> str:
        """回执出门前把密钥抹掉：模型在云上，回执一上去就收不回来了。

        只在「看起来像密钥」和「配置里真在用的那把」上动手，正常文本一字不动；
        抹过就在回执末尾交代一句，免得模型以为文件里写的就是这串。
        """
        try:
            fixed, n = secret.scrub(out, self._secrets)
        except Exception:                    # noqa: BLE001  打码器坏了不许挡住干活
            return out
        if not n:
            return out
        log(f"回执里 {n} 处像密钥，已打码：{name}")
        return f"{fixed}\n（回执里有 {n} 处密钥已打码：只剩前 6 位，别照着抄原文）"

    def _trace_tool(self, name: str, ok: bool, kind: str, out: str, elapsed: float = 0.0) -> None:
        """记一笔工具结果分层留痕：状态 / 一句话摘要 / 产物路径 / 耗时 / 时间戳。

        只存首行短摘要与状态，完整工具输出不入库；产物路径复用本轮产物账。
        摘要截断防长错误现场进账，记失败不挡干活。
        """
        try:
            brief = ""
            for ln in str(out or "").splitlines():
                if ln.strip():
                    brief = ln.strip()
                    break
            if len(brief) > 120:
                brief = brief[:120] + "…"
            paths = [a.get("path") for a in getattr(self, "_artifacts", [])
                     if isinstance(a, dict) and a.get("path")]
            with self._guard:
                self._trace.append({
                    "name": name,
                    "ok": bool(ok),
                    "kind": kind or "runtime",
                    "brief": brief,
                    "paths": paths[-5:],
                    "elapsed": round(float(elapsed or 0.0), 2),
                    "ts": time.time(),
                })
        except Exception as e:      # 留痕失败不该带崩整轮
            log(f"工具留痕失败（忽略）：{e}")

    @staticmethod
    def _call_key(name: str, args: dict) -> str:
        """同一组参数的身份证：工具名 + 排序后的 JSON（顺序不同算同一组）。"""
        try:
            payload = json.dumps(args, sort_keys=True, ensure_ascii=False)
        except Exception:
            payload = repr(args)
        return f"{name}|{payload}"

    # 一条消息里最多同时跑几个只读工具。读文件基本是 I/O 等待，开四个已经
    # 把「翻十个文件」从十步压成三步；再往上加，收益全花在线程和磁盘抖上。
    MAX_PAR = 4
