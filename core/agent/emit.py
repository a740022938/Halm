"""产物卡、界面底账、图喂：Agent 往界面「摆东西」的那一半。

界面看到的每样东西都过这里：产物卡（谁落了文件）、底账（这轮用了哪些工具）、
进度与用量（实时数字）、图（模型要看的那几张）。全是单向推送，
不参与循环判断，出事也只影响「显示得准不准」。

本文件不得 import core.agent（会成环）。
"""
import json
import time

from core import artifacts, context, tools
from core.infra import events
from core.agent.prompt import _ui_args, images_text
from core.infra.logging import log, problem


class EmitMixin:
    def _emit_artifact(self, name: str, args: dict) -> None:
        """记下这一轮落盘的产物，等收尾时统一下发。

        为什么不当场发：工具一跑完事件就到了，可模型的话还没写出来，卡片会抢在
        「写好了」前面，读起来像倒着放。攒到 _finish 一次发，顺序永远是
        「回答 → 给你看东西」。中途想看进度，右侧工具卡片里有。

        路径先过 tools.resolve：越界或文件不在就不记。卡片必须点得开，
        点不开的卡只是噪音。落盘这件事另由 verify 核，这里只管「让人看见」。
        """
        key = self.ARTIFACT_ARGS.get(name)
        if not key:
            return
        raw = ""
        for k in (key if isinstance(key, tuple) else (key,)):
            raw = str((args or {}).get(k) or "").strip()
            if raw:
                break
        if not raw:
            return
        try:
            p = tools.resolve(raw)
            size = p.stat().st_size
        except Exception as e:                # noqa: BLE001
            # 这一处决定「这一轮的产出要不要挂成卡片」；静默 return 就是卡片凭空不见。
            problem("core.agent.emit._emit_artifact", e)
            return
        if not p.is_file():
            return
        self.__dict__.setdefault("_out_cards", []).append(
            {"type": events.ARTIFACT, "path": str(p), "name": p.name,
             "size": size, "tool": name, "kind": artifacts.kind_of(p)})

    def _emit_marked(self, out: str) -> None:
        """工具在回执里用 __ART__ 报的产物，也记成卡。

        和 _emit_artifact 一样攒到 _finish 再发，顺序仍然是「回答 → 给你看东西」。
        """
        for a in artifacts.pick(out):
            a["type"] = events.ARTIFACT
            self.__dict__.setdefault("_out_cards", []).append(a)
            # 标记行产物同样进产物账：这类路径由工具自己算出来（如打包出的 exe），
            # 不在入参里，verify.note 从 args 推不出来；不收进来自治跨轮合并就丢了。
            path = a.get("path")
            arts = getattr(self, "_artifacts", None)
            if arts is not None and path and not any(x.get("path") == path for x in arts):
                arts.append({"tool": "marked", "path": path, "name": a.get("name")})

    def _unwrap_plan(self, out: str) -> str:
        """工具用 {"__plan__":…, "text":…} 申报计划时：结构转事件，文本回灌模型。

        约定比在 agent 里硬编码工具名干净——以后任何工具想往界面上推结构，
        照这个形状返回就行。
        """
        if not out.startswith('{"__plan__"'):
            return out
        try:
            obj = json.loads(out)
            plan = obj["__plan__"]
        except Exception:
            return out
        self.emit({"type": events.PLAN, **plan})
        # 留存最近计划步骤：断点账的 scratch 从中取进行中 / 待办要点，
        # 只留短文本与状态，不堆整条工具回执。
        try:
            self._plan_steps = list(plan.get("steps") or [])
        except Exception:
            self._plan_steps = []
        return obj.get("text") or "计划已更新"

    def _ui_tool(self, name: str, args: dict, ok: bool, elapsed: float) -> None:
        """记一笔「这一轮调过什么」。只留在内存，收工时跟正文一起落盘。

        参数**必须裁**：write_file 的 content 动辄几千字，整段存进会话，
        一个会话几百 KB，列表都加载不动。界面那行本来就只显示一行摘要，
        留前几个短值够了。
        """
        steps = getattr(self, "_ui_steps", None)
        if steps is None:
            return
        secs = round(float(elapsed or 0.0), 2)
        now = time.time()
        with self._guard:            # 并发跑时这一笔可能同时来，别把起止时间算串
            steps.append({"name": name, "args": _ui_args(args),
                          "ok": bool(ok), "secs": secs})
            if not getattr(self, "_ui_t0", 0.0):
                self._ui_t0 = now - secs
            self._ui_t1 = max(getattr(self, "_ui_t1", 0.0), now)

    def _ui_brief_data(self):
        """打包给 session.add_assistant。没调过工具也没计过账也没出产物就返回 None。"""
        steps = getattr(self, "_ui_steps", None) or []
        m = getattr(self, "_last_metrics", None) or {}
        # 产物也存一份：不然重开旧会话，昨天做的配音和视频一张卡都不剩，
        # 只剩正文里一句「产物：D:\...」，得自己去文件夹里翻。
        arts = [{"path": a.get("path"), "name": a.get("name"),
                 "size": int(a.get("size") or 0), "kind": a.get("kind") or ""}
                for a in (self.__dict__.get("_out_cards") or []) if a.get("path")]
        if not steps and not m and not arts:
            return None
        span = ((self._ui_t1 - self._ui_t0)
                if getattr(self, "_ui_t0", 0) else 0.0)
        d = {
            "steps": steps,
            "span": round(span, 1),
            "metrics": {k: m[k] for k in
                        ("model", "where", "ttft", "tps", "completion",
                         "elapsed", "estimated") if k in m},
            "reason": int(getattr(self, "_ui_reason", 0)),
        }
        if arts:
            d["arts"] = arts
        return d

    def _on_progress(self, name: str, done: int = 0, total: int = 0, text: str = "") -> None:
        """工具执行中途报进度（下载百分比之类）。

        只往界面送，不进对话、不进账本：模型等的是最终结果，中间过程喂给它只是烧 token。
        """
        self.emit({"type": events.PROGRESS, "name": name, "text": text,
                   "done": done or 0, "total": total or 0})
        if text:
            log(f"进度 {name}: {text}")

    def _on_metrics(self, m: dict) -> None:
        """这一轮的速度账，转给界面。

        流式里约 0.25s 来一次（实时刷速度），`final=True` 那次定稿。
        界面就地覆盖同一行，不会堆成一片。
        """
        self._last_metrics = m
        self.emit({"type": events.METRICS, **m})

    def _on_usage(self, u: dict) -> None:
        """把这次请求的用量累进当前会话，并转给界面。"""
        s = self.session
        prompt = int(u.get("prompt_tokens") or 0)
        completion = int(u.get("completion_tokens") or 0)
        total = int(u.get("total_tokens") or (prompt + completion))
        s.usage["prompt"] = s.usage.get("prompt", 0) + prompt
        s.usage["completion"] = s.usage.get("completion", 0) + completion
        s.usage["total"] = s.usage.get("total", 0) + total

        # 拿真实值校正估算比例，估算越准，预算裁得越贴边
        if prompt and self._est:
            s.ctx_ratio = context.calibrate(s.ctx_ratio, prompt, self._est)
            context.save_ratio(self._pname, s.ctx_ratio)

        self.emit({"type": events.USAGE, "usage": u, "totals": dict(s.usage)})

    def _image_turn(self, ids: list, step: int = 0) -> dict:
        """把工具回传的图拼成一条临时多模态消息。

        不放 tool 消息里：tool 的 content 按规范是纯字符串，塞数组各家实现不一致；
        单起一条 user 消息最稳，且它只活一轮（_born 记它是哪一步生的，
        run() 开头据此清理）。
        """
        parts = [{"type": "text",
                  "text": "（上面那个工具回传了图，附在下面——你看得到，直接照着回答，不要再截一次）"}]
        for i in ids:
            parts.append({"type": "image_url", "image_url": {"url": f"att://{i}"}})
        return {"role": "user", "content": parts, "_img": True, "_born": step}

    def _img_note(self, ids: list, step: int = 0) -> dict:
        """工具回传了图，但这个模型不看图：改走本机 OCR，把图里的字交给它。

        坐标、按钮文字这类关键信息都在字里，OCR 够用；图本身留在附件仓库，
        界面上人照样看得到。
        """
        text = images_text(ids)
        body = text or "（本机 OCR 没从这张图里认出字）"
        return {"role": "user",
                "content": "（上面那个工具回传了图。当前模型不看图，"
                           "下面是本机 OCR 认出来的字，照着这个回答，不要再截一次）\n"
                           + body,
                "_img": True, "_born": step}

    # 哪些工具会落一个实实在在的文件，以及目标路径写在哪个参数里。
    # fs_batch 故意不收：它一次动几十上百个，一张卡列不下，看工具卡片正文更实际。
    ARTIFACT_ARGS = {
        "write_file": "path",
        "edit_file": "path",
        "doc_write": "path",
        "doc_patch": "path",
        "zip_pack": "path",
        "restore_file": "path",
        "download_file": "save_to",
        "convert_media": "out",
        "pdf_patch": ("out", "path"),
        "image_ops": ("out", "path"),
        "chart_make": "out",
        "ppt_write": "path",
        "ppt_patch": "path",
        # 只认 out：译文默认落在原文件旁边时这里拿不到路径（翻译工具自己算的），
        # 退回用 path 会把「原文」当产物登记，卡片点开是没翻的那份，比没有更糟。
        "translate_file": "out",
        "mail_draft": "out",
    }
