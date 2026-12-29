# S7m-2c-7 真装 llama.cpp（第一次真下载 · 真起 · 真推理，链路打通）

## 一、目标与判据

**目标**：把「按序阶段」all-green 的引擎线，第一次真的跟上游打一次交道——真下一版 llama.cpp 落到 `engines/`，真起进程，真推理一句，用结果证明整条链路（多连接下载 → `.part` 原子改名 → sha256 校验 → 两包合并解压 → 写激活指针 → 起进程 → 端口探活 → OpenAI 协议出字）没有断点。用户口径：「先装 llama.cpp，Strata 链路通了之后，装其他引擎的模版就可以继续了」。

**判据**（逐条都实测过，见第五节）：

1. 真装：785MB 两包经镜像下载完成，sha256 与上游 `digest` 一致，`engines/llama-server/b13808-cuda-12.4/` 里 56 个文件齐全（含 `llama-server.exe`）。
2. 真激活：`engine.json` 指向 `b13808 / cuda-12.4`，`current_version()` 读得出。
3. 真起：走 `EngineHost`（产品路径，含 supervisor），回执 `ok=True`，8～15s 端口返 `{"status":"ok"}`。
4. 真推理：`/v1/chat/completions` 200，`content` 命中「链路已通」，26.7 tok/s。
5. 起不来那天有人话：进程输出落 `data/logs/engine-<name>.log`，失败回执把上游最后一句带上。

## 二、改动清单

| 文件 | 改了什么 |
|---|---|
| `core/infra/engine/host.py` | `EngineHost.__init__` 新增 `models=` 参数：显式给 > `config.load()["models_dir"]` > `DEFAULTS["models_dir"]`；`instance()` / `host()` 透传；`start()` 失败时把日志最后一行拼进 `Booted.error`；新增 `tail(name, n)` |
| `core/infra/engine/runtime.py` | `EngineProcess` 输出从 `DEVNULL` 改为落 `data/logs/engine-<name>.log`（每次起追加一段「=== 时间 起 命令行」）；新增 `log_dir` 参数、`log_path` 属性、`tail(n)` |
| `core/infra/engine/manifests/llama-server.json` | `-m` 指向真机上那份模型（`${MODELS}/Qwen4-35B-A3B-Uncensored-AD-IQ2_XS/…-00001-of-00002.gguf`）；`flash` 从 `bool` 改 `choice`（on/auto/off），默认 `on` |
| `ui/dialogs/engine_center.py` | 页面走单例时带上 `models=models`；`_Probe` 在 `ok` 且上游没留话时给「正常」（不再显示「—」）；新增 `_was_up` 与 `_say_gone`：起过又掉下来的那一刻，把日志最后一句顶上状态栏 |
| `tests/test_engine_host.py` | 24 → 29 项：输出落盘 2 项、模型目录来源 3 项（含「页面不传 manager 也一路到宿主」） |
| `tests/test_engine_params.py` | 54 → 57 项：真清单 `-fa` 后面必须跟值、`-m` 指向存在的分片、模型不在仓库内 `models/` |

## 三、决策与真坑

1. **`${MODELS}` 在一个进程里算出了两个值**（本刀最贵的坑）。`EngineCenter` 那侧一直传了 `config.models_dir`，但 `EngineHost` 单例那侧 `engine.load()` 没传，退回 `root/models`＝`D:\Halm\models`。结果：**装完的引擎一按启动就秒退**，报错只有一句「文件不存在」。修法是把「模型目录」在宿主这一层收成唯一来源。这条不改，`sd` 装上也是一样的死法。
2. **`-fa` 从开关变成了带值参数**。b13808 的 usage 是 `-fa, --flash-attn [on|off|auto]`，裸写 `-fa` 会把下一个参数 `-ctk` 当值吃掉，报 `unknown value for --flash-attn: '-ctk'`。manifest 里 `flash` 原先是 `bool`，现在改 `choice`（默认 `on`）。旧的 `params.json` 里存着 `true` 也不炸：`coerce` 对认不出的选项回默认。
3. **stdout/stderr 进 DEVNULL 等于把排障线索扔了**。上面第 2 条那个报错，Halm 完全看不到——只能靠裸跑 exe 抓。所以这一刀顺手把输出落盘，失败回执带尾行。**这是给「以后每次上游参数漂移」留的抓手**，不只是这一次。
4. **`ok` 但 `detail` 为空，卡上那格就是「—」**。运行中的引擎探活明明通了，界面显示「探活 —」，像没探到。`_Probe` 补一句「正常」。
5. **模型名写死在 manifest 里的取舍**：真机上 llm 有两个（AD-Q4_K_M 36.8G 与 IQ2_XS 22.6G），manifest 只能写一个默认。按「先跑通」选了小的那颗（IQ2_XS），3060 12G 上 `-ngl 99` 会自动把放不下的层挪回 CPU。想换大的改 manifest 一行、或在参数页把 `-m` 走 `extra` 覆盖。
6. **`${TAIL}` / `${TAG}` 等模板不变**：这次下载命中的是 `llama-b13808-bin-win-cuda-12.4-x64.zip`，与 2c-4a 定下的模板一致，说明资产命名没漂。

## 四、遗留与风险

- **sd 的 exe 名仍未核实**：manifest 写 `sd-server.exe`，上游包若叫 `sd.exe`，真装会报「包里没有 …」（人话，不会默默装坏）。等装 sd 那刀确认。
- **上游参数漂移没有自动自检**：`-fa` 这类「开关变带值」只能靠人工发现。可以考虑装完跑一次 `<exe> --help` 并与 manifest 用到的短选项比对，作为下一刀的候选（未做）。
- **配置里两条外部 launcher 的 probe 都指 8686**：现在 8686 由引擎中心自管，那两条 `phone-qwen4u.bat` / `phone-qwen4iq2.bat` 与自管引擎同端口，同时起会撞。要不要把这两条从「外部启动器」挪走，等用户拍板。
- **`KEEP_VERSIONS=2` 仍是常量**：没做成设置项。
- **真装只跑了 llama 一条**：sd（985MB）、以及「升级到下一版」这条（要等上游再发一版才有真升级可测）都没跑过。

## 五、验证输出

**真装**（`var\tmp\real_install_llama.py`）：

```
问上游…  最新 b13808  共 785 MB（1.8s）
  · llama-b13808-bin-win-cuda-12.4-x64.zip   393 MB  sha256=395064abd5c3
  · cudart-llama-bin-win-cuda-12.4-x64.zip   391 MB  sha256=8c79a9b226de
  当前激活：None
装完：b13808-cuda-12.4  785 MB（69s）
激活指针：('b13808', 'cuda-12.4')
exe 在：True  D:\Halm\engines\llama-server\b13808-cuda-12.4\llama-server.exe
版本目录 56 个文件
```

**真起 + 真推理**（`var\tmp\real_run_llama.py`，走 `EngineHost`）：

```
命令：D:\Halm\engines\llama-server\b13808-cuda-12.4\llama-server.exe
尾巴：--host 127.0.0.1 --port 8686 -m D:\AI-Models/Qwen4-35B-A3B-Uncensored-AD-IQ2_XS/…-00001-of-00002.gguf
      --jinja -c 32768 -ngl 99 -t 12 -b 512 -fa on -ctk f16 -ctv f16
start 返回： 无错
健康 ok（15s，模型加载完）
GET /v1/models -> 200
推理 -> 200  2.4s  tok=64  ~26.7 tok/s
```

**回话字段**（`var\tmp\probe_llama_msg.py`）：

```
message 的字段： ['role', 'content', 'reasoning_content']
content： '链路已通'
reasoning_content： 'The user says: "只回四个字：链路已通" …'
finish_reason： stop
usage： {'completion_tokens': 73, 'prompt_tokens': 29, 'total_tokens': 102}
```

> Qwen4 是 thinking 模型：正文在 `content`，思考过程在 `reasoning_content`。Halm 对话链读的是 `content`，不受影响；若以后要展示思考过程，读后者。

**测试**：`test_engine_params.py` 57 项全绿、`test_engine_host.py` 29 项全绿。

**全量**：`& .\tests\regress.ps1` → **205 支全绿 445s**（清掉 83 项测试残留）。改完 `engine_card` 那处文案后，再跑子集 `-Only engine,ui_layout` 11 支全绿 32s。

**真件图**：`var\tmp\audit\live-engine-center-{dark,light}.png`（已装 b13808 / 0-1 在跑 / 上游 748MB 已装过这版 / sd 未安装「安装」实心蓝）、`live-engine-center-running-dark.png`（1/1 在跑 · 运行中 00:00:09 · 绿点）、`live-engine-params-dark.png`。

## 六、回滚

```
git reset --hard s7m2c7-2026-12-30   # 回到本刀
git reset --hard 39ae85c              # 撤掉本刀（回到 S7m-2c-6）
```

引擎目录 `engines/` 不进 git，回滚代码不会带走已下载的那版——`engines/llama-server/b13808-cuda-12.4/` 仍在，只是代码回到「单例不带 models」的旧行为时启动会失败（这正是本刀修的坑）。真要回到「装不了」的状态，手工删 `engines/llama-server/` 即可。
