"""提醒工具：到点说一句话。

为什么不复用 `job_run`（到点跑一条 echo）：提醒的全部内容就是那句话，
不该为它起一个进程、落一份日志、在面板上显示成一串命令行。所以任务表里
单开一种 `remind`，到点只往界面送一条提示（也进任务面板，能删）。

一个口径：**只说一次**。要每天说，用 `daily`；要一次，用 `at` / `in_minutes`。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

from core import jobs
from core.tools._framework.registry import tool


def _parse_when(at: str, in_minutes: int, daily: str) -> dict:
    """把三种说法之一翻成 when 字典。给多了、给错了都当场说清楚。"""
    at = str(at or "").strip()
    daily = str(daily or "").strip()
    n = int(in_minutes or 0)
    picked = [bool(at), n > 0, bool(daily)]
    if sum(picked) == 0:
        raise ValueError("没说什么时候提醒：at=\"15:30\" / in_minutes=20 / daily=\"09:00\" 三选一")
    if sum(picked) > 1:
        raise ValueError("at / in_minutes / daily 只能给一个")
    if daily:
        return {"type": "daily", "at": daily}
    if n > 0:
        return {"type": "once", "ts": time.time() + n * 60}
    # at：认 "YYYY-MM-DD HH:MM"、"%m-%d %H:%M" 和裸 "HH:MM"
    for fmt in ("%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M", "%m-%d %H:%M", "%H:%M"):
        try:
            d = datetime.strptime(at, fmt)
        except ValueError:
            continue
        now = datetime.now()
        if fmt == "%H:%M":
            d = now.replace(hour=d.hour, minute=d.minute, second=0, microsecond=0)
            if d <= now:                       # 今天这个点已经过了 → 明天
                d += timedelta(days=1)
        elif fmt in ("%m-%d %H:%M",):
            d = d.replace(year=now.year)
            if d <= now:
                d = d.replace(year=now.year + 1)
        else:
            d = d.replace(second=0, microsecond=0)
        return {"type": "once", "ts": d.timestamp()}
    raise ValueError(f"看不懂这个时间：{at}（要 15:30 / 2026-12-28 09:00 这种写法）")


def _left(ts: float) -> str:
    """还剩多久，说人话：20 分钟后 / 1 小时 5 分后 / 2 天后。"""
    sec = max(0, int(ts - time.time()))
    if sec < 90:
        return f"{max(1, sec // 60 or 1)} 分钟后"
    if sec < 3600:
        return f"{sec // 60} 分钟后"
    if sec < 86400:
        h, m = sec // 3600, (sec % 3600) // 60
        return f"{h} 小时{f' {m} 分' if m else ''}后"
    return f"{sec // 86400} 天后"


@tool(
    "remind",
    "到点提醒一件事。时间三选一：at=\"15:30\" 今天（过了就明天）这个点；"
    "in_minutes=20 二十分钟后；daily=\"09:00\" 每天这个点。"
    "到点会直接在对话里出现一条提示，也在右栏「定时任务」里能看到、能删。"
    "要取消就说取消哪一条，用 job_remove。",
    {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "到点要说的那句话，比如「该吃药了」"},
            "at": {"type": "string", "description": "几点提醒：15:30 / 2026-12-28 09:00"},
            "in_minutes": {"type": "integer", "description": "多少分钟后提醒一次"},
            "daily": {"type": "string", "description": "每天几点提醒，如 09:00"},
            "title": {"type": "string", "description": "任务名，默认就叫「提醒」"},
        },
        "required": ["text"],
    },
    group="job",
    mode="write",
)
def remind(text: str, at: str = "", in_minutes: int = 0, daily: str = "",
           title: str = "") -> str:
    body = str(text or "").strip()
    if not body:
        return "要提醒什么？给一句 text。"
    try:
        when = _parse_when(at, in_minutes, daily)
    except ValueError as e:
        return str(e)
    try:
        job = jobs.add("remind", text=body, when=when,
                       title=str(title or "").strip() or "提醒")
    except Exception as e:                                  # noqa: BLE001
        return f"建不了提醒：{e}"
    when_txt = time.strftime("%m-%d %H:%M", time.localtime(job["next_ts"]))
    left = _left(float(job["next_ts"]))
    return (f"记下了（{job['id']}）：{when_txt} 提醒你「{body}」（{left}）。"
            "到点会直接出现在对话里；这条也在右栏「定时任务」里，要取消就说一声。")


@tool(
    "remind_list",
    "看现在有哪些提醒等着响（只列提醒，不含跑流程/跑命令那类任务）。",
    {"type": "object", "properties": {}, "required": []},
    group="job",
    par=True,
)
def remind_list() -> str:
    items = [j for j in jobs.load() if j.get("kind") == "remind"]
    if not items:
        return "现在没有提醒。"
    items.sort(key=lambda j: (not j.get("enabled"), float(j.get("next_ts") or 0)))
    rows = []
    for j in items:
        state = "开着" if j.get("enabled") else "已经响过/停了"
        rows.append(f"· {j.get('id')}（{state}）{jobs.describe(j)}")
    return f"共 {len(items)} 条提醒：\n" + "\n".join(rows)
