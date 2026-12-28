# S7c-3a 工具框架五件套下沉 `core/tools/_framework/`（L2 机制层落地）

- 施工日期：2026-12-29
- 依据：`docs/architecture/架构方案-v1.3-定稿-2026-12-29.md` §6（目标树 `core/tools/_framework/` + `core/tools/<domain>/`）
- 前置：S7c-2（`core/agent/` 包化，tag `s7c2-agent-2026-12-29`）
- 结论：**已完成**。全量回归 **166/166 全绿**（359s），内置工具仍是 **85** 个，`core.tools` 门面一个符号没少。

---

## 1. 目标

`core/tools/` 根下原来平铺着两样完全不同的东西：

- **机制**：`registry / dispatch / validate / errors / loader` —— 「工具怎么被挂上、怎么被校验、怎么被执行」；
- **内容**：`builtin/` 里 41 个文件、85 个工具 —— 「具体有哪些工具」。

两者混在一起，导致下一个动作（把 85 个工具按域拆成 `core/tools/file/`、`core/tools/office/`……）一动就要命：分域目录和框架文件平级摆在同一个根下，读目录时还是看不出谁是机制、谁是内容。

这一刀先把**机制**摘出来放进 `_framework/`（下划线开头 = 「不是工具域，别当域扫描」），把根目录腾干净。分域留给下一刀 S7c-3b。

---

## 2. 改动清单

### 2.1 搬迁（`git mv`，保留历史）

| 原路径 | 新路径 | 角色 |
|---|---|---|
| `core/tools/registry.py` | `core/tools/_framework/registry.py` | 注册表 / 路径沙箱 / 权限档 / 统一调用 |
| `core/tools/dispatch.py` | `core/tools/_framework/dispatch.py` | 调度：纯读缓存 → 限时执行 → 分类 → 克制重试 |
| `core/tools/validate.py` | `core/tools/_framework/validate.py` | 入参校验（说明书驱动） |
| `core/tools/errors.py` | `core/tools/_framework/errors.py` | 失败分类 |
| `core/tools/loader.py` | `core/tools/_framework/loader.py` | 装载内置域与用户插件 |

### 2.2 `_framework/__init__.py`：把分层纪律写死在代码里

五件套的分工与边界写进包 docstring：只许依赖标准库 / `core.infra`（L1）/ 本包兄弟；严禁 import `core.agent`、`ui`、以及 `core/tools` 下的具体工具域——**框架不认识业务**。

### 2.3 引用重写：AST 定位 + 行级文本手术

不能再用正则（S7c-1 的教训：`from core import a, b, c` 一行多名会整行误判）。这次按 AST 节点定位语句范围，只在该语句的源码片段里替换模块路径，`asname` 原样保留：

| 原写法 | 新写法 | 说明 |
|---|---|---|
| `from core.tools.registry import ...` | `from core.tools._framework.registry import ...` | 深层模块路径 |
| `from core.tools import registry` | `from core.tools._framework import registry` | 78 处（含 `as treg` / `as tools` 别名） |
| `import core.tools.dispatch` | `import core.tools._framework.dispatch` | 个别脚本 |

共 **151 条语句 / 116 个文件**。落盘一律 `read_bytes/write_bytes` 并保留原 EOL（S7c-1 最贵的一课），因此 diff 干净、没有被识别成整文件重写。

### 2.4 门面纪律：`core.tools` 只给名字，不再外挂模块

`core/tools/__init__.py` 仍是唯一入口，但从此不再「顺手能摸到 registry 模块」。判断依据很实际：`core.tools.registry` 这种写法等于绕过门面直接抓内部对象，机制层一搬家它就碎一地。想摸内部必须显式写 `core.tools._framework.registry`，让越界看得见。

### 2.5 真坑：`loader.py` 的路径锚点

`loader.load_builtin()` 原本用 `Path(__file__).resolve().parent / "builtin"` 找内置工具目录。文件一进 `_framework/`，`__file__` 的父目录就变成了 `core/tools/_framework`，`glob("*.py")` 扫到一个不存在的目录 → **静默返回 0 个错误**、注册表里 0 个工具。

第一次冒烟就是 `预载 0 / 内置 0 / +用户 2`，工具数从 85 掉到 2。修法不是改数字，而是把锚点显式提到包根：

```python
_TOOLS_DIR = Path(__file__).resolve().parent.parent   # core/tools —— 本文件在 _framework/ 下，包根要上跳一层
```

修完 `预载 0 / 内置 85 / +用户 87`，与 S7c-2 口径一致。

**这类坑的共同点**：搬目录后 `__file__`/`parent` 推导出来的路径会跟着漂，而失败又是静默的（只进 `errors` 列表、不影响启动）。所以每次搬家后都要**直接数数**，不能只看「没报错」。

### 2.6 新增形状护栏 `tests/test_tools_framework.py`（26 项）

形状测试的判据不是「跑得通」，而是「下一刀别悄悄把边界挪回去」：

1. 五件都在 `_framework/` 下，`core/tools/` 根下**没有**同名旧副本（留一份 = 双份状态）；
2. 门面 15 个符号齐全（`Tool / tool / call / resolve / schemas / groups / configure / is_inside / register_remote / load_all / load_builtin / load_user_tools / REGISTRY / WORK_DIR / DISABLED`）；
3. 门面**不再**暴露五个模块属性（防有人加兼容壳把越界又抹平）；
4. `_framework/*.py` 的 import 逐个 AST 检查，不许碰 `core.agent` / `ui` / `core.tools.builtin` / `core.tools.<domain>`；
5. 子进程单导入 `_framework.loader`，`sys.modules` 里不许出现任何 `core.tools.builtin.*`（机制层不牵出内容层）；
6. `load_builtin()` 报错为 0、注册数 ≥ 80。

### 2.7 顺手补的注（S7c-2 日志里答应过的）

`core/agent/tools.py` 与 `core/tools/` 同名，读代码容易看花。文件头补了一句：函数级工具的定义/注册/校验/执行在 `core/tools/_framework/` 与 `core/tools/<domain>/`，这里只是编排侧的「调用接缝」。

### 2.8 文档同步

- `docs/architecture/架构.md`：`tools\` 子树重画成 `_framework\` + `builtin\`，并写明门面纪律；
- 同文件「想加的东西 → 改哪里」表里，`core/tools/dispatch.py` 改到 `_framework/`，顺手把早已过期的 `core/agent_tools.py` 改成 `core/agent/tools.py`；
- `docs/ops/施工日志/README.md`：S7c-3 拆成 3a（已完成）/ 3b（未开始）两行；
- `docs/architecture/目录树-现状与目标对照-2026-12-29.md`：脚本重扫生成，完成度 2/6 → **2.5/6**。

---

## 3. 验证输出

- `compileall core ui mcp tools tests scripts`：通过。
- 冒烟：`预载 0 / 内置 85 / +用户 87`；`_framework.registry` / `_framework.dispatch` 可独立导入；门面 8 个常用符号照旧可用。
- 子进程断言：单导入 `_framework.loader` 牵出的 `core.tools.builtin.*` 为 `[]`。
- 残留检查：全仓 `core.tools.(registry|dispatch|validate|errors|loader)` 直接路径 **0 处**，新路径 `core.tools._framework` **151 处**。
- 形状护栏 `tests/test_tools_framework.py`：**26/26 全过**。
- 全量回归：`tests/regress.ps1` → **166/166 全绿**，环境噪声跳过 2 个（`test_offline` / `test_proxy`），用时 359s。
  - 166 = 原 165 + 本刀新增的形状护栏 1 个。
- 日志：`var/tmp/regress-s7c3a.log`。

---

## 4. 遗留风险

1. **`builtin/` 还是单层平目录**：`loader.load_builtin()` 现在 `glob("*.py")` 只扫一层。S7c-3b 把工具按域拆成 `core/tools/<domain>/` 时，必须同步改这个遍历逻辑（改 `rglob` + 域名白名单），否则又是「静默 0 个工具」。这条已写进 3b 的施工前置。
2. **门面不再外挂模块是破坏性的**：任何现存或未来的代码写 `core.tools.registry` 都会 ImportError。这是故意的——宁可当场炸，也不要绕过门面偷偷抓内部对象。仓内已全部改到新路径（残留 0 处）。
3. **`_framework` 下划线命名的副作用**：`tools/`（用户插件位）扫描器本来就跳下划线开头的路径，所以 `_framework` 不会被当插件加载；但也意味着以后别指望「往 `_framework` 扔文件自动生效」。这是想要的。
4. 静默失败审计基线仍是 229 处（高 0 / 中 64 / 低 165），本刀未新增 `except … pass`。
5. 本刀只动机制层，**85 个工具的功能与权限档一位没变**——回归 166/166 是这一点的凭据。

---

## 5. 回滚

- 回退本刀：`git reset --hard s7c2-agent-2026-12-29`
- 母项目 `D:\agent-shell` 全程未动。
