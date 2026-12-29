# Halm 目录树 · 现状与目标对照（2026-12-29）

> 用途：施工对齐的"图纸落地版"。§1 是**现在真实长什么样**（脚本扫描生成，非手写），§2 是 v1.3 §6 定下的目标树，§3 是两者差距。
> 扫描口径：跳过 `.git / venv / data / engines / runtime / var / work / __pycache__`；资源文件不逐个列名，按扩展名计数。

---

## 0. 一页看懂

| 项 | 数字 |
|---|---|
| 项目根 | `D:\Halm` |
| 顶层目录 | 15 个（其中 `data / engines / runtime / venv / work` 不进 git） |
| 已对齐的新层 | `core/infra/`（L1，8 py）+ `core/agent/`（L3，9 py）+ `core/tools/_framework/`（7 py）+ `core/tools/<8 域>`（40 模块）+ `ui/`（五件套 46 py）+ `core/phone/`（server / remote / tokens / static + netutil）+ `mcp/manifests/`（5 份 json） |
| 还散在 `core/` 根下的扁平模块 | 61 个 `.py`（agent 八件已归位） |
| 工具注册数 | 85（静态 `@tool(` 定义数同为 85） |
| 回归 | 176 脚本全绿（173 实跑 + 3 个环境噪声按机器状态跳过） |

目标树 = **组装根 + 5 层（L1–L5）+ 用户插件位**。当前完成度 **7/7**——`core/infra/`（L1）、`core/agent/`（L3）、`core/tools/`（L2 全线：机制层 + 8 个能力域）、`ui/`（L4 五件套）、`core/phone/`（L4：server / remote / tokens / static）、`mcp/` manifest（S7c-6）已落地。S7c-7 的 `scripts/` 四域复核归位已收，S7c 到此 7/7 全收。后面每一刀见 §5。

---

## 1. 现状树（扫描生成）

__NOW_TREE__

---

## 2. 目标树（v1.3 §6）

```text
D:\Halm\                       ← 组装根（唯一可执行入口）
├── app.py                      ← 启动入口（薄壳，只做装配）
├── 启动.bat
├── README.md
│
├── apps/                       ← L5 应用层（预留，本期不建空壳）
│
├── core/                       ← 内核
│   ├── agent/                  ← L3 智能体编排（同名包化，导入路径不变）
│   │   ├── __init__.py         ← 对外只导出稳定接口
│   │   ├── loop.py             ← 原 agent.py：主循环
│   │   ├── prompt.py  dialog.py  emit.py  finish.py  state.py  tools.py
│   │   └── turn_prompt.py
│   ├── runtime/                ← TurnBroker / Runtime（单轮调度与并发）
│   ├── tools/                  ← L2 能力层
│   │   ├── _framework/         ← 框架六件套 perm / registry / dispatch / validate / errors / loader
│   │   ├── fs/ office/ media/ web/ desktop/ dev/ phone/ …   ← 85 工具按能力域，域名在前
│   │   └── builtin/__init__.py ← 只做聚合注册
│   ├── phone/                  ← L4 手机接入（server / remote / static 三拆）
│   └── infra/                  ← L1 基础设施（只许依赖标准库与同层兄弟）✅ 已落
│       └── config.py  store.py  engine.py  logging.py  events.py  journal.py
│
├── ui/                         ← L4 界面层
│   ├── shell/                  ← 窗口骨架：main_window / controller / sidebar / worker / theme / i18n
│   ├── views/                  ← 各页面 chat / tools / settings / monitor / phone / …
│   ├── widgets/                ← 可复用控件
│   ├── dialogs/                ← 弹窗
│   └── theme/                  ← 主题与样式
│
├── mcp/                        ← MCP 服务：manifests/<name>.json 一人一份声明 + 各 server 代码
├── tools/                      ← 用户插件位（不进框架，随时增删）
├── tests/                      ← 回归（176 脚本，不许删）
├── scripts/                    ← 手动脚本四域（97 支）：dev / bench / shots / ops
├── docs/                       ← architecture / guides / ops / archive / personas
├── assets/                     ← icons / brand / shots
├── config/                     ← defaults.json / config.json / archive
├── var/                        ← logs / tmp / backups
└── data/ engines/ runtime/ venv/   ← 不进 git
```

**分层依赖规则**

| 层 | 目录 | 允许依赖 |
|---|---|---|
| L1 | `core/infra/` | 只许标准库 + 同层兄弟（这条已写进 `core/infra/__init__.py`） |
| L2 | `core/tools/` | L1 |
| L3 | `core/agent/`、`core/runtime/` | L1、L2 |
| L4 | `ui/`、`core/phone/` | L1–L3 |
| L5 | `apps/` | 全部 |
| — | `tools/`（用户插件） | 只许 L2 框架，反向禁止 |

---

## 3. 现状 vs 目标 · 差异表

| 目标位置 | 现状 | 状态 |
|---|---|---|
| `core/infra/` | 7 模块已归位 + `__init__.py`（8 个 py；S7b-2 新增 `dpapi.py`） | **已完成**（S7c-1，提交 `8d2ddb9`） |
| `core/agent/` | ✅ 8 件已归位，懒加载入口对外零改动 | **已完成**（S7c-2） |
| `core/tools/_framework/` | ✅ 六件套：五件套 + `perm.py`（7 个 py），权限判据是冻结快照 | **已完成**（S7c-3a + S7b-5） |
| `core/tools/<domain>/` | ✅ 8 域 40 模块 / 85 工具，`builtin/` 已消失，域间跨域 import 有白名单 | **已完成**（S7c-3b） |
| `ui/shell` + `ui/views` | ✅ 根下只剩 `__init__.py`；五件套 22 / 6 / 12 / 5 / 1，`window/`、`panels/` 已删 | **已完成**（S7c-4） |
| `core/phone/` | ✅ 落位：`server.py` / `remote.py` / `tokens.py` / `static/page.py`，`netutil.py` 留根共用 | **已完成**（S7c-5 + S7b-4） |
| `mcp/manifests/<name>.json` | ✅ 5 份声明（browser / disk / beer / demo / freedl），`mcpcfg.builtin_specs()` 读 manifest、缺一台退回 FALLBACK；`media` 与 `sites` 显式豁免 | **已完成**（S7c-6） |
| `scripts/{dev,bench,shots,ops}` | 已按类分好 + 锚点/跑法复核（S7c-7） | 对齐 |
| `core/runtime/` | 能力现在分散在 `engine.py`（已进 infra）/ `jobs.py` / `flows.py` / `execenv.py` | 设计期，S7d 再动 |

---

## 4. 扁平模块清单（搬迁时逐条勾掉）

__CORE__

__TOOLS__

__UI__

__PHONE__

---

## 5. 搬迁顺序与验收口径

| 刀 | 内容 | 破坏性 | 验收 |
|---|---|---|---|
| S7c-1 ✅ | import 绝对化（255 处）+ `core/infra` | 零 | 165/165 全绿 |
| S7c-2 ✅ | `core/agent/` 同名包化 | 零（导入路径不变） | 165/165 |
| S7c-3a ✅ | `core/tools/_framework/` | 中（改前缀 151 处 / 116 文件） | 166/166 + 工具数 85 |
| S7c-3b ✅ | 85 个工具按域分目录 | 大（改前缀 54 处 / 40 文件搬迁） | 166/166 + 工具数 85 |
| S7c-4 ✅ | `ui/` 拆 shell/views/widgets/dialogs/theme | 中（29 件搬迁 / 114 条引用） | 167/167 + 形状护栏 24 项 |
| S7c-5 ✅ | `core/phone/` 三拆（server / remote / static） | 低（1 件搬迁 / 4 处引用） | 169/169 + 手机形状护栏 11 项 |
| S7c-6 ✅ | `mcp/manifests/<name>.json`（5 份声明 + 内核改读 manifest） | 低（零搬码） | 170/170 + manifest 护栏 102 项 |
| S7c-7 | `scripts/` 复核归位（锚点 parents[2] · 跑法校准 · 护栏 10 项） | 低 | 已完成（176/176 全绿） |

**每刀三条硬规矩**

1. 一律 `git mv`，保留历史；批量改引用走 **AST**，禁止正则（正则会把 `from core import a, b, c` 整行误判）。
2. 批量写盘一律 `read_bytes / write_bytes`，**不碰换行符**。本项目 LF/CRLF 混用，Python 默认文本写盘会把 LF 写成 CRLF，直接制造整文件假 diff。
3. 提交前 `git diff --stat` 必须与预期量级吻合；回归必须全绿才算过（当前 176 脚本）。

---

## 6. 两处需要你拍板（不影响现在开工，但会影响树形）

1. **`core/runtime/` 要不要现在就建目录？**
   我的倾向：**先不建**。现在"跑批/调度"分散在 `jobs.py`、`flows.py`、`execenv.py`、`engine.py`（后者已归 L1）。等 S7d 真正把"单轮调度（TurnBroker）"抽出来再落目录，否则就是个空壳目录、看着专业实际上骗自己。

2. **`apps/` 要不要现在就建？**
   我的倾向：**保持不建**。v1.3 写的也是"预留不建空壳"。等你真要做手机端独立入口或命令行版时才需要，那时再建，一分钟的事。

---

## 7. 一句话总结

五层已经物理落地（`infra` / `agent` / `tools` 全线 / `ui` 五件套 / `phone` 三拆）且插头有了自己的声明（`mcp/manifests/`），**最难的一步已经过了**——import 全部绝对化之后，剩下的搬迁都是"挪文件 + 改前缀"的机械活。真正会咬人的只剩两类：`__file__` 锚点随搬包漂移、测试里把源码路径当字面量读（两刀各踩一次，护栏已钉）。
