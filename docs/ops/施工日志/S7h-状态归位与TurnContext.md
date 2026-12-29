# S7h 状态归位全量（D01-B）

> 日期：2026-12-29　时段：12:40 → 13:20　tag：`s7h-turn-ctx-2026-12-29`

## 1. 目标与判据

方案 §4.1 + ADR-002：12 个全局按生命周期拆两类——**进程级冻结只读**进 `Runtime`/`Perm`，
**turn 级**（`ACCESS` `ASK_HANDLER` `PROGRESS` `DISABLED` `ACTIVE_GROUPS` `DENY_GROUPS`）
归 `TurnContext`，**显式传参**，不依赖 ContextVar 隐式跨线程传播。DoD：**无裸全局；跨线程取到正确上下文**。

自检清单：

1. 一轮的工具表状态（挂哪些组 / 锁哪些组 / 停用哪些工具 / 工具配置段）与两个回调，
   全部挂在 `TurnContext` 上，不再写 registry 模块全局；
2. `registry.call(name, args, ctx=…)` / `dispatch.run(…, ctx=…)` 显式带 ctx，
   **执行工具的那个子线程里重新绑一次**——工具函数里读到的就是提交这一轮；
3. 两个线程各跑各的一轮，读到的组/停用/回调互不串（桌面在跑、手机进来改档不再互相污染）；
4. 退出即解绑：进程级默认值一个没动，下一轮看到的是干净默认（不再靠「记得清回 None」）；
5. `enable_group` 中途挂组要**当轮立刻生效**（同一轮下一步就能调那几个工具）；
6. 静态护栏：`core/` 里不许再出现 `treg.ASK_HANDLER = …` 这类往轮级全局赋值的代码。

## 2. 改动清单

| 文件 | 改了什么 |
|---|---|
| `core/runtime/context.py` | `TurnContext` 新增 `tools: ToolState`（本轮工具表状态）+ `ask`/`progress` 两个回调；**新增 `ToolState`**（`active/deny/disabled/settings` 可变对象，`set_active/widen/set_deny/set_disabled`）；`make()` 收齐这些参数；`with_tools()/with_hooks()` 返副本；`disabled/active_groups/deny_groups/settings` 改为**只读属性**（读 `tools` 里那份真值）；`state_brief()` |
| `core/tools/_framework/registry.py` | 新增 `bind(ctx)`（上下文管理器，线程本地 + 嵌套还原）、`cur()`、`cur_disabled/cur_active/cur_deny/cur_settings/cur_ask/cur_progress`；`Tool.blocked_reason`、`call`、`report`、`active/deny_groups/is_active/parked` **全部改读 `cur_*()`**（没人绑才退回模块默认）；`set_active/set_deny` 绑了 ctx 就写 `ctx.tools`（`enable_group` 当轮生效），没绑仍写进程默认（脚本/测试兼容） |
| `core/tools/_framework/dispatch.py` | `run(…, ctx=None)`；`_exec_with_timeout(…, ctx)` 在**工作线程里** `with registry.bind(ctx)` 重新绑；新增 `_takes_kw()` 按签名决定传不传 `perm=/ctx=`（不许靠 catch TypeError，会把工具内部的 TypeError 当签名不符重跑，副作用翻倍） |
| `core/agent/loop.py` | `run(ctx=None)`：Broker 传下来的 ctx 直接用，直接调用就现造一份；组/锁/停用/回调并进 ctx，**删掉** `treg.ASK_HANDLER=… / treg.PROGRESS=…` 与 `set_active/set_deny` 的写全局；整段循环用 `treg.bind(self._ctx)` 包住，`finally` 只解绑 |
| `core/agent/prompt.py` | 新增 `plan_groups(cfg, session) -> (groups, deny)`（**不写全局**，纯计算）；`_groups_for()` 保留老签名，内部调它并顺手写一次全局（老脚本/测试兼容） |
| `core/agent/tools.py` | `dispatch.run(…, perm=…, ctx=self._ctx)` |
| `core/autonomous/runtime.py` | 自治轮也带 ctx（`origin="auto"`、`unattended=True`） |
| `core/phone/remote.py` / `ui/shell/worker.py` | Broker 的 `fn(ctx)` 真把 ctx 交给 `agent.run(ctx)`（之前收下了没用） |
| `core/tools/flow/ask.py` | `registry.ASK_HANDLER` → `registry.cur_ask()` |
| `core/tools/system/catalog.py` / `groups.py` / `core/tools/web/web.py` | 三处读轮级全局改成 `cur_disabled()/cur_active()/cur_settings()` |
| `tests/test_turn_ctx.py` | **新增** 22 项：绑定/还原/嵌套/异常还原、两线程并发不串、dispatch 子线程里 ctx 生效、停用按本轮判（`blocked_reason` 与 `call(ctx=)` 同判据）、进度回调按本轮走、**静态护栏（`core/` 里没有写轮级全局的赋值）** |
| `tests/test_lazy.py` / `tests/test_ask.py` | 断言口径跟着改：跑完看「本轮状态随 ctx 收走、进程默认没被动过」，而不是「全局被写回 None」 |

跑法不变：`agent.run()`（不传 ctx）照样能跑，只是这一轮的状态是临时造的、跑完就丢。

## 3. 决策与真坑

### 3.1 真坑：`ToolState` 必须可变，冻结字段会把 `enable_group` 挂成哑炮

第一版把 `active_groups` 也做成冻结字段，`enable_group` 里 `set_active(cur | {组})` 写进
ctx 副本——**Agent 手里那份还是旧的**，于是「挂上了」但同一轮下一步拼提示词时看不见，
`test_lazy` 立刻红了 3 项（第二轮没多带那一组）。

根因：一轮之内**有合法的中途变更**（模型自己挂组），冻结只适合「跨进来那一刻」的边界
（权限、来源、turn_id）。处理：把可变的四样收进 `ToolState`，**每轮一个新对象、对象本身可变**——
谁拿到同一个 ctx 就拿到同一份状态（Agent 线程、dispatch 子线程、工具内改动全一致），
跨轮隔离靠「每轮新对象」而不是靠「字段不可变」。

### 3.2 真坑：绑了 ctx 之后，测试里那条「跑完全开」成了假断言

`test_lazy` 原来断言「跑完 `treg.active()` 是 None」，那是**旧机制的补丁**（全局被写过所以要清）。
现在全局压根没被写，测试自己前面 `set_active(set(LAZY_BASE))` 的设定还在——断言红得对，
但错的是断言口径，不是实现。改成「跑完没有残留绑定，且进程默认还停在测试自己设的那份」。
这条反过来更有力：**证明运行一轮没有污染进程默认**。

### 3.3 `_takes_kw()` 而不是 `except TypeError`

`dispatch` 的后端在测试里常是 mock（只认 `(name, args)`），塞 `ctx=` 会 TypeError。
不能用 `except TypeError` 兜底重试——工具内部真抛的 TypeError 会被当成「签名不对」再跑一遍，
**副作用翻倍**（S7b 就吃过这个亏）。所以只问 `inspect.signature`，问不到就不塞。

### 3.4 进程级的还剩什么

`WORK_DIR / EXTRA_ROOTS / SHELL_ALLOWED / 写禁区` 早在 S7b-5 就收成冻结 `Perm` 快照，本轮
没再动它们——它们已经满足「进程级只读」这条。本轮动的是**turn 级那六样**。
`REGISTRY`（工具表本身）仍是进程级单例，这是设计（工具表是装配结果，不是轮次状态）。

## 4. 遗留风险

1. **模块默认值还在**：`DISABLED / ACTIVE_GROUPS / DENY_GROUPS / SETTINGS / ASK_HANDLER /
   PROGRESS` 六个名字仍留在 registry，作用降级为「没有 ctx 时的兜底」（脚本、测试、`configure()`
   写停用清单）。**没删**是有意的：删了会让所有直接调 `registry.call()` 的脚本改签名。
2. **`_CALL` 是线程本地**：如果将来把工具改成**进程池**或 asyncio 任务，绑定要重新设计
   （线程本地跟不过去）。当前 dispatch 是「每次调用一个新线程」，绑定是显式带进去的，安全。
3. **`ctx.tools` 没有跨线程读的锁保护读**（写有锁）：读的是 `set` 的成员判断，CPython 下安全；
   换实现（PyPy 等）要重新评估。
4. **静态护栏只查 `core/`**：`ui/`、`mcp/` 里若有人写 `treg.PROGRESS = …` 拦不住（当前没有）。
5. **`_groups_for` 仍写一次全局**（兼容老调用方）。真跑一轮走 `plan_groups()`，不写；
   但「谁还在用老函数」会随时间变模糊，S7i 之后应把它彻底退场。

## 5. 回滚

```
git reset --hard s7g-domains-2026-12-29
```
回滚后 `TurnContext` 只剩 sid/turn_id/perm/access/unattended/scope/origin/extras，
registry 回到「读写模块全局」，`enable_group` 仍靠全局生效（老行为）。
数据无迁移，无配置变更，回滚零成本。

## 6. 验证输出

```
test_turn_ctx.py    本轮上下文测试 22/22: 通过
test_lazy.py        懒加载测试：42 通过 / 0 失败
test_ask.py         提问通道测试 19/19: 通过
test_dispatch.py    调度层测试 58/58：通过
test_parallel.py    并发只读测试 44/44：通过
test_abilitybar.py  32 通过 / 0 失败
test_broker.py      TurnBroker 37/37: 通过
test_presets.py     75 过 / 0 挂
...（14 支关联脚本全绿，13s）
```

### 6.1 全量回归

```
全绿：180 个脚本，环境噪声跳过 3 个（test_approval / test_desk / test_see），用时 391s
```

两轮红的账（都记下来，因为它说明了「护栏在哪一层）：

1. **`test_lazy` 3 项**：`enable_group` 挂组挂成哑炮——见 §3.1，冻结字段改成可变 `ToolState` 后复绿。
2. **`test_autonomous` 4 项**：自治轮的假 Agent 是 `def run(self)`，硬塞 ctx 直接 TypeError，
   规划轮一步没跑。修法不是 `try/except TypeError` 重试，而是新增 `core/runtime/context.run_agent()`
   **按签名决定带不带 ctx**（见 §3.3）。顺带把 `worker.py` / `phone/remote.py` 也换成它。
3. **`test_phone_launcher_close` 一轮红 12 项**：单跑 49/49 全绿，属于「跟别的脚本一起跑时
   端口/时序撞车」的老噪声（它起假启动器 + 探 `127.0.0.1:8791`）。已记入已知噪声，未改护栏口径。
4. **`test_flows` 一轮红**：单跑 41/41 全绿。它是真机重放（记事本 + 剪贴板 + 窗口挪位），
   跟前一支 GUI 脚本留下的窗口状态撞车。
