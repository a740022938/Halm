# 施工日志 · 看板

> 迁移与架构改造的唯一进度来源。规则见 §使用规范，与 `docs/ops/迁移方案-Halm.md` §6 一致。

## 当前进度

| 阶段 | 内容 | 状态 | 开始 | 完成 | 日志 |
|---|---|---|---|---|---|
| S0 | 基线冻结（四刀提交 · 回归 · tag · 冷备） | 已完成 | 12-29 02:20 | 12-29 02:45 | [S0-基线冻结](S0-基线冻结.md) |
| S1 | 建树（复制到 `D:\Halm`，保留 `.git`） | 已完成 | 12-29 02:47 | 12-29 02:52 | [S1-建树](S1-建树.md) |
| S2 | 目录重排（docs/scripts/assets/config 分类） | 已完成 | 12-29 02:53 | 12-29 03:05 | [S2-目录重排](S2-目录重排.md) |
| S2.5 | 更名 Halm（Agent Shell → Halm，56 文件/175 处） | 已完成 | 12-29 03:31 | 12-29 03:39 | [S2.5-改名](S2.5-改名.md) |
| S3 | 环境重建（自持 venv + pyvenv.cfg） | 已完成 | 12-29 03:41 | 12-29 03:47 | [S3-环境重建](S3-环境重建.md) |
| S4 | 验收（import · 回归 · CLI） | 已完成（163/166，3 个待补跑） | 12-29 03:50 | 12-29 04:02 | [S4-验收](S4-验收.md) |
| S5 | 补引擎（engines / runtime） | 已完成（并入 S3） | 12-29 03:44 | 12-29 03:46 | 见 S3 日志 §4 |
| S6 | 切主（3 天真实使用 → 改 3 处指向 → legacy） | **进行中**：三处指向全改完（`.lnk` / `extra_roots` / 启动器条目）+ 运行态继承（`data\attachments` 13→150）+ 手机端端到端一轮 + **自治任务真机三闭环 A/B/C 全 DONE**；切主收尾已脚本化（`scripts/ops/cutover_to_halm.py`，干跑通过，待三天期满 `--apply`）。「真用三天」自 12-29 起算 | 12-29 09:40 | | [S6-首启冒烟-预演](S6-首启冒烟-预演.md) · [S6-1-开手机接入](S6-1-开手机接入与真机验票.md) · [S6-2-切主指向与自治闭环](S6-2-切主指向与自治闭环.md) |
| S7a | 止血四项（P1-1 线程池 / P1-3 unattended / P1-2 会话副本 / P2-4 原子写） | 已完成（并入 S0 四刀） | 12-29 02:20 | 12-29 02:45 | 见 S0 日志 |
| S7b-1 | 写禁区（config/ · data/sessions/ · 源码）+ 额外目录去 ROOT + shell/exec 同过闸 | 已完成 | 12-29 04:00 | 12-29 04:35 | [S7b-1-写禁区](S7b-1-写禁区.md) |
| S7b-2 | 密钥 DPAPI 加密 + 清掉明文历史备份（41 文件 / 109 处，残留 0）+ 护栏 21 项 | 已完成（171/171 全绿） | 12-29 13:40 | 12-29 15:05 | [S7b-2-密钥落盘加密](S7b-2-密钥落盘加密.md) |
| S7b-3 | 远程/自治「无人可问一律拒绝」（G2）+ 三处留痕 + 扩权不挂起直接拒 | 已完成（173/173 全绿） | 12-29 15:20 | 12-29 16:05 | [S7b-3-无人值守一律拒绝](S7b-3-无人值守一律拒绝.md) |
| S7b-4 | 入场券换 cookie（P2-1 后半）+ 产物文件 LRU 与分块 Range（P2-5）| 已完成（174/174 全绿） | 12-29 16:20 | 12-29 17:25 | [S7b-4-换票与分块](S7b-4-换票与分块.md) |
| S7b-5 | 权限四件套收成冻结 `Perm` + 按调用显式传参（D01-C）+ 老全局赋值当场报错 | 已完成（175/175 全绿） | 12-29 17:40 | 12-29 18:55 | [S7b-5-权限快照](S7b-5-权限快照.md) |
| S7c | 单一编排入口：`core/runtime/` 的 TurnContext + TurnBroker（按 sid 串行 / 会话即实例 / ctx 下发），手机与桌面两条入口全改走它 | 主体完成（`test_broker` 37/37；关联 8 支 + 手机 4 支全绿；真机重启后手机端端到端通过）。**自治 Runtime 未接**（与桌面共用会话，接了会静默排队，留给 S7e 之后） | 12-29 11:05 | 12-29 12:05 | [S7c-单一编排入口](S7c-单一编排入口.md) |
| S7c-1 | 目录树对齐第一步：import 绝对化（255 处/96 文件）+ L1 归位 `core/infra/`（6 模块） | 已完成（165/165 全绿） | 12-29 05:10 | 12-29 05:52 | [S7c-1-目录树对齐](S7c-1-目录树对齐-import绝对化与infra归位.md) |
| S7c-2 | `core/agent/` 同名包化（8 件：loop/prompt/turn_prompt/tools/state/dialog/emit/finish） | 已完成（165/165 全绿） | 12-29 06:05 | 12-29 06:52 | [S7c-2-agent包化](S7c-2-agent包化.md) |
| S7c-3a | `core/tools/_framework/` 五件套下沉（registry/dispatch/validate/errors/loader） | 已完成（166/166 全绿） | 12-29 07:10 | 12-29 07:38 | [S7c-3a-框架层下沉](S7c-3a-框架层下沉.md) |
| S7c-3b | 85 个工具按域分目录（8 域 / 40 模块，`builtin/` 消失） | 已完成（166/166 全绿） | 12-29 08:20 | 12-29 09:05 | [S7c-3b-工具按域分家](S7c-3b-工具按域分家.md) |
| S7c-4 | `ui/` 拆 shell / views / widgets / dialogs / theme（29 件搬迁 · 114 条引用 · 新增形状护栏） | 已完成（167/167 全绿） | 12-29 09:40 | 12-29 11:10 | [S7c-4-界面五件套](S7c-4-界面五件套.md) |
| S7c-5 | `core/phone/` 三拆（server / remote / static + netutil）· 新增手机形状护栏与源码路径活性护栏 | 已完成（169/169 全绿） | 12-29 11:20 | 12-29 12:05 | [S7c-5-手机层三拆](S7c-5-手机层三拆.md) |
| S7c-6 | `mcp/manifests/` 侧车声明（5 份）+ 内核 `builtin_specs()` 改读 manifest、FALLBACK 兜底 | 已完成（170/170 全绿） | 12-29 12:20 | 12-29 13:05 | [S7c-6-插头侧车manifest](S7c-6-插头侧车manifest.md) |
| S7c-7 | `scripts/` 四域**复核**归位：锚点一律 `parents[2]`（修 6 处指错 + 15 处 `insert(".")`）· 63 文件跑法路径校准 · `tests/` 三支手动脚本搬 `dev/` · `regress -Smoke` 路径修正 · 新增脚本形状护栏 10 项 | 已完成（176/176 全绿） | 12-29 09:05 | 12-29 09:55 | [S7c-7-scripts四域复核归位](S7c-7-scripts四域复核归位.md) |
| S7d | 配置分层（D06：三层 + 结构自检 + 原子写；P2-2 幽灵模型） | 已完成（`test_config_selfcheck` 29/29、`test_model_ctx` 45/45；全量 174 跑 3 跳，2 项 GUI 噪声单跑复绿） | 12-29 10:25 | 12-29 11:05 | [S7d-配置分层与自检](S7d-配置分层与自检.md) |
| S7e | 会话即目录（D07）：`data/sessions/<sid>/` = state.json + transcript.jsonl（追加式 + retry 标记 + `valid_line` 有效末行指针）+ overrides.json；旧单文件档懒迁移 + 迁移器 `scripts/ops/migrate_sessions.py`（干跑/--apply，冷备 `var/archive/sessions-legacy/`） | 已完成（`test_session_dir` 39/39；关联 7 支全绿；全量 177 全绿 404s；真数据 3 条迁完 0 失败，另处置 1 条旧进程残渣）。产物/附件目录**位置留好但没搬**（写禁区会挡工具写，见日志 §3.4） | 12-29 11:05 | 12-29 11:20 | [S7e-会话即目录](S7e-会话即目录.md) |
| S7f | 侧车 manifest + 生命周期 supervisor（D05/E03）：`core/infra/supervisor.py` 统一启动/停止/健康/重拉策略（never·on-fail·always + 次数上限）/逆序关停；`Manager` 每台 server 登记成一台服务，调用前 `ensure()` 可自愈；P2-6 `_warm_mcp` 接 `LatestGen` 代次号，晚回来的一发不再覆盖且自收进程 | 已完成（`test_supervisor` 22/22；关联 11 支全绿；真机 6 台 MCP gen=1 全起 68–173ms；全量 178 全绿 413s） | 12-29 11:25 | 12-29 11:45 | [S7f-侧车manifest与supervisor](S7f-侧车manifest与supervisor.md) |
| S7g | 工具分域与能力契约（D08/D10）：8 个域各一行 `DOMAIN` 声明（name/label/caps/desc），`domains.py` 用 AST 读声明（不 import 域包）；`loader.domain_of()` **按模块路径**定域（不按 `group`），装载后校验「工具 mode 必须被本域 caps 覆盖」 | 已完成（`test_domains` 20/20；护栏当场揪出 office/system 的 3 个 exec 工具声明写小；关联 7 支全绿；全量 178 全绿见 §6.1） | 12-29 12:05 | 12-29 12:35 | [S7g-工具分域与能力契约](S7g-工具分域与能力契约.md) |
| S7h | 状态归位全量（D01-B）：`TurnContext` 收下本轮工具表状态（`ToolState`：挂哪些组/锁哪些组/停用/配置段）与 `ask`/`progress` 两个回调，registry 全部改读 `cur_*()`（没人绑才退回进程默认）；`registry.bind(ctx)` + `dispatch.run(ctx=…)` 把 ctx 带进执行工具的**子线程**重新绑；`enable_group` 当轮生效（写同一份 `ToolState`）；新增 `run_agent()` 按签名决定带不带 ctx | 已完成（`test_turn_ctx` 22/22（含「内核无裸全局」静态护栏）；关联 14 支全绿；全量见 §6.1） | 12-29 12:40 | 12-29 13:20 | [S7h-状态归位与TurnContext](S7h-状态归位与TurnContext.md) |
| S7i | 事件总线与命令口（D03）：`core/runtime/bus.py` 的 `Bus`（seq/ts、每会话环形缓冲 500 条、`subscribe(sid=)`、`since()` 补课、订阅方出错只记账）+ `Commands`（未注册明确 `KeyError`）；`BROKER` 发 `turn_started`/`turn_finished`（跑崩也发带 `error`）；`Agent` 的 emit 经 `_tee` 进总线并补 `sid/turn_id`；手机层改订阅总线、换会话换订阅 | 已完成（`test_bus` 26/26（含真跑一轮 9 条事件全带 sid/turn_id）；关联 9 支全绿；全量第一轮红 1（新兜底未标记）→ 补理由后 181 全绿 420s） | 12-29 13:30 | 12-29 14:05 | [S7i-事件总线与命令口](S7i-事件总线与命令口.md) |
| S7j | 可观测性（D11/E02）：`core/infra/errcode.py` 稳定错误码（`HALM-E-` + 出错点 sha1 前 8 位，非递增号）；`problem()` 行尾缀码并返码、`ON_PROBLEM` 回调槽；`core/runtime/observe.py` 的 `Tracer` 订阅总线写 `var/log/trace/<sid>.jsonl`（正文只记长度）+ `metrics.jsonl` 一轮一行 + `errors.jsonl`；`find(code)` 翻码回原文 | 已完成（`test_observe` 31/31；关联 9 支全绿；全量见 §6.1） | 12-29 14:10 | 12-29 15:05 | [S7j-可观测性](S7j-可观测性.md) |
| S7l-1 | 内核门面与面板注册表（U01/U02 地基）：`ui/shell/adapter.py` 只读门面（事件/会话/叫停/指标/错误码/能力域，**不 import Qt、不造 Agent**）；`ui/shell/panels.py` 的 `PanelSpec`+`PanelRegistry`（planned 一等公民、`make()` 三种结果、惰性工厂）；`PlaceholderCard` 占位卡 + QSS 三条；命令口补六条默认命令 | 已完成（`test_panels` 30/30（含 AST 护栏）；关联 11 支全绿；全量见 §6.1） | 12-29 15:10 | 12-29 16:05 | [S7l-1-内核门面与面板注册表](S7l-1-内核门面与面板注册表.md) |
| S7l-2 | 右栏改从注册表取面板（U02 接线）：`main_window` 删掉四条 `from ui.views… import`，四页改 `PANELS.make(id)`（属性名与信号连线不动）；接线护栏进测试（不 import 视图页 / 不自己 new / 确实走注册表） | 已完成（`test_panels` 33/33；真机截图与改动前一致；全量见 §6.1） | 12-29 16:10 | 12-29 16:45 | [S7l-2-右栏改从注册表取面板](S7l-2-右栏改从注册表取面板.md) |
| S7m-1 | 引擎抽象地基（E1/E2）：`core/infra/engine.py` → 包（`_endpoint.py` 原样搬、`__init__` re-export 老 API）；`manifest.py` 字段校验 + `${ROOT}/${MODELS}` 占位；`registry.py` 扫 json（坏一份记一份、重名拒收、`order()` 拓扑排序报环）；`manifests/llama-server.json`、`sd-server.json` | 已完成（`test_engine_manifest` 33/33；关联 10 支全绿；未接管进程，起停留 S7m-2） | 12-29 16:50 | 12-29 17:40 | [S7m-1-引擎抽象与manifest](S7m-1-引擎抽象与manifest.md) |
| S7k | 按需扩展（E01/E04）：**按方案留白，不建 `apps/`**——现在只有一件真实业务，空目录会被误当承诺；契约已有三处落点（能力域声明 S7g / 面板注册表 S7l / 引擎 manifest S7m-1）。触发条件与最小形状写进 `docs/architecture/S7k-按需扩展留白-2026-12-29.md` | 已完成（留白决策 + 触发条件；无代码变更，故不打 tag） | 12-29 17:45 | 12-29 17:50 | [S7k-按需扩展留白](../architecture/S7k-按需扩展留白-2026-12-29.md) |
| S7o-1 | 设计系统地基（UI 换皮第一铲，只动地基不动页面）：`core/tokens.py` 成为**颜色唯一来源**（DARK/LIGHT 各 46 键 + 字阶 5/间距 6/圆角 4/动效 6 档 + 三族字体）；`core/palette.py` 降为读取层（老键名全保留）；`ui/theme/motion.py` 动效基座（`MOTION.ms()` 关掉返 0、`follow_system()` 读系统设置）；`ui/` 里 11 处硬写白色与 3 处自绘兜底色收进 token；`tests/test_tokens.py` 14 项护栏（ui/ 无十六进制、QSS 每个 hex 须有出处、深浅键集相等） | 已完成（`test_tokens` 14/14；全量 189 支全绿 415s；修前红 1 支 `test_silent_audit`，见日志 §3.7） | 12-29 14:05 | 12-29 14:46 | [S7o-1-设计系统地基](S7o-1-设计系统地基.md) |
| S7o-2 | 拼装件（`ui/widgets/kit.py`）：`Card`（标题/说明/正文，`add_row` 直出表单行）、`FormRow`（标签定宽 132 + 说明缩进）、`Switch`（36×20 自绘，程序设值不播、用户拨动才播、`MOTION.off()` 直接终态）、`NumberField`（关原生箭头 + 自画步进 + 单位）、`EmptyState`（虚线框）、`Chip`（四色风险）、`StatCard`（数字 + 右下小折线）、`button()` 四变体、`Band`（卡片内透明横排容器）；QSS 加 18 条选择器，全走 token | 已完成（`test_kit` 76/76；关联 9 支全绿 7s；全量 190 支全绿 407s） | 12-29 14:46 | 12-29 14:58 | [S7o-2-拼装件](S7o-2-拼装件.md) |
| S7o-3 | 设置·模型页重排：一根 `QFormLayout` 拆成**五张卡**（连接/推理/行为/目录/通知与语音），每卡一句说明；动作按钮（测试连接/一键接管/同步列表/探测工具调用）搬进「连接」卡头；`FormRow` 分三档宽度（宽类占满 / 数字定宽 168 / 其余站左）；顺手修掉**一直存在**的静默失败——图标全在 `assets/brand/` 而主题按 `assets/` 拼路径，`image:url()` 失败不报错，下拉框从来没有箭头、勾选框没有对勾；新增 `_BRAND` 与两条护栏（QSS 引图必须真在盘上、必须从 brand 取） | 已完成（`test_tokens` 16/16、`test_kit` 76/76；全量 190 支全绿 402s） | 12-29 14:58 | 12-29 15:44 | [S7o-3-设置模型页重排](S7o-3-设置模型页重排.md) |
| S7o-4 | 工具页换皮：85 张「一条一行」的卡改成**两列卡墙**（62px 定高、中文名 + 风险胶囊 + 单行说明，英文名收进悬停）；顶部加**七枚筛选胶囊**（全部/已开/已关/只读/写文件/执行/MCP，数字实时），胶囊同时充当风险图例；卡片左侧 3px **风险色条**（只读灰/写蓝/执行琥珀），琥珀开关只给 exec；筛完按可见集合重排（不留窟窿）；列数按滚动区视口宽 2/1 切换，滚动对齐改「等 rangeChanged」 | 已完成（`test_tool_settings` 36→46 项全过；关联 12 支全绿 10s；全量 190 支全绿 405s，首遍红 1 支系被我 TaskStop 留下的残留，见日志 §6.1） | 12-29 15:44 | 12-29 16:41 | [S7o-4-工具页卡墙](S7o-4-工具页卡墙.md) |
| S7o-5…S7o-n | 页面换皮：插件页（启动器拆到引擎管理、空态收成提示卡 + 「探测工具」大按钮）→ 存储页（KPI 大数字 + danger 按钮）→ 能力页（`capability` 面板）→ 自治弹窗 → 主窗口三栏；字阶护栏随页面一起收 | 未开始 | | | 逐段另立日志 |
| S7m-2…S7n | supervisor 接管引擎起停 → 视图迁移（以 `docs/architecture/架构方案-v1.3-定稿-2026-12-29.md` §8 为准） | 未开始 | | | 逐段另立日志 |

## 使用规范

1. **开工先建日志**：文件名 `S{序号}-{短名}.md`，从 `_模板.md` 复制，先把「目标」写完再动手。
2. **收工必须填完**：改动清单、验证命令与**真实输出**、遗留、回滚。验证输出要粘原文，不许写"已验证"了事。
3. **状态只有两态**：`未开始` / `已完成`。做了一半就写 `未开始`，在日志里写清卡在哪。
4. **不写日志 = 这阶段没做完。**
5. 决策类变更不要改日志，改 `docs/architecture/ADR-*.md` 或迁移方案，然后在这里留一行指过去。

## 规则一句话

> 任何一次"改完了"，都要能回答三个问题：改了什么文件、用什么命令证明它对、出问题怎么退回去。答不出，就不算改完。
