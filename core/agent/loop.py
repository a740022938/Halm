"""Agent 循环：模型决策 → 调工具 → 回灌结果 → 继续。

这里是整个程序唯一的控制流中枢，但只剩骨架：`Agent` 自己只有 `__init__` /
`stop` / `run` 三个方法，其余按职责拆在同一目录下的六件里，成员名一个没改，
UI / 测试 / 脚本照旧 `agent._ask(...)`、`from core.agent import wire_message`：

    core/agent_prompt.py   三套提示词模板、消息拼装、记忆与会话摘要（纯函数，无 self）
    core/turn_prompt.py    TurnScaffold：一轮的 system / schemas / 历史预算装配
    core/agent_tools.py    LoopToolsMixin   工具分批、单次执行、并发锁、密钥遮蔽
    core/agent_state.py    StateMixin       会话落盘、断点续跑、影像口径、记忆候选
    core/agent_dialog.py   DialogsMixin     人工审批 / 模型提问 / 目录授权三处挂起
    core/agent_emit.py     EmitMixin        事件出口：产物卡、计划、进度、用量、回传图
    core/agent_finish.py   FinishMixin      收尾交代、中止解锁、跑满兜底

`run()` 按六段读，每段开头都有注释标着它管什么：

    ①  起手清账    一轮的账本、能力档、界面底账归零
    ②  定预算与分路 步数上限、寒暄闸、档位建议
    ③  挂工具与提示词台 工具懒加载、记忆摘要、TurnScaffold 就位
    ④  取历史与断点  历史裁 note、`_pickup()` 接上一轮、`can_see` 定稿
    ⑤  主循环      compose → stream → 空回补 → 收尾自检 / 跑工具批 → 撞墙停 → 记账顺延
    ⑥  跑满收尾与收口 补一句交代、`finally` 清回调与厂房锁

要改「怎么做任务」先看它落在上面哪一件里，别往这个文件里加新东西——
这里再长回去，这次拆分就白做了。拆分方案与验收口径见 `docs/施工方案-agent拆分.md`。
"""
import threading
import time

from core import (context, grounding, nudge, route, secret, smalltalk, tools, verify,
                  watchdog)
from core.infra import config, events, journal
from core.client import LLMClient
from core.infra.logging import log
from core.session import Session
from core.tools._framework import registry as treg
from core.tools._framework import dispatch

# 提示词模板、消息拼装、记忆/会话摘要——搬家到 agent_prompt（纯函数，不碰 self）。
# 这里保留同名 re-export：测试与脚本一直 `from core.agent import wire_message`，
# 拆分不该让它们改一行。新代码请直接从 core.agent.prompt 取。
from core.agent.prompt import (ATTACH_RE, EMPTY_RETRY, SMALL_TMPL, SYSTEM_CHAT_TMPL,
                           SYSTEM_TMPL, _cap_digest, _groups_for,
                           _is_local_endpoint, _local_identity, images_text,
                           jobs_brief, memory_digest, plan_groups, _ui_args,
                           wire_message)

# mixin：`Agent` 只剩循环骨架，四块各自可单独读、单独改（成员名一个没变，
# UI/测试/脚本照旧 `agent._ask(...)`）。
from core.agent.dialog import DialogsMixin
from core.agent.emit import EmitMixin
from core.agent.finish import FinishMixin
from core.agent.state import StateMixin
from core.agent.tools import LoopToolsMixin
from core.agent.turn_prompt import TurnScaffold


class Agent(DialogsMixin, EmitMixin, StateMixin, FinishMixin,
            LoopToolsMixin):
    """一轮任务的执行者：拿着配置与会话跑 `run()`，事件全从 `emit` 出去。

    自身只留三件：`__init__`（装客户端 / 会话 / 几对挂起事件）、`stop()`
    （外部叫停并叫醒所有等待流）、`run()`（主循环）。其余能力都来自下面
    五个 mixin，分工见模块头部那张表。
    """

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
        # 会话写占用用的身份：一个进程里可能有桌面、手机两套 Agent，
        # 靠这个区分「这条会话是谁在写」（见 store.claim / phone.remote._fork_session）。
        self._owner = f"agent-{id(self):x}"
        self._claim_sid = ""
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
        # 无人值守标记：自治 Runtime 跑轮期间为 True（屏幕前没人点确认框），
        # 只影响 _need_confirm 的口径，**不写 cfg**——跑过一次自治任务就把全局
        # confirm_danger 永久关掉的那条老路已经堵死（见 core.autonomous.runtime）。
        self.unattended = False
        # 本轮步长上限的实例级覆盖：自治轮按 autonomous.max_steps 走这里，
        # None 表示照 cfg 的普通聊天口径（8 步）。同样不写 cfg。
        self.step_limit: int | None = None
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

    def run(self, ctx=None) -> None:
        # 这一轮的身份与状态（S7h）：TurnBroker 传下来的 ctx 带着 sid / turn_id /
        # perm / origin；直接 `agent.run()`（脚本、老调用方）就现造一份。
        # 从这一刀起，工具表状态与两个回调**不再写进 registry 模块全局**，而是
        # 挂在这份 ctx 上、经 `treg.bind()` 绑到本轮线程（工具跑在 dispatch 的
        # 子线程里，子线程会再绑一次）。所以桌面在跑、手机进来改档，两边互不影响。
        from core.runtime.context import TurnContext
        ctx = ctx if ctx is not None else TurnContext.make(
            getattr(self.session, "id", ""), perm=treg.perm(), origin="desktop")
        self._ctx = ctx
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
        # 自治轮的单轮步长走实例字段（Runtime 每轮置、跑完清），不写 cfg：
        # cfg 是桌面/手机共用的那一整块，写进去等于把普通聊天的 8 步也改成 99。
        if getattr(self, "step_limit", None):
            max_steps = int(self.step_limit)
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

        # S10-17 托管检索：这一问要是「外部事实」，由壳替它查好再让它开口。
        # 判、抽词、检索三步都在壳里（core/grounding.py）——上一场它自己抽词，
        # 押到「Qwen3-30B-A3B」上，于是有理有据地答错。查不到也照样进提示词，
        # 只是明写「没查到」，逼它说不知道而不是补编。
        self._ground = {}
        if not self._small:
            # 抽词时把最近两轮原文一起给它：用户常说「它」「那个引擎」，
            # 实体只在上文里，光看当前这句会抽出「的引擎 最新版本」这种空词。
            # 注意 messages 里夹着 note，取「最近的 user/assistant」而不是最后两条，
            # 否则上下文被一条 note 顶掉，等于没给。
            _hist = [m for m in (self.session.messages or [])
                     if m.get("role") in ("user", "assistant")]
            _cur = str(_last_user.get("content") or "")
            if _hist and str(_hist[-1].get("content") or "") == _cur:
                _hist = _hist[:-1]
            _ctx = " ".join(str(m.get("content") or "")[:300] for m in _hist[-2:])
            _gp = grounding.plan(_cur, _ctx)
            if _gp.get("on"):
                self.emit({"type": events.STATUS,
                           "text": f"这一问要外部事实 · 替你查「{_gp.get('query') or ''}」…"})
                _gp = grounding.fetch(_gp, self.cfg)
                self._ground = _gp
                self.emit({"type": events.STATUS, "text": grounding.brief(_gp)})
                log("托管检索：" + grounding.brief(_gp))

        # 工具懒加载：先认这轮像什么活（core/presets.py），挂相应的几组，其余挂起，
        # 用到再 enable_group 揽过来。102 件工具的说明书全平铺有 20K token 上下，
        # 占窗口一大截，本地 35B 每轮都要重新预填充——有一截就慢在这里。
        # 配置写 tools.lazy=false 回到全量下发的老样子；tool_full 直接全量放开。
        if not self.has_tools:
            self._ctx = self._ctx.with_tools(disabled=treg.cur_disabled(),
                                             active_groups=None, deny_groups=())
        elif self.tool_full:
            self._ctx = self._ctx.with_tools(disabled=treg.cur_disabled(),
                                             active_groups=None, deny_groups=())
        else:
            groups, deny = plan_groups(self.cfg, self.session)
            self._ctx = self._ctx.with_tools(
                disabled=treg.cur_disabled(), active_groups=groups,
                deny_groups=deny)
        mem_txt = memory_digest(self.session.id, self.cfg)
        nothink = config.no_think(self.cfg)
        lvl = treg.ACCESS

        # 拼提示词那几件事（三套模板、四段前情、预算裁剪、阶段小结）搬家到
        # core/turn_prompt.py 的 TurnScaffold：这里只留「什么时候问它、什么时候收工」。
        # 提示词正文一字未改，搬家前后用 work/prompt_probe.py 抓真实请求对过账。
        sc = TurnScaffold(emit=self.emit, session=self.session, small=self._small,
                          has_tools=self.has_tools, tool_allow=self.tool_allow,
                          max_steps=max_steps, mem_txt=mem_txt, cs=cs,
                          nothink=nothink, lvl=lvl, cfg=self.cfg,
                          ground=(grounding.block(self._ground) if self._ground else ""))


        if not self.has_tools:
            self.emit({"type": events.STATUS,
                       "text": f"{config.active(self.cfg)['model']} 不支持工具调用 · 本轮只能纯对话"})
        else:
            n_sch = len(sc.schemas())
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


        # 两个回调也挂在 ctx 上（S7h）：无人值守 / 手机那一轮自己带着自己的；
        # 不再往 registry 全局上写，收工时也不用"记得清掉"。
        self._ctx = self._ctx.with_hooks(ask=self._ask_user, progress=self._on_progress)
        said = ""                        # 最后一次模型说的正文，收尾时要看它有没有
        _binder = treg.bind(self._ctx)   # 本线程按这一轮的状态跑（子线程见 dispatch）
        _binder.__enter__()
        # 事件同时发一份到总线（S7i）：轨迹不再只属于「传 emit 给我的人」。
        # 桌面、手机、以后的面板页谁想看谁订阅；这一轮原来的回调照旧收，行为不变。
        _out_emit = self.emit
        _sid = getattr(self.session, "id", "")
        _turn_id = self._ctx.turn_id

        def _tee(ev: dict):
            from core.runtime import BUS
            try:
                BUS.publish({**ev, "sid": _sid, "turn_id": _turn_id})
            except Exception:            # noqa: BLE001  总线故障不许影响对话
                pass                     # silent-ok: 总线上只是「旁听者」，发不出去也不该让这一轮对话停摆；订阅方自己的异常由 Bus.errors() 记账
            return _out_emit(ev)

        self.emit = _tee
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

                plan = sc.compose(history, turn, max_steps=max_steps,
                                  can_see=self.can_see, open_=self._open)
                self._sch, self._est = plan["sch"], plan["est"]
                self._dropped = plan["dropped"]
                messages = plan["messages"]      # 先按预算裁好，再报状态
                self.emit({"type": events.STEP, "index": step, "of": max_steps})
                hint = (f" · 已省略最早 {self._dropped} 条"
                        if getattr(self, "_dropped", 0) else "")
                self.emit({"type": events.STATUS,
                           "text": f"第 {step}/{max_steps} 步 · 推理中{hint}"})

                # 传档位而不是折好的三态：低 / 中 / 高 要落到 reasoning_effort 上，
                # 在 client 里折成布尔就取不回来了。
                thinking = self.thinking_mode()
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
                                     tool_steps=self._tool_steps,
                                     grounded=bool((self._ground or {}).get("ok")))
                    if not v["ok"] and self._verifies < verify.RETRY:
                        self._verifies += 1
                        log(f"收尾自检没过：{v['bad']}，叫它回来补"
                            f"（第 {self._verifies} 次）")
                        self.emit({"type": events.STATUS,
                                   "text": f"自检没过：{v['brief']}，让它回去补"})
                        turn.append({"role": "user",
                                     "content": verify.retry_text(v)})
                        continue
                    # 参考来源由代码附上（S10-17）：模型只写 [1][2] 编号，URL 它编不出来。
                    # 放在自检之后、落盘之前——自检看的是它的原话，来源是壳加的事实。
                    # 三档由 grounding.attach 判（引了 → 完整来源；没引但对得上 →
                    # 「系统检索结果（未经它逐句标注）」；对不上 → 一条都不附）。
                    _src, _kind = grounding.attach(self._ground or {}, text)
                    if _src:
                        text = text + _src
                        self._said = text
                        self.emit({"type": events.DELTA, "text": _src})
                        if _kind == "uncited":
                            log("托管检索：它没标编号，按相关性附了来源（已注明未经逐句引用）")
                    elif (self._ground or {}).get("ok"):
                        log("托管检索：资料与回答对不上（或它没用资料），本次不附来源")
                    else:
                        # 壳没查到、它自己抓过页面时，把**它这轮真打开过的地址**列出来。
                        # 这是工具账本上的事实，不是替它背书；否则「我刚核实过」这句话
                        # 用户依然无从核对（真机第三例就是这样：说核实过、底下什么都没有）。
                        _own = []
                        for _st in (self._ui_steps or []):
                            _u = (_st.get("args") or {}).get("url")
                            if isinstance(_u, str) and _u.startswith("http") and _u not in _own:
                                _own.append(_u)
                        if _own:
                            _blk = ("\n\n它这轮自己打开过：\n"
                                    + "\n".join(f"{i}. {u}" for i, u in enumerate(_own[:3], 1)))
                            text = text + _blk
                            self._said = text
                            self.emit({"type": events.DELTA, "text": _blk})
                            log(f"托管检索没有可用资料，附上它自己打开过的 {len(_own[:3])} 个地址")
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
                wrap = self._limit_wrap(sc.compose(history, turn, max_steps=max_steps,
                                        can_see=self.can_see,
                                        open_=self._open)["messages"], max_steps)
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
            # 这一轮的状态与回调都随 ctx 走，退出时只要解绑：进程级默认值一个没动，
            # 下一个 turn 进来看到的就是干净的默认（不再需要"手动清回 None"）。
            self.emit = _out_emit
            _binder.__exit__(None, None, None)
