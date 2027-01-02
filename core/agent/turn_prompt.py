"""一轮提示词的装配台：`Agent.run()` 里那几段「话是怎么拼出来的」。

以前它们是挤在 `run()` 里的闭包：三套模板 + 四段临时前情（挂起组、厂房锁、
接着上轮、记忆）+ 预算裁剪 + 阶段小结。搬出来只为一件小事——想改「这一轮怎么
交代任务」，不必在 481 行里先找到它在第几步。

**提示词正文一个字都不能改**。改了模型行为就跟着变，而回归里没有断言能抓住
「这段话说得对不对」，所以这一刀的验收是搬家前后各抓一遍真实请求做 diff
（`work/prompt_probe.py`，见 `docs/施工方案-agent拆分.md` 刀 4）。

闭包读的外层局部变量全部走构造参数或方法入参，**不往 Agent 上挂临时状态**。
`max_steps` 会在一轮里往上跳（update_plan 这类记账不算步数），所以它进
`compose()` 的入参而不是构造参数——`system_now()` 必须看到当步的真值。

本文件不得 import core.agent（会成环）。
"""
import json

from core import (abilities, artifacts, context, jobs, localfacts, personas, summary,
                  tools, toolnames)
from core.infra import events, journal
from core.agent.prompt import (SMALL_TMPL, SYSTEM_CHAT_TMPL, SYSTEM_TMPL, _local_identity,
                           jobs_brief, wire_message)
from core.infra.logging import log, problem
from core.tools._framework import registry as treg


class TurnScaffold:
    """一轮的提示词装配：`schemas()` 出工具表，`compose()` 出这次要发的消息。"""

    def __init__(self, *, emit, session, small: bool, has_tools: bool, tool_allow,
                 max_steps: int, mem_txt: str, cs: dict, nothink: bool, lvl,
                 cfg: dict = None, ground: str = ""):
        self.emit = emit
        # 壳替它查回来的资料段（见 core/grounding.py）。空串 = 这一问不需要查。
        # 它整轮不变，所以不必每步现算。
        self.ground = ground or ""
        self.session = session
        self._small = small
        self.has_tools = has_tools
        self.tool_allow = tool_allow
        self.max_steps = max_steps
        self.mem_txt = mem_txt
        self.cs = cs
        self.nothink = nothink
        self.cfg = cfg or {}
        self.lvl = lvl
        self._tide = [False]          # 待播报只取一次：本轮第一步带走
        # 上一次拼完的三本账，`run()` 要用：重算上下文比例、状态栏提示、stream 传工具表
        self.sch: list = []
        self.est = 0
        self.dropped = 0

    # schemas / extra / system 三者都必须每步现算：模型中途 enable_group 挂上
    # 一组后，这一步的工具表、预算、以及「还有哪些没挂」那段话全都要跟着变。
    def schemas(self) -> list:
        if self._small:
            return []                   # 寒暄不需要扳手，给了它就想拧
        sch = tools.schemas() if self.has_tools else []
        if self.tool_allow is not None:
            sch = [s for s in sch
                   if s["function"]["name"] in self.tool_allow]
        return sch

    def pending_text(self) -> str:
        pk = treg.parked()
        if not pk:
            return ""
        lines = ["", "以下功能组工具都已装好、对应服务也在线；本轮为省上下文"
                     "暂不下发说明书，处于挂起待激活（不是未安装或未接入）："]
        for g, names in pk.items():
            lines.append("  " + toolnames.group_brief(g, names))
        lines.append("需要哪类先调 enable_group(组名) 激活，下一步就能直接调；"
                     "传 all 一次全部激活。这些组是挂起而非缺失，"
                     "别把它们说成没接上、没装或缺失。")
        return "\n".join(lines)

    def locked_text(self) -> str:
        """厂房锁 + 人手动开着的能力。

        锁这段不加，模型会凭习惯连调 list_dir 三次，撞三次 PermissionError
        然后被看门狗硬停，一句正经话都没答上来（实测）。

        「人开着什么」也得一起说：底栏按开的组是真能用的，不提一句，
        它明明手里有 read_file，照旧会告诉用户「这一轮没法读这个文件」。
        """
        out = []
        opened = abilities.opened(getattr(self.session, "abilities", None))
        if opened:
            out += ["", "## 老板这轮手动开着的能力（重要）",
                    "- 这几组**是能用的**（老板在底栏按开的，压过场景锁）："
                    + "、".join(toolnames.group(g) for g in sorted(opened)),
                    "- 该用就用，别再说「这一轮没法读文件 / 没法开浏览器 / 没这组工具」。"]
        denied = treg.deny_groups()
        if not denied:
            return "\n".join(out)
        out += ["", "## 这一轮这几组是关着的（重要）",
                f"- 工具权限里 {', '.join(sorted(denied))} 这几组**这一轮是关着的**："
                + "、".join(toolnames.group(g) for g in sorted(denied)) + "，一件都没有。",
                "- 别去调它们，也别想用 enable_group 把它们揽回来——锁是场景级的，揽不动。"
                "调了只会拿到 PermissionError，白烧步数。",
                "- 手上确实没有的能力，直接说「这个得老板在底栏把对应能力按开」，"
                "**先把用户问的事用现有工具答完**，别卡在工具上。"]
        return "\n".join(out)

    def open_text(self, open_) -> str:
        """上一轮跑满停下的地方，接上。只挂提示词，不进历史——它是一次性前情。"""
        op = open_
        if not op:
            return ""
        step = int(op.get("open_step") or op.get("step") or 0)
        arts = [a.get("path") for a in (op.get("artifacts") or []) if a.get("path")]
        lines = ["", "## 接着上一轮做（用户这句是「继续」，不是新任务）",
                 f"- {journal.open_brief(dict(op, step=step))}就停下了，**不是做完了**。"
                 f"别从头再来，先看上面那串工具回执确认已经做成了什么。"]
        if arts:
            lines.append("- 已经落盘的文件直接接着改（`doc_patch` / `edit_file`），"
                         "**不要重写一遍**：" + "、".join(arts[:6]))
        said = (op.get("wrap") or "").strip()
        if said:
            lines.append("- 上一轮你临走时是这么交代的：" + said[:300])
        lines.append("- 从停下的那一步往下走；已经做完的别重做，做不了的直说差什么。")
        return "\n".join(lines) + "\n"

    def system_now(self, *, max_steps: int, open_) -> dict:
        ident = _local_identity()
        if self._small:
            return {"role": "system", "content": SMALL_TMPL}
        text = (SYSTEM_TMPL if self.has_tools else SYSTEM_CHAT_TMPL).format(
            work_dir=tools.WORK_DIR, max_steps=self.max_steps,
            art_dir=artifacts.dir_of(self.session.id),
            access=treg.ACCESS_LABELS.get(self.lvl, self.lvl),
            access_hint=treg.ACCESS_HINTS.get(self.lvl, ""),
            host=ident["host"], user=ident["user"], home=ident["home"],
            os=ident["os"], engine=ident["engine"],
            facts=localfacts.block(self.cfg),
            memory=self.mem_txt,
            pending=(self.pending_text() + self.locked_text()) if self.has_tools else "")
        # 本机没装这个引擎时，把引擎目录那两行从提示词里摘掉，不留空路径
        if not ident["engine"]:
            text = "\n".join(
                ln for ln in text.splitlines()
                if "本机引擎配置/日志目录" not in ln
                and "引擎相关的配置、预设、日志去这里找" not in ln)
        # 壳替它查的资料（S10-17）：挂在角色约束之前——它属于"本轮的事实前提"，
        # 和本机实况一个位置；角色那段必须仍是最靠后的行为指导（近因效应）。
        if self.ground:
            text += "\n\n" + self.ground
        # 角色的硬约束挂在最靠后的位置：这里是模型读完记忆之后看到的最后一段
        # 行为指导，近因效应最强。放前面会被那 22 条通用规则压过去。
        # 寒暄那一档（_small）不挂：一两句话的事，用不着工作协议。
        text += personas.block(getattr(self.session, "persona", None))
        if open_:
            text += self.open_text(open_)
        # 自治任务：待命令验收的源码/测试落工作目录，让验收命令和产物同目录。
        if getattr(self.session, "mode", "chat") == "autonomous":
            text += (
                "\n\n## 自治任务要求\n"
                f"- 待命令验收的源码、测试等文件，落在工作目录 {tools.WORK_DIR}；"
                "会话产物目录只放图片/音视频这类成品。\n"
                "- 验收命令要在工作目录直接跑通，写明具体测试文件名，"
                "不要只跑裸 pytest。\n"
                "- 这是无人值守的长任务：不要调用 ask_user 反问用户，"
                "也不要停下来等人回复；方案取舍你自己按首选决定，"
                "需要人拍板的节点由系统在验收环节统一收口。"
            )
        # Qwen3 系默认先写一大段推理再动手，每一步都要多等好几秒。
        # 这个软开关挂在 system 末尾就整轮生效，只在配置明确要求时加（见 config.no_think）
        if self.nothink:
            text += "\n\n/no_think"
        return {"role": "system", "content": text}

    def _wire(self, m: dict, can_see: bool) -> dict:
        return wire_message(m, can_see)

    def job_notes(self) -> str:
        """后台任务跑完了，把结论说给模型听（界面那条只给人看）。"""
        if self._tide[0]:
            return ""
        self._tide[0] = True
        try:
            return jobs_brief(jobs.take_pending())
        except Exception as e:                       # noqa: BLE001
            # 后台活跑完的结论就在这里交给模型；吞掉等于「活干完了没人知道」。
            problem("core.agent.turn_prompt.job_notes", e)
            return ""

    def compose(self, history: list, turn: list, *, max_steps: int,
                 can_see: bool, open_) -> dict:
        """每次请求前重新拼一遍，顺手按预算裁掉太老的。

        裁的是"这次带什么"，会话文件不动，所以旧内容不会丢。
        工具表也在这里现取——模型上一步可能刚 enable_group 挂了一组，
        这一步的说明书和上下文预算都得跟着变。

        被裁掉的早期消息不直接丢：压成一段阶段小结（目标 / 产物 / 要点），
        追加在主 system 末尾（和前情、自治要求同一位置，不新增第二条 system
        消息，规避各家模板对多 system 的拼接差异），免得长任务中段忘了最初要干什么。
        """
        self.sch = self.schemas()
        extra = len(json.dumps(self.sch, ensure_ascii=False))
        system_msg = self.system_now(max_steps=max_steps, open_=open_)
        _jobs_note = self.job_notes()
        if _jobs_note:
            # 挂在主 system 末尾，和「阶段小结」同一位置：不新增第二条 system，
            # 也不在结尾硬插一条 user（各家模板对“连续两条 user”处理不一致）。
            # 取走即删，只在第一取到它的那一步生效。
            system_msg["content"] += "\n\n" + _jobs_note
        msgs = [system_msg] + [self._wire(m, can_see) for m in history] + turn
        trimmed, dropped = context.fit(
            msgs, self.cs["budget"], extra,
            self.session.ctx_ratio, self.cs["min_keep"])
        if dropped:
            # rest = history + turn；被裁的只可能在 history 前段，turn 在末尾
            lost = history[:min(dropped, len(history))]
            brief_text = summary.brief(lost)
            if brief_text:
                system_msg["content"] += "\n\n" + brief_text
        est = context.estimate(trimmed, extra, self.session.ctx_ratio)
        self.est = est
        self.dropped = dropped
        self.emit({"type": events.CONTEXT, "tokens": est,
                   "budget": self.cs["budget"], "dropped": dropped,
                   "total": len(msgs) - 1})
        if dropped:
            log(f"上下文超预算，本次省略最早的 {dropped} 条")
        return {"messages": trimmed, "sch": self.sch,
                "est": self.est, "dropped": self.dropped}
