# S7m-2c-13j · 打包成 exe：三层分发里的第一层（壳）

日期：2026-12-30　分支：`feature/ui-tools-2026-12-27`　上一刀：`f41e163`（13i 归位入口）

## 一、目标判据

用户拍板的是"打包测试一下功能，然后再继续完善"。所以这一刀不追"装到别人机器上能用"，
只追一件事：**壳能不能脱离源码树、在 exe 形态下把自己跑起来，且数据不写进安装目录**。

四条判据：

1. 双击 `Halm.exe` 能起界面，85 个内置工具全装上，能力页八个域不报错。
2. 用户数据（会话、日志、traces、下载器库）落在 exe 所在目录，**`_internal` 里不许有新数据**。
3. 起一个 exe 只开一个进程——不许每拉一个插头就多一份主界面。
4. 产物的定位是"纯内置壳"：85 个内置工具零外部依赖，插头（外部进程）一律不进产物。

## 二、改动清单

| 文件 | 改了什么 |
|---|---|
| `core/infra/home.py` | **新建**。壳根唯一权威：`HALM_HOME` 环境变量 > frozen 态 `dirname(sys.executable)` > 源码态上三层；导出 `ROOT / CONFIG_DIR / DATA_DIR / MODELS_DIR / ENGINES_DIR / TOOLS_DIR / VAR_DIR` |
| `core/infra/config.py` | `ROOT` 改从 `home.ROOT` 取（原来是 `Path(__file__).parent.parent.parent`） |
| `core/infra/journal.py` | 同上 |
| `core/runtime/observe.py` | 同上 |
| `app.py` | frozen 态兼任解释器：第一个参数是 `.py` 就 `runpy.run_path` 替跑、不进 GUI（见 §3.3） |
| `mcp/freedl_server.py` | 加 `_shell_root()` / `FROZEN` / `SHELL_ROOT` / `FREEDL_DIR` / `FREEDL_EXE`；`INNER_APP` 在 frozen 态指 `<壳根>\freedl\app`；新增 `_server_cmd()`（frozen → `freedl-server.exe`，源码 → `server.py`）；Popen 从写死参数改成吃 `cmd`；顺手补上"找不到解释器"分支漏掉的 `_release_start()` |
| `mcp/freedl/app/server.py` | frozen 分支原来无条件 `job.BASE = _app_dir`（会把 `freedl.db`/`config.json` 写进安装目录）→ 改成**只有调用方没设 `FREEDL_DATA` 时才覆盖** |
| `packaging/halm.spec` | **新建**。onedir、`console=False`、图标 `assets/icons/app.ico`；`collect_submodules` 收 `core/ui/mcp/tools` 四棵树的 hiddenimports；datas 带 `assets`、`mcp/manifests`、`core/tools` |
| `packaging/freedl.spec` | **新建**。独立 `freedl-server.exe`，`pathex=[app]`，排除 `tkinter/PySide6/shiboken6` |
| `packaging/build.ps1` | **新建**。一键：清场 → 打主壳 → 打后端 → 后端挪进 `<dist>\Halm\freedl\` → 复制后端 `app\` 源码 → `mcp\*.py` 落 exe 根 → 清 `_internal\core\tools\__pycache__` → 摆用户层目录 → 拷配置 → 改 `hf_dir` → **剔除插头** → junction 引擎 → 双冒烟 |

## 三、决策与踩到的坑

### 1. 壳根必须先抽象出来，否则打包就是给未来埋雷

源码态的路径全都写成 `Path(__file__).parent.parent.parent`——在仓库里正好是 `D:\Halm`，
打包后却指向 `_internal`。**数据写进 `_internal` 等于写进安装目录**：升级覆盖会丢数据，
装到 `Program Files` 直接崩，卸载时删程序目录会顺手把历史一起删。这与 13i 修的
`db.py` 落点漂移是同一个病根，只是换了个壳再犯一次。

所以先立 `core/infra/home.py` 这一个权威，三处 `parent.parent.parent` 改成从它取。
判据很硬：源码态 `home.ROOT` 必须**仍然等于 `D:\Halm`**，否则就是把现役改坏了。

### 2. PyInstaller 第一轮的两个"看不见"

**坑一：懒加载模块它看不见。** `core/agent/__init__.py` 等用 `__getattr__ + importlib.import_module`
做懒加载，静态分析跟不到。首轮 338.3 MB 打包成功，起主壳弹红叉
`ModuleNotFoundError: No module named 'core.agent.prompt'`。
修法：spec 里 `collect_submodules` 把四个包整棵收进 `hiddenimports`，体积涨到 367.7 MB。

**坑二：`AST 读目录` 在打包后没有目录可读。** 第二轮仍弹红叉
`FileNotFoundError: ..._internal\core\tools`。根因是 `core/tools/_framework/domains.py`
用 **AST 读 `<域>/__init__.py`** 拿 `DOMAIN` 声明，`loader.domains()` 又用 `iterdir() + glob("*.py")`
扫文件——PyInstaller 把包压进 PYZ，磁盘上没有这些目录。
修法：spec 的 datas 增加 `(core/tools, "core/tools")`，让 57 个 `.py` 作为**真文件**落地
（顺带清掉混进去的 `__pycache__`）。

第 1、2 条合起来是一条经验：**打包不是"把文件塞进去"，是把所有"运行时靠目录结构/靠动态
import 干活"的地方逐个找出来改成显式声明**。

### 3. `{py}` 这个洞：每拉一个插头就多一份主界面

这是本轮最值钱的发现，也是 137 个僵尸窗口的真凶。插头是靠 `{py} <脚本>` 拉起来的，
而 `core/mcpcfg.py` 的 `_py()` 取的是 `sys.executable`——打包后那就是 `Halm.exe` 自己。
于是壳每拉起一台插头，就**再开一份主界面**：插头永远握不上手，窗口还越堆越多。

`_py()` 里本来就有"pythonw 换成 python.exe"的先例，注释写着"用 pythonw 拉子进程没有可用的
stdio，MCP 握手会直接哑掉"——同一个坑换了个形态又出现一次。

修法两件，缺一不可：

- `app.py` 顶部加分支：`sys.argv[1]` 以 `.py` 结尾就 `runpy.run_path` 替它跑完再 `sys.exit(0)`，
  不进 GUI。这样 `Halm.exe` 在 frozen 态也能顶替解释器。
- `build.ps1` 把 `mcp\*.py` 复制到 **exe 根**（`{shell}` 的位置），必须是真文件——
  只在 `_internal` 里的话 `{shell}/mcp/xxx.py` 这一串路径不存在。

### 4. 下载器后端：frozen 态不许自己决定数据写哪

`mcp/freedl/app/server.py` 的 frozen 分支原来**无条件**把 `job.BASE` 指到 exe 旁边，
于是 `freedl.db` / `config.json` 会写进安装目录（又是 §3.1 那个病）。
改成"只有调用方没设 `FREEDL_DATA` 才覆盖"——壳调用时一定设了，就永远听壳的；
单独双击 exe 才退回自给自足。

### 5. 产物只留纯内置：插头一个都不启用

用户拍板"把不是纯内置的工具先踢出去"。落地方式不是删代码，是**改产物那份 config**：

- `mcp.servers = {}`，剔除 `beer / browser / demo / disk / freedl / media` 六台；
- 仓库里那份 `config\config.json` **一个字节不动**——日常驾驶还在用它们。

判据是可逆：想加回来在设置页从预设加一台即可（有 §3.3 的 runpy 分支兜着）。
为什么保留代码而不删：插头是"外部的东西"，将来按三层分发会变成独立的插件包，
现在删了等于把未来的入口也删了。

### 6. 顺带清掉一处语法粘连

`build.ps1` 里 `Step "摆用户层目录"$dirs = @(` 被上一次编辑粘成一行了。PowerShell 能跑但
下次谁改这一段都要愣一下，拆回两行。

## 四、遗留风险（说清，不粉饰）

1. **windowed exe 的 stdio 能不能做 MCP 握手，没验过。** `console=False` 的 exe 理论上没有
   控制台，`sys.stdout/stderr` 在 PyInstaller 里可能被置空；`_py()` 的注释早就点过这个雷。
   产物现在是纯内置、不拉插头，所以这条没有暴露——但**重新启用插头之前必须先验**
   （或者干脆做一个 `halm-mcp.exe` 控制台小程序专门跑 server 脚本，那是正解）。
2. **引擎靠 junction 借现役** `D:\Halm\engines\freedl`。删了现役，产物就废。正式分发前
   必须把引擎做成独立安装包（三层分发的第二层），这条是硬要求。
3. **`tools\` 用户层在产物里是空的**，所以 `tools/image/imagegen.py`、`tools/media/videogen.py`
   这两个"出图/出视频"的薄封装**不在产物里**。它们硬编码 `D:\AI-Models\sd-shell`，
   本质也是外挂链路——要随壳发行得先做"引擎包"并把路径改成配置项。
4. **产物 `config\config.json` 带着现役的 dpapi 加密 key**（测试期借来用，免得是空壳）。
   这份产物不许外传。
5. `_internal` 里仍然带着 `mcp.*_server` 的编译字节码（spec 整棵收的）。不启用就无害，
   但意味着"代码还在包里"——与"踢出去"的说法有点出入，属于体积与可回退性的取舍。
6. 体积 368.9 MB（含 junction 过去的引擎）。壳本体偏大，主要是 Qt + matplotlib + pymupdf + lxml；
   真要瘦身得逐库评估，不在这一刀的范围。
7. **`test_launchers` 退出时 fastfail**（95 项断言全过，进程退出码 `0xC0000409`）。
   已用 stash 对着 `HEAD` 复现过，与本刀无关；崩溃点已定位到"解释器退出阶段"而非测试体。
   一个字都别急着 `os._exit(0)` 糊过去——那等于把以后真发生的 teardown 崩溃一起吞了。
   下一刀单独查（怀疑方向：Qt 与守护线程同时在场时的析构顺序）。

## 五、验证输出

### 打包产物结构

```
Halm.exe            主壳
_internal\          PyInstaller 私货（core\tools 作为真文件落地）
freedl\             后端（未启用，留着给未来的插件包）
mcp\                六台插头脚本（`{py}` 的落点，未启用）
config\ data\ models\ engines\ tools\ var\
```

三次迭代：338.3 MB（缺懒加载模块）→ 367.7 MB（补 hiddenimports）→ 368.8 MB（补 core/tools 真文件）。
本轮剔除插头后 **368.9 MB**。

### 打包版自证（用产物自己的 exe 跑一段探测脚本）

`Halm.exe _probe.py` → 写回 `_probe.json`。这一条同时验了两件事：runpy 分支真的能用，
以及工具清单真是 85：

```
frozen = True
exe    = D:\Halm\build\exe\dist\Halm\Halm.exe
root   = D:\Halm\build\exe\dist\Halm
builtin= 85
mcp_servers = []
load_errors = []
mcp_errors  = []
```

### 起壳实测

```
== Halm 进程 ==
   Id        WS
   --        --
68612 161689600          <- 只有 1 个进程，无子进程

== 有没有拉插头 ==
68612 <- parent 22772 :: "...\dist\Halm\Halm.exe"     <- 命令行干净，没有 .py 参数

== 日志目录 ==
agent-20261230.log     70      <- 只有 agent 日志，零 mcp-*.log
```

对照上一轮：同样的启动方式下 `data\logs` 里会多出 `mcp-browser.log`（39 KB）、
`mcp-disk.log`（1.9 KB）、`mcp-media.log`（0 B，虽然起来了但握手失败）。
这一轮**一个都没有**——插头确实没被拉起，也没有多余的主界面进程。

### 另附：上一轮（带插头）的界面实测

顶栏「qwen4 · 本地」、侧栏会话、底栏「D:\agent-work · 完全权限 · 可用工具 85」、
能力芯片「文档助手 / 浏览器自动化 / 操作电脑 / 图片 / 视频」都在；能力页独立窗口报
85 工具 / 8 域 / 11 需放行 / 读·写·执行 37·37·11。

发一句「用一句话证明你活着，别调工具」→ 顶栏出现「停止」+「第 1/999 步 · 推理中」→
15 秒后报「⚠️ 连不上 本地 llama.cpp（http://127.0.0.1:8686/v1）……后手：本机「Strata（本机 8080）」
没起」。**这是模型没起，不是打包问题**——恰恰证明读配置、拼请求、报错兜底三处都对。

### 全量回归

```
本地回归：209 个脚本，用时 823s
  RETRY test_approval.py（第一次红，前台是 Doubao；重跑 19/19 通过）   <- 环境噪声
  FAIL  test_launchers.py（全文 var\tmp\regress-fail-test_launchers.txt）
  其余 207 支全绿
```

`test_launchers` 这份 **95 项断言逐条 ok、「全绿：95 项」照常打出来**，红的是**进程退出码**
（`-1073740791` = `0xC0000409` STATUS_STACK_BUFFER_OVERRUN，CRT 的 fastfail）。

查证过程（避免把账记错）：

1. 单跑三次，三次都是同一退出码 → 不是偶发。
2. `git stash` 把这刀改的四个文件全部暂存、用 `HEAD` 的代码跑 → **还是同一个退出码**
   → **与本刀改动无关**，是树里已有的地雷。
3. `-X faulthandler` 抓不到任何 Python 层 traceback → 不是 Python 段错误。
4. 外面包一层 `runpy` + 末尾 `os._exit(0)` 跑同一个测试 → **退出码 0**
   → 崩点在**解释器退出阶段**，不在测试体内（断言全过是对的）。
5. 缩小复现：只 `import core.launchers + LauncherBar + McpDialog + QApplication` → 退出码 0；
   只起一个 `HTTPServer` 守护线程 → 退出码 0。说明要"两样都有"才触发，不是单个模块。

结论：断言层面 95/95 是绿的，红的是 Qt/线程在 teardown 时的一个 fastfail。
**没有在本刀里塞 `os._exit(0)` 糊过去**——那会把以后真的 teardown 崩溃一起吃掉。
记进遗留风险，下一刀单独查。


## 六、下一步

1. **`halm-mcp.exe`**：控制台子系统的小 exe，专跑 `mcp/*.py`。把这层做掉，插头就能在
   打包态干净地握手，`{py}` 也彻底不必再借主壳。
2. **引擎包安装器**（三层分发第二层）：现役是 junction，删了就废；要有独立包 + 界面上的
   状态（已装/未装/版本）。
3. **把出图/出视频收成内置**：两个薄封装硬编码 `D:\AI-Models\sd-shell`，改成从配置读路径后
   挪进 `core/tools/media/`，就正式成为内置工具（85 → 87），打包自然也带上。
4. 体积瘦身：Qt 与几个大库按需裁，不急。
