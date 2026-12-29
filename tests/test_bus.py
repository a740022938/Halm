"""事件总线与命令口测试（S7i / D03）。

验五件事：
    1. 发出的事件带单调 `seq` 和时间戳；只发给关心这条会话的订阅者；
    2. 每会话有环形缓冲，**晚到的订阅者**能用 `since()` 把错过的补上（多视图同看的基础）；
    3. 订阅方自己抛异常只记账，**不许把发布方带崩**（一条视图的 bug 不能中断一轮对话）；
    4. `TurnBroker` 把「开始 / 结束」也发到总线上，跑崩了同样发一条带 `error` 的结束；
    5. 命令口：没注册就是明确报错，注册了才发得出去；
    6. 一轮真跑起来（mock 模型）时，Agent 的每个事件都带 `sid` / `turn_id` 进总线。
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import config  # noqa: E402
from core.runtime.bus import Bus  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


class Mock(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece in ({"content": "好"},):
            self.wfile.write(("data: " + json.dumps(piece, ensure_ascii=False) + "\n\n").encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def log_message(self, *a):
        pass


def main():
    # ---------- 1/2/3. 总线本体 ----------
    b = Bus(keep=3)
    seen = []
    t_all = b.subscribe(lambda e: seen.append(("all", e["type"], e.get("sid"))))
    e1 = b.publish({"type": "step", "sid": "s1"})
    b.publish({"type": "tool_call", "sid": "s2"})
    t_s1 = b.subscribe(lambda e: seen.append(("s1", e["type"], None)), sid="s1")
    e3 = b.publish({"type": "tool_result", "sid": "s1"})
    check("seq 单调递增", e1["seq"] == 1 and e3["seq"] == 3, f'{e1["seq"]}/{e3["seq"]}')
    check("自动补时间戳", isinstance(e1.get("ts"), float) and e1["ts"] > 0)
    check("按会话过滤", [x[1] for x in seen if x[0] == "s1"] == ["tool_result"],
          str([x for x in seen if x[0] == "s1"]))
    check("不筛 speaker 的订阅者全收", len([x for x in seen if x[0] == "all"]) == 3)

    # 环形缓冲 + 晚到补课
    for i in range(5):
        b.publish({"type": "tick", "sid": "s3", "n": i})
    late = b.since("s3", 0)
    check("环形缓冲按 keep 截断", len(late) == 3, f"{len(late)} 条")
    check("补回来的是最近几条", [e["n"] for e in late] == [2, 3, 4], str([e["n"] for e in late]))
    check("只补比 seq 晚的", all(e["seq"] > late[0]["seq"] - 1 for e in b.since("s3", late[0]["seq"])))
    check("没这条会话给空表", b.since("不存在", 0) == [])

    # 退订
    check("退订成功", b.unsubscribe(t_s1) is True and b.subscribers() == 1, str(b.subscribers()))
    n0 = len(seen)
    b.publish({"type": "after", "sid": "s1"})
    check("退订后不再收", len([x for x in seen[n0:] if x[0] == "s1"]) == 0)

    # 订阅方抛异常不炸发布方
    tok = b.subscribe(lambda e: 1 / 0)
    try:
        b.publish({"type": "boom", "sid": "s9"})
        survived = True
    except Exception:            # noqa: BLE001
        survived = False
    check("订阅方抛异常不带崩发布方", survived)
    check("异常进账不丢", len(b.errors()) >= 1, str(b.errors()[:1]))
    b.unsubscribe(tok)
    b.forget("s9")
    check("forget 后缓冲清空", b.since("s9", 0) == [])
    b.clear()
    check("clear 清干净", b.subscribers() == 0 and b.last_seq() == 0)

    # ---------- 4. Broker 的生命周期事件 ----------
    from core.runtime.broker import TurnBroker
    bb = Bus()
    br = TurnBroker(bus=bb)
    got = []
    bb.subscribe(lambda e: got.append(e), sid="sb")
    br.submit("sb", lambda ctx: None)
    kinds = [e["type"] for e in got]
    check("开始/结束都发", kinds[:1] == ["turn_started"] and kinds[-1:] == ["turn_finished"],
          str(kinds))
    check("带着 turn_id", got[0].get("turn_id") == got[-1].get("turn_id"), str(got[0].get("turn_id")))

    got.clear()

    def boom(ctx):
        raise RuntimeError("炸")

    try:
        br.submit("sb", boom)
    except RuntimeError:
        pass
    check("跑崩也发结束（带 error）",
          [e["type"] for e in got][-1:] == ["turn_finished"] and got[-1].get("error") is True,
          str([e["type"] for e in got]))

    # ---------- 5. 命令口 ----------
    from core.runtime.bus import Commands
    cm = Commands()
    try:
        cm.send("nope")
        raised = False
    except KeyError as e:
        raised = "没有这条命令" in str(e)
    check("没注册的命令明确报错", raised)
    cm.register("echo", lambda **kw: kw)
    check("注册后能发", cm.send("echo", a=1) == {"a": 1})
    check("命令表能列", cm.names() == ["echo"])
    check("注销后发不出", cm.unregister("echo") and cm.names() == [])

    # ---------- 6. 真跑一轮：Agent 事件带 sid/turn_id 进总线 ----------
    srv = HTTPServer(("127.0.0.1", 18791), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    cfg = config.load()
    cfg["provider"] = "mock"
    cfg.setdefault("providers", {})["mock"] = {
        "label": "mock", "base_url": "http://127.0.0.1:18791/v1",
        "model": "mock", "api_key": "x", "temperature": 0.1, "request_timeout": 30,
    }
    cfg["max_steps"] = 2
    cfg["tools"] = {"lazy": False}
    from core import tools
    tools.configure(cfg)
    tools.load_all()

    from core.agent import Agent
    from core.runtime import BROKER, BUS
    got2 = []
    tok = BUS.subscribe(lambda e: got2.append(e))
    try:
        evs = []
        ag = Agent(cfg, evs.append)
        ag.add_user("你好")
        BROKER.register(ag.session.id, ag)
        BROKER.submit(ag.session.id, lambda ctx: ag.run(ctx))
        sid = ag.session.id
        mine = [e for e in got2 if e.get("sid") == sid]
        with_turn = [e for e in mine if e.get("turn_id")]
        check("Agent 的事件都进总线", len(mine) >= 3, f"{len(mine)} 条")
        check("每条都带本轮 turn_id", len(with_turn) == len(mine), f"{len(with_turn)}/{len(mine)}")
        check("总线上有 step 与结束",
              any(e["type"] == "step" for e in mine)
              and any(e["type"] in ("done", "turn_finished") for e in mine),
              str(sorted({e['type'] for e in mine})))
        check("原回调照旧收（不夺权）", len(evs) >= 3, f"{len(evs)} 条")
        check("总线补课能拿到这一轮的轨迹", len(BUS.since(sid, 0)) >= 3)
    finally:
        BUS.unsubscribe(tok)
        srv.shutdown()

    ok = all(checks)
    print(f"\n事件总线测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
