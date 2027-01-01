# S10-1-两条刀：#55 仓库下模型 + n_cpu_moe 默认

- 阶段：S10-1
- 日期：2027-01-01
- 状态：已完成
- 执行：助手 · 拍板：用户（口径「一版只带 1~2 条改动，验过再叠」；「两条两条修吧」）

## 1. 目标

新机器「装了引擎、可模型目录是空的」这条路，界面不再沉默、也不再起一台没模型的空引擎：
引擎卡摆出一颗「填仓库下模型」，填 HF 仓库名 → 列出里面的权重与体积 → 挑一份下到模型目录。
外加一刀：`n_cpu_moe` 的默认值从 11 改 0，稠密模型不再被一个「凭空拼上去的 `--n-cpu-moe`」弄起不来。

## 2. 改动清单

| 类型 | 路径 | 说明 |
|---|---|---|
| 新增 | `core/infra/engine/hub.py` | `clean_repo` 收地址成 `作者/仓库`；`list_files` 问 `/api/models/<repo>?blobs=true`（镜像先、官方兜底，两条腿失败原因分开说）只收权重后缀、带真实 size 与 lfs sha256；`dest` 按后缀定落点（gguf → `models/llm/`）；`pull` 走 `fetch.get` 带心跳与 sha256 校验；`examples` 给三条**确实有 gguf** 的仓库 |
| 新增 | `ui/dialogs/model_pull.py` | `ModelPullDialog`：输入 + 查一下 + 三条示例 + 结果列表（名字/体积/下这份）+ 进度 + 打开模型目录；`_Ask` / `_Pull` 两条 QThread；`shutdown()` 供外层收线程 |
| 新增 | `tests/test_hub.py` | 28 项：地址收纳 / 两条腿失败分开说 / 后缀过滤 / 双镜像地址 / 落点 / 目录失败 |
| 新增 | `tests/test_model_pull.py` | 21 项：卡片空态不隐藏、按钮分流、环境型不收、空输入不起线程、示例填空、列表条数与体积、下成/没下成两句人话、shutdown 不炸 |
| 修改 | `ui/widgets/engine_card.py` | `set_models` 无条目时**不再整段隐藏**（改摆「还没检测到模型」+ 按钮）；新增 `_needs_model` 判「这台要不要 gguf」；`models_btn` 由固定 `models_install` 改成按 `_mdl_mode` 分流 |
| 修改 | `ui/dialogs/engine_center.py` | ctl 新增 `models_pull`；新增 `_models_pull(name)` 打开对话框，下完 `_rebuild()` 让模型下拉当场有值 |
| 修改 | `core/infra/engine/runtime.py` | 新增 `_missing_model(cmd)`：要 `-m` 却拼不出来时**起之前就说清楚**（缺什么、找过哪些目录、去哪儿拿）；`start()` 里前置调用 |
| 修改 | `core/infra/engine/manifests/llama-server.json` | `params.n_cpu_moe.default` 11 → 0（`skip_zero` 已保证 0 不拼这一项），hint 改写 |
| 修改 | `ui/shell/main_window.py` | 补 `from ui.widgets import kit`（`_ask_close_choice` 用它却从没 import，1.1.5 那刀的 NameError）；`_close_confirmable` 加 `HALM_NO_CLOSE_ASK` 闸门 |
| 修改 | `tests/test_close_choice.py` | 补 4 条：`main_window` 里 kit 真可用、`_ask_close_choice` 不抛、真弹一次框、没点按钮当取消；开头摘掉 `HALM_NO_CLOSE_ASK` |
| 修改 | `tests/test_engine_runtime.py` | 补 7 条：空目录命令行无 `-m`、点启动当场说「没有模型可跑」、说清怎么补与找过哪些目录、没真起进程、放了 gguf 后带 `-m`、不要模型的引擎不报 |
| 修改 | `tests/regress.ps1` | 统一设 `HALM_NO_CLOSE_ASK=1`：界面测试 show 过窗再 close 时不再弹模态框把整支挂住 |
| 修改 | `core/infra/config.py` · `packaging/installer.nsi` | `APP_VERSION` / `APP_VER` → 1.1.6（nsi 写回带 BOM） |
| 修改 | `docs/ops/待修清单.md` | #55 标已修并写四刀 |

## 3. 验证命令与真实输出

```powershell
& D:\Halm\venv\Scripts\python.exe -X utf8 D:\Halm\tests\<各支>.py
```

```
test_close_choice.py   exit=0  关闭三选测试 16/16
test_hub.py            exit=0  全绿：28 项
test_model_pull.py     exit=0  21 项通过，0 项失败
test_modelpack.py      exit=0  全绿：51/51
test_engine_runtime.py exit=0  引擎运行时测试 20/20: 通过
test_engine_center.py  exit=0  全绿：106 项
test_engine_manifest.py exit=0 引擎 manifest 测试 35/35: 通过
test_engine_params.py  exit=0  全绿：60 项
test_engine_presets.py exit=0  全绿：63 项
test_engine_ready.py   exit=0  32/32 通过
test_engine.py         exit=0  全部 27 项通过
test_engine_host.py    exit=0  引擎宿主测试 30/30: 通过
test_engine_stop.py    exit=0  21/21 通过
test_engine_reap.py    exit=0  26/26 通过
test_silent_audit.py   exit=0  静默失败审计测试 10/10
test_abilitybar.py     exit=0  57 通过 / 0 失败
```

无模型的现场原文（`test_engine_runtime` 里的实拍）：

```
no-model-llm：没有模型可跑——模型目录里没扫到能喂给它的权重（找过 D:\Temp\engrun-5mjiw16_\empty-models）。
先去下一份（引擎卡上的「填仓库下模型」），或者把 .gguf 直接放进上面任一目录，再点启动。
```

结论：通过。全量回归见本节下方「第二轮」记录。

## 4. 遗留与风险

- **遗留**：`#55` 定案取 ③（手填仓库）为主，**不做 ①「最小可用集」**——它与用户「预设模型列表全部删除」的硬口径冲突。若用户以后要「装完开箱就能跑」，那是一项新决策，不是补这条。
- **风险 1**：`hub.list_files` 走公网（镜像 / 官方），无代理、被墙、仓库改名都会失败——失败时把两条腿的原因都摆出来，不静默。
- **风险 2**：下完不写清单、不改预设，只落在 `models/llm/`，靠扫盘认领。若用户把模型根改到别的盘，`dest` 会跟着配置走，但仍需扫到才进下拉。
- **风险 3（已修，值得记）**：1.1.5 的退出确认那刀 `_ask_close_choice` 用了 `kit` 却没 import，桩掉它的三支全绿、真走 closeEvent 的 `test_abilitybar` 才照出来。教训：**桩掉方法的分支不算验过**。

## 5. 回滚方式

`git -C D:\Halm reset --hard <本批提交的父提交>`；版本号若要留着不回滚，只回代码时用
`git -C D:\Halm checkout <父提交> -- core/infra/engine/hub.py ui/dialogs/model_pull.py ui/widgets/engine_card.py ui/dialogs/engine_center.py core/infra/engine/runtime.py core/infra/engine/manifests/llama-server.json ui/shell/main_window.py`。
