# S7c-3b 85 个内置工具按域分家（`core/tools/<domain>/`）

- 施工日期：2026-12-29
- 依据：`docs/architecture/架构方案-v1.3-定稿-2026-12-29.md` §6（目标树 `core/tools/<domain>/`，域名在前）
- 前置：S7c-3a（机制层 `_framework/`，tag `s7c3a-framework-2026-12-29`）
- 结论：**已完成**。全量回归 **166/166 全绿**（361s，修完 1 个红之后终轮全绿），内置工具仍是 **85** 个。

---

## 1. 目标

上一刀把「机制」从 `core/tools/` 根里摘走了，但**内容**还是一个大平目录：`builtin/` 下 41 个文件、85 个工具挤在一起，读目录看不出能力边界，想加一类新能力也没地方放。

这一刀把 85 个工具按**能力域**分进 8 个目录。核心不是「分类好看」，而是三件实际的事：

1. **域名即能力清单**：`loader.domains()` 遍历 `core/tools/` 子目录就能报出全部能力域，不需要任何清单文件去同步维护；
2. **加能力不用改装配**：新写 `core/tools/<域>/xxx.py` 就自动被装载，界面上的能力卡片也自动多出来；
3. **一域坏不拖垮全局**：装载按域遍历，一个文件坏只记账，其它域照常起来。

---

## 2. 改动清单

### 2.1 域划分（8 域 / 40 模块 / 85 工具）

| 域 | 模块数 | 工具数 | 装的是哪些文件 |
|---|---|---|---|
| `fs` 文件 | 5 | 11 | fs `fsbatch` pack search text |
| `office` 办公 | 7 | 10 | office office_patch pdf ppt chart translate mail |
| `media` 媒体 | 3 | 8 | media convert image_ops |
| `web` 网络 | 3 | 4 | web net download |
| `desktop` 桌面 | 3 | 16 | desktop ui shortcut |
| `dev` 开发 | 4 | 5 | pyexec git packexe shell |
| `system` 系统 | 8 | 11 | system install uninstall authorize groups catalog projects history |
| `flow` 编排 | 7 | 20 | ask plan flows batch jobs remind memory |

合计 **40 模块 / 85 工具**，与搬家前的 85 对得上。

划分口径（写进各域 `__init__.py` 的 docstring，不只是这份日志）：

- **按「本事」分，不按「实现手段」分**：`translate` 用网络也归办公域，因为人找它时想的是「翻这份文档」；
- **一个文件不拆**：同文件里的工具共享辅助函数，硬拆会把私有函数变成跨文件依赖；
- **执行类集中**：会改系统的（跑命令 / 跑 Python / Git / 打包）全在 `dev`，审计只要盯一个域。

### 2.2 `loader`：从「扫一个平目录」改成「先列域，再逐域装载」

`load_builtin()` 原来 `glob("builtin/*.py")` 单层扫描。现在两步：

```python
def domains() -> list:
    return sorted(p.name for p in _TOOLS_DIR.iterdir()
                  if p.is_dir() and not p.name.startswith("_") and (p / "__init__.py").is_file())

def load_builtin() -> list:
    for dom in domains():
        for f in sorted((_TOOLS_DIR / dom).glob("*.py")):
            ...
```

`domains()` 是给上层用的公共接口：界面上的「能力域卡片」、以后的「按域授权」，都该从这里取，而不是各自写死一份域名单（域名单只有目录这一个权威来源）。

### 2.3 引用重写：AST 改 import，纯文本补字符串

第一阶段：AST 定位 `ImportFrom`，把 `from core.tools.builtin[.X] import ...` 改到对应域；一条语句里跨域的多名导入（如 `from core.tools.builtin import fs, pdf`）按域拆成多条，别名与行尾注释保留。共 **54 条语句 / 49 个文件**。

第二阶段：补字符串与注释里的路径（`problem("core.tools.builtin.fs._prune", …)`、`core/toolnames.py` 的中文注释、测试里以字符串形式喂给子进程的 `from core.tools.builtin import shell`）。**这一步第一版漏了**，见 §3.2。

### 2.4 护栏升级 `tests/test_tools_framework.py`（26 项 → 40 项）

新增四组判据：

1. **域结构**：域必须正好是这 8 个（写死在测试里的 `DOMAINS` 字典，加域必须改测试 = 逼人想清楚是不是真的一类能力）；每个域模块数与清单一致，合计 40；`builtin/` 目录必须不存在（防止有人留下一份旧拷贝形成双份真相）；
2. **域纪律**：域之间不许互相 import。现存 **8 处**共享辅助记为白名单（办公/媒体域复用文件域的 `_backup`、系统域复用编排域的后台任务、`_run_ps` 复用开发域的 shell 定位），新增跨域 import 立刻红；
3. **装载**：`domains()` 认得 8 个域、`load_builtin()` 报错 0、工具数 **85**（数量钉死，防止再出现「静默 0 个工具」）；
4. **不牵连**：子进程单导入 `_framework.loader`，`sys.modules` 里不许出现任何能力域模块。

---

## 3. 三处真坑（都留档，因为下次搬家还会遇到）

### 3.1 重建 import 语句时丢了缩进（5 处，全仓编译才发现）

第一版重写里，处理「一条语句多名、跨域」的分支是**重新拼一行新语句**，拼的时候忘了带原缩进：

```python
# 原（函数体内，8 空格）
        from core.tools.builtin import shell                 # 延迟导入，避开循环
# 重写后（跑到顶格）
from core.tools.dev import shell  # 延迟导入，避开循环
```

顶格后 `if` 块空掉，全仓 `compileall` 报 5 个 `IndentationError`（`core/flows.py`、`core/tools/system/system.py`、`tests/test_tasks_panel.py`、`test_fsbatch.py`、`test_net.py`）。修法是拿 `git show HEAD:<path>` 的原文件，按「同一条导入」找回原始缩进逐行还原，再跑 `compileall` 直到全绿。

**规则**：AST 只该用来**定位**，写回时要么只改语句内的模块路径（保留其余字符），要么从原文取缩进——任何「重新拼一行」都会丢格式。

顺带一个反例：我第一版自动修把 `tests/test_download.py:294` 一处**本来就在模块级**的导入也加了 8 空格缩进，只能再修回来。所以修缩进必须对着原文件，不能靠「看下一行」。

### 3.2 字符串形态的导入漏改（3 个红）

`tests/test_shell.py` 里有一段以**字符串**形式喂给子进程的代码：

```python
"from core.tools.builtin import shell as s; "
```

注意这里是 `core.tools.builtin import`（空格分隔），不是我第一轮正则写的 `core.tools.builtin.shell`（点号）。更糟的是，重写脚本里 `if not uniq: return 0` 提前返回——**没有 import 可改的文件，整个字符串替换阶段都被跳过了**，于是 `core/toolnames.py` 的中文注释、`fs.py` 的诊断标签全都没换。

回归里 `test_shell` 报 3 红（剥掉 PATH 里的 pwsh 后起不了 shell），根因就是子进程里那句旧路径导入失败。

修法：加第二遍纯文本替换（只换路径与模块名，不碰 import 语句），并显式处理 `core.tools.builtin import a, b` 这种空格形式。改完 `test_shell` 29/29。

**规则**：改路径永远有两类目标——**语法里的 import** 和**字符串里的路径**。前者 AST，后者必须单独扫，而且不能因为「这个文件没有 import 要改」就跳过它。

### 3.3 「数量归零」的第二次提醒

装载数从 85 掉到 59 的那一刻没有任何报错，是 `load_builtin()` 的 `errors` 列表里有 7 条异常、但**没人打印**。所以护栏里把「工具数 == 85」「报错 == 0」写成硬判据——搬家后不数数，等于没验。

---

## 4. 验证输出

- `compileall core ui mcp tools tests scripts`：通过（修完 5 处缩进后）。
- 顶格误伤体检：全仓「当前顶格但原文件是缩进的 tools 导入」= **0 处**。
- 残留检查：`core.tools.builtin` / `core/tools/builtin` 路径 **0 处**。
- 冒烟：`domains()` → 8 域；`load_builtin()` → 报错 0，注册 **85**。
- 形状护栏 `tests/test_tools_framework.py`：**40/40 全过**。
- 全量回归：`tests/regress.ps1` → **166/166 全绿**，用时 361s。
  - 首轮 `test_shell` 3 红（§3.2），修完终轮全绿；日志：`var/tmp/regress-s7c3b.log`（首轮）、`regress-s7c3b-final.log`（终轮）。

---

## 5. 遗留风险

1. **8 处跨域 import 是白名单，不是理想状态**：办公域/媒体域直接 import 文件域的 `_backup`。彻底做法是把「写前留底」上提成公共设施（`core/infra` 或 `_framework` 下的独立小模块），但那会动到 `_backup` 的 12 处调用，留作后续独立一刀。
2. **加域要改两处**：`core/tools/` 建目录（自动被 `domains()` 发现）+ 测试里的 `DOMAINS` 清单（故意设卡）。以后若域多到十几个，应该把清单改成读 `loader.domains()`，只在「域必须叫什么」这种治理问题上保留人工判断。
3. **工具分组的中文名与界面分类没动**：`core/toolnames.py` 与设置页的「工具分组」仍按原来的 `group` 属性走，这一刀只改物理目录，**用户看到的分组、权限档、开关状态一位没变**（回归 166/166 是凭据）。
4. **用户插件位 `tools/` 不受影响**：那是「你的工具」，扫描器仍按子目录分类加载，与本刀的 `core/tools/<域>` 是两套东西。
5. 静默失败审计基线仍是 229 处，本刀未新增 `except … pass`。

---

## 6. 回滚

- 回退本刀：`git reset --hard s7c3a-framework-2026-12-29`
- 母项目 `D:\agent-shell` 全程未动。
