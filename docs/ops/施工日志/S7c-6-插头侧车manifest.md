# S7c-6 插头侧车 manifest（`mcp/manifests/<name>.json`）

- 施工日期：2026-12-29
- 依据：`docs/architecture/架构方案-v1.3-定稿-2026-12-29.md` §6（`mcp/` 每个 server 一份 manifest）+ §7.3（侧车 manifest）
- 前置：S7c-5（手机层三拆，tag `s7c5-phone-2026-12-29`）
- 结论：**已完成**。壳自带五台插头的身份从内核表搬到代码旁边，`core/mcpcfg.builtin_specs()` 读 manifest、读不到才退回 FALLBACK 快照。全量回归 **170/170 全绿**。

---

## 1. 目标

以前「壳带哪几台插头、怎么把它们拉起来」只写在 `core/mcpcfg.py` 的 `BUILTIN` 表里。后果有两个：

1. **加一台要回内核改表**——`mcp/xxx_server.py` 写好了也不算数，还得去 `core/` 里补一行，容易漏；
2. **同一份事实存两处**——`BUILTIN` 管「重置为出厂」的路径，`ui/dialogs/mcp_manage.py` 的 `PRESETS` 管「＋ 添加」的模板，两边各写一遍命令与参数，改一处忘另一处就漂移。

这一刀把权威来源挪到代码旁边：**一个 server 一份 manifest**，写清它是什么、怎么拉起、默认什么权限。内核从声明读表，不再把命令硬编码在自己肚子里。

---

## 2. 改动清单

### 2.1 五份 manifest（`mcp/manifests/`）

| 文件 | 名字 | 默认权限 | 首个参数 |
|---|---|---|---|
| `browser.json` | browser | read（点/填/下载/上传/JS 单独提档） | `{shell}/mcp/browser_server.py --port 9222` |
| `disk.json` | disk | read（clean / open_folder 提档） | `{shell}/mcp/disk_server.py` |
| `beer.json` | beer | write | `{shell}/mcp/beer_server.py` |
| `demo.json` | demo | write（`sample: true`，模板可删） | `{shell}/mcp/demo_server.py` |
| `freedl.json` | freedl | read（add_download / job_action / open_folder 提档） | `{shell}/mcp/freedl_server.py` |

字段口径（写进 manifest 也写进测试）：

- **仓库事实**进 manifest：`name` `label` `desc` `file` `command` `args` `owner` `transport` `mode` `timeout` `tool_modes` `sample`；
- **机器事实**不进 manifest：外部 venv 路径（工具箱）、被转发服务的端口位置（FreeDL 的 `app/config.json`）——它们属于这台机器，仓库是公开的。这类东西继续由 `config.json` 与 `PRESETS` 持有。

### 2.2 `core/mcpcfg.py`：读 manifest，FALLBACK 兜底

- 新增 `MANIFEST_DIR = Path(__file__).resolve().parent.parent / "mcp" / "manifests"`（core 上跳一层是仓库根）；
- `RESET_KEYS = ("command", "args", "env", "cwd", "owner", "deps", "sample")`——manifest 里的说明、默认权限、超时**不属于「重置为出厂」的范围**（重置不该顺手改人的权限档，这条是旧规矩，沿用）；
- `manifests()` 扫目录，坏 JSON / 缺 `name` / `name` 与文件名不一致 → 记进 `MANIFEST_ERRORS` 并跳过该台；
- `builtin_specs()` = manifest 优先 + 缺一台退回 `FALLBACK` 那一台；顺序沿用旧表，新增名字排在后面；
- `FALLBACK` 就是原来的 `BUILTIN` 内容（冻结快照），`BUILTIN = FALLBACK` 保留成别名——老脚本还在读这个名字，新代码一律用 `builtin_specs()`；
- `factory()` / `looks_builtin()` 改读 `builtin_specs()`，对外行为一位没变（回归 103/103 是凭据）。

### 2.3 护栏 `tests/test_mcp_manifests.py`

102 项检查，七组判据：

1. `MANIFEST_ERRORS` 为空、目录里正好五份、五台名字齐；
2. 每份字段齐（`name/label/desc/file/command/args/owner/transport/mode`），`owner`/`mode` 取值合法，`transport` 必须是 stdio；
3. `file` 指向真实代码；`args[0]` 渲染后**正好是那个 file**（防 manifest 指到别处的代码）；
4. 参数里不许出现盘符绝对路径（公开仓库不装机器路径）；
5. manifest 与 FALLBACK 在重置字段上**逐条一致**（两份真相不许漂移）——这是这条护栏最值钱的一条；
6. 每个 `mcp/*_server.py` 要么有 manifest、要么在豁免表里（`media_server.py`：跑在工具箱自己的 venv；`sites.py` 不是 server）；
7. **口子还在**：往 manifest 目录临时放一份新 json，`builtin_specs()` 立刻认得；没写 manifest 的老 server 仍靠 FALLBACK 兜住。

---

## 3. 决策与真坑

### 3.1 为什么 manifest 放 `mcp/manifests/<name>.json`，而不是 v1.3 §7.3 举的 `mcp/<name>/manifest.json`

§7.3 的示例是「每台 server 一个目录、目录里 `server.py` + `manifest.json`」，字段里有 `port` / `health` / `transport: http` / `restart`。对照现实，这个形状对不上，也不划算：

- 现实里 **6 台是单文件 stdio 转发层**，没有随身资源；唯一带资源的 `freedl` 已经有 `mcp/freedl/app/`。包化只会得到「一个目录里一个 py」；
- 包化要动**三处 `__file__` 锚点**：`browser_server.py` 的 `sys.path.insert(parent)`（它靠这个 import 同目录的 `sites`）与 `--profile` 默认的 `parent.parent`、`freedl_server.py` 的 `HERE`、`sites.py` 的 `data/sites` 锚点。前两刀（`ui/theme`、`core/phone/page`）已经证明这类锚点每搬必漂，而且**漂了不报错**；
- 还要迁一次 live `config.json` 里的五个 args 路径，收益只是目录好看。

所以本刀只做「声明与内核分开」，不动代码位置。**判据**：等某台 server 真需要自带资源（模板文件、前端静态页）时，再按 §7.3 包化，manifest 跟着搬进 `<name>/manifest.json`——那时包化有收益。

`port` / `health` / `transport: http` 也没照抄：**端口属于被转发的服务，不属于插头**。FreeDL 的 18787 在它自己的 `app/config.json` 里，插头只是 stdio 转发；把它写进插头 manifest 就是第二次造「同一地址存三份」（封板记录 #520 踩过一次）。

### 3.2 `media` 没有 manifest，是刻意的

它跑在 **工具箱自己的 venv**（`E:\AI\工具箱Pro\venv\Scripts\python.exe`），命令是本机事实，而 manifest 进的是公开仓库。这条路径现在由 `ui/dialogs/mcp_manage.py` 的 `PRESETS` 持有，本刀不动它，只在测试里做成**显式豁免 + 理由**，而不是默默漏掉。

### 3.3 真坑：全是测试自己的 bug（产品代码零返工）

第一版护栏把自己绊了两次：

1. 拿 `py.stem`（`browser_server`）直接和 manifest 名（`browser`）比 → 5 红，全是「有 manifest 或已豁免」那一条。改成先剥 `_server` 后缀；
2. 补进 `os.path.normcase` 比较时忘了 `import os`。

这不影响产品代码，但值得记一句：**护栏写错和代码写错，回归都会红**，所以改完护栏必须立刻单独跑一次，别等六分钟的全量。

### 3.4 真坑：静默失败审计 2 红（这一刀唯一一次全量红）

全量首轮 169/170，红的是 `test_silent_audit`：待看 229 → **230**，中风险 64 → **65**。

根因在新写的 `manifest_of()`——`except (OSError, ValueError): return {}` 只写了个注释就兜底返回空字典，看起来像"读不到就算了"，审计器按规矩把它算成一处中风险静默。**代码没错，缺的是那句 `# silent-ok: 理由`**。

修法：注释改成符合审计格式的标记 `# silent-ok: 读不到就当没有，坏文件由 manifests() 记账`——理由是实的：`manifests()` 那条路径把坏文件逐条塞进 `MANIFEST_ERRORS` 并在测试里钉住，`manifest_of()` 单点查询本来就没有报错通道。修完 `test_silent_audit` 10/10，基线仍是 229/64。

---

## 4. 验证输出

- `mcp/manifests` 五份 JSON 解析全过（`beer/browser/demo/disk/freedl`）。
- `core.mcpcfg` 冒烟：`MANIFEST_ERRORS == []`；`builtin_specs()` → 五台；`factory("browser")` → `{'command': '{py}', 'args': ['{shell}/mcp/browser_server.py', '--port', '9222'], 'owner': 'shell'}`；`manifest_of("demo")` 含 11 个字段。
- `tests/test_mcp_manifests.py`：**102/102 全过**。
- 相关子集（`-Only mcpcfg,mcp,mcp_ui,freedl_builtin,mcp_manifests,plug,toolnames,source_paths`）：**8/8 全绿，8s**（`test_mcpcfg` 103/103、`test_mcp` 54/54、`test_mcp_ui` 82/82、`test_freedl_builtin` 24/24）。
- 全量回归：首轮 `var/tmp/regress-s7c6.log` **169/170**（红 `test_silent_audit`，原因见 §3.4）；修完标记后 `var/tmp/regress-s7c6b.log` → **170/170 全绿，环境噪声跳过 2 个（test_offline / test_proxy），用时 404s**。

---

## 5. 遗留风险

1. **`PRESETS` 还有一份参数副本**：`ui/dialogs/mcp_manage.py` 的 `PRESETS` 里 browser/disk/freedl 三条仍各自写着 `args`，与 manifest 重复。下一步可以让 PRESETS 的这三条直接读 `mcpcfg.manifest_of(name)`（media 那条机器路径继续自己持有）——本刀没动界面代码，避免影响插头页的 82 项测试口径。
2. **`FALLBACK` 与 manifest 是两份真相**：现在由测试钉住一致。真正的「一份」要等 FALLBACK 彻底退休，但它在「manifest 目录被裁掉」时是救命的，保留是权衡后的选择。
3. **`port` / `health` 仍只在 `config.json`**：如果将来插头自己起 HTTP 服务，manifest 才需要 `port` 字段——那时按 §7.3 补，别提前造。
4. **manifest 不带 `deps`**：健康检查的依赖描述（工具箱在不在、下载器进程在不在）都是机器事实，继续留在配置里。
5. 静默失败审计基线仍是 229 处（高 0 / 中 64 / 低 165）：本刀新增的那一处已按格式标记 `# silent-ok: 理由`，没抬基线。

---

## 6. 回滚

- 回退本刀：`git reset --hard s7c5-phone-2026-12-29`
- 母项目 `D:\agent-shell` 全程未动。
