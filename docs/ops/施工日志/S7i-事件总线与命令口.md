# S7i 事件总线与命令口（D03）

> 日期：2026-12-29　时段：13:30 → 14:05　tag：`s7i-bus-2026-12-29`

## 1. 目标与判据

方案 §4.3：内核把「发生了什么」发到**一根进程内总线**上，界面 / 手机 / 日志 / 自治
各自订阅，谁也**不抢占** Agent 的回调；再把「要它做什么」收成一个**命令口**，
视图侧不直接抓 `Agent` 对象、不直接改内部字段。DoD：**多视图同看同一轮；订阅方出错不许带崩对话**。

自检清单：

1. 一次 emit 只发一遍，总线上事件带 `seq` / `ts` / `sid` / `turn_id`；
2. 订阅可以**只关心某条会话**；也能不筛、全收（日志、遥测）；
3. 每会话有环形缓冲，**晚到的视图**用 `since(sid, seq)` 把错过的补上
   ——断线重连 / 后打开的窗口不用再从零问一遍；
4. 订阅方自己抛异常只进 `errors()` 账本，**发布方照常往下走**（一条视图的 bug 不能中断一轮对话）；
5. `TurnBroker` 把「开始 / 结束」也发到总线，且**跑崩了同样发一条带 `error` 的结束**
   （视图只认这一个信号解锁，漏一条界面就永远转圈）；
6. 命令口：没注册就是明确 `KeyError`，不静默；注册了才发得出去。

## 2. 改动清单

| 文件 | 改了什么 |
|---|---|
| `core/runtime/bus.py` | **新增**。`Bus`：`publish()` 补 `seq`/`ts`、每会话环形缓冲 `deque(maxlen=KEEP=500)`、`subscribe(fn, sid=None)->token`、`unsubscribe`、`subscribers()`、`since(sid, seq)`、`last_seq()`、`forget(sid)`、`clear()`、`errors()`（订阅方异常只记最近 50 条）。`Commands`：`register/unregister/names/send`，未注册抛 `KeyError("没有这条命令：…")` |
| `core/runtime/__init__.py` | 先造 `BUS = Bus()`、`COMMANDS = Commands()`，**再** import broker（broker 模块级 `TurnBroker()` 构造时要取这根总线；顺序颠倒必炸循环 import）；`__all__` 补四项 |
| `core/runtime/broker.py` | `TurnBroker.__init__(bus=None)`：`self.bus = bus or BUS`；`submit()` 发 `turn_started`（sid/turn_id/origin/access/unattended）与 `turn_finished`（sid/turn_id/origin/elapsed）；新增 `except BaseException:` 发带 `error=True` 的 `turn_finished` 再 raise |
| `core/agent/loop.py` | 在 `_binder.__enter__()` 之后把 `self.emit` 换成 `_tee`：先 `BUS.publish({**ev, "sid":…, "turn_id":…})`（异常吞掉、不影响对话），再调原回调；`finally` 里换回原回调再解绑 |
| `core/phone/remote.py` | `Agent(cfg, lambda ev: None, …)`——Agent 的 emit 置空，事件**只走总线**；新增 `_watch(sid)` / `_unwatch()`（换订阅先退旧 token），`_rebind()` 里换会话就换订阅 |
| `tests/test_bus.py` | **新增** 26 项：seq/ts、会话过滤、keep 截断与补课顺序、退订、订阅方 `1/0` 不带崩、forget/clear、Broker 生命周期含 error 路径、命令口四种情形、**真跑一轮**（mock SSE `127.0.0.1:18791`）断言 Agent 的 9 条事件全带 `sid`/`turn_id` 进总线且原回调照旧收 |

## 3. 决策与真坑

### 3.1 `core.runtime.__init__` 的 import 顺序（会炸的那种）

`broker.py` 模块级就 `TurnBroker()`，构造时要 `BUS`。若 `__init__` 先 `from .broker import …`
再定义 `BUS`，报的是：

```
ImportError: cannot import name 'BUS' from partially initialized module 'core.runtime'
```

看着像「broker 有问题」，其实是**自己 import 自己**。定为：`__init__` 里**先造对象、后 import 模块**，
并在 `bus.py` 顶部注释写明这条顺序不能改。这不是风格问题，改回去立刻炸。

### 3.2 `except BaseException` 也发结束（为了界面不转圈）

`turn_finished` 是视图唯一的解锁信号。若只在 `except Exception` 分支补发，`KeyboardInterrupt`
或进程级中断就让界面一直「忙」。所以结束信号在 `try/finally` 语义上发：
正常、异常、被取消，三条路都发一条，异常那条带 `error=True`。
**不是**吞异常——发完照样 `raise`，该炸的还是炸，只是账已经记了。

### 3.3 「订阅方出错不带崩发布方」而不是「订阅方出错就退订」

第一版想把炸了的订阅者直接踢掉，后来改成**只记账**（`errors()` 保留最近 50 条）：
踢掉之后界面再也不动，表现是「静默死掉」，比报错难查得多。留在账上，界面上还能看到「谁在报错」。

### 3.4 手机端不再靠 emit 回调，而是订阅总线

原来手机层给 Agent 塞自己的回调，桌面视图和手机视图是两条并行回调链，
**谁都能改 `self.emit`**，加了第三个视图（日志、遥测）就得再改一次驱动代码。
现在：驱动只往总线上发，手机 `_watch(sid)` 订阅；换会话就换订阅（`_rebind` 里做），
旧 token 先退掉，不留两根订阅同时推。

### 3.5 又一次的行尾事故（同一坑，第二次）

用 `Edit` 改 `core/phone/remote.py`，diff 冒出 **1315 行** 假改动——文件被整篇写成 CRLF。
按旧 blob 恢复成 LF 后 diff 收敛为 **25 行**。**规矩再收紧一条**：凡改大文件，
提交前先 `git diff --stat` 看一眼行数，超过预期就先查行尾。

## 4. 遗留与风险

1. **`COMMANDS` 还没有默认命令**：`register/send` 的通道已验证，但业务命令（切档、停轮、
   载会话）留给 S7l 视图地基时按按钮逐个注册。现在视图侧仍走 HTTP/直调的老路径。
2. **总线是进程内的**：手机页跨进程没关系（同一个 Python 进程内起服务），
   但**将来若把引擎拆成独立进程**，总线要换成 IPC——这条已在方案 §9 风险里。
3. **环形缓冲 500 条**是按一轮 20~40 条事件、留十几轮余量定的；真跑长任务（自治）可能不够，
   到时按会话类型给不同 `keep`。
4. `since()` 只补「比 seq 晚的」，**不补**更早的；断线太久只能拿最后 500 条，够看过程、不够复盘全轨迹。
5. 手机端的 `_on_event` 仍按老事件类型分发（`step/delta/done/...`），总线新增的
   `turn_started/turn_finished` 它**还没用**，等 S7l 统一事件 schema 时一起对齐。

## 5. 回滚

```powershell
cd D:\Halm
git reset --hard s7h-turn-ctx-2026-12-29      # 回到总线之前
```

只回滚总线、保留别的改动：`git revert <本刀提交>`（`bus.py` 与 `test_bus.py` 会一并撤掉）。

## 6. 验证输出

```
test_bus.py                事件总线测试 26/26: 通过
test_broker.py             TurnBroker 37/37: 通过
test_phone_server.py       手机接入测试 106/106: 通过
test_phone_launcher_close.py  全绿：49/49
test_phone_layout.py       手机层形状测试：全过
test_phone_session_gone.py 全绿：10/10
test_turn_ctx.py           本轮上下文测试 22/22: 通过
test_lazy.py               懒加载测试：42 通过 / 0 失败
test_autonomous.py         218 通过 / 0 失败
```

关联 9 支全绿，36s（前后台同跑，环境噪声：前台播放器 APlayer、`local` 端点 8686 未起——本轮不涉）。

### 6.1 全量回归

两轮，如实记：

```
第一轮：有失败（1 个）—— test_silent_audit.py  9/10（待看 230 处 > 基线 229）
第二轮：全绿：181 个脚本，环境噪声跳过 3 个（test_approval / test_desk / test_see），用时 420s
```

第一轮唯一那盏红灯是**自己带出来的**：给 `_tee` 写「总线故障不许影响对话」时顺手
`except Exception: pass`，静默审计按规矩判它「未标记的兜底」，待看从 229 涨到 230。
修法不是抬基线，而是补上行尾理由 `# silent-ok: 总线上只是旁听者…`；补完单跑 10/10、全量复绿。
这正是那条护栏该抓的东西：**新代码想吞异常，就得当场说清为什么吞。**
