# 迁移方案：`agent-shell` → `AI-Agent`（六阶分层）

> 状态：**执行中** · 起草 2026-12-29 · 执行人：助手（用户只做拍板）
> 基线：`baseline-2026-12-29`（commit `7f3cf2f`，四刀已修，166 回归全绿 382s）· 冷备 `D:\agent-shell-backup\baseline-2026-12-29`（81.3MB，含 .git）
> 配套：`docs/architecture/ADR-001-六阶分层.md`、`docs/ops/施工日志/`
> 本文件是**唯一权威施工口径**。与本文冲突的任何口头讨论，以本文为准；要改口径，先改本文再施工。

---

## 0. 一句话

把现有 `D:\agent-shell` **整棵复制**到 `D:\AI-Agent`，在新树里做目录重排 + A 版六阶落地；母项目从建树那一刻起**冻结为只读镜像**，新树验收通过后切主，母项目留 30 天再删。

**目标**：加一个能力域 = 一个目录 + 一行注册；改一个域不出这个目录；删一个域 = 删目录 + 删注册。
**非目标**：本次不动任何业务逻辑（除必要的路径改写），不做功能新增，不改架构行为。

---

## 1. 决策记录（摘要，详见 ADR-001）

| # | 决策 | 结论 | 理由 |
|---|---|---|---|
| D1 | 架构形态 | 选 **A 版：分层六阶（Ports & Adapters）** | 加功能时只需在 L3 挂一格，L0–L2 零改动；B 版（能力总线）留作 L3 内部的组织方式 |
| D2 | 是否改名根目录 | 改：`agent-shell` → `AI-Agent`（无空格） | 空格在 ffmpeg/正则/命令行里长期恶心；拼写统一 |
| D3 | 是否改 Python 包名 | **不改**（`core` / `ui` / `mcp` / `tools` 原地不动） | 全仓 500+ 处 `from core import …`，改包名是审美，代价是整轮回归 |
| D4 | `venv` 是否改名 `.venv` | **本轮不改** | pyvenv.cfg / 启动器 / 快捷方式三处引用，纯审美收益；等切主稳定后单独一刀 |
| D5 | `docs/personas/` 是否挪 | **不挪** | `core/personas.py` 硬编码 `docs/personas`，挪要改代码 |
| D6 | 搬迁方式 | 新树复制 + 渐进搬，**不做原地改名** | 母项目一个字不动，可随时整目录删除回退 |
| D7 | L1 接入层范围 | 只保留 **会话认领 + 事件分发**，不做鉴权限流网关 | 单用户本机进程，网关层会变成没人敢删的僵尸层 |
| D8 | 会话模型 | 每会话一个 Agent 实例 + 独立 cfg 视图 | P1-2 / P1-3 / 步数污染三处 bug 的同源病灶 |

---

## 2. 目标目录树

```
D:\AI-Agent\
├─ app.py  ·  启动.bat                 唯一入口，原地不动
├─ README.md                          门面（190KB 手册拆薄，只留 30 行 + 指针）
├─ requirements.txt  ·  requirements-dev.txt  ·  .gitignore  ·  .editorconfig
│
├─ core\                              内核：包名冻结（L2 编排 · L3 能力域 · L4 基础）
├─ ui\                                桌面客户端（L0）
├─ mcp\                               侧车 server（进程外）
├─ tools\                             用户插件位
├─ tests\                             测试
│
├─ docs\
│  ├─ README.md                       文档索引（先看这个）
│  ├─ architecture\                   概念图 · ADR · 模块地图
│  ├─ guides\                         使用 / 部署 / 手机端 / 插件开发
│  ├─ ops\                            迁移方案 · 施工日志 · 备份恢复 · 回归说明
│  ├─ personas\                       角色手册（代码要读，位置不动）
│  └─ archive\                        19 篇施工方案 + 6 篇长程验收 + 封板记录
│
├─ scripts\
│  ├─ dev\                            try_*（一次性真机验证，63 个）
│  ├─ bench\                          stress_* + bench_window
│  ├─ shots\                          shot_*（出界面截图，12 个）
│  └─ ops\                            backup_local · audit_silent · make_icon · takeover_local
│
├─ assets\
│  ├─ icons\                          app.ico + png×7
│  ├─ brand\                          svg×3
│  └─ shots\                          41 张旧界面快照（从根目录搬走）
│
├─ config\                            config.json · defaults.json · autobak-0..4
│  └─ archive\                        33 份手工 .bak（带明文 key，只留最近 3 份）
├─ data\                              运行态（git 忽略）
├─ engines\                           外部引擎（git 忽略）
├─ runtime\                           便携 pwsh（git 忽略）
├─ var\                               运行期杂物：logs / tmp / backups / 旧内核副本
└─ venv\                              自持解释器 + 依赖（本轮不改名）
```

**不进树的**：`D:\AI-Models`、`C:\llama.cpp`、Strata —— 模型与引擎是外部大件，只在 `config.extra_roots` 里登记。

---

## 3. 阶段划分

| 阶段 | 目标 | 关键动作 | 产出 | 回滚 |
|---|---|---|---|---|
| **S0 基线冻结** | 母项目进入可复现的干净状态 | 四刀拆 4 commit → 全量回归 → 打 tag → 冷备一份 | tag `baseline-2026-12-29` + `D:\agent-shell-backup\baseline.zip` | 删 tag / 恢复 zip |
| **S1 建树** | 新树出现且带完整历史 | `robocopy` 复制，排除 `venv/data/engines/runtime/work`，**保留 `.git`** | `D:\AI-Agent`（约 130MB） | 删目录 |
| **S2 目录重排** | 树变干净 | docs/scripts/assets/config 分类；`data` 根散落文件搬 `scripts/dev` | 一次 `chore(tree)` 提交 | `git revert` |
| **S3 环境重建** | 新树能自己跑 | 新建自持 venv（`_base` + requirements 4 个包）→ 改 pyvenv.cfg | venv 自检通过 | 删 venv 重来 |
| **S4 验收** | 代码在新区位是对的 | import 检查 → 166 个回归脚本 → CLI 冒烟 | 全绿记录进日志 | 回 S2 |
| **S5 补引擎** | 功能面齐 | 拷 `engines` / `runtime` | 出图、下载、pwsh 可用 | 删目录 |
| **S6 切主** | 日常改用它 | 3 天真实使用 → 改 3 处指向 → 母项目改名 legacy | 快捷方式指新树 | 指向改回 |

**S1–S5 期间铁律**：新树**不许起 GUI、不许起手机服务**（8765 端口唯一、`data/browser-profile` 是单实例锁、scheduler 会各跑各的、会话会双写）。只跑测试与命令行。

---

## 4. 硬编码路径清单（搬根必须改）

实测：除 `venv/runtime/engines` 外，**52 个文件 / 171 行**写着 `agent-shell`。

| 位置 | 处数 | 处理 |
|---|---|---|
| `venv\pyvenv.cfg` | 4 行（`home` / `executable` / `command`） | S3 重写为新路径 |
| `config\config.json` | 5 处 `extra_roots` | 改 `D:\AI-Agent\…`；顺手删 `test-sessions-ui` 两条测试残留 |
| `tests\test_tidy.py` / `tests\test_projects.py` | 各 15 处断言 | 改成新根；**这两个就是搬运验收器** |
| `scripts\backup_local.py` | 9 处 | 改新根 |
| 桌面 `Agent Shell.lnk` | 1 处目标 | S6 改指向 |
| 启动器条目（config 内） | 若干 | S6 逐条核对 |
| `README.md` / `docs\*.md` | 9+ 处示意路径 | 文档可最后批量替换，不影响运行 |

> 判断标准：**凡是能影响“能不能跑起来”的，S1–S4 内改完；凡是只影响“看得懂”的，S6 后批量改。**

---

## 5. 验收判据

**S4 验收（全部满足才算过）**
1. `D:\AI-Agent\venv\Scripts\python.exe -c "import core, ui"` 无异常；
2. `tests\regress.ps1` 166 个脚本全绿；
3. `test_tidy.py` / `test_projects.py` 断言全过（路径口径正确）；
4. 命令行冒烟：列目录、读文件、一次工具调用成功。

**S6 切主判据（全部满足才切）**
1. 新树连续 3 天承担真实使用：GUI 正常、手机扫码能进、至少一次自治任务跑通；
2. 3 处指向已改（`.lnk` / `extra_roots` / 启动器条目）；
3. 运行态继承完成（见下）。

**切主时的运行态继承**

| 复制 | 不复制 |
|---|---|
| `data\sessions`（会话历史） | `data\backups`（14 个脏 py） |
| `data\autonomous`（任务账） | `data\browser-profile` 可选：省重登就拷（440MB） |
| `data\jobs.json` | `var\tmp` |
| `config\config.json` | |

---

## 6. 记录纪律

- 每个阶段**开工先建日志**、**收工必须填完**，文件放 `docs/ops/施工日志/S{n}-{短名}.md`，模板 `_模板.md`。
- 日志五段固定结构：目标 / 改动清单 / 验证命令与真实输出 / 遗留与风险 / 回滚方式。
- 看板 `docs/ops/施工日志/README.md` 的状态列，**只有两种写法**：`未开始` / `已完成`。半成品就写 `未开始` 并在日志里写卡在哪。
- **不写日志 = 这一阶段没做完**。这是硬规矩。

---

## 7. 风险清单

| # | 风险 | 触发条件 | 兜底 |
|---|---|---|---|
| R1 | 双轨分叉 | 新树与母项目同时在改 | 母项目只接受 bug 修复，修完立刻在新树复现一遍 |
| R2 | 端口/Profile 冲突 | 新树误起 GUI 或手机服务 | 验证期硬禁；起之前先查 8765 与 Edge 进程 |
| R3 | 运行态失忆 | 切主时 `data` 没继承 | 按 §5 清单复制，切主前先备份 `data\sessions` |
| R4 | 路径改漏 | `extra_roots` / 启动器条目漏改 | `test_tidy` + `test_projects` 当验收器；切主后手工点一遍启动器 |
| R5 | venv 绝对路径 | pyvenv.cfg 没重写 | python 起不来时第一步就看这 4 行 |
| R6 | 磁盘吃紧 | 复制 + 新 venv 约 1.7G | D 盘余 80.6G，足够；不放 C 盘 |
| R7 | 伪完成 | 阶段没验证就标完成 | 看板只允许两态；验证输出必须粘进日志 |

---

## 8. 附：A 版六阶 ↔ 现有代码映射

| 阶 | 现有落点 | 状态 |
|---|---|---|
| L0 入口层 | `ui/`（51 py / 12,253 行）、`app.py`、`core/phone/page.py` | 已有，但手机是**第二个 Agent 构造点**（待收口到 L2） |
| L1 接入层 | 现为 `ui/window/*` 的 mixin + `core/phone/server.py` 的 HTTP | 弱，需独立出「会话认领 + 事件分发」 |
| L2 会话与编排 | `core/agent*.py`（agent + 5 mixin）、`core/autonomous/runtime.py` | **缺 Session Manager**，agent 是单例、cfg 共享 |
| L3 能力域 | `core/tools/`（47 py / 87 工具）、`core/phone/`、`core/autonomous/`、`core/memory.py` 等 | 基本齐，边界待划 |
| L4 基础服务 | `core/config.py`、`core/store.py`、`core/secret.py`、`core/logging.py` | 齐，但**配置被当会话态就地改写**（P1-3 来源） |
| 侧车 | `mcp/*`（7 个 server）、`engines/`、`runtime/` | 齐 |

> 这段是 A 版真正施工（切主之后）的入口：先 L4 配置三级视图，再 L2 会话化，最后碰 L0/L1。
