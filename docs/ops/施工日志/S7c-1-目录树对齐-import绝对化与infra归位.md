# S7c-1 目录树对齐第一步：import 绝对化 + L1 基础设施归位 `core/infra/`

- 施工日期：2026-12-29
- 依据：`docs/architecture/架构方案-v1.3-定稿-2026-12-29.md` §3.1（分层）、§6（目标树）
- 提交：`8d2ddb9`（tag `arch-tree-b1-2026-12-29`）
- 结论：**已完成**。全仓回归 165/165 全绿；工具注册 85 个不变；`git status` 干净。

---

## 1. 目标

v1.3 §6 定下的目标树里，`core/` 要被拆成 `agent/`（L3）、`runtime/`、`tools/_framework/`（L2）、`phone/`（L4）、`infra/`（L1）。
真搬之前必须先解决一个前置问题：**全仓 255 处相对 import**。

相对 import 是搬家第一大杀手——`from ..config import X` 里的点数（`.` 的层数）取决于当前文件深度，文件一旦挪进子目录，所有点数全错，且 255 处里 61 处是 2 级、51 处是 3 级，靠人眼改必然漏。

因此本刀（S7c-1）只做两件事，都是"零语义变更"的基础工程：

1. **T1**：全仓相对 import → 绝对 import（`from ..config import X` → `from core.infra.config import X` 的前置形态 `from core.config import X`）。
2. **B1**：把 6 个纯基础设施模块搬进新层 `core/infra/`，验证"搬目录"这条路走得通、且能被回归抓住。

搬完之后，后续每一刀（agent / tools / ui / phone）就都只是"挪文件 + 改前缀"，不再有数点数的风险。

---

## 2. 改动清单

### 2.1 T1：相对 import 绝对化

- 范围：96 个文件、255 行 import。
- 转换器：`%TEMP%\abs_dry.py`（AST 解析 ImportFrom 的 `level`，按文件深度换算成绝对包路径；`--apply` 才落盘）。
- 先 dry-run 全量打印，确认 0 处解析失败再 apply；落盘统一走 `read_bytes / write_bytes`，**不碰换行符**。
- 结果：残留相对 import **0 处**；`compileall` 全过。

### 2.2 B1：`core/infra/` 建立与归位

| 原路径 | 新路径 | 层 |
|---|---|---|
| `core/config.py` | `core/infra/config.py` | L1 |
| `core/logging.py` | `core/infra/logging.py` | L1 |
| `core/events.py` | `core/infra/events.py` | L1 |
| `core/store.py` | `core/infra/store.py` | L1 |
| `core/engine.py` | `core/infra/engine.py` | L1 |
| `core/journal.py` | `core/infra/journal.py` | L1 |

- 一律 `git mv`，保留历史。
- 新增 `core/infra/__init__.py`，docstring 写明本层纪律：**只许 import 标准库与同层兄弟**，不许 import `core.tools` / `core.agent` / `ui`——这是 L1 的定义，也是防止以后反向依赖的把关点。
- 全仓引用重写：`from core.X` → `from core.infra.X`，覆盖 233 个文件。
- `config.py` / `journal.py` 内的 `ROOT` 定位深度修正：`parent.parent` → `parent.parent.parent`（2 处），因为文件下沉了一层。
- 校验：`ROOT = D:\Halm`、`CONFIG_FILE = D:\Halm\config\config.json`、`tools = 85`、`import core.jobs / core.execenv / core.flows` 全部 OK。

### 2.3 关键判断：为什么先做 import 绝对化，而不是直接搬

把 `core/agent.py` 这种模块改成同名包 `core/agent/`（内部 `__init__.py` 对外导出），`from core.agent import X` 这条路径**根本不变**——这类改法是零破坏的。
真正会断的是 `core.tools.registry` → `core.tools._framework.registry` 这种**路径变长**的搬法。所以策略是：先用 T1 把"点数"这个变量彻底消掉，之后所有搬家只需要机械地改前缀字符串。

---

## 3. 验证输出

- `compileall`：全仓通过。
- 残留相对 import 扫描：0。
- 工具注册数：`len(tools.REGISTRY) = 85`；`core/tools/builtin` 内 `^@tool\(` 静态定义数也是 85 —— **两侧一致，确认没有丢工具**。（记忆里的"87"是旧口径，本刀实测以 85 为准。）
- 全量回归：`tests/regress.ps1` → **165/165 全绿，约 359s**；`test_offline` / `test_proxy` 因代理环境噪声跳过（既有情况，非本刀引入）。
- 日志：`var/tmp/regress-t1-absimport.log`、`regress-b1-infra.log`、`regress-b1b.log`、`regress-b1-final.log`。
- 提交规模：284 文件 / +1364 −1212 行，与 255 行 import 重写 + 6 次改名 + 新 `__init__.py` 的预期量级吻合。

---

## 4. 遗留风险 / 踩过的坑

### 4.1 两个真实失败（都已回退重放修正）

**坑一：逐行正则重写 import 会整行误判。**
第一版按行匹配 `from core import X` / `from core.X import` / `\bcore.X\b`，遇到 `from core import config, artifacts, fsbatch` 这种**一行多名**的导入，整行被打包判成 infra，产生 155 行损坏（`from core.infra import artifacts`）。工具注册掉到 39/54，回归 34 红。
→ 结论：**批量改 import 必须走 AST 语法节点，不能走正则。**

**坑二：AST 重写但忽略 `asname` 会造 NameError。**
改用 AST 按 `ImportFrom` 整段替换后仍 34 红，根因是丢了别名：`from core import logging as logmod` 被写成 `from core.infra import logging`，于是运行期 `NameError: logmod`（同类还有 `cfgmod` / `cfg_mod` / `_cfg` / `shellcfg`）。
→ 修正：生成名字列表时拼上 `a.name + (" as " + a.asname if a.asname else "")`；判定取 `n.split(" ")[0].split(".")[0]`。

两次都是 `git reset --hard HEAD` 干净回退，重放 T1，再跑修正版 B1 —— 因为 T1 是可确定性重跑的脚本，回退成本极低。**这正是"脚本化搬家"相对"手改"的价值。**

### 4.2 换行符噪声（本刀最贵的一课）

- 现象：功能全绿、`git status` 干净，但 `git diff --stat HEAD~1` 显示 **284 文件 / +10950 −10798**，而抽查单文件只有 1–9 行改动。
- 根因：**Python 的 `Path.write_text()` 在 Windows 上默认把 `\n` 写成 `\r\n`**。批量改文件时凡是走 `read_text/write_text` 的，EOL 被整体翻转，Git 视作"整文件重写"。
- 第一次处置失败：我误以为全仓是 LF 风格，把 283 个文件统一转成 LF —— 结果那批**原本就是 CRLF** 的文件反而变成整文件 diff，噪声没消。
- 最终处置：以 `HEAD~1` 的 blob 为基准，**逐文件**判断原始 EOL（39 个文件是 CRLF 风格），逐文件还原。规模回到 `+1364 −1212`。
- **硬规则（写进纪律）**：本项目所有批量改文件，一律 `read_bytes() / write_bytes()`，或显式 `newline=""`；绝不使用默认的文本模式写盘。

### 4.3 其它

- 静默失败审计基线 229 处（高 0 / 中 64 / 低 165），本刀新增的异常分支都按规矩写了 `# silent-ok: 理由`。
- `core/infra/` 的层级纪律目前只写在 docstring 里，**尚未有自动化检查**；建议后续在 `tests/` 加一条"infra 反向依赖"断言（属 S7c-2 可选加固项）。

---

## 5. 回滚

- 回退到本刀之前（v1.3 勘误后、搬家前）：`git reset --hard 38b74b4`
- 回退到本刀提交点：`git reset --hard arch-tree-b1-2026-12-29`
- 母项目 `D:\agent-shell` **全程未动**，冷备在 `D:\agent-shell-backup\baseline-2026-12-29`。

---

## 6. 下一步（S7c-2 及以后）

按 v1.3 §6，搬家的顺序定为"从底层往上、从叶子往主干"，每刀独立提交 + 独立 tag + 独立日志：

1. **S7c-2** `core/agent/`：`agent.py` 及 `agent_{dialog,emit,finish,prompt,state,tools}.py`、`turn_prompt.py` → `core/agent/`（同名包，`from core.agent import X` 路径不变，零破坏）。
2. **S7c-3** `core/tools/_framework/`：`registry / dispatch / validate / errors / loader` 五个框架文件下沉；`core/tools/<domain>/` 把 85 个工具按能力分域（这一步引用要重写，量最大）。
3. **S7c-4** `ui/` 拆分：扁平模块进 `ui/shell/`，页面进 `ui/views/`，`widgets / dialogs / theme` 归位。
4. **S7c-5** `core/phone/` 三拆（server / remote / static）。
5. **S7c-6** `mcp/` 每个 server 补 `manifest.json`。
6. **S7c-7** `scripts/` 按 `dev / bench / shots / ops` 归位。
7. 全部完成后才谈 **S6 切主**（首次启动冒烟是切主唯一凭据）。
