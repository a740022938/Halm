# 施工方案：拆 `core/agent.py`

> 2026-12-27 起草。**只搬家，不改逻辑**——这一条是整份方案的红线，
> 每刀都用「方法体源码逐字节相同」来证明，而不是靠跑通就算数。

## 一、为什么拆（实测，不是感觉）

| 指标 | 现状 |
|---|---|
| `core/agent.py` | **2027 行**（全仓第二是 `core/phone/page.py` 1751） |
| `class Agent` | 44 个方法、1485 行，**没有基类** |
| `run()` | **481 行**：拼提示词、认寒暄、查断点、跑工具批、验产物、收尾交代，六件事挤在一个函数里 |
| `_exec_one()` | 181 行：一把工具从审批到回执的全流程 |
| 外部依赖面 | UI/手机只碰 13 个成员：`run / stop / use_session / add_user / resolve_approval / resolve_answer / resolve_grant / cfg / emit / client / session / _pname / _pname_raw / _ratio_key` |
| 测试依赖面 | 9 个模块级名字：`Agent / SYSTEM_TMPL / SYSTEM_CHAT_TMPL / _local_identity / jobs_brief / images_text / wire_message / _groups_for / _ui_args` |

结论：**依赖面很小、内部很挤**——这正是能安全拆的形状。怕的不是文件大，是
「想改收尾自检，得先在 481 行里找到它在第几步」。

## 二、切法总览

仓库已有的拆法惯例是 **mixin**（`ui/window/rightpane.py::RightPaneMixin`、
`ui/window/sessions.py::SessionsMixin`），本方案沿用：`Agent` 变成
「组合若干 mixin 的薄壳」，成员名一个都不改（`self._xxx` 照旧能访问，
UI/测试/脚本零改动）。

| 新文件 | 内容 | 约行数 | 风险 |
|---|---|---|---|
| `core/agent_prompt.py` | 三套系统提示词模板 + `jobs_brief` / `_local_identity` / `_is_local_endpoint` / `recent_digest` / `_cap_digest` / `memory_digest` / `images_text` / `_ui_args` / `wire_message` / `_groups_for` / `ATTACH_RE`（**全是模块级函数，不碰 self**） | ~390 | 极低 |
| `core/agent_dialog.py` | `DialogsMixin`：审批挂起与回话（`_ask` / `resolve_approval`）、模型提问（`_ask_user` / `resolve_answer` / `_need_confirm`）、目录授权（`_confirm_grant` / `resolve_grant`） | ~110 | 低 |
| `core/agent_emit.py` | `EmitMixin`：产物卡（`_emit_artifact` / `_emit_marked` / `_unwrap_plan`）、界面底账（`_ui_tool` / `_ui_brief_data` / `_on_progress` / `_on_metrics` / `_on_usage`）、图喂（`_image_turn` / `_img_note`） | ~170 | 低 |
| `core/agent_state.py` | `StateMixin`：断点账（`_pickup` / `_save` / `_save_open` / `_face_fields`）、会话切换与比例（`use_session` / `_ratio_key`）、能力校正（`_reconcile_vision` / `thinking_on`）、`add_user` / `reset` / `_memory_candidates` | ~240 | 中低 |
| `core/agent_tools.py` | `LoopToolsMixin`：`_guard` / `_par_ok` / `_batches` / `_run_group` / `_exec_one` / `_hide_secrets` / `_trace_tool` / `_call_key` | ~310 | **中高**（`_exec_one` 是审批+执行+回执的接缝） |
| `core/agent_finish.py` | `FinishMixin`：`_finish` / `_abort` / `_close_turn` / `_wall_stop` / `_limit_wrap` | ~130 | 中低（收尾决定「界面解不解锁」） |
| `core/turn_prompt.py` | `TurnScaffold`：把 `run()` 里那五个闭包（`schemas_now` / `pending_text` / `locked_text` / `open_text` / `system_now` / `compose`）提成带参数的方法 | ~230 | **高**（唯一需要动逻辑形态的一刀） |
| `core/agent.py` | 只剩：模块 docstring、re-export、`Agent` 类壳、`__init__`、`run` 的循环骨架（**目标 ≤ 450 行**） | ~430 | — |

## 三、顺序与每刀的验收

原则：**风险从低到高，一刀一 commit，每刀都能单独 revert。**

### 刀 1：`agent_prompt.py`（纯函数搬家）

搬 10 个模块级函数 + 模板常量 + `ATTACH_RE`。
`core/agent.py` 顶部改 `from .agent_prompt import (…, ATTACH_RE)`，
**保留同名 re-export**，测试 `from core.agent import wire_message` 照旧。

验收：
- `git diff` 里 `core/agent.py` 只有「删块 + import」，`agent_prompt.py` 是纯新增；
- `scripts/check_moved.py --pair core/agent.py:old core/agent_prompt.py` 报「10 个函数体源码完全一致」；
- `regress.ps1 -Only jobs_brief,ocr,presets,restore_ui,vision_reconcile,artsession,caps,remind`（用到这些名字的测试）+ `test_list_tools`；
- `python -c "import core.agent"` 后 `Agent` 能建。

### 刀 2：四个 mixin 一次搬（dialogs / emit / state / finish）

这四个之间没有调用交叉，且都不碰 `run()` 的局部变量，搬法是同一个机械动作，
合成一刀（分成四刀也得跑四遍全量，收益不抵工时）。

做法：
1. 每个新文件写 `class XxxMixin:`，方法体**原样复制**（含注释与 docstring）；
2. `core/agent.py` 里 `class Agent(DialogsMixin, EmitMixin, StateMixin, FinishMixin):`
   并删除已搬走的方法；
3. 新文件顶部 import 用**绝对导入**（`from . import attach, config, …`），
   并加一句模块级注释「本文件不得 import core.agent（会成环）」。

验收：
- `check_moved.py` 报 **33 个方法体**逐字节一致（对话 7 + 界面/产物 10 + 状态 11 + 收尾 5）；
- 方法总数守恒：`44 = agent.py 里剩的 3（`__init__` / `run` / `stop`）+ 33 + 8`，脚本断言；
- `regress.ps1 -Only approval,ask,artifact,artmedia,error_finish,wall,limit,rightwidth,restore_ui,secret,vision_reconcile`；
- 真机 `smoke_ui.py` 起窗 + 手工发一句「你好」（寒暄路径会走 `_finish`）。

### 刀 3：`agent_tools.py`（执行接缝单独一刀）

`_exec_one` 是审批 → 缓存 → 并行 → 回执 → 图喂的接缝，牵 `dispatch` / `treg` /
`_trace` / `_artifacts` / `_fails` / `_dog` / `_nudge` 七处状态。搬它的时候
**只搬不改**，特别盯住：

- `treg.ASK_HANDLER = self._ask_user` / `treg.PROGRESS = self._on_progress`
  这两处赋值仍在 `run()` 的 `try` 里（别跟着搬进 mixin）；
- `self._wall` / `self._wall_stop()` 的先后顺序不变。

验收：
- `check_moved.py` 报 8 个方法体一致；
- `regress.ps1 -Only parallel,dispatch,wall,watchdog,nudge,patch,desk,save,access,secret`；
- 全量 `-Cloud`（这一刀值得一次全量）。

### 刀 4：`turn_prompt.py`（`run()` 瘦身，唯一动形态的一刀）

把 `schemas_now / pending_text / locked_text / open_text / system_now / compose`
六个闭包提成 `TurnScaffold(cfg, session, small, mem_txt, cs, nothink, max_steps)`
的方法，`run()` 里改叫 `sc = TurnScaffold(...)`、`sc.compose()`。

规则：
- 闭包读的局部变量一律**显式传参或进构造**，不往 `self` 上挂临时状态
  （`self` 已经是 40 多个属性的账本，再挂就白拆了）；
- `job_notes` 的「一轮只取一次」用实例字段 `sc._tide`，语义不变；
- 提示词正文**一个字都不改**——用 `test_compose_summary` / `test_caps` /
  `test_artsession` 的现成断言兜（它们逐段比 system 文本）。

验收：
- 搬家前后各跑一次「同配置同会话，打印 system+compose 的 tokens 与首尾 200 字」，
  两段 diff 为空（`work/prompt-before.txt` / `-after.txt`）；
- `regress.ps1 -Only compose_summary,caps,artsession,lazy,small,plan,limit,empty_reply,open,resume`；
- 全量 152。

### 刀 5：收版面 + 文档

- `agent.py` 头顶写清「这个类由哪些 mixin 组成、每个负责什么、`run()` 的六段各在哪」；
- `docs/架构.md` 的目录树把 `core/agent*.py` 六件列出来（现在只一行「循环中枢」）；
- 封板记录 #225，附最终行数表。

## 四、「没改逻辑」怎么证明

新增 `scripts/check_moved.py`（一次性工具，留在 `scripts/` 里给以后拆分复用）：

```
venv\Scripts\python.exe scripts\check_moved.py --before HEAD~1 --after HEAD
```

它做三件事：

1. 用 `ast.get_source_segment` 把「旧文件里的每个函数/方法体」和「新文件里同名同签名的」
   取原文，**去空行后逐字节比较**，不一致就列出来；
2. 断言方法/函数**总数守恒**（分散到多个文件也算总数）；
3. 断言 `core/agent.py` 仍然 `from` 出那 9 个测试在用的名字（`import` 后 `getattr` 试一遍）。

判据：**三个都过才算这刀成立**。跑不通就 revert，不带着改。

## 五、兼容与红线

- **成员名不改**：mixin 拆分靠继承，`self._pickup` / `agent.resolve_approval` 全部照旧。
- **re-export 保留**：`core/agent.py` 继续导出那 9 个名字（`_ui_args` 这种带下划线的
  是测试在用，注释里写明「仅为兼容测试，新代码请从 agent_prompt 取」）。
- **不动的东西**：`core/tools/registry.py` 与 87 个工具的装载（`test_av/conv/desk/patch`
  里四处硬编码 87）；`run()` 的六段**顺序**；提示词正文；`dispatch` 的并行策略。
- **不许新起线程/新起进程**：拆分只搬文件，不改并发模型。
- 每刀前 `git status` 必须干净（工作树静止），跑完回归再动下一刀。

## 六、风险与兜底

| 风险 | 兜底 |
|---|---|
| mixin 搬漏一处 `self.xxx` 依赖（例如某 mixin 用了只在 `__init__` 才设的属性顺序） | `check_moved.py` 比方法体；`__init__` 不动，所以顺序不变 |
| 循环 import（mixin ↔ agent） | 新文件只 import `core.*` 兄弟模块，绝不 import `core.agent`；`check_moved.py` 加一条「新文件里不许出现 `from .agent`」 |
| `run()` 瘦身后 `self._dropped` / `self._sch` / `self._est` 的写入时机变了 | 刀 4 单独一刀 + 搬家前后 prompt diff 双跑 |
| 大文件搬到新文件后 `python -X importtime` 变慢 | 拆分不改 import 链深度（都是同层兄弟），实测对比一次启动耗时，>10% 就查 |
| 回归里那些「数 87 个工具」的测试挂了 | 红线：不碰注册表；真挂了就是搬错，revert |

## 七、时间盒

刀 1 / 刀 2 / 刀 3 各约 1 次全量回归的工时；刀 4 最贵（要双跑 prompt 对账）；
刀 5 半天。整体按「一天两刀」推，中途任何一刀过不了 `check_moved` 就停在那刀，
不往下推。
