"""本机实况：一小段常驻 system 的事实，省得它把「自己在用的东西」当成别人家的。

**为什么要有**：2027-01-02 手机端那场会话，模型两件事都不知道——
① 它自己跑的就是 `Qwen4-35B-A3B`（本机 `D:\\AI-Models` 里有整套，Strata 加载的
`Qwen4-35B-A3B-Balanced` 就是它的后端），却张口「没有 Qwen4」；
② 用户机器显存 10.9/12 GB 被占着，那其实是它自家后端在吃，它猜成「像 ComfyUI 在跑」。

小模型不会主动去查，它只会拿训练时的记忆答——于是把这类**稳定事实**直接摆进
system prompt：当前后端与模型、这家后端配过哪些模型、一行硬件、采集时间。

三条设计约束：
1. **不许压在这一轮的请求路径上**：硬件要跑 PowerShell（一两秒），首轮只起后台线程，
   这一轮先用提示语，下一轮就有真值。
2. **「你在用什么」每轮现算，只有硬件走 TTL**：换了服务商/模型，下一句就得以新的为准；
   拿 15 分钟前的旧账答「你跑着什么模型」，等于换个地方继续骗人。
3. **不许挂了就炸**：任何一段采不到都降级写「读不到」，绝不让拼提示词失败。

本文件不得 import core.agent（会成环）。
"""
import threading
import time

TTL = 900.0                     # 15 分钟刷一次：只有「硬件」走缓存，「你在用什么」每轮现算
MAX_MODELS = 6                  # 「这家配过哪些模型」只列前几个，多了是噪音
HW_PENDING = ("- 硬件：正在采集（下一轮就有准数；现在就要用 system_report）")

_lock = threading.Lock()
_state = {"tail": "", "at": 0.0, "busy": False}


def block(cfg: dict = None) -> str:
    """常驻段 = 现算的「你在用什么」+ 缓存的「这台机器什么样」。

    两段分开是这一刀的重点：**头部每次现算**（换了服务商 / 模型必须立刻反映，
    不能拿 15 分钟前的旧账去答「你跑着什么模型」），只有硬件那几行走 TTL 缓存
    （它要跑 PowerShell，且不会每轮变）。
    """
    now = time.time()
    with _lock:
        fresh = _state["tail"] and (now - _state["at"] <= TTL)
        if not fresh and not _state["busy"]:
            _state["busy"] = True
            threading.Thread(target=_run, daemon=True, name="localfacts").start()
        tail = _state["tail"]
    return _render(_head(cfg), tail or HW_PENDING)


def reset() -> None:
    """清缓存（测试用；将来「设置里点刷新」也走它）。"""
    with _lock:
        _state.update({"tail": "", "at": 0.0, "busy": False})


def _run() -> None:
    """后台采硬件。只采硬件——头部是现算的，不走这儿。"""
    try:
        tail = _tail_now()
    except Exception as e:                                # noqa: BLE001
        from core.infra.logging import log
        log(f"本机实况采集失败（{type(e).__name__}: {e}），这一段先不带")
        tail = ""
    with _lock:
        if tail:
            _state["tail"] = tail
            _state["at"] = time.time()
        _state["busy"] = False


def _render(head: str, tail: str) -> str:
    body = "\n".join(x for x in (head, tail) if x)
    return "本机实况（系统常驻；这些不用翻目录、不用搜、更不许猜）：\n" + body


def _head(cfg: dict = None) -> str:
    """「你此刻在用什么」——每次现算，切换服务商/模型立刻生效。"""
    lines = []
    a = {}
    try:
        from core.infra import config
        a = config.active(cfg or {})
    except Exception:                                     # noqa: BLE001
        a = {}

    name = a.get("name") or ""
    model = a.get("model") or ""
    base = a.get("base_url") or ""
    if not model:
        lines.append("- 当前后端：未知（这一轮没拿到配置；问到就说不知道，别猜）")
        return "\n".join(lines)

    head = f"- 当前后端：{name or '?'} · `{model}`"
    if base:
        head += f" · {base}"
    head += ("（这就是「你」此刻在用的模型：问「你跑着什么模型 / 你用的什么 / 这台机器在跑什么」"
             "照这一行答，别说不知道，也别去猜）")
    lines.append(head)

    models = [m for m in (a.get("models") or []) if m and m != model]
    if models:
        head = "、".join(models[:MAX_MODELS])
        more = f" 等 {len(models)} 个" if len(models) > MAX_MODELS else ""
        lines.append(f"- 这家后端配过的模型：{head}{more}"
                     "（换模型是用户自己的决定，别替他改配置）")
    return "\n".join(lines)


def _build(cfg: dict = None) -> str:
    """头 + 现采的硬件，拼成整段（测试与「立即要一份准的」时用，会跑 PowerShell）。"""
    return _render(_head(cfg), _tail_now())


def _tail_now() -> str:
    """硬件的两行：机器什么样 + 什么时候采的。"""
    hw = _hardware()
    stamp = f"- 采集于 {time.strftime('%m-%d %H:%M')}" \
            "（每 15 分钟自动刷一次；要实时占用、要更细的报告就调 system_report）"
    return "\n".join(x for x in ("- " + hw if hw else "", stamp) if x)



def _hardware() -> str:
    """一行硬件：CPU / 内存 / 显卡 / 固定盘余量。采不到就直说读不到。"""
    try:
        from core.tools.system import system as sysmod
        caps = sysmod._ps_collect()
    except Exception:                                     # noqa: BLE001
        return "硬件：读不到（要细的用 system_report）"
    if not caps:
        return "硬件：读不到（要细的用 system_report）"

    bits = []
    cpu = (caps.get("cpu_name") or "").strip()
    if cpu:
        cores, threads = caps.get("cpu_cores"), caps.get("cpu_threads")
        if cores and threads:
            cpu += f"（{cores} 核 {threads} 线程）"
        bits.append(cpu)

    mem = caps.get("mem_total")
    if mem:
        s = f"内存 {sysmod._gb(mem)}"
        free = caps.get("mem_free_kb")
        if free:
            try:
                s += f"（空闲 {sysmod._gb(float(free) * 1024)}）"
            except (TypeError, ValueError):
                pass
        bits.append(s)

    gpus = caps.get("gpus") or []
    if isinstance(gpus, dict):
        gpus = [gpus]
    if gpus:
        gname = (gpus[0].get("Name") or "").strip()
        hit = None
        if gname:
            try:
                hit = sysmod._match(gname, sysmod._nvidia_gpus())
            except Exception:                             # noqa: BLE001
                hit = None
        if hit:
            bits.append(f"显卡 {hit['name']} {hit['total_mb'] / 1024:.1f} GB")
        elif gname:
            # AdapterRAM 超 4GB 会截断，宁可不报数也不报错数
            bits.append(f"显卡 {gname}（显存读不准，要准的用 system_report）")

    disks = caps.get("disks") or []
    if isinstance(disks, dict):
        disks = [disks]
    free_disk = []
    for d in disks[:3]:
        dev, size, free = d.get("DeviceID"), d.get("Size"), d.get("Free")
        if dev and size and free is not None:
            free_disk.append(f"{dev} 余 {sysmod._gb(free)}/{sysmod._gb(size)}")
    if free_disk:
        bits.append(" · ".join(free_disk))

    return "硬件：" + " · ".join(b for b in bits if b) if bits else \
        "硬件：读不到（要细的用 system_report）"
