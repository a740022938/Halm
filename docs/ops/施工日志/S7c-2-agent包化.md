# S7c-2 `core/agent/` 同名包化（L3 编排层落地）

- 施工日期：2026-12-29
- 依据：`docs/architecture/架构方案-v1.3-定稿-2026-12-29.md` §6（目标树 `core/agent/`）
- 前置：S7c-1（import 绝对化 + `core/infra/`，tag `arch-tree-b1-2026-12-29`）
- 结论：**已完成**。全量回归 165/165 全绿；`from core.agent import X` 老写法一行未改照常可用。

---

## 1. 目标

`core/` 根下躺着 7 个 `agent*.py` + `turn_prompt.py` 共 8 件、约 2,200 行。它们本来就**只是逻辑上的一层**（主循环 + 五个 mixin + 提示词 + 一轮装配），物理上却和 69 个业务模块平铺在一起，看不出谁是谁的。

这一刀把 8 件收进 `core/agent/` 目录，并且**对外入口一个不改**——这是"目录搬家"和"接口搬家"分开做的关键：前者动文件，后者才动调用方。调用方 121 处里，绝大多数是 `from core.agent import Agent` 这种，搬完一个字都不用改。

L3 层就此有了一段可以被自动检查的边界：`core/agent/` 只许向下依赖 `core.tools`（L2）与 `core.infra`（L1），不许 import `ui`。

---

## 2. 改动清单

### 2.1 搬迁（一律 `git mv`，保留历史）

| 原路径 | 新路径 | 角色 |
|---|---|---|
| `core/agent.py` | `core/agent/loop.py` | `Agent` 主循环（构造 / run / stop） |
| `core/agent_prompt.py` | `core/agent/prompt.py` | 三套提示词模板 + 消息拼装（纯函数） |
| `core/turn_prompt.py` | `core/agent/turn_prompt.py` | `TurnScaffold`：一轮的 system / schemas / 预算 |
| `core/agent_tools.py` | `core/agent/tools.py` | `LoopToolsMixin`：工具分批、并发、执行接缝 |
| `core/agent_state.py` | `core/agent/state.py` | `StateMixin`：断点账、会话切换、口径校正 |
| `core/agent_dialog.py` | `core/agent/dialog.py` | `DialogsMixin`：审批 / 提问 / 授权挂起 |
| `core/agent_emit.py` | `core/agent/emit.py` | `EmitMixin`：产物卡、进度、用量、图喂 |
| `core/agent_finish.py` | `core/agent/finish.py` | `FinishMixin`：收尾、中止、跑满兜底 |

### 2.2 `core/agent/__init__.py`：懒加载入口（本刀的关键设计）

不能简单地写 `from core.agent.loop import *`——那会让 `import core.agent.prompt` 这种「只想拿纯函数」的导入顺手把主循环（以及它背后的 tools / client）全拖进来，`tests/test_agent_split.py` 里专门有一条子进程断言钉死了这个性质。

所以用 PEP 562 的模块级 `__getattr__`：

- 取名字时先看是不是子模块名（`loop` / `prompt` / `tools` …），是就直接返回模块；
- 否则按 `prompt → turn_prompt → loop` 的顺序找符号，**便宜的先试**，主循环最后；
- 因此 `from core.agent import Agent` 照样有效（触发 `__getattr__` 才加载 loop），而 `from core.agent import _groups_for` 只加载 prompt。

`__init__.py` 的 docstring 同时写清了 L3 的依赖纪律（不许 import ui）。

### 2.3 引用重写（8 组路径映射）

`core.agent_prompt / agent_tools / agent_state / agent_dialog / agent_emit / agent_finish / core.turn_prompt` → 全部改成 `core.agent.<对应子模块>`，共改动 19 处（7 个文件）。

### 2.4 测试与脚本的三处语义修正（不是简单改名）

**这是本刀唯一的真坑**：有些地方写的 `core.agent.tools` 原本**不是**模块路径，而是「`core.agent` 这个模块的属性 `tools`（它 `from core import tools` 进来的）」。搬完之后 `core.agent.tools` 变成了真的子模块，`mock.patch` 的解析顺序改了，属性 `call` 就找不到了。

| 原写法 | 实际含义 | 改成 |
|---|---|---|
| `mock.patch("core.agent.tools.call")` | `core.tools.call`（模块属性穿透） | `core.tools.call` |
| `mock.patch("core.agent.journal.clear")` | `core.infra.journal.clear`（同上） | `core.infra.journal.clear` |
| `mock.patch("core.agent.verify.note")` | `core.verify.note`（同上） | `core.verify.note` |
| `from core import abilities, agent_prompt, presets` | 取包的属性 | `from core.agent import prompt as agent_prompt` |

同类还有两处**诊断标签**（只在日志里印出来，不影响逻辑）：`problem("core.agent.job_notes", …)` → `core.agent.turn_prompt.job_notes`，`problem("core.agent._emit_artifact", …)` → `core.agent.emit._emit_artifact`。改它是因为标签要能指回真实位置。

### 2.5 `tests/test_agent_split.py` 同步（形状护栏搬到新路径）

护栏的**判据本身也升级了**，不只是改路径：

- 六个 mixin 的 import 改成 `core.agent.dialog / emit / finish / state / tools`；
- 「不成环」从「不 import `core.agent`」改成「**不 import 整包或主循环 `core.agent[.loop]`**」——同层兄弟用完整路径 import 是正常依赖，不该被误判；
- 子进程那条从「单导入 `agent_prompt` 不牵出 `core.agent`」改成「**单导入 `core.agent.prompt` 不牵出 `core.agent.loop`**」——包结构下前者不可能成立，后者才是真收益。

### 2.6 文档同步

`docs/architecture/架构.md` 的目录树重写：新增 `core/infra/` 与 `core/agent/` 两个子树，删掉已经平铺进 infra 的 `logging.py / config.py / store.py / events.py` 四行旧条目，正文两处指向 `core/agent_tools.py` / `core/agent.py` 的说明改到新路径。

`docs/archive/封板记录.md` 等历史档案**不动**——那是当时的事实，不追改。

---

## 3. 验证输出

- `compileall core ui mcp tools tests scripts`：通过。
- 形状护栏 `tests/test_agent_split.py`：**全过**（含新的「不牵出主循环」子进程断言）。
- 逐个单导入 9 个模块（`core.agent.prompt / turn_prompt / state / dialog / emit / finish / tools / loop` + 包本身）：全部 `ok`，无循环导入。
- 工具注册：`loader.load_builtin()` 后 **85**；`load_user_tools()` 再 +2 = 87（用户插件位 `tools/image`、`tools/media`）。与 S7c-1 口径一致，没丢工具。
- 全量回归：`tests/regress.ps1` → **165/165 全绿**（vector 见 §4.1 的两轮记录）。
- 日志：`var/tmp/regress-s7c2-agent.log`（首轮 4 红）、`regress-s7c2-agent-final.log`（终轮全绿）。

### 3.1 首轮 4 红的排查过程（留档，因为这类红最容易误判成"搬坏了"）

首轮回归 4 个红：`test_abilitybar`（ImportError: cannot import name 'agent_prompt' from 'core'）、`test_nudge` / `test_wall` / `test_watchdog`（AttributeError: module 'core.agent.tools' does not have the attribute 'call'）。

**都不是代码搬坏了**：全部是"字符串里写的路径在语义上变了"。`core.agent.tools` 以前是「模块 → 属性」，现在是「包 → 子模块」，`mock.patch` 解析到的对象换了人。改成真实路径（`core.tools.call` 等）后 4 个全绿，其余 161 个首轮就是绿的。

---

## 4. 遗留风险

1. **`core/agent/tools.py` 与 `core/tools/` 同名**，读代码时容易看花。文件头已写明它只管「一轮里的工具接缝」，但下一刀（S7c-3a）把 `core/tools/_framework/` 立起来之后，建议在 `core/agent/tools.py` 的 docstring 里再加一句「函数级工具在 `core/tools/`，这里是编排侧的调用接缝」。
2. **懒加载的副作用**：`core.agent` 上取任何不存在的名字都会依次尝试 import 三个子模块，拼错名字时会多花一次 import 开销（不影响正确性）。已在 `__getattr__` 里按「便宜的先试」排序缓解。
3. 包结构下「单导入 prompt 不牵出包」已不可能，护栏改判「不牵出主循环」。这是包结构的固有代价，记录在案。
4. 静默失败审计基线仍是 229 处待看，本刀未新增 `except … pass`。

---

## 5. 回滚

- 回退本刀：`git reset --hard arch-tree-b1-doc-2026-12-29`（= `af5809c`，UI 效果图那次提交）
- 回退到本刀提交点：`git reset --hard s7c2-agent-2026-12-29`
- 母项目 `D:\agent-shell` 全程未动。
