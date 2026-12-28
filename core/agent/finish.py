"""收尾：一轮怎么结束、界面什么时候解锁。

`_finish` 是唯一出口——正常交代、出错、被停都走它；`_abort` / `_close_turn` /
`_wall_stop` / `_limit_wrap` 是它身边的几种收场。收尾写错的症状很典型：
界面一直转圈，或者下一句话还没发就把上一句的账带进来。

本文件不得 import core.agent（会成环）。
"""
import json

from core import handoff, pending
from core.infra import events, journal
from core.infra.logging import log


class FinishMixin:
    def _finish(self, reason: str) -> None:
        """收工。走到这儿说明这一轮有了结论（答完、停了、到上限），断点账要销掉——
        留着它，下次开机会拿旧账去套新问题。"""
        self._close_turn(reason)
        try:
            if self._keep_open:
                self._save_open()
            else:
                journal.clear(self.session.id)
        except Exception:
            pass
        cands = self._memory_candidates()
        if cands:
            try:
                pending.add(cands, self.session.id)
            except Exception:  # noqa: BLE001 入账失败不挡收工
                pass
            try:
                self.session.add_note(
                    "本轮可沉淀候选：" + "；".join(cands) +
                    "（值得长期留的用 remember；临时输出、过程不必记）")
            except Exception:  # noqa: BLE001 留痕失败不挡收工
                pass
        # 产物卡在 DONE 之前一次发完：模型已经把话说完了，读者正好接着看东西
        for ev in self.__dict__.pop("_out_cards", []) or []:
            self.emit(ev)
        self.emit({"type": events.DONE, "reason": reason, "memory_candidates": cands})

    def _abort(self, reason: str) -> None:
        """出错收尾：照样发 DONE 解锁前端，但不落 assistant、不销断点账。

        为什么不落 assistant：中途的工具往返只记在断点账（journal.turn）里，
        session 里提前补一条 assistant，会让断点恢复把"session 变长"误判成
        "这轮已经答完"，重开就接不上了。断因靠一条 note 留在会话里。
        """
        for ev in self.__dict__.pop("_out_cards", []) or []:
            self.emit(ev)
        self.emit({"type": events.DONE, "reason": reason})

    def _close_turn(self, reason: str) -> None:
        """这一轮不管怎么收场，历史里都得留一条。

        以前只有"正常答完"会落 assistant，其余几路（跑满步数、被中止、撞墙）
        屏幕上有字、历史里是空的——过一天翻记录只剩一张产物卡，
        压根看不出当时为什么断在这儿。
        """
        if getattr(self, "_turn_saved", False):
            return
        self._turn_saved = True
        said = (getattr(self, "_said", "") or "").strip()
        if not said:
            said = f"> 这一轮没走到结论：{reason}。"
        try:
            self.session.add_assistant(said, ui=self._ui_brief_data(), images=self._turn_imgs or None)
        except Exception as e:            # noqa: BLE001 落盘失败不该盖住真正的原因
            log(f"收尾落盘失败：{e}")

    def _wall_stop(self) -> None:
        """同一组参数连着撞三次同一堵墙：停下来，把路摆给用户。

        为什么是硬停，不是再补一句建议：三次同样的错，说明它已经不是在
        "没看见提示"，是这条道它自己转不出来。再喂十步也是原地烧钱——
        真机上就是这么把 20 步跑满的，中间一句正经话都没说。

        为什么不弹问题卡挂着等：用户可能已经睡了，挂到超时之后模型只会
        "按自己的判断接着干"，等于绕一圈回到原地。停在这里、把卡在哪说清楚，
        他醒了回一句话就能接着走。

        这段要落进会话：撞墙停下来的这一轮，历史上必须看得见——
        否则过一周翻记录，只看到一串失败的工具，不知道为什么断的。
        """
        w = self._wall or {}
        self._wall = None
        name = w.get("name") or "工具"
        n = w.get("n", handoff.HARD_AT)
        brief = json.dumps(w.get("args") or {}, ensure_ascii=False)
        if len(brief) > 160:
            brief = brief[:160] + "…"
        lines = (w.get("out") or "").splitlines()
        err = lines[0][:160] if lines else "（工具没给出错因）"
        # 两种墙的说法不一样：handoff 记的是「同一组参数栽同一个错」，
        # 看门狗记的是「参数换了一路，错的是同一类」。对用户来说都很具体，
        # 混着说会让人以为是同一个参数被敲了 N 遍。
        if w.get("src") == "dog":
            what = f"这一轮连着失败 {n} 次，参数换了、路没换"
            why = f"看门狗硬停 · {name} 失败 {n} 次"
        else:
            what = f"连续 {n} 次栽在同一个错上"
            why = f"撞墙硬停 · {name} 连续 {n} 次失败"
        text = (f"> 停在这里：`{name}` {what}，"
                f"再往下跑只是原地打转。\n>\n"
                f"> 卡在哪：`{name}({brief})`\n>\n"
                f"> {err}\n>\n"
                f"> 接着说一句就行：换个办法绕过去 / 这活先不做了。")
        self.emit({"type": events.DELTA, "text": "\n\n" + text})
        self.session.add_assistant(text, ui=self._ui_brief_data(), images=self._turn_imgs or None)
        self._turn_saved = True                  # 这条已经是那一轮的收尾了
        self._finish(why)

    def _limit_wrap(self, messages, max_steps: int) -> str:
        """走满步数时，再要一句"人话交代"；要不出来回空串。

        为什么值得多花一次调用：走满时真机上最常见的是"一串工具流水 + 我们自己补的一句
        跑满了"，用户看不出做成了什么、该不该说继续。让它**不带工具、关掉思考**说两三句，
        比我们替它编一句准。代价有上限：只在"最后一次模型没说正文"时发一次，
        不重试、不追加第二次；失败就把我们自己那句说明用上。

        输出先攒着、整段拿到再一次性推给界面：中途失败时半句正文已经上了屏，
        再补一句"跑满了"会像两段自相矛盾的话。
        """
        note = self.LIMIT_NOTE.replace("步数预算用完了", f"步数预算用完了（一共 {max_steps} 步）")
        pieces = []
        try:
            text, _calls = self.client.stream(
                list(messages) + [{"role": "user", "content": note}],
                [],                              # 不给工具：这一刀只能是"说话"
                on_delta=pieces.append,
                thinking=False,                  # 关掉推理：额度再被思考吃掉就白发了
                on_usage=getattr(self, "_on_usage", None),
                on_metrics=getattr(self, "_on_metrics", None),
            )
        except Exception as e:                    # noqa: BLE001  兜底坏了不许盖住上限这件事
            log(f"走满兜底：调用失败，用说明顶（{type(e).__name__}: {e}）")
            return ""

        got = "".join(pieces).strip() or (text or "").strip()
        if not got:
            log("走满兜底：模型还是没出正文，用说明顶")
            return ""
        log(f"走满兜底：补了一句交代（{len(got)} 字，没带工具、没开推理）")
        return got

    LIMIT_NOTE = (
        "（系统提示）这一轮的步数预算用完了——现在**不能再调用任何工具**，也不能再要新的东西，"
        "只能说话。用两三句话交代：①照工具回执看，你实际做成了什么；②停在哪一步、还差什么；"
        "③如果用户回一句「继续」，你从哪接着做。"
        "不要复述工具输出，不要道歉，不要把没做成的事说成做成了。"
    )
