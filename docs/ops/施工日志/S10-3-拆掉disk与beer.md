# S10-3 拆掉 disk 与 beer 两台插头

## 1. 目标

用户原话：「顺手删了吧」（上一轮我问的是「要不要把 disk / beer 的 server 代码和 manifest 也真删了」）。

背景：S10-1 之后，这两台已经从 `config/config.json` 的 `mcp.servers` 里去掉——**不装**了，
页面只剩 browser / freedl / demo 三台。但代码还整整齐齐躺在仓库里：

- `mcp/disk_server.py`（27 KB，扫盘 / 按编号清到回收站 / 打开报告）
- `mcp/beer_server.py`（43.7 KB，虚拟酿酒车间那套人话工具）
- 两份 manifest、一支整支的 `tests/test_disk.py`、一支 `tests/test_plant_lock.py`
- 内核里为它俩写的**场景、别名、关键词、报错文案、组中文名**，以及
  `presets.BREWING_LOCK` / `lock_for()` 那一套「厂房锁」的触发点
- 一份 `docs/guides/插头-beer-虚拟酿酒车间.md`、一支 `scripts/dev/archive/try_disk.py`

删的理由不是「占地方」（加起来 70 KB），是**留着它们等于留着一条走不通的路**：
场景表里还写着「酿酒」→ 挂 `mcp:beer`，可这台根本不会起来，模型拿到的是
一个永远不来的组；报错文案还会对用户说「这一轮是酿酒车间场景」；
`mcp_manage.PRESETS` 里「磁盘清理」还能一键加回去。留着就是三道会说话的谎。

## 2. 口径（四条）

- **删的是「插头」，不是「机制」。** `registry.set_deny()` / `abilities.apply()` /
  `ToolState.deny` 这套「使用权不给拆房权」的机制**一行不动**——它是通用政策位，
  将来哪台业务插头要锁组，在 `agent/prompt.plan_groups()` 里返回要锁的组就行。
  跟着 beer 一起走的只有它的**触发点**：`BREWING_LOCK`、`lock_for()`、`brewing` 场景与别名。
- **场景表只留能兑现的场景。** `SCENES` 里每条都必须是「挂上去就有工具」的。
  删掉 brewing 后 `system` 那组的 `mcp:disk` 也一并摘掉（磁盘清理没了），
  顺手把只指向它的关键词（磁盘清理 / 垃圾 / 清缓存）删掉；「空间不足 / 瘦身 / 占用空间」
  留着——那两个词靠 `system` + `shell` 也能真答（看盘、找大文件），不是空头支票。
- **历史记录不改。** `docs/archive/`、`docs/ops/施工日志/S0…S10-1`、
  `docs/architecture/目录树-现状与目标对照-2026-12-29.md`（那天拍的照片）里提到
  beer/disk 的地方**全部保留原样**——那是「当时是这样」的证据，改了才是造假。
  这次只改**现行口径**：根 `README.md`、`docs/README.md` 索引、代码与测试。
- **删完要有反向断言。** 不能只是「文件没了」。测试里新增几条守「拆干净了」：
  酒味的话不再挂 `mcp:beer`、场景表里没有 `brewing`、这一轮不再凭空多出一把锁。

## 3. 改动

**删掉的文件（8 个，`git rm`）**

| 文件 | 是什么 |
| --- | --- |
| `mcp/disk_server.py` | 磁盘清理插头（3 个工具 + 报告目录） |
| `mcp/beer_server.py` | 虚拟酿酒车间插头（看锅/测什么/能否出厂/申请单/配方草稿） |
| `mcp/manifests/disk.json`、`beer.json` | 两份侧车声明 |
| `tests/test_disk.py` | 整支针对 disk server 的测试 |
| `tests/test_plant_lock.py` | 整支针对厂房锁的测试（锁的机制测试改由 `test_turn_ctx` / `test_abilitybar` 覆盖） |
| `scripts/dev/archive/try_disk.py` | disk 的手动试跑脚本 |
| `docs/guides/插头-beer-虚拟酿酒车间.md` | 那台的接法教程 |

**改的代码**

| 文件 | 改了什么 |
| --- | --- |
| `core/mcpcfg.py` | `FALLBACK` 去掉 `disk` / `beer` 两条（权威来源仍是 `mcp/manifests/`，现在三份） |
| `core/presets.py` | 删 `brewing` 场景（含 20 个酒味关键词）、删 `BREWING_LOCK` 与 `lock_for()`、`ALIAS` 去掉 `brewing`、`system` 组去掉 `mcp:disk`、`system` 关键词去掉「磁盘清理/垃圾/清缓存」、注释里「外部 MCP 组（媒体/下载器/磁盘）」改「（媒体/下载器）」 |
| `core/agent/prompt.py` | `plan_groups()` 不再调 `lock_for()`（`deny` 传空集，机制由调用方可选传）；docstring 写明「厂房锁随那台插头一起拆了，机制还在」；`_groups_for()` 说明同步 |
| `core/agent/turn_prompt.py` | 上锁段标题从「这一轮厂房上锁」改「这一轮这几组是关着的」，删掉那句「车间里的事只用 beer 插件那套人话工具」 |
| `core/tools/_framework/registry.py` | `PermissionError` 文案去掉酿酒/车间/beer（改成通用「这几组是关着的」）；`set_deny()` docstring 改通用并举新例子 |
| `core/tools/system/groups.py` | 组说明去掉 `mcp:disk 磁盘清理` |
| `core/toolnames.py` | 组中文名去掉 `"disk": "磁盘清理"` |
| `core/abilities.py` | 模块 docstring 的例子从「精酿啤酒那锅」换成通用说法（行为未变） |
| `ui/dialogs/mcp_manage.py` | `PRESETS` 删 `disk` 那一项（「＋ 添加 MCP」菜单里不再能一键加回） |
| `ui/views/tool_settings.py` | 注释里「browser / disk / beer / freedl」改「browser / freedl」 |

**改的测试**

| 文件 | 改了什么 |
| --- | --- |
| `tests/test_mcp_manifests.py` | `SHELL_SERVERS` 五台 → 三台（browser/demo/freedl），三处「五台/五份」文案跟着改 |
| `tests/test_presets.py` | `samples` 去掉 brewing 一项；原来那组「酒味的话挂 beer」的断言改成反向守「不再挂 `mcp:beer`、认不出那个档、场景表里没有 brewing」 |
| `tests/test_abilitybar.py` | 第 4 条口径重写：原来守「酿酒场景锁 fs/shell、按开文档助手才解开」，现在守「这一轮不再凭空多出一把锁，按开的组照旧并进来」；模块 docstring 同步 |
| `tests/test_verify.py` | 插头动作那两条断言原来拿 beer 工具名当样例，换成 `mcp__freedl__add_download` / `list_jobs`（守的是「插头动作不算空口说完成」，与哪台无关） |

**文档**

| 文件 | 改了什么 |
| --- | --- |
| `README.md` | 插件段「内置能力（浏览器 / 磁盘 / 下载器 / 酿酒车间）」→「（浏览器 / 下载器）」；目录树 `browser / disk / demo / beer / freedl` → `browser / demo / freedl` |
| `docs/README.md` | 索引里那行「插件怎么接（以酿酒车间为例）→ guides/…」换成「插头（MCP server）怎么接 → 架构.md 那张表 + 程序内设置·MCP 页」 |

## 4. 验证

**逐支真跑（`HALM_NO_CLOSE_ASK=1`，与 `regress.ps1` 同环境）**

```
test_abilitybar: exit=0 55 通过 / 0 失败
test_mcp_manifests: exit=0 manifest 测试：全过
test_verify: exit=0 收尾自检测试 75/75：通过
test_mcpcfg: exit=0 MCP 配置测试 103/103
test_mcp_ui: exit=0 MCP 界面测试 90/90
test_plug: exit=0 插头页测试 44/44
test_mcp: exit=0 MCP 测试 54/54: 通过
test_tool_switch: exit=0 工具开关分档：23 通过 / 0 失败
test_presets: exit=0 72 过 / 0 挂
```

（`test_mcp_ui` 92 → 90 不是掉了两条功能：那一段按 `PRESETS` 逐项断言「脚本真在 / 干净能过校验」，
删掉 disk 预设就少两项，属预期。）

**相关一批（`regress.ps1 -Only` 27 支）**

```
全绿：27 个脚本，用时 33s，清掉 4 项测试残留
```

含 `test_capability` 33、`test_engine_presets` 63、`test_history` 55、`test_list_tools` 30、
`test_menu_external` 16、手机批 10 支、`test_sidebar` 14、`test_system` 24、`test_tool_settings` 46、
`test_tools_framework`、`test_topbar` 50、`test_turn_ctx` 22。

**全量回归**：见 §6.1（跑完回填）。

**一次排查记录（留给后来人）**：手工单跑 `test_abilitybar` 会「卡住」不动——不是死锁，
是 `w.close()` 弹了「退出还是缩到托盘」的确认框，没人能点。`main_window._close_confirmable()`
里写着 `HALM_NO_CLOSE_ASK=1` 这道门（注释里点名的就是这支测试），`regress.ps1` 会设，
手工跑不设就会挂在模态循环里。**别把它当回归红**。

## 5. 遗留

- **`docs/guides/` 现在是空目录。** 唯一那篇教程跟着 beer 删了。目录不进 git，
  往后要写教程（比如「怎么自己写一台 MCP server」）就在这儿重开一篇——这次没顺手补，
  是因为现成答案在程序内「设置 · MCP」页与 `mcp/demo_server.py` 那份模板里，硬写一篇
  二手教程只会跟代码漂。
- **`mcp/sites.py` 与 `media_server.py` 没动。** 前者是浏览器白名单，后者是工具箱转发，
  与这次无关（`media` 仍是可选预设）。
- **老会话里如果存过 `"abilities": ["..."]` 或提过 `mcp__beer__` 工具名**，那些名字现在
  解析不到了：`abilities.normalize()` 会滤掉脏键（预留位同一条路），工具名只在历史
  transcript 里当文本，不会被再调。**不需要迁移脚本。**
- **`config/config.json` 里已无 `disk` / `beer` 两台**（S10-1 那次删的），这次删的是代码。
  两份一起干净了，重启不会自己回来（`DEFAULTS["mcp"]["servers"]` 是 `{}`，manifest 也只剩三份）。

## 6. 回滚

`git revert <这一刀的提交>` 一把回干净（8 删 + 14 改 + 4 测试全在同一提交里），
无需动 `config/`（那份本来就没这两台）。

### 6.1 全量回归

**250 支全绿**（仓库共 255 支，其余为环境跳/预检支），用时 634s。分成五批跑，不是挑着跑：

| 批 | 支数 | 用时 | 结果 |
| --- | --- | --- | --- |
| 1 | 81 | 275s | 全绿（含 `test_engine_*` 全族、`test_engine_center` 111、`test_engine_env` 58、`test_engine_provider` 64） |
| 2 | 43 | 107s | 全绿（含 `test_freedl*` 四支、`test_launchers` 95、`test_mcp*` 四支、`test_menu_external` 16） |
| 3 | 42 | 102s | 全绿（含手机批 9 支、`test_patch` 93、`test_perm` 42、`test_personas` 76） |
| 4 | 42 | 94s | 全绿（含 `test_scope` 70、`test_silent_audit` 10、`test_session_*`、`test_shell*`） |
| 5 | 42 | 56s | 全绿（含 `test_tool_settings` 46、`test_turn_ctx` 22、`test_verify` 75、`test_webview_tools` 58、`test_ui_isolation` 31） |

为什么分批：前台单次命令最长 5 分钟，整轮 634s 塞不进一次；而用后台跑这一轮时，回归在
`test_attach_gc` 处挂住了二十多分钟不动（后台那一档的文件沙箱与它起子进程那一步不合），
不是代码问题。**分批用 `regress.ps1 -Only` 跑，环境自检、`HALM_NO_CLOSE_ASK`、
残留清理都跟整轮完全一致**，五批的「清掉 N 项测试残留」也都在。

合计与 S10-1 那次（252 支 / 680s）对得上：少的两支正是这次删掉的 `test_disk` / `test_plant_lock`。
