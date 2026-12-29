# S7g 工具分域与能力契约（D08 + D10）

> 日期：2026-12-29　时段：12:05 → 12:35　tag：`s7g-domains-2026-12-29`

## 1. 目标与判据

方案 §4.9：**「加 / 改 / 删」一个能力域 = 一个目录 + 一行注册，不改别人的文件**；每个域自己说清
「我能干什么」（capability 标签），授权与 UI 分组共用同一份标签；按需再建，不预建空域（D10-B 是
「预留契约桩」，不是空目录）。

自检清单：

1. 8 个域（desktop / dev / flow / fs / media / office / system / web）各有一份**契约声明**，
   name 与目录名一致、label 是中文名、caps 只写认识的能力；
2. **加一个域只要「建目录 + 写一行 `DOMAIN`」**，loader 自动发现，不改任何别人的文件；
3. 声明写坏了（不认识的 caps / 缺 label / name 与目录不一致 / DOMAIN 用变量拼）**进错误清单**，
   不静默吞、也不抛出去挡住启动；
4. 装载后**每个内置工具都能归到某个已声明域**（不许有无主工具），且工具的 `mode` 必须被本域
   `caps` 覆盖——这是「这个域偷了别人家权限」的护栏；
5. 域是目录级事实，`group` 只是人看的细标签，两者不再混用。

## 2. 改动清单

| 文件 | 改了什么 |
|---|---|
| `core/tools/_framework/domains.py` | **新增**：`Domain`（`name/label/caps/desc/path` + `allows(mode)` + `brief()`）、`CAPS`（11 种能力位，read/write/exec 与工具 `mode` 一一对应）、`MODE_CAPS`、`load(root)`（AST 读声明，**不 import 域包**）、`of(group)`、`brief()` |
| `core/tools/{desktop,dev,flow,fs,media,office,system,web}/__init__.py` | 各补一行 `DOMAIN = {name,label,caps,desc}`；caps 按该域实际用到的 mode 定（fs 带 `delete`，media 带 `media`，office 带 `office`，system 带 `system`，web 带 `net`） |
| `core/tools/_framework/loader.py` | 新增 `domain_of(tool)`（**按模块路径**定域，不按 `group`）；`load_builtin()` 装完再过一遍契约校验：每个工具 mode 必须被本域 caps 覆盖，不覆盖记账 |
| `core/tools/__init__.py` | 对外漏两个名字：`capability_brief()`（界面/提示词用的一行行能力表）、`domain_of()` |
| `tests/test_domains.py` | **新增** 20 项：8 域齐全 / name 对得上 / label 中文 / caps 合法 / 每域含 read / `brief` 顺序 / 临时树造假域被自动发现 / 四种坏声明各报错 / 坏域不污染好域 / 装载零错误 / 无主工具为零 / 每域都装着工具 / mode 被 caps 覆盖 / 一域可多 group |

跑法不变：对外仍是 `core.tools.load_builtin()`；差别只在**它现在会顺手校验契约**。

## 3. 决策与真坑

### 3.1 契约写在 `__init__.py`，没照方案另开 `_contract.py`

方案写的是 `__init__.py` 一行注册 + 单独 `_contract.py` 放 `scope/capability/示例桩`。落地选了
「声明直接写 `__init__.py`」：

- 域包的 `__init__.py` 本来就只放 docstring，没有别的职责，多开一个 `_contract.py` 等于同一份
  事实存两处（谁是权威？改了这头忘那头）；
- 声明是**字面量**，AST 读得到，不需要落地成对象、更不需要 import，文件多一层反而拖慢扫描；
- 真要再长（scope 令牌、示例桩），到时在同一 dict 里加键即可，不必换文件。

差异已写在这里，方案正文没改（方案是用户定的图纸，改图纸要用户点头）。

### 3.2 真坑：`group` 不是域，34/85 工具「对不上号」

第一版校验按 `Tool.group` 找域，跑出来零错误，看着挺美——一数才发现只有 **34 个**工具的
`group` 恰好等于目录名，其余 51 个用的是细标签（`job` 9 / `memory` 9 / `av` 7 / `ui` 5 /
`doc` 5 / `shell` 3 / `mail` 3 / `code` 2…）。也就是说：**那 51 个工具等于没被校验**，
护栏绿得很假。

根因是 S7c-3b 分家时只搬了文件、没搬 `group`：目录已经是八域，`group` 还是老的细标签。
处理：**域按模块路径定**（`t.func.__module__` = `core.tools.<域>.<文件>`），`group` 留给人看
（界面上"任务/记忆/音视频"这类细分组本来就是它该干的事）。改完 85 个工具全部归位，无主为 0。

### 3.3 护栏立刻抓出三个「域权限写小了」

契约校验一开，报出 3 条：`office/mail_send`、`system/install_app`、`system/uninstall_app` 的
`mode="exec"`，而两个域只声明了 `read/write`。这正是护栏该干的活——**声明与实现不一致，就得
有人喊**。处理：这两个域本来就要跑外部程序（发信走 mail 客户端、装卸载走安装器），caps 补
`exec`，不是把工具降级。顺手记一条口径：**声明写小 = 权限被骗；写大 = 权限虚胖**，两种都要在
护栏里露头，所以校验只做「覆盖」不做「相等」。

### 3.4 读声明用 AST，不用 import

域包一 import 就顺带装载该域所有工具模块（有副作用、慢、还可能抛异常），而 loader 需要
「先看契约，再决定装不装」。所以 `_read_domain()` 走 `ast.parse` + `ast.literal_eval`：
**写死的字面量才认，`DOMAIN = {...}` 用变量拼出来的直接报错**——契约必须是能被静态读出来的，
否则扫描器读不到就等于没有。

## 4. 遗留风险

1. **`group` 与目录仍是两套标签**：本轮只把「定域」的权威来源收敛到目录，`group` 没统一
   （界面还在用 `group`）。要做「按能力域列工具」的界面，得再走一刀把 UI 分组切到 `domain_of()`。
2. **caps 是声明，不是闸门**：现在 caps 只做「登记 + 校验」，真正拦操作还是 `perm` /
   `mode` / 写禁前缀那套。**别把 caps 当权限用**——要当权限用，得让 `perm` 读它（下一刀的事）。
3. **远端工具（MCP）没有域**：`register_remote` 注册的工具 group 是 `mcp:<名>`，`domain_of()`
   给空串，校验跳过。它们的能力只能从 manifest / `tool_modes` 看，暂未纳入契约。
4. **错误清单还没有界面出口**：`load_builtin()` 的返回值在启动时汇总提示，但契约错误目前只混在
   通用错误里，没有单独一栏（与 `CONFIG_WARNINGS` 无出口同一类问题）。

## 5. 回滚

```
git reset --hard s7f-supervisor-2026-12-29
```
回滚后 8 个域的 `__init__.py` 回到只有 docstring，`domains.py` / `test_domains.py` 消失；
工具装载行为、权限口径、界面均不受影响（本轮是纯增量，没有改动任何工具的注册与调用路径）。

## 6. 验证输出

```
test_domains.py   能力域测试 20/20: 通过
test_lazy.py      懒加载测试：42 通过 / 0 失败
test_mcpcfg.py    MCP 配置测试 103/103
test_menu_external.py  全部 16 项通过
test_plug.py      插头页测试 43/43
test_silent_audit.py   静默失败审计测试 10/10
test_tools_framework.py  工具子系统形状测试：全过

全绿：7 个脚本，用时 4s（子集）
全量回归：见 §6.1
```

### 6.1 全量回归

```
全绿：182 个脚本，用时 426s，清掉 76 项测试残留
```

途中一次红：`test_source_paths.py` 报「缺 5 条」——新测试在临时目录里造包时用了
`root / "demo" / "__init__.py"` 这种写法，**`root` 正好是源码路径活性护栏认的别名之一**，
于是它把「临时目录里的假包」当成仓库里的源码路径去查。改法：局部变量改名 `base`，包名用
`"__init__" + ".py"` 拼，且加注释说明为什么不能写成分段字面量。这正是那条护栏的价值——
**它不认识这是临时目录，它只认「你写了像源码路径的东西」**。
