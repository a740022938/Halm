# S10-14 本机实况进 system：它连自己在用什么都不知道

## 为什么动

S10-13 那道闸管的是「不许把猜的说成查到的」。但它只解决"说谎"，不解决"真不知道"——

2027-01-02 手机端那场会话里，模型有两处纯属**无知**：

1. 它自己跑的就是 `Qwen4-35B-A3B`（本机 `D:\AI-Models` 里有整套，Strata 加载的
   `Qwen4-35B-A3B-Balanced` 就是它自己的后端），却张口「没有 Qwen4」。
2. 用户机器显存被占到 10.9/12 GB，它猜「像是 ComfyUI 在跑」——**吃显存的就是它自家后端**。

小模型不会主动去查，它只会拿训练时的记忆答。行为约束改不了这件事，得把这类
**稳定事实**直接摆进 system prompt。

## 动了什么

1. 新增 `core/localfacts.py`：拼一小段常驻实况，五行以内。
   - 当前后端：服务商 · 模型 id · base_url，并写明「这就是『你』此刻在用的模型，
     问到你用什么照这行答」；
   - 这家后端配过的模型（最多 6 个，多了写「等 N 个」）；
   - 一行硬件：CPU 核/线程 · 内存（含空闲）· 显卡显存 · 前三个固定盘余量；
   - 采集时间 + 「每 15 分钟刷一次，要实时占用调 system_report」。
   三条约束写进模块头：**首轮不许压请求路径**（硬件要跑 PowerShell，先起后台线程、
   这一轮给提示语、下一轮才有真值）、**TTL 内不重采**（常驻段每轮都变会毁 KV 缓存）、
   **采不到就明说读不到**（不报错数：AdapterRAM 超 4GB 会截断）。
2. `core/agent/prompt.py`：`SYSTEM_TMPL` 在「本机引擎配置/日志目录」之后加 `{facts}` 占位，
   位置在路径说明之后、工作目录之前——跟本机有关的都在一段里。
3. `core/agent/turn_prompt.py`：`TurnScaffold` 新增 `cfg` 入参，`system_now()` 填
   `facts=localfacts.block(self.cfg)`；缺 cfg 也照拼（老调用方不受影响）。
4. `core/agent/loop.py`：构造 `TurnScaffold` 时把 `self.cfg` 传进去。

## 验证

- 新增 `tests\test_localfacts.py`：**24/24 通过**。
  覆盖：五段都拼得出、模型清单上限与「等 N 个」、硬件采不到降级为「读不到」且不编数字、
  首轮 **<50ms** 返回提示语且后台采完第二轮出真值、TTL 内不复采、真进 system prompt
  且落在「本机：」之后「工作目录：」之前。
- 相邻全绿：`test_personas` 76/76（它正是拼 system 的那支，新增 `{facts}` 占位没拼坏）、
  `test_verify` 91/91、`test_notes` 30/30、`test_agent_split` 全过、`test_turn_ctx` 22/22、
  `test_small` 32/32、`test_compose_summary` 7/7。
- 真机实采（`config.load()` + 等 3 秒），本机现在注入的就是这段：

  ```
  本机实况（系统常驻；这些不用翻目录、不用搜、更不许猜）：
  - 当前后端：strata · `qwen4-35b-a3b-balanced` · http://127.0.0.1:8080/v1（这就是「你」此刻在用的模型…）
  - 这家后端配过的模型：inkling-2-mini-sq-15、inkling-2-mini-sq-10、qwen4-35b-a3b-compact（…）
  - 硬件：12th Gen Intel(R) Core(TM) i3-12100F（4 核 8 线程） · 内存 31.9 GB（空闲 1.4 GB） ·
    显卡 NVIDIA GeForce RTX 3060 12.0 GB · C: 余 9.4 GB/237.8 GB · D: 余 78.2 GB/223.6 GB ·
    E: 余 109.8 GB/223.6 GB
  - 采集于 01-02 14:43（每 15 分钟自动刷一次；要实时占用、要更细的报告就调 system_report）
  ```

## 副作用 / 值得盯的

- **C 盘只剩 9.4 GB**、空闲内存只剩 1.4 GB（Strata Balanced 在吃）。事实摆进上下文后，
  它以后会主动说这两件事——这是想要的，但用户重装系统前要先处理 C 盘。
- 常驻段约 400 字：system 每轮多这 400 字，比它瞎猜一轮再被驳回来回省得多。
- 段里带采集时间，**每 15 分钟会变一次**，KV 缓存会跟着失效一次；若实测对首字延迟
  有影响，把时间戳降级成「每 15 分钟刷一次」这句话本身、不写具体时刻即可。

## 没做的事

- 没把「实时占用」写进常驻段（会立即过期）：这类仍走 `system_report`。
- `SYSTEM_CHAT_TMPL`（不支持工具调用的模型）没挂这段，仍是纯对话档。
- 全量 `tests\regress.ps1` 未跑，只跑了 localfacts 与相邻七支。

## 回滚

`git revert <本次提交>`：新增文件 `core/localfacts.py` 直接删掉，其余三处是加参数与占位，
回退即恢复原状；`{facts}` 占位若留着而 `block()` 没了会 KeyError，所以三处要一起退。
