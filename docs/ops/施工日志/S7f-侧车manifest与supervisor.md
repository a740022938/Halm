# S7f 侧车 manifest + 生命周期 supervisor（D05 + E03）

> 日期：2026-12-29　时段：11:25 → 11:45　tag：`s7f-supervisor-2026-12-29`

## 1. 目标与判据

方案 §4.7：**manifest 声明 + 父进程 supervisor 统一「启动 / 停止 / 健康探针 / 重启策略 / 关停顺序」**，判据「加一个示例 server 只写 manifest」。同一节还点名要顺带修 **P2-6 `_warm_mcp` 竞态（代次号防旧线程覆盖新 Manager）**。

自检清单：

1. 每台服务能起、能停，**一台起不来不挡别人**，失败原因逐台记账；
2. 关停**逆序**（后起的先关，它多半依赖先起的）；
3. 重启策略三档（`never` / `on-fail` / `always`），带次数上限；
4. 「要用这台了」的 `ensure()`：健康就不动，不健康按策略拉一把，`never` 不发脾气；
5. `_warm_mcp` 并发时**只有最后一发算数**，被盖掉的那一发自己把进程关干净；
6. `restart` / `order` 这类「怎么管」的默认值写在 manifest 里，用户配置写了就认用户的。

## 2. 改动清单

| 文件 | 改了什么 |
|---|---|
| `core/infra/supervisor.py` | **新增**：`Service`（start/stop/healthy 三个钩子注入 + 代次号 + 重拉计数）、`Supervisor`（`add/start/start_all/heal/ensure/stop/stop_all/clear/health/snapshot/errors`，`RLock` + 生命周期事件回调）、`Booted`（启动回执 dict）、`LatestGen`（「最后一发算数」令牌） |
| `core/mcp.py` | `Server.boot()`（起进程 + 握手 + 拉工具，合成一个「启动」动作）；`Manager` 内置 `Supervisor`，`load()` 改成「先登记服务 → 由 supervisor 逐台起 → 起成了才注册工具」；`close()` 走 `sup.clear()`（逆序关 + 清表）；`_caller` 调用前 `ensure()`，策略 `on-fail` 的插头能自愈；生命周期事件写进 `data/logs/agent-*.log` |
| `mcp/manifests/*.json`（5 份） | 补 `restart: "on-fail"`、`order`（disk 10 / browser 20 / freedl 30 / media 40 / beer 50 / demo 60）、`cwd: "{shell}"` |
| `core/mcpcfg.py` | `FALLBACK` 五台补 `cwd: "{shell}"`（与 manifest 的重置字段保持一致，护栏才认） |
| `ui/shell/probes.py` | `_warm_mcp` 接 `LatestGen`：**晚回来的那一发不再写 `self.mcp`**，并 `mgr.close()` 收掉自己那套进程 |
| `tests/test_supervisor.py` | **新增** 22 项：起停顺序 / 失败隔离 / 三档策略 / 次数上限 / 探针缺失与抛异常 / `LatestGen` / MCP 登记取 manifest |

跑法不变（`Manager.load` 对外签名没动）；看运行期证据：`data/logs/agent-YYYYMMDD.log` 里的
`mcp <name> 启动 gen=… …ms`、`mcp <name> 重拉 …`、`mcp 关停顺序：[…]`。

## 3. 决策与真坑

**3.1 supervisor 不认识 MCP，也不认识引擎**
三个钩子（`start` / `stop` / `healthy`）由调用方注入。这样同一套东西以后能管启动器拉起的 llama-server、sd-server、scheduler——方案 §4.7 要的就是这个：**加第 7 个 server 只写 manifest，不改代码**。测试里能用纯假服务把顺序、策略、失败隔离全跑一遍，不用真起进程。

**3.2 「重拉」为什么必须有次数上限**
`on-fail` + 每次调用前 `ensure()` = 一个坏掉的插头会在每轮对话里被反复拉起来。`max_restarts=3` 到顶后 `heal()` 直接返回「次数到顶」，不再动进程——否则用户看到的是「每句话都慢两秒」。

**3.3 `ensure()` 的返回是二元组 (可用?, 回执)**
不是抛异常：插头不可用是**正常业务状态**（用户没开浏览器、FreeDL 端口被占），工具层要把它变成一句人话回给模型，而不是把整轮对话打崩。`_caller` 里就是这么用的：`（插头 browser 不可用：…）`。

**3.4 P2-6 的实质不是「加锁」，是「谁有资格写回」**
加锁只能保证不撕裂，保证不了「旧结果覆盖新结果」。真正的判据是**代次号**：`_GENS.issue("mcp")` 拿到号，回来时 `is_current()` 才写 `self.mcp`；不是最新那一发的，**顺手 `mgr.close()`**——不然两套 server 会同时抢 9222 端口和数据文件。真机日志里已经能看到这个守卫在工作（启动阶段那两条 `mcp 关停顺序：['browser']` 就是被盖掉的一发在收自己）。

**3.5 撞墙：manifest 的 `restart` / `order` 进不了用户配置**
`mcpcfg` 的 `RESET_KEYS` 只管「重置为出厂」那几个字段，`migrate()` 不会把 `restart/order` 搬进 `cfg["mcp"]["servers"]`。硬塞进去会把「管理策略」变成「用户配置项」，还会让 `test_mcpcfg` 的快照对不上。所以 `Manager._build_supervisor` 直接读 `mcpcfg.manifest_of(name)` 兜底：**用户配置优先，manifest 给默认**。这也是「manifest 是身份、配置是覆盖」这条边界的延续。

**3.6 撞墙：给 manifest 加 `cwd` 把老护栏弄红了**
`test_mcp_manifests` 断言「manifest 的重置字段 == FALLBACK 快照」，manifest 多了 `cwd` 而 FALLBACK 没有 → 红。处理：**两份一起改**（FALLBACK 五台都补 `cwd: "{shell}"`），而不是把护栏放宽。这条护栏的价值就是逼着两边同步。

**3.7 真机验证**
重启 GUI 后 6 台（browser / disk / freedl / media / beer / demo）全部 `gen=1` 启动，耗时 68–173ms；`data/logs/mcp-*.log` 六份都在；手机端 `/api/state` 正常。

## 4. 遗留风险

| 编号 | 风险 | 现状 | 下一步 |
|---|---|---|---|
| R1 | supervisor 目前只接 MCP；启动器（llama-server / sd-server）与 scheduler 仍各起各的 | 明确未做 | 按方案并入 S7m「引擎抽象」：引擎写 manifest，supervisor 统一健康/关停 |
| R2 | `restart: on-fail` 对 freedl 这类「长下载」有副作用（进程真死了才会重拉，但重拉等于下载中断） | 已评估：只在**不健康**时才拉，下载中的进程是健康的 | 若以后要给 freedl 单独设 `never`，改它自己那份 manifest 即可 |
| R3 | 重拉上限 3 次是写死的默认值 | `Service(max_restarts=…)` 可传，但没接到界面上 | 设置页要不要露出「插头自愈」开关，等用户拍板 |
| R4 | `Supervisor.snapshot()` 还没有界面出口 | 数据结构已备好（name/running/healthy/restart/gen/started_at） | 随 S7l UI 地基接进「插头页/运行信息」 |
| R5 | 关停顺序只在进程退出路径（`Manager.close`）跑到；GUI 被强杀时走不到 | 与 S7e 同类：强杀不保证收尾 | 需要时在 `app.py` 的退出钩子里显式 `BROKER.cancel_all()` + `mcp.close()`（并入 S7j 可观测/收尾） |

## 5. 回滚

```
git reset --hard s7e-session-dir-2026-12-29
```

`core/infra/supervisor.py` 是新文件，`core/mcp.py` / `probes.py` / `mcpcfg.py` 的改动都是「包一层」：
回滚后 `Manager.load` 回到直接 `handshake` 的老路径，manifest 里多出来的 `restart/order/cwd` 是
**无害的多余字段**（老代码不读），不需要回滚数据。

## 6. 验证输出

- `tests/test_supervisor.py`：**22/22 通过**
- 关联子集（11 支）：`mcp` 54/54、`mcpcfg` 103/103、`mcp_manifests` 全过、`mcp_ui` 82/82、`plug` 43/43、`list_tools` 30/0、`lazy` 42/0、`tools_framework` 全过、`menu_external` 16/16、`silent_audit` 10/10、`supervisor` 22/22
- 真机：6 台 MCP `gen=1` 全起（68–173ms），`data/logs/agent-20261229.log` 有 6 条启动记录 + 2 条被代次号守卫收掉的关停记录
- 全量回归：**178 个脚本全绿，413s**，环境噪声跳过 3 个（approval/desk/see，前台播放器）——`var/tmp/regress-s7f.log`
