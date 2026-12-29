# S7m-1 引擎抽象：把 engine.py 变成包，侧车写进 manifest（E1/E2 地基）

> 日期：2026-12-29　时段：16:50 → 17:40　tag：`s7m1-engine-2026-12-29`

## 1. 目标与判据

方案 §6 + §8（E1/E2/E3）：**加一台引擎 = 一份 manifest（+ 可选 adapter），不改 Python**；
健康与关停由 supervisor 统一。这一刀只打**声明与读取**这一半：把
`core/infra/engine.py` 升级成包、把「一台侧车怎么起」写成 json、给注册表与依赖排序。
**不接管进程**（那是 S7m-2，要和 supervisor 接上、还要冒烟真起真停）。

自检清单：

1. `core.infra.engine` 变成包之后，**老调用方一行不用改**
   （`engine.health / is_local_url / managed / external_names` 照旧可用）；
2. manifest 是一份纯数据：字段少而明确（name/label/kind/exe/args/port/health/cwd/deps/env/stop/note），
   只认 `${ROOT}` `${MODELS}` 两个占位，**不许写能执行的东西**；
3. 写错了要指名道姓：缺名、kind/stop 不认识、端口越界或非整数、args/deps 不是列表，
   全部当场拒，并说清是哪份文件、错在哪；
4. 坏一份不拖垮一桌：坏 json 进 `errors()`，其余照常加载（一个笔误不该让整机没有引擎）；
5. 重名当场拒：两份同名会让「起哪台」变成猜谜；
6. `order()` 按 `deps` 排「先起谁」，成环时把环打出来（这是 supervisor 逆序关停的前提）。

## 2. 改动清单

| 文件 | 改了什么 |
|---|---|
| `core/infra/engine.py` → `core/infra/engine/_endpoint.py` | 原样搬迁（探活、本机/远端分组、`managed` 口径），内容未改 |
| `core/infra/engine/__init__.py` | **新增**。re-export 老 API + 新 `Manifest/ManifestError/Engine/Registry/REGISTRY`（老 import 路径继续有效） |
| `core/infra/engine/manifest.py` | **新增**。`Manifest.loads/load`：字段校验 + `${ROOT}/${MODELS}` 展开 + `url()/command()/brief()` |
| `core/infra/engine/registry.py` | **新增**。`Registry(folder).load()`：扫 `*.json`、坏一份记一份、重名拒收、`order()` 拓扑排序（成环报环） |
| `core/infra/engine/manifests/llama-server.json` | **新增**。现役侧车声明（8686、`/health`、`--jinja`、ctx 32K） |
| `core/infra/engine/manifests/sd-server.json` | **新增**。出图侧车声明（8188、`deps: ["llama-server"]`） |
| `tests/test_engine_manifest.py` | **新增** 33 项：占位展开、命令行/健康地址拼装、七种写错逐一拒收、坏 json/坏字段/重名三分账、`order()` 与成环、仓库两份声明可读、老 API 仍在 |

## 3. 决策与真坑

### 3.1 做成包而不是再加一个 `engine2.py`

方案要的是「引擎抽象」这一层，`engine.py` 已经是那一层的入口（`core.infra.engine.health`
被四处调用）。做成包是**原地升级**：`__init__` 把老名字全部 re-export，
`client.py` / `launchers.py` / `offline.py` 一行没动——这是能把重构压到一小时的唯一办法。
若另起模块名，就得同时维护两套入口，迟早两套口径分叉（本仓踩过：端口单一来源那条）。

### 3.2 占位只认两个，且 manifest 不许执行任何东西

`${ROOT}` `${MODELS}` 够了；写成「支持任意表达式」就等于给了一份可执行配置，
这台机器跑的是用户自己的盘、启动的是用户自己的 exe，多一个求值口就是多一个被误用的口。
`${MODELS}` 默认 `ROOT/models`，真机的模型在别的盘时由调用方传 `models=`（S7m-2 从配置取
`models_dir`）。

### 3.3 缺 name 不报错，是「文件名即名」

第一版测试里 `{}` 期望报错，实际没报——因为 `path="bad.json"` 时名字从文件名推成 `bad`。
这条**是设计**（少写一个字段也能用，文件名就是身份证），所以改的是测试口径：
**既没 name 又没文件名** 才拒。顺手把「拒收」文案改成说清这条。

### 3.4 报错必须带文件名，不能只带 manifest 里的 name

`badkind.json` 里写的是 `{"name": "three", "kind": "talk"}`，报错原文是
`three：kind 只能是…`——人拿着这句话去找文件，得先猜哪个文件叫 three。
注册表加载时统一补前缀：消息里没有文件名就加 `f.name：`。
一条报错的价值，一半在「错在哪一行」，另一半在「在哪个文件」。

## 4. 遗留与风险

1. **manifest 里的路径是示例**：`${ROOT}/engines/llama/llama-server.exe` 之类按本机
   llama.cpp 布局写的，真机路径不对就改 json——这正是这份设计的意义；但**没有真起过**，
   所以两份声明都只是「可读、可校验」，不代表能一键拉起。
2. **`deps` 还没人用**：`order()` 有了，supervisor 接管是 S7m-2；那一步要处理
   「用户桌面上已经有启动器在跑同一台」的冲突（不能双开），得先探活再决定起不起。
3. **`state` 字段目前恒为 `declared`**：运行态由 supervisor 回填，现在没有来源，
   界面上不要把它当「在不在跑」用。
4. **没有 UI 入口**：引擎页（列出 manifest、显示健康、起停按钮）留给 S7m-2/S7l 后续；
   本刀只保证数据层可读。
5. `engines/` 目录在 `.gitignore` 里（大文件不进库），所以 manifest 指向的 exe
   在新机器上需要自己装——这条与「免费/开源链路」的既定偏好一致。

## 5. 回滚

```powershell
cd D:\Halm
git reset --hard s7l2-wire-2026-12-29
```

只回滚 manifest 层、保留「engine 变包」：删 `manifest.py/registry.py/manifests/` 与
`__init__` 里对应的 import 即可（`_endpoint.py` 保持不动）。

## 6. 验证输出

```
test_engine_manifest.py   引擎 manifest 测试 33/33: 通过
test_launchers.py         全绿：84 项
test_supervisor.py        supervisor 测试 22/22: 通过
test_offline.py           断网后手测试 23/23: 通过
test_config_selfcheck.py  配置分层与自检 29/29: 通过
test_source_paths.py      源码路径活性测试：全过
test_tracked_sources.py   源码入库完整性 7/7: 通过
test_silent_audit.py      静默失败审计测试 10/10
test_model_sync.py        40 通过 / 0 失败
```

关联 10 支全绿，23s。

### 6.1 全量回归

```
全绿：187 个脚本，用时 446s，清掉 78 项测试残留
```

`engine.py` 变包的风险点全在这一条上：四个调用方（`client` / `launchers` / `offline` /
`config`）走的还是老 import 路径，全量绿说明 re-export 是干净的。
