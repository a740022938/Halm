"""顶栏 / 状态条 / 运行信息 / 任务面板同步。

灯答「能不能发消息」，中间行答「这一轮跑到哪」；运行信息面板退休但对象留着，
方法照常写。任务面板只在任务表 / 流程目录指纹变了才重建。

**底栏那一行说「此刻在做什么」，不摆配置快照**（#45）。以前是
`D:\agent-work · 标准权限 · 可用工具 104` —— 三样都是打开那一刻就定了的静态值，
占着屏幕上最贵的一行却不随时间动一下；用户的原话是「这里要去除，没任何作用」。
现在它是活动行：待命 / 思考中 1.2s / 正在调用 read_file / 生成中 128 tok · 12 tok/s /
出错 · 上下文不够。工作目录、权限、工具数收进 tooltip（要用的人悬停就看得到）。
"""
from core import flows, jobs, ocr, think, tools
from core.infra import config
from ui.theme import theme

from ui.shell.controls import _tiny

# 报错压成半句：底栏就 30 来个字的位置，一整段栈会把这一行撑成两条（#45）。
_BRIEF = (
    ("上下文", "上下文不够"),
    ("context size", "上下文不够"),
    ("exceed_context", "上下文不够"),
    ("401", "Key 不对"),
    ("402", "余额不足"),
    ("404", "模型名或地址不对"),
    ("429", "请求太频，等一会儿"),
    ("timeout", "超时，模型没回话"),
    ("超时", "超时，模型没回话"),
    ("connection refused", "那头没起服务"),
    ("拒绝", "那头没起服务"),
    ("没有配置接口地址", "还没配接口地址"),
)


def brief_error(msg) -> str:
    """把一条报错压成底栏能放下的半句；认不出来的截前 26 字。"""
    text = str(msg or "").strip()
    if not text:
        return "原因见对话"
    first = text.splitlines()[0].strip()
    low = first.lower()
    for key, say in _BRIEF:
        if key.lower() in low:
            return say
    return first[:26] + ("…" if len(first) > 26 else "")



def _engine_of(act: dict) -> str:
    """本地那一侧「现在在跑的是什么引擎」（#46）。

    这里以前显示 `qwen4` —— 那是**发给端点的 model 参数**，不是引擎名。
    引擎名登记在 provider 的 `label` 上（默认 `本地 llama.cpp`）：把「本地」
    这个前缀剥掉就是它。将来接第二个本地引擎，只要它的 label 也按
    「本地 <引擎>」写，这里不用改。取不到就退回 llama.cpp —— 壳目前的本地
    端点只对接它，写错也错不到哪去。
    """
    label = str((act or {}).get("label") or "").strip()
    for pre in ("本地 ", "本地"):
        if label.startswith(pre):
            tail = label[len(pre):].strip()
            if tail:
                return tail
    return "llama.cpp"


class StatusMixin:
    # ---------- 控制条 / 顶栏 ----------

    def _sync_bar(self) -> None:
        """配置变了（比如换了服务商）就把控制条和顶栏对齐，别让界面骗人。"""
        if not hasattr(self, "think_box"):
            return
        # 软关思考（no_think）：这家每一步都在 system 里挂 /no_think，思考下拉说了不算。
        # 不置灰的话，用户选「开」、控件亮着、模型照样不推理——界面就成了假账。
        hard_off = config.no_think(self.cfg)
        # 本机引擎走模板变量（chat_template_kwargs），它认这个开关——不能因为
        # providers.local.thinking 那个能力位是 False 就把下拉整个禁掉。
        # 以前这里只看了能力位，本地档下拉直接是灰的，点都点不动。
        # 认 reasoning_effort 的模型额外给 低/中/高，那也算「支持思考」。
        effort = bool(config.model_caps(self.cfg).get("effort"))
        supported = (self._is_local(self._active())
                     or bool(self._active().get("thinking")) or effort) and not hard_off

        # 档位集合跟模型能力走：换到认 effort 的模型才多出 低/中/高，
        # 换回来就收回三档。只在集合真变了的时候重建控件，不然每刷新一次
        # 就 clear + addItem，用户正拉着下拉会被打断。
        if getattr(self.think_box, "_effort", None) != effort:
            self.think_box.blockSignals(True)
            self.think_box.clear()
            for key, name in think.items(effort):
                self.think_box.addItem(f"思考 · {name}", key)
            self.think_box._effort = effort
            self.think_box.blockSignals(False)

        key = think.tier_of(self.cfg)
        if self.think_box.findData(key) < 0:
            # 老档位落在新模型上：能说多细的说不出来了，语义上仍有「开」这个意思
            key = think.ONOFF_TIER if think.wants_think(key) else "off"
        if self.think_box.findData(key) < 0:
            key = "auto"

        self.think_box.blockSignals(True)
        self.think_box.setCurrentIndex(max(0, self.think_box.findData(key)))
        self.think_box.blockSignals(False)
        self.think_box.setEnabled(supported)
        if hard_off:
            self.think_box.setToolTip(
                "这家服务商配了 no_think：system 末尾挂 /no_think，思考已被关掉。\n"
                "Qwen3 默认先写一大段推理再动手，Agent 每步都在等；实测关掉快四倍、"
                "工具调用还更干净。\n想恢复：设置里去掉这家的 no_think")
        elif supported and effort:
            self.think_box.setToolTip(
                "关闭：直接答，最快\n"
                "自动：不发参数，交给模型自己判断\n"
                "低 / 中 / 高：先推理再答，越高想得越细，也越费额度\n"
                "（低 / 中 / 高 要模型认 reasoning_effort，本模型认）")
        elif supported:
            self.think_box.setToolTip(
                "开：先推理再回答，过程显示在回复上方\n"
                "关：直接答，最快\n"
                "自动：不发参数，交给模型自己判断\n"
                "（这个模型只认开关，认不出 低/中/高）")
        else:
            self.think_box.setToolTip(
                f"{self._active()['label']} 不支持 thinking 参数，换到支持的服务商才有用")

        self.access_box.blockSignals(True)
        self.access_box.setCurrentIndex(
            max(0, self.access_box.findData(self.cfg.get("access") or "standard")))
        self.access_box.blockSignals(False)

        # 不支持工具的模型，输入框就先说实话，别让用户白等
        caps = config.model_caps(self.cfg)
        if hasattr(self, "input"):
            self.input.setPlaceholderText(
                "这个模型不支持工具调用，只能纯对话 · Enter 发送" if not caps.get("tools")
                else "描述任务，Enter 发送 · Shift+Enter 换行 · 拖文件进来也行")

        self._sync_topbar()

    def _sync_topbar(self) -> None:
        """顶栏那个灯和模型名，全窗口只有这一处改。

        灯答「现在能不能发消息」，中间那行答「这一轮跑到哪」。两件事分开写，
        因为合成一句之后，「它在思考」和「它坏了」在屏幕上长得一模一样。
        """
        if not hasattr(self, "topbar"):
            return
        act = self._active()
        local = self._is_local(act)
        if local:
            # #46：本地这一侧写「在跑的引擎」，不写请求别名。
            # `model`（qwen4）是发给端点的参数，写它等于让顶栏说一件没发生的事；
            # `display` 是云端那套换模型用的，对本地也不适用。
            name = _engine_of(act)
        else:
            name = _tiny(act["model"]) or "（没配模型）"
            # 可选显示名：offering 上写的 model 是要发出去的参数，但顶栏该说人话。
            # 配了 display 就原样上屏，不配就照旧用 model 的短名。
            shown = str(act.get("display") or "").strip()
            if shown:
                name = shown
        self.topbar.set_model(
            f"{name} · {'本地' if local else '云端'}",
            f"{act['label']}\n{act['model'] or '（没配模型）'}\n{act['base_url']}\n"
            "点一下换端点 / 换模型")
        state, tip = self._lamp_for(act)
        self.topbar.set_lamp(state, tip)

    def _lamp_for(self, act: dict):
        """这个灯到底能说什么——说不了的就别说。

        本地：真探端口（`engine.health`），绿/黄/灰/红都是实测。
        云端：探活要花钱，而且云端没有「启动中」这个过程，所以只报**上一次调用**的
              结果，并在 tooltip 里写明是上次的——不装作实时。

        本地灯不亮时只报事实（连不上 / 在加载），不承诺"我能帮你起"：
        启停不归这个程序管，灯只管说实话。
        """
        if not self._is_local(act):
            # 没填 Key 的云端不是「不知道通不通」，是「根本发不出去」。
            # 以前这里只报上一次调用的结果，从没调过就说"不知道通不通"——
            # 灯是灰的、话是含糊的，用户点发送才撞 401。
            if not str(act.get("api_key") or "").strip():
                return "error", (f"{act['label']}：还没填 API Key\n"
                                 "发消息会直接 401，先去设置里填上")
            last = getattr(self, "_last_call", None)
            if not last:
                return "down", (f"{act['label']}：还没调用过，不知道通不通\n"
                                "（云端不主动探活，每探一次都要钱）")
            ok, when, why = last
            return ("ok" if ok else "error",
                    f"{act['label']}：上次调用{'成功' if ok else '失败'}于 {when}"
                    + (f"\n{why}" if why else ""))
        h = getattr(self, "_health", None)
        if not h:
            return "down", "本地端口还没探过（每 5 秒探一次）"
        st = h.get("state")
        return ({"ok": "ok", "loading": "loading", "error": "error"}.get(st, "down"),
                h.get("detail") or "")

    def _show_step(self, text: str) -> None:
        """顶栏中间那行：这一轮跑到哪。和底部状态栏同一句话，只是放进视线里。"""
        if hasattr(self, "topbar"):
            self.topbar.set_step(text or "")

    # ---------- 底栏活动行（#45） ----------

    def _set_activity(self, kind: str, **kw) -> None:
        """底栏一行只回答「程序此刻在做什么」。

        kind：idle 待命 / thinking 思考中 / tool 正在调用 / gen 生成中 /
              progress 工具报的进度 / note 一句话结果 / error 出错。
        `thinking` 与 `gen` 带起始时刻，秒表自己走——所以「思考中」不是一句话，
        是**真的在动**（用户的原话：只要能感知它活着就行）。
        """
        import time
        self._act = {"kind": kind, "at": time.monotonic(), **kw}
        if kind in ("thinking", "gen"):
            self._act_timer_start()
        self.status.setToolTip(self._status_tip())
        self._paint_activity()

    def _paint_activity(self) -> None:
        import time
        a = getattr(self, "_act", None) or {}
        k = a.get("kind") or "idle"
        if k == "thinking":
            text = f"思考中 {time.monotonic() - float(a.get('at') or 0):.1f}s"
        elif k == "tool":
            text = f"正在调用 {a.get('name') or '工具'}"
        elif k == "gen":
            tok = int(a.get("tok") or 0)
            tps = float(a.get("tps") or 0)
            text = f"生成中 {tok} tok" + (f" · {tps:.0f} tok/s" if tps else "")
            if not tok:                # 刚开头还没数到字：至少让秒表在走
                text = f"生成中 {time.monotonic() - float(a.get('at') or 0):.1f}s"
        elif k == "progress":
            text = a.get("text") or "进行中…"
        elif k == "note":
            text = a.get("text") or ""
        elif k == "error":
            text = f"出错 · {a.get('why') or '原因见对话'}"
        else:
            text = "待命"
        self.status.setText(text)

    def _act_timer_start(self) -> None:
        """秒表：200ms 刷一次就够看（一秒 5 帧，肉眼是连续的），CPU 也吃得起。"""
        from PySide6.QtCore import QTimer
        t = getattr(self, "_act_timer", None)
        if t is None:
            t = QTimer(self)
            t.timeout.connect(self._paint_activity)
            self._act_timer = t
        if not t.isActive():
            t.start(200)

    def _status_tip(self) -> str:
        """底栏的 tooltip：原来摆在那一行上的静态值挪到这儿（要查的人悬停就看）。"""
        p = self._active() if hasattr(self, "_active") else {}
        caps = config.model_caps(self.cfg)
        usable = len(tools.schemas()) if caps.get("tools") else 0
        bad = sum(len(v) for v in (getattr(self, "load_errors", None) or {}).values())
        acc = self.access_box.currentText() if hasattr(self, "access_box") else ""
        lines = [f"工作目录：{tools.WORK_DIR}",
                 f"权限档：{acc or '标准'}",
                 f"可用工具：{usable}" + ("（该模型不能调工具）" if not caps.get("tools") else ""),
                 f"模型：{(p or {}).get('label') or ''} {(p or {}).get('model') or ''}".strip()]
        if bad:
            lines.append(f"{bad} 个工具加载失败")
        return "\n".join([x for x in lines if x.strip("： ")])


    # ---------- 状态条 / 运行信息 ----------

    def _refresh_status(self) -> None:
        # 底栏不再写「工作目录 · 权限 · 工具数」（#45）：那三样是打开就定了的静态快照，
        # 占着最贵的一行却从不随时间动。现在这一行由活动状态驱动，静态值进 tooltip。
        self._paint_activity()
        self.status.setToolTip(self._status_tip())
        self._update_info()
        self._sync_topbar()

    def _update_info(self) -> None:
        if not hasattr(self, "info"):
            return
        p = self._active()
        caps = config.model_caps(self.cfg)
        u = self.ctl.session.usage or {}
        total = int(u.get("total") or 0)
        token = ("—" if not total else
                 f"{total:,}（入 {int(u.get('prompt') or 0):,} / "
                 f"出 {int(u.get('completion') or 0):,}）")
        if caps.get("tools"):
            tool_txt = f"{len(tools.schemas())} 可用 / {len(tools.REGISTRY)} 注册"
        else:
            tool_txt = "不可用（该模型不支持工具调用）"
        self.info.update_info({
            "模型": self._model_text(),
            "服务端": self._served_text(),
            "工作目录": str(tools.WORK_DIR),
            "认字": ocr.status(),
            "消息": f"{len(self.ctl.session_messages())} 条",
            "Token": token,
            "上下文": self._ctx_text(),
            "工具": tool_txt,
            "任务": self._jobs_text(),
            "配色": "深色" if theme.scheme() == "dark" else "浅色",
        })

    def _jobs_text(self) -> str:
        """运行信息里那行「任务」：几个开着、共几个。"""
        try:
            items = jobs.load()
        except Exception:                        # noqa: BLE001  面板不该为它报错
            return "—"
        if not items:
            return "无"
        on = [j for j in items if j.get("enabled")]
        return f"{len(on)} 个开着 / 共 {len(items)}"

    def _on_job_done(self, kind: str, title: str, text: str) -> None:
        """后台任务有结果——插一条提示进对话（不进上下文，不烧 token）。"""
        head = {"flow": "⏰", "watch": "👀", "run": "✅", "fail": "⚠️",
                "remind": "🔔"}.get(kind, "·")
        # 日志第一行是 `$ 命令` 的回显，命令在发起的那个气泡里已经有了，
        # 通知里再占一行只会把真正的输出挤掉。
        lines = [ln for ln in (text or "").strip().splitlines()
                 if ln.strip() and not ln.lstrip().startswith("$ ")]
        if kind == "run":
            # 命令输出是「开头是过程、结尾是结论」：编译结果、安装成功与否、脚本最后一行
            # 都压在最后几行，取开头等于把最有用的信息扔掉。
            keep = lines[-4:]
        elif kind == "fail":
            keep = [ln for ln in lines if "✗" in ln][:3] or lines[-3:]
        else:
            keep = lines[:2] + ([lines[-1]] if len(lines) > 2 else [])
        body = "\n".join(keep[:5]) or "（没有输出）"
        # 跑成了就用正常字色（左边一道竖线标出来），红色只留给真出事
        self.chat.append_notice(f"{head} {title}\n{body}", ok=(kind != "fail"))
        self._push_notification(kind, title, body)
        self._poll_tasks()
        self._update_info()

    # ---------- 任务面板 ----------

    def _task_stamp_now(self):
        """任务表 + 流程目录的指纹：文件不动就不重建控件。"""
        try:
            a = jobs.FILE.stat().st_mtime_ns if jobs.FILE.is_file() else 0
        except OSError:
            a = 0
        try:
            meta = [p.stat().st_mtime_ns for p in flows.DIR.glob("*.json")]
        except OSError:
            meta = []
        return (a, sum(meta), len(meta))

    def _poll_tasks(self) -> None:
        sig = self._task_stamp_now()
        if sig == self._task_stamp:
            return
        self._task_stamp = sig
        self.task_list.reload()
        self._sync_task_badge()
        self._update_info()

    def _on_tasks_changed(self) -> None:
        """面板上点了开关/删/跑一次——它自己已经刷过，我这边同步账目。"""
        self._task_stamp = self._task_stamp_now()
        self._sync_task_badge()
        self._update_info()

    def _sync_task_badge(self) -> None:
        try:
            items = jobs.load()
        except Exception:                          # noqa: BLE001
            items = []
        on = len([j for j in items if j.get("enabled")])
        # 角标只放一件「一眼就知道走到哪」的事：有计划就看第几步（2/4），
        # 没计划才退回任务数。两样都放会跟下面任务面板那句「2 个任务开着」重复。
        prog = ""
        try:
            prog = self.plan.progress_text()
        except Exception:                          # noqa: BLE001  面板还没搭好
            prog = ""
        self.progress_panel.set_badge(prog or (f"{on} 个开着" if items else ""))

    def _ctx_text(self) -> str:
        """上次请求实际带了多大的上下文，以及裁了几条。"""
        c = self._ctx or {}
        tokens, budget = c.get("tokens") or 0, c.get("budget") or 0
        if not tokens or not budget:
            return "—"
        pct = 100 * tokens / budget
        txt = f"{tokens / 1000:.1f}K / {budget / 1000:.0f}K（{pct:.0f}%）"
        if c.get("dropped"):
            txt += f"\n省略最早 {c['dropped']}/{c.get('total', 0)} 条"
        return txt
