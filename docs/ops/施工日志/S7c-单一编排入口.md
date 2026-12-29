# S7c · 单一编排入口（TurnBroker + TurnContext）

- 编号：S7c
- 状态：**主体已完成**（桌面与手机两条入口全走 Broker；自治 Runtime 尚未接，原因见 §4）
- 起止：2026-12-29 11:05 → 12:05（真实时钟）
- 依据：`docs/architecture/架构方案-v1.3-定稿-2026-12-29.md` §4.1 / §4.2 / ADR-005
- 上承：S7d（提交 `918ca06`）

---

## 1. 目标

按方案 §4.2：**所有 turn 都向 TurnBroker 提交，禁止任何代码直接 `new Agent().run()`**。
目的不是"好看"，是治三件已经在真机上发生过的病：

- 双 Agent 双写（体检 P1-2）：桌面与手机各持一个同 id 的 Session，各自整文件覆盖；
- 全局状态互踩（P1）：`set_active(None)` 能解掉另一端的锁；
- 自治任务锁死窗口（体验 1.1）。

Broker 收三件事：**按 sid 串行**、**会话即实例**（`sid → Agent` 注册表）、
**每轮造 `TurnContext` 显式下发**。

## 2. 改动清单

| # | 内容 | 位置 |
|---|---|---|
| 1 | `TurnContext`：冻结数据类（`sid / turn_id / perm / access / unattended / scope / origin / started / extras`），`make()` / `with_perm()` / `brief()` / `age` | `core/runtime/context.py`（新） |
| 2 | `TurnBroker`：`agent_for / register / drop / sessions / agent / gate / busy / live / submit / cancel / cancel_all / reset`；`Busy` 异常；进程内单例 `BROKER` | `core/runtime/broker.py`（新） |
| 3 | 包口 `from core.runtime import BROKER, TurnContext` | `core/runtime/__init__.py`（新） |
| 4 | 手机入口改走 Broker：`send()` → `_submit(sid)` → `BROKER.submit(..., origin="phone", unattended=True, blocking=False)`；撞上占用发一条 note 而不是并排起第二个执行流 | `core/phone/remote.py` |
| 5 | 手机会话切换时同步登记：`_rebind(old, new)` 接进 `load_session / new_session / delete_session / _fork_session` | 同上 |
| 6 | 手机建 Agent 多一条判据：Broker 里这条 sid 已有人登记 → 另开一条手机自己的会话 | 同上 |
| 7 | 桌面 worker 改走 Broker：`AgentWorker.run()` → `BROKER.submit(sid, agent.run, origin="desktop")` | `ui/shell/worker.py` |
| 8 | 桌面 Agent 登记进 Broker（起窗即登记） | `ui/shell/main_window.py` |
| 9 | 桌面换会话时登记跟着换：`Controller._rebind()` | `ui/shell/controller.py` |
| 10 | 新护栏 `tests/test_broker.py`（37 项） | `tests/` |

## 3. 决策与真坑

### 3.1 `RLock.acquire(blocking=True, timeout=None)` 会 TypeError
第一版写成 `gate.acquire(blocking=blocking, timeout=timeout if blocking else -1)`，
`timeout=None` 直接炸 `TypeError: 'NoneType' object cannot be interpreted as an integer`。
分成三个分支写才对。**这类坑只有在真跑线程时才会暴露**，纯静态读代码看不出来。

### 3.2 闸门用 `RLock` 不是 `Lock`
同一线程里嵌套提交（自治轮里再提交一次同一个 sid）不该自己把自己锁死。
`RLock` 允许同线程重入，`Lock` 会死等。

### 3.3 异常必须原样抛、闸门必须 `finally` 释放
`submit` 里 `try: fn(ctx) finally: 清 live + gate.release()`。少这一层，
一次异常就让这条会话永久卡死（后面每一轮都 `Busy`）。测试里专门钉了「异常之后下一条能跑」。

### 3.4 手机 `blocking=False`：不排队、直接告诉人
手机是"另一个人在另一台设备上"，让它默默排队几分钟最糟。撞上占用就发一条 note
「这条会话电脑上正在用，等它跑完再发（或新建一条）」。桌面则用 `blocking=True`（串行共写）。

### 3.5 手机不能拿桌面那份 Agent
Broker 是进程级单例，桌面那条会话已经登记了 Agent。手机若 `agent_for(sid)` 直接拿，
拿到的就是**桌面那份**——双写立刻回来。所以手机建 Agent 时多一条判据：
`BROKER.agent(sid) is not None` 也一样另开一条自己的会话。

### 3.6 ctx 里的 perm/scope 这一刀还不消费
`TurnContext` 已经把 `perm / access / scope / unattended` 全带住了，但工具执行路径
仍是 `registry.call(name, args, perm=)` 显式传（S7b-5 的形态）。ctx 真正被工具层消费
是 **S7h（状态归位全量）** 的活。别在这一刀里顺手改工具协议——那会把两个阶段的风险叠一起。

## 3.7 `.gitignore` 把新包吞了（提交后才发现）

`.gitignore` 里有一条**裸目录**规则 `runtime/`（本意是根下那个运行态目录）。
Git 的目录规则不锚根，于是 `core/runtime/` 一起被忽略：`git add core/runtime`
**静默跳过**（只在终端留一行 "paths are ignored" 提示），第一次提交 `10a21cd`
里整个包不存在——而本地跑得好好的，回归也绿。换台机器 clone 下来就是"少个模块"。

已修：规则改成 `/runtime/`（只锚根，并写明踩坑注释），包补进提交（amend 成 `49575b0`）。
并新增护栏 `tests/test_tracked_sources.py`（7 项）：忽略规则不许有会吞源码的裸目录写法、
`core/` 下每个含 `.py` 的子包都必须有文件被 git 跟踪、`core/runtime/` 三件在库里。
**这类坑只有静态检查守得住**，跑测试永远发现不了。

## 4. 遗留（明确没做）
1. **自治 Runtime 还没接 Broker**。它现在仍在自己的线程里直接 `self.agent.run()`，
   而且**和桌面聊天共用同一个 Agent 与会话**（`Runtime(self.agent, ...)`）。
   要把自治切成独立会话再走 Broker，属于 S7e（会话即目录）之后的事；
   现在就接会让「自治跑着时桌面发消息」变成静默排队几分钟，体验更差。
   已记在 `OPEN_ITEMS`，判据「桌面跑长任务时手机可独立聊」目前靠**手机自己一条会话**成立。
2. `TurnContext` 未进事件流（S7i 才把 turn_id 贯穿事件与日志）。
3. `BROKER.reset()` 只在测试与重载配置时用；程序退出时的 `cancel_all()` 尚未接到关闭流程。

## 5. 回滚

```powershell
cd D:\Halm; git reset --hard s7d-config-layers-2026-12-29
```

`core/runtime/` 是新增目录，回滚即消失；手机与桌面两处接线各自只改了几行，
回滚后立刻回到"各自起线程"的老形态（功能不受影响，只是双写风险回来）。

## 6. 验证输出

- `tests/test_broker.py` **37/37 通过**：注册表（同 sid 同实例 / factory 只跑一次 / drop 重建）、
  串行（两条同 sid 严格交替）、并行（不同 sid 同刻都在跑）、占用（`Busy` / `busy()` / `live()`）、
  ctx（冻结 / 唯一 turn_id / perm 回填 / scope / origin / with_perm）、异常（原样抛 + 闸门释放）、叫停。
- 关联回归 **8 支全绿**：`broker / controller / sessions_ui / desktop(32) / topbar(41) / sessions(24) / auto_resume_ui(22) / agent_split`。
- 手机接口回归：`phone_server 106/106`、`phone_layout`、`phone_session_gone 10/10`、`phone_tokens 23/23` 全绿。
- **真机冒烟**（重启 GUI 走新代码）：`Halm` 重启后手机 API `/api/state` 正常，
  `POST /api/chat` 一轮端到端通过，模型正确答出所在会话与入口：
  > 会话：12-29 10:47 · 手机对话　入口：S7c 联调（本轮未动文件）
- 全量回归：见 `var\tmp\regress-s7c.log`。
