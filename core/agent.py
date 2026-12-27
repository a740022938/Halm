"""Agent 循环：模型决策 → 调工具 → 回灌结果 → 继续。

这里是整个程序唯一的控制流中枢。想改“怎么做任务”（并行工具、失败熔断、
人工审批、子 Agent 分派），改这一个文件，界面不用动。

两个"停下来等人"的通道都在这：
    审批   _ask()       危险操作执行前，界面弹窗问放不放
    提问   _ask_user()  模型主动把选项摆给用户（ask_user 工具）
两者都让执行线程挂起，界面回话后唤醒。超时一律按保守处理。
"""
import concurrent.futures
import json
import threading
import time

from . import (artifacts, config, context, events, handoff, jobs, journal, nudge,
               route, secret, smalltalk, summary, toolnames, tools, verify,
               watchdog)
from .client import LLMClient
from .logging import log, log_exec, problem
from .session import Session
from .tools import registry as treg
from .tools import dispatch

# 提示词模板、消息拼装、记忆/会话摘要——搬家到 agent_prompt（纯函数，不碰 self）。
# 这里保留同名 re-export：测试与脚本一直 `from core.agent import wire_message`，
# 拆分不该让它们改一行。新代码请直接从 core.agent_prompt 取。
from .agent_prompt import (ATTACH_RE, EMPTY_RETRY, SMALL_TMPL, SYSTEM_CHAT_TMPL,
                           SYSTEM_TMPL, _cap_digest, _groups_for,
                           _is_local_endpoint, _local_identity, images_text,
                           jobs_brief, memory_digest, _ui_args, wire_message)

# mixin：`Agent` 只剩循环骨架，四块各自可单独读、单独改（成员名一个没变，
# UI/测试/脚本照旧 `agent._ask(...)`）。
from .agent_dialog import DialogsMixin
from .agent_emit import EmitMixin
from .agent_finish import FinishMixin
from .agent_state import StateMixin


class Agent(DialogsMixin, EmitMixin, StateMixin, FinishMixin):
    def __init__(self, cfg: dict, emit, session: Session = None):
        self.cfg = cfg
        self.emit = emit
        # 工具得先装进 REGISTRY，schemas() 才有东西。界面启动时装过一次，
        # 但脚本 / 测试 / 将来的 CLI 未必记得——漏了这一步的后果很难看：
        # 模型手上 0 个工具，它会老老实实说"我做不到"，看着像模型坏了，
        # 实际是没人给它装手。loader 自带去重，装过就只是空转，兜一次底不亏。
        if not tools.REGISTRY:
            tools.load_all()
        self.client = LLMClient(cfg)
        self.session = session or Session()
        self._stop = False
        dispatch.clear_cache()          # 跨会话不串陈旧的只读结果

        # 人工审批：危险工具执行前挂起，等界面回话
        self._approval_event = threading.Event()
        self._approval = None
        self.approval_timeout = 120      # 没人理就按拒绝处理

        # 模型提问：ask_user 工具执行时挂起，等界面把选择送回来
        self._answer_event = threading.Event()
        self._answer = None
        self._answer_lock = threading.Lock()
        # 目录授权：grant/revoke 待用户确认，界面回话后叫醒
        self._grant_event = threading.Event()
        self._grant = None
        # 待藏清单：配置里真在用的 key。回执出去之前按原样抹掉（不靠格式猜）
        self._secrets = secret.known(self.cfg)
        # 十分钟没人理就当跳过。脚本/无人值守的活等不起这十分钟——
        # 真机验证里模型问一句"要不要保存"，整轮就干等了 617 秒。
        self.answer_timeout = float(self.cfg.get("ask_timeout") or 600)

        self._est = 0                    # 本次请求的估算 token，用来校正比例
        # 撞墙计数：同一组参数（工具名 + 排序后的参数）连续失败几次。
        # 通了就清账；到 handoff.HARD_AT 次不再只给建议，把话说死。
        self._fails = {}

        # 看门狗：按"工具名"计数，参数怎么变都算在同一把刀上。
        # 上面那份 _fails 按参数计数，参数一变就清零——真机上 35B 就是靠
        # 换编号、换路径写法把这个账一直清零，HARD_AT 永远够不着，绕满 20 步。
        self._dog = watchdog.Watchdog()

        # 劝退手：不报错、但原地踏步的那几刀（连看不动手 / 原样重来 / 结果一字不差）。
        # 撞墙那两套只管报错，这一层管"看起来成功其实没往前走"——真机上多出来的
        # 那五六刀，全是这种。
        self._nudge = nudge.Nudge()

        # 收尾自检：这轮落了盘的东西 + 已经被叫回来补过几次
        self._artifacts = []
        self._verifies = 0
        # 本轮成功调过的工具步数（只读查证/远端查询都算）：自检判"一次都没调"用它，
        # 不看产物账——只读工具不进产物账，但不等于没动手。
        self._tool_steps = 0
        # 本轮工具回传的附件图 id（read_file 看图 / 出图 / 截图）：实时推界面，
        # 收尾落进 assistant 消息 images，翻历史时还能还原图卡。
        self._turn_imgs: list[str] = []
        # 工具结果分层留痕：状态 / 一句话摘要 / 产物路径 / 时间戳（不存完整输出）。
        # 复用现有断点账，不另开大存储；跨轮恢复时能回溯每步成败与落点。
        self._trace = []
        # 工具白名单：非空时只向下发名单内的工具（规划轮只给只读工具，
        # 模型想写也没有写工具可调）；None = 不裁剪，全部下发。
        self.tool_allow: set[str] | None = None
        # 全量工具档：True 时跳过懒加载收窄，激活组置 None（全量下发）。
        # 自治执行轮无人值守，不先 enable_group 也能直接调写/命令工具。
        self.tool_full = False
        # 规划轮标志：自治规划轮只交计划文本、不落盘交付物，不走产物收尾自检
        # （否则计划被当成"没干活却说做完了"反复回炉，空转到步数耗尽）。
        self._plan_turn = False
        # 并发跑只读工具时护住的那把锁：撞墙账、看门狗、产物账、界面底账都在
        # 多个线程里动。用 RLock 是因为 _ui_tool 会在已经被护住的段里再拿一次。
        self._lock = threading.RLock()
        self._pname = self._ratio_key()          # "服务商/模型"，比例按它存
        self._pname_raw = config.active(cfg)["name"]
        self.caps = config.model_caps(cfg)
        self.has_tools = bool(self.caps.get("tools", True))
        self.use_session(self.session)

    def stop(self) -> None:
        self._stop = True
        self._approval_event.set()       # 叫醒可能正在等确认的执行流
        self._answer_event.set()         # 也叫醒可能在等选择的
        self._grant_event.set()          # 同样叫醒授权等待流

    def run(self) -> None:
        self._stop = False
        self._fails = {}                    # 撞墙计数按"这一次任务"重算
        self._dog.reset()                   # 看门狗同理：新任务不带旧账
        self._nudge.reset()                 # 劝退手也一样
        self._wall = None                   # 撞到第三面墙的那一组，等这批工具跑完就停
        self._said = ""                     # 这一轮最后那段正文
        self._turn_saved = False            # 这一轮落过 assistant 没有，收尾别重复记
        self._artifacts = []                # 收尾自检要核的产物
        self._turn_imgs = []                # 本轮工具回传图，翻历史要还原
        self._verifies = 0
        self._tool_steps = 0               # 本轮成功工具步数（自检判"没动手"用）
        self._trace = []                    # 工具结果分层留痕（状态/摘要/路径/时间）
        self._plan_steps = []               # 最近一次 update_plan 的步骤（留作断点临时结论）
        self._empty_retries = 0             # 空回已补几次（见 EMPTY_RETRY）
        self._small = False                 # 这一轮是不是寒暄（见 core/smalltalk.py）
        self._open = {}                     # 上一轮"跑满待续"的账（有就在提示里给它接上）
        self._keep_open = False             # 这一轮走满，账要留给下一条「继续」，别销
        self._open_step = 0
        # 这一轮「界面上长什么样」的底账：收工后跟正文一起落进会话，
        # 过一周翻旧会话还能看见调了几个工具、哪个失败、跑了多久。
        self._ui_steps = []
        self._ui_reason = 0
        self._ui_t0 = 0.0                   # 第一个工具开始
        self._ui_t1 = 0.0                   # 最后一个工具结束
        self._pname = self._ratio_key()
        self._pname_raw = config.active(self.cfg)["name"]

        # 这个模型会不会调工具，不看它心情，看配置里怎么标的
        self.caps = config.model_caps(self.cfg)
        self.has_tools = bool(self.caps.get("tools", True))
        # 看图这一项例外：配置里那条账可能是别的档留下的，问一句服务端再定
        # （别名和真 id 是两本账，见 _reconcile_vision）
        self._reconcile_vision()

        max_steps = int(self.cfg.get("max_steps", 8))
        if not self.has_tools:
            max_steps = 1                       # 没工具就没有第两步

        # 寒暄闸：先认来意，再决定进不进工具循环。
        # 一句话招呼被当成活干，根子在"整篇提示词都是给干活写的"——
        # 它照着规矩列计划、开表格、问要不要帮忙，不是它不听话，是我们没给它分路。
        # 这里认出寒暄就换一套极短提示、一个工具表都不发、只走一步（见 core/smalltalk.py）。
        _last_user = next((m for m in reversed(self.session.messages)
                           if m.get("role") == "user"), {}) or {}
        _attach = bool(_last_user.get("images")) or bool(
            ATTACH_RE.search(str(_last_user.get("content") or "")))
        self._small = bool(self.has_tools and smalltalk.is_smalltalk(
            str(_last_user.get("content") or ""), has_attach=_attach))
        if self._small:
            max_steps = 1
            log("这一轮是寒暄，不进工具循环：只回一句话")
        cs = context.settings(self.cfg)

        # 档位建议：按任务难度给倾向，只提示、不自动切（切档由人拍板）。
        # 寒暄和中间档不打扰；偏强 / 偏轻才在状态栏提一句。
        if not self._small:
            _route = route.suggest(str(_last_user.get("content") or ""))
            if _route["tier"] == "strong":
                self.emit({"type": events.STATUS,
                           "text": f"任务偏复杂，建议切到{_route['label']}（当前档不变，可手动切换）"})
            elif _route["tier"] == "cheap":
                self.emit({"type": events.STATUS,
                           "text": f"任务偏简单，可走{_route['label']}省些额度（当前档不变）"})

        # 工具懒加载：先认这轮像什么活（core/presets.py），挂相应的几组，其余挂起，
        # 用到再 enable_group 揽过来。102 件工具的说明书全平铺有 20K token 上下，
        # 占窗口一大截，本地 35B 每轮都要重新预填充——有一截就慢在这里。
        # 配置写 tools.lazy=false 回到全量下发的老样子；tool_full 直接全量放开。
        if not self.has_tools:
            treg.set_deny(())
            treg.set_active(None)
        elif self.tool_full:
            treg.set_deny(())
            treg.set_active(None)
        else:
            treg.set_active(_groups_for(self.cfg, self.session))
        mem_txt = memory_digest(self.session.id, self.cfg)
        nothink = config.no_think(self.cfg)
        lvl = treg.ACCESS

        # schemas / extra / system 三者都必须每步现算：模型中途 enable_group 挂上
        # 一组后，这一步的工具表、预算、以及「还有哪些没挂」那段话全都要跟着变。
        def schemas_now() -> list:
            if self._small:
                return []                   # 寒暄不需要扳手，给了它就想拧
            sch = tools.schemas() if self.has_tools else []
            if self.tool_allow is not None:
                sch = [s for s in sch
                       if s["function"]["name"] in self.tool_allow]
            return sch

        def pending_text() -> str:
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

        def locked_text() -> str:
            """厂房锁：这一轮明说了没有文件/命令/代码工具，省得它硬试。

            实测不加这段，模型会凭习惯连调 list_dir 三次，撞三次 PermissionError
            然后被看门狗硬停，一句正经话都没答上来。
            """
            denied = treg.deny_groups()
            if not denied:
                return ""
            return "\n".join([
                "",
                "## 这一轮厂房上锁（重要）",
                f"- 工具权限里 {', '.join(sorted(denied))} 这几组**这一轮是关着的**："
                "文件、命令行、代码、文档、桌面、流程、定时任务一个都没有。",
                "- 别去调它们，也别想用 enable_group 把它们揽回来——锁是场景级的，揽不动。"
                "调了只会拿到 PermissionError，白烧步数。",
                "- 车间里的事只用 beer 插头那套人话工具（看锅、看该测什么、看能不能出厂、"
                "提申请单、建配方草稿）。手上确实没有的能力，直接说「这个得老板单独开一轮」，"
                "**先把用户问的事用现有工具答完**，别卡在工具上。",
            ])

        def open_text() -> str:
            """上一轮跑满停下的地方，接上。只挂提示词，不进历史——它是一次性前情。"""
            op = self._open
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

        def system_now() -> dict:
            ident = _local_identity()
            if self._small:
                return {"role": "system", "content": SMALL_TMPL}
            text = (SYSTEM_TMPL if self.has_tools else SYSTEM_CHAT_TMPL).format(
                work_dir=tools.WORK_DIR, max_steps=max_steps,
                art_dir=artifacts.dir_of(self.session.id),
                access=treg.ACCESS_LABELS.get(lvl, lvl),
                access_hint=treg.ACCESS_HINTS.get(lvl, ""),
                host=ident["host"], user=ident["user"], home=ident["home"],
                os=ident["os"], engine=ident["engine"],
                memory=mem_txt,
                pending=(pending_text() + locked_text()) if self.has_tools else "")
            # 本机没装这个引擎时，把引擎目录那两行从提示词里摘掉，不留空路径
            if not ident["engine"]:
                text = "\n".join(
                    ln for ln in text.splitlines()
                    if "本机引擎配置/日志目录" not in ln
                    and "引擎相关的配置、预设、日志去这里找" not in ln)
            if self._open:
                text += open_text()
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
            if nothink:
                text += "\n\n/no_think"
            return {"role": "system", "content": text}

        if not self.has_tools:
            self.emit({"type": events.STATUS,
                       "text": f"{config.active(self.cfg)['model']} 不支持工具调用 · 本轮只能纯对话"})
        else:
            n_sch = len(schemas_now())
            n_park = sum(len(v) for v in treg.parked().values())
            if n_park:
                self.emit({"type": events.STATUS,
                           "text": f"工具按需挂载 · 本轮先给 {n_sch} 个，另有 {n_park} 个挂起待唤"})

        # note 是留给用户看的历史证据（自检结论），不回灌模型——
        # 它不是对话内容，塞进上下文只会白烧 token
        history = [m for m in self.session.messages if m.get("role") != "note"]

        # 断点续跑：上次没跑完的那一轮，把已经跑完的工具往返原样接回来。
        # 接回来的都是"已成事实"，不重放——write_file 不会写两遍，run_shell 不会跑两遍。
        pick = self._pickup()
        turn = list(pick.get("turn") or [])     # 本次任务内的工具往返
        step0 = int(pick.get("step") or 0)
        self._resumes = int(pick.get("resumes") or 0)
        self._started = pick.get("started") or time.time()
        if pick:
            self._artifacts = list(pick.get("artifacts") or [])
            self._fails = dict(pick.get("fails") or {})
            self._dog.seed(self._fails)         # 旧账折成"每个工具失败过几次"
            self._verifies = int(pick.get("verifies") or 0)
            self._tool_steps = int(pick.get("tool_steps") or 0)
            self._trace = list(pick.get("trace") or [])
            if step0 >= max_steps:              # 上次卡在上限边上，给它两步收尾
                max_steps = step0 + 2
            line = ("接着上一轮跑满的地方 · " + journal.open_brief(pick)
                    if pick.get("open") else f"接上上次的断点 · {journal.summary(pick)}")
            face = journal.face_brief(pick)
            if face:
                line = line + "\n" + face
            self.session.add_note(line)         # 人和将来的自己都能看见这一轮是接的
            self.emit({"type": events.NOTE, "ok": True, "text": line})

        # 这一轮人到底说了什么：收尾自检用它判断「是不是让干活的活」。
        # 只看历史里最后一条 user（本轮提问），不看往轮。
        # 名字不能叫 _ask——那是审批回调的方法名，覆盖了会让危险工具直接崩。
        self._ask_text = next((m.get("content") or "" for m in reversed(history)
                               if m.get("role") == "user"), "")

        # 这个模型能不能看图，也看配置，别把图硬塞给睁眼瞎的模型白烧 token
        self.can_see = bool(self.caps.get("vision", False))
        n_img = sum(len(m.get("images") or []) for m in history)
        if n_img and not self.can_see:
            self.emit({"type": events.STATUS,
                       "text": f"当前模型不看图 · {n_img} 张附件改用本机 OCR 认字给它读"})

        def wire(m: dict) -> dict:
            return wire_message(m, self.can_see)

        _job_tide = [False]                 # 待播报只取一次：本轮第一步带走

        def job_notes() -> str:
            """后台任务跑完了，把结论说给模型听（界面那条只给人看）。"""
            if _job_tide[0]:
                return ""
            _job_tide[0] = True
            try:
                return jobs_brief(jobs.take_pending())
            except Exception as e:                       # noqa: BLE001
                # 后台活跑完的结论就在这里交给模型；吞掉等于「活干完了没人知道」。
                problem("core.agent.job_notes", e)
                return ""

        def compose() -> list:
            """每次请求前重新拼一遍，顺手按预算裁掉太老的。

            裁的是"这次带什么"，会话文件不动，所以旧内容不会丢。
            工具表也在这里现取——模型上一步可能刚 enable_group 挂了一组，
            这一步的说明书和上下文预算都得跟着变。

            被裁掉的早期消息不直接丢：压成一段阶段小结（目标 / 产物 / 要点），
            追加在主 system 末尾（和前情、自治要求同一位置，不新增第二条 system
            消息，规避各家模板对多 system 的拼接差异），免得长任务中段忘了最初要干什么。
            """
            self._sch = schemas_now()
            extra = len(json.dumps(self._sch, ensure_ascii=False))
            system_msg = system_now()
            _jobs_note = job_notes()
            if _jobs_note:
                # 挂在主 system 末尾，和「阶段小结」同一位置：不新增第二条 system，
                # 也不在结尾硬插一条 user（各家模板对“连续两条 user”处理不一致）。
                # 取走即删，只在第一取到它的那一步生效。
                system_msg["content"] += "\n\n" + _jobs_note
            msgs = [system_msg] + [wire(m) for m in history] + turn
            trimmed, dropped = context.fit(
                msgs, cs["budget"], extra,
                self.session.ctx_ratio, cs["min_keep"])
            if dropped:
                # rest = history + turn；被裁的只可能在 history 前段，turn 在末尾
                lost = history[:min(dropped, len(history))]
                brief_text = summary.brief(lost)
                if brief_text:
                    system_msg["content"] += "\n\n" + brief_text
            est = context.estimate(trimmed, extra, self.session.ctx_ratio)
            self._est = est
            self._dropped = dropped
            self.emit({"type": events.CONTEXT, "tokens": est,
                       "budget": cs["budget"], "dropped": dropped,
                       "total": len(msgs) - 1})
            if dropped:
                log(f"上下文超预算，本次省略最早的 {dropped} 条")
            return trimmed

        treg.ASK_HANDLER = self._ask_user
        treg.PROGRESS = self._on_progress
        said = ""                        # 最后一次模型说的正文，收尾时要看它有没有
        try:
            step = step0
            while step < max_steps:            # 用 while 而不是 for：记账类的刀要把预算还回去
                step += 1
                self._left_steps = max_steps - step + 1      # 含这一步还剩几步
                if self._stop:
                    self._finish("已停止")
                    return

                # 上一轮工具回传的图只给模型看一次，看完就撤——每步都背着
                # 一张截图走，几轮下来 prompt 全被图占满，用户对这个很敏感。
                # 留 _born==step-1 那条：它是上一步刚塞的，这一步正要给它看。
                turn = [m for m in turn
                        if not m.get("_img") or m.get("_born") == step - 1]

                messages = compose()        # 先按预算裁好，再报状态
                self.emit({"type": events.STEP, "index": step, "of": max_steps})
                hint = (f" · 已省略最早 {self._dropped} 条"
                        if getattr(self, "_dropped", 0) else "")
                self.emit({"type": events.STATUS,
                           "text": f"第 {step}/{max_steps} 步 · 推理中{hint}"})

                thinking = self.thinking_on()
                try:
                    text, calls = self.client.stream(
                        messages,
                        self._sch,
                        on_delta=lambda p: self.emit(
                            {"type": events.DELTA, "text": p}),
                        should_stop=lambda: self._stop,
                        on_usage=self._on_usage,
                        thinking=thinking,
                        on_reasoning=lambda p: (
                            self.emit({"type": events.REASONING, "text": p}),
                            setattr(self, "_ui_reason",
                                    getattr(self, "_ui_reason", 0) + len(p))),
                        on_metrics=self._on_metrics,
                    )
                except Exception as e:
                    log(f"模型错误：{e}")
                    self.emit({"type": events.ERROR, "message": str(e)})
                    # 会话里得留一句"为什么断的"，不然翻记录只看到一串工具。
                    try:
                        self.session.add_note(f"这一轮模型调用出错，停在半路：{e}")
                    except Exception:         # noqa: BLE001
                        pass
                    # 照样发 DONE 解锁前端（前端只在 DONE 解锁，漏了手机端一直卡忙）；
                    # 不落 assistant、不销断点账，下次开机还能接着跑。
                    self._abort(f"模型调用出错：{type(e).__name__}")
                    return

                said = text or ""
                self._said = said        # 收尾补记要用：中途停下时它就是最后那段正文

                # 空回：正文一个字没有、也没调工具。多半是生成额度被推理吃光，
                # 或服务回包为空。不直接落空气泡：限次叫回来补一次；补不出就
                # 落一句说明，对话里不留空白。
                if not calls and not said.strip():
                    if self._empty_retries < EMPTY_RETRY:
                        self._empty_retries += 1
                        log("这一轮空回：没出正文也没调工具，叫它再出一次")
                        self.emit({"type": events.STATUS,
                                   "text": "模型这一轮没出正文，补一次"})
                        turn.append({"role": "user",
                                     "content": "你上一条既没返回正文、也没调用任何工具。"
                                     "请直接回答用户的问题；如果是思考把生成额度占满了，"
                                     "把回答压短一些。"})
                        continue
                    text = ("（模型这一轮没返回正文：可能是生成额度被推理占满，"
                            "或服务回包为空。可以重试一次，或把额度调大些。）")
                    said = text
                    self._said = text

                if not calls:
                    if self._small:
                        # 寒暄没有产物，也没有假账可查：直接收尾。
                        # 让自检在这儿插一句"没核实"，只会把一句招呼变成一段报告。
                        self.session.add_assistant(text, ui=self._ui_brief_data(), images=self._turn_imgs or None)
                        self._turn_saved = True
                        self._finish("完成")
                        return
                    if self._plan_turn:
                        # 规划轮只交计划条目，不交付落盘产物：不进产物自检回炉，
                        # 直接把计划落会话收尾，交给自治运行时去转执行轮。
                        self.session.add_assistant(text, ui=self._ui_brief_data(), images=self._turn_imgs or None)
                        self._turn_saved = True
                        self._finish("完成")
                        return
                    # 它准备收尾。先核一遍这轮落盘的东西——不核上就不让它收工，
                    # 免得"写好了"只是它以为写好了（小模型最常见的假账）。
                    v = verify.check(self._artifacts, tools.WORK_DIR, answer=text,
                                     ask=getattr(self, "_ask_text", ""),
                                     tool_steps=self._tool_steps)
                    if not v["ok"] and self._verifies < verify.RETRY:
                        self._verifies += 1
                        log(f"收尾自检没过：{v['bad']}，叫它回来补"
                            f"（第 {self._verifies} 次）")
                        self.emit({"type": events.STATUS,
                                   "text": f"自检没过：{v['brief']}，让它回去补"})
                        turn.append({"role": "user",
                                     "content": verify.retry_text(v)})
                        continue
                    # 先落回答、再落证据：会话里的顺序要和界面上看到的一样
                    #（界面上回答是流式先出现的，提示跟在它后面）
                    self.session.add_assistant(text, ui=self._ui_brief_data(), images=self._turn_imgs or None)
                    self._turn_saved = True          # 已经落了，收尾别再补一条
                    # 结论留在会话里：过一周翻记录，也能看见当时核没核、核出了什么
                    note = verify.note_text(v, exhausted=not v["ok"])
                    if note:
                        self.session.add_note(note)
                        self.emit({"type": events.NOTE, "text": note, "ok": v["ok"]})
                    self._finish("完成" + (f" · 自检 {v['brief']}"
                                          if v["lines"] or v["opaque"] else ""))
                    return

                turn.append(
                    {"role": "assistant", "content": text or None,
                     "tool_calls": calls}
                )

                for group in self._batches(calls):
                    if self._stop:
                        self._finish("已停止")
                        return
                    for c, out, imgs in self._run_group(group, messages):
                        turn.append(
                            {"role": "tool", "tool_call_id": c["id"], "content": out}
                        )
                        if imgs:
                            # 不看图的模型（本地纯文本档）绝对不能塞多模态消息：
                            # llama.cpp 会直接 500「image input is not supported」，
                            # 整轮断在截屏这一步。改走本机 OCR，把图里的字给它。
                            turn.append(self._image_turn(imgs, step) if self.can_see
                                        else self._img_note(imgs, step))
                        # 每跑完一个工具就记一笔：正好在这儿被拔电，回来还能接着走
                        self._save(step, max_steps, turn)
                    if self._stop:
                        self._finish("已停止")
                        return

                # 这一批工具跑完才停：tool_calls 必须配齐 tool 消息，
                # 半路跳出会在会话里留一个"问了没答"的洞，续跑就接不上。
                if self._wall:
                    self._wall_stop()
                    return

                # 记账不算步数：update_plan 只是把计划写给人看，一步活都没干。
                # 真机上它一轮能记四笔账，四步预算就这么没了，最后"活干对了、话没说完"。
                names = {c["function"]["name"] for c in calls}
                if nudge.free_turn(names) and not self._stop:
                    max_steps += 1
                    log(f"这一刀只在记账（{next(iter(names))}），不占步数：上限顺延到 {max_steps}")

            # 跑到上限还没收尾。以前只写状态栏一句话，对话里是一片空白——
            # 上面一串工具流水、下面一行计费，中间什么都没有，看着像两行叠在一起。
            # 现在先让它自己说两三句人话（不带工具、不许推理），说不出来再补说明。
            files = [a["path"] for a in self._artifacts if a.get("path")]
            self._keep_open = True          # 走满不是收工：账留给下一条「继续」
            self._open_step = max_steps
            wrap = ""
            if not said.strip() and not self._stop:
                wrap = self._limit_wrap(compose(), max_steps)
            if wrap:
                self._said = wrap
                self.emit({"type": events.DELTA, "text": "\n\n" + wrap})
            elif not said.strip():
                # 兜底没出正文，才用我们自己这句。先看这一轮有没有真落盘的东西：
                # 有就别说"还没收尾"——产物卡已经躺在下面了，再听一句"没做完"，
                # 用户只会以为它失败了。只认带 path 的产物：run_shell 跑成功也是
                # opaque，拿它当"做完了"就是拿删目录当成产出，骗人。
                if files:
                    tail = (f"\n\n> 跑满 {max_steps} 步。该做的做完了——"
                            f"{len(files)} 个文件已经落盘，只是没来得及总结。"
                            f"说句「继续」我给你收个尾。")
                else:
                    tail = (f"\n\n> 跑满 {max_steps} 步还没收尾，停在这里了。"
                            f"说一句「继续」我就接着跑；这件事太大，也可以拆成两件。")
                self.emit({"type": events.DELTA, "text": tail})
                self._said = tail            # 历史里要跟着这条说明一起落
            self._finish(f"已达步数上限 {max_steps}，停在这里"
                         + (" · 补了一句交代" if wrap else ""))
        finally:
            treg.ASK_HANDLER = None         # 线程收工，别留悬挂的回调
            treg.PROGRESS = None
            treg.set_active(None)           # 懒加载只管这一轮，别带进下一次任务
            treg.set_deny(())               # 厂房锁同理：出了这一轮就放

    # 一条消息里最多同时跑几个只读工具。读文件基本是 I/O 等待，开四个已经
    # 把「翻十个文件」从十步压成三步；再往上加，收益全花在线程和磁盘抖上。
    MAX_PAR = 4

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
        if t.blocked_reason():        # 禁用 / 权限不够：交回单跑那条路原样报错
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
        """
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
                    if not self._confirm_grant(act, str(args.get("path") or ""), call["id"]):
                        out = ("用户拒绝了这次目录授权，名单没有改动。"
                               "可以换个不需要该目录的做法，或等用户在设置里手动放行。")
                        self.emit({"type": events.TOOL_RESULT, "name": name,
                                   "call_id": call["id"], "ok": False, "output": out,
                                   "elapsed": 0.0, "args": args, "kind": "permission"})
                        self._ui_tool(name, args, False, 0.0)
                        return out, []
            res = dispatch.run(name, args, backend=tools.call)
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
                verify.note(self._artifacts, name, args)            # 记下产物，收尾时核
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
