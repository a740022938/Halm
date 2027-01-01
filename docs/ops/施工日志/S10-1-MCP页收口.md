# S10-1 MCP 页收口：改名 + 内置能力搬进来

## 1. 目标

用户原话：「把第三方应用插件改名为 MCP，并把 MCP 应用搬到这个页面里。」

两件事，其实是一件事：**同一个配置不要两个入口**。

- 之前设置里第 3 页叫「第三方插件应用」，只列「我装的」和「示例」；
- 壳自带的四台（browser / disk / freedl / beer）藏在「工具」页那颗「内置服务」按钮后面，
  另开一窗管——同一个 `mcp.servers`，两个界面，改完说不清哪边生效；
- 而「第三方插件应用」这个名字本身也不对：这一页管的明明是 MCP server，
  「第三方插件」听着像浏览器扩展那类东西。

## 2. 口径（三条）

- **一页三堆，靠分组说清身份，不靠拆页。** 内置能力 / 我装的 / 示例 三堆并列；
  壳自带那堆的「不可卸」由三处一起表达：分组标题、只读字段（名字/命令/参数/工作目录锁着）、
  右下按钮变「停用这台」。原先把它们分两页的理由（怕用户以为 browser 是可选增强、
  卸了就清净）现在由这三处承担，不必再多一个入口。
- **接口不删。** `scope="third"` / `scope="builtin"` 两个老用法留着（独立弹窗、测试还在用），
  只是设置页改成 `scope="all"`。想再拆回来不用重写。
- **顺手把字眼统一。** 页签、窗口标题、左栏标题、添加按钮、空态全改说 MCP：
  「＋ 添加插件」→「＋ 添加 MCP」，「还没装任何插件」→「还没接任何 MCP」。
  按钮文案与它添加的东西同名，用户点之前就知道自己接的是什么。

## 3. 改动

| 文件 | 改了什么 |
| --- | --- |
| `ui/dialogs/settings.py` | 页签 3「第三方插件应用」→ **MCP**；`McpDialog(..., scope="all")`；**删掉 `_open_builtin()`** 与「工具」页那颗入口的接线；`_sync_title` 注释同步 |
| `ui/dialogs/mcp_manage.py` | 三种 scope 的标题/顶行文案/左栏标题分成三支（`all` → 「MCP」/ 三堆说明 / 「全部」）；添加按钮与空态改成 MCP 口径；类 docstring 改写成「一页三堆 + 为什么不再拆两页」 |
| `ui/views/tool_settings.py` | 撤掉 `on_builtin` 形参与「内置服务」按钮（含 `btn_builtin` 整块）；注释说明入口搬到 MCP 页 |
| `ui/shell/sidebar.py` | 左栏「插件」那枚按钮的 tooltip 改成「MCP：…（壳自带的那几台也在里面）」 |
| `tests/test_mcp_ui.py` | 86 → 92：新增「合并成一页（MCP）：三堆并列」6 条（三堆标题、标题就叫 MCP、添加入口、壳自带只能停用、字段锁着、我装的照旧能改能卸）；两条按钮文案断言跟着改 |
| `tests/test_plug.py` | 页签名与标题跟随断言改成 MCP |

`scope="builtin"` 那一份（内置能力小窗）保留原行为：不给引擎入口、不给添加入口、空态文案另写。

## 4. 验证

- `test_mcp_ui` **92/92**（新增 6 条）；`test_plug` 44/44、`test_tool_settings` 46/0、
  `test_tool_switch` 23/0、`test_mcp` 54/54、`test_mcpcfg` 103/103、`test_mcp_manifests` 全过、
  `test_stray_window` 9/9（合并页没带出「没爹就显示」的老毛病）。
- 另跑牵到设置页的一批：`test_caps` 28、`test_extra_roots` 36、`test_key_guard` 14、
  `test_model_ctx` 49、`test_model_id` 21、`test_providers` 60、`test_update_check` 44、
  `test_memmode` 26，全绿。
- 真机截图（深色、1010×940）：页签 `['模型','工具','MCP','浏览器','存储','更新']`，
  标题「设置 · MCP」，左栏三堆（内置能力 4 台 / 示例 1 台；「我装的」此时为空所以不显示），
  选中 browser 时命令/参数只读、按钮「停用这台」、「＋ 添加 MCP」在位。
- 全量回归：见 §5 遗留第一条。

## 5. 遗留

- **全量回归（`tests\regress.ps1`）本轮改完已跑，日志 `_regress_mcp.log`；** 已知会红的还是那几支环境噪声
  （`test_aim` 全屏锁前台、`test_see`/`test_desk`/`test_approval` 同源、`test_proxy` 因本机
  `download_proxy` 占了 1082、`test_offline`），不是这次改动引起的。
- 「我装的」这一堆空的时候不显示分组——目前全机没有 user 类型的 server（`media` 只是预设、没接），
  所以界面上看不到「我装的」这四个字。接上 media 之后才会出现；要是觉得该给个空占位，
  下一刀再说（空占位会让人以为漏装了东西，倾向不加）。
- 内置那堆里 `demo` 仍归「示例」而不是「内置能力」——它 manifest 里 `sample: true`，
  分组按这一位判，没动。
