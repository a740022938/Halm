# S7j 可观测性：事件流 / 每轮指标 / 错误码（D11 / E02）

> 日期：2026-12-29　时段：14:10 → 15:05 　tag：`s7j-observe-2026-12-29`

## 1. 目标与判据

方案 §4.3 + §4.9（D11 / E02）：出问题时能**按一个码**把全链路翻出来，
而不是靠「你截图给我看」；平时能回答「最近变慢没有、哪个工具老失败」，
不用去扒聊天记录。DoD：**按错误码检索全链路**。

自检清单：

1. **错误码稳定**：同一个出错点永远同一个码（重启、换机器都不变），
   不同点不同码，格式固定短小可 grep；
2. **老日志不被动**：`problem()` 那一行的老前缀原样保留，码缀在行尾；
   `recent_problems()` 多一个 `code` 字段，老字段不动；
3. **事件流**按会话落盘，顺序与总线 `seq` 一致；流式正文（`delta`/`reasoning`）
   只记长度不记全文，工具参数也不整段入轨迹；
4. **每轮指标**一轮一行：步数 / 工具调用数 / 失败数 / token / 耗时 / 模型 / 出错原因；
5. **出错自动进账**：工具失败、整轮崩，都带码进 `errors.jsonl` 与当天日志，
   `find(code)` 能翻回「哪条会话、哪一轮、日志原文哪几行」；
6. **能装能摘**：不 `install()` 就零开销；`stop()` 之后一行都不写；
   观测层自己出任何错都不许影响对话。

## 2. 改动清单

| 文件 | 改了什么 |
|---|---|
| `core/infra/errcode.py` | **新增**。`code_for(where)` = `HALM-E-` + `sha1(where)[:8]`（固定码，不是递增号）；`where_of()` 反查、`is_code()`、`seen()`、`clear()` |
| `core/infra/logging.py` | `problem()` **返回错误码**，日志行尾缀 `· HALM-E-xxxxxxxx`（老前缀一字不动）；`_RECENT` 多一列码，`recent_problems()` 带 `code`；新增 `ON_PROBLEM` 回调（观测层挂这个口，日志层不依赖 runtime，避免成环） |
| `core/runtime/observe.py` | **新增**。`Tracer`：订阅总线写 `var/log/trace/<sid>.jsonl`（每类事件只留事后能解释的最小字段；`delta`/`reasoning` 只记 `len`）；每轮汇总写 `var/log/metrics.jsonl`；`note_error()` 写 `var/log/errors.jsonl` + 当天日志 `[error]` 行；`metrics()/summary()/errors()/find(code)` 四个出口；`install()/stop()` 幂等。进程内单例 `OBSERVE` |
| `core/runtime/broker.py` | 跑崩那条 `turn_finished` 增加 `error_text`（异常类型+原话，截 300）与 `code`（`errcode.code_for("core.runtime.broker.submit")`） |
| `app.py` | 启动前 `OBSERVE.install()`（挂不上只打一行 warn，不挡界面）、退出 `finally` 里 `stop()` |
| `.gitignore` | 新增 `/var/log/`（事件流与指标是本机运行态，含真实会话，不进库） |
| `tests/test_observe.py` | **新增** 31 项：码的稳定性/唯一性/格式/反查、`problem` 行尾带码且老格式可 grep、钩子能收到、轨迹 13 行顺序与 `seq` 一致、`delta` 只记长度、工具行留 `ok/kind` 但**不留 args**、指标六项、汇总、工具失败与整轮崩进账并可 `find` 回原文、`stop` 后不再写、未安装零开销 |

## 3. 决策与真坑

### 3.1 码用「出错点的哈希」而不是递增编号

递增号每跑一次都变：用户昨天截的图、今天日志里的行就对不上，「查一下这个码」
无从下手。改成 `where`（写成 `模块.函数` 的点分名）的 sha1 前 8 位后：
同一个位置永远同一个码，拿到码反查就知道是哪一层；**码只回答「哪里」，
异常类型和原话进 `detail`**——同一个位置会抛超时/权限/格式三种异常，
按类型拆码会把「这块一直有毛病」拆成三个互不相干的码。

### 3.2 `problem()` 的码放行尾，不放行首

`test_silent_problem` 按老格式断言 `[problem] t.where —— RuntimeError: 坏了`，
真机上人的 grep 习惯也是搜这个前缀。码要是插在 `[problem]` 后面，
所有老 grep 与老测试一起断。定：**老前缀一字不动，码缀行尾 `· HALM-E-…`**。
验证输出里那条断言就是这条规矩的护栏（改成 `in` 而不是 `startswith`，
因为 `log()` 本来就带 `[HH:MM:SS]` 前缀）。

### 3.3 日志层不 import 观测层（否则成环）

`problem()` 是「内部故障」的唯一入口，观测层想在每一处故障上记账。
如果 `logging` 直接 `from core.runtime.observe import OBSERVE`，
就变成 `logging → observe → bus → …→ logging` 的环。定：日志层只留一个
`ON_PROBLEM` 回调槽，观测层 `install()` 时挂上、`stop()` 时摘掉。
日志层不知道谁在听，观测层不在也不影响任何日志。

### 3.4 轨迹里不留正文，也不留工具参数

第一版把事件整个 `json.dumps` 进去，一个长回答就是几百 KB 的 `delta` 行，
翻轨迹先卡死；`write_file` 的 `content` 也整段进轨迹，等于把文件内容抄一份。
定：`delta`/`reasoning` 只记 `len`；每类事件有白名单 `_KEEP`；
工具调用只留 `name/call_id`，**不留 `args`**；单行上限 1500 字符。
要正文，会话的 `transcript.jsonl` 本来就有——轨迹回答的是「顺序与成败」，
不是「内容」。

### 3.5 `error=True` 曾被当成原因写进账（当场抓的）

`broker` 崩的时候发的是 `error=True`（布尔）。第一版指标直接
`str(e.get("error"))` → 指标行里出现 `"error": "True"`，错误账里
`detail: "True"`——**看着有账，其实一个字信息都没有**。改成优先取
`error_text`，没有就写「出错（没留原话）」，并且给 `broker` 补上
`error_text` 与 `code`。这条是测试里 `find()` 翻不到原文时顺着查出来的。

### 3.6 `find()` 只翻当天日志，不扫全历史

日志按天分文件，全量翻 grep 更快更省内存。`find(code)` 的定位是
「拿到码的当下就能看到这一条在哪」，所以：内存账 + 当天日志，
返回 `{code, where, hits, lines, known, why?}`；日志被转走时给 `why`，不抛。

## 4. 遗留与风险

1. **`var/log/` 没有轮转**：`trace/` 每会话一个文件、按天不切，跑久了会慢慢涨。
   量级估算：一轮 20~40 行 × 每行约 200B ≈ 每轮 6KB，一天一百轮也才 0.6MB，
   暂不做轮转；S8 稳定期再按实测决定要不要按天切 / 保留 N 天。
2. **指标只在内存留最近 200 轮**：`summary()` 是「本次进程」的累计，不是历史总和。
   要跨重启汇总，读 `metrics.jsonl` 自己算（文件里一行一轮，格式稳定）。
3. **界面还没消费**：`summary()/metrics()/find()` 已经可用，但界面侧看板、
   「这一轮为什么慢」的入口留给 S7l 的 adapter + 面板注册；
   手机页的 `/api/state` 也还没带这些读数。
4. **`delta` 只记长度**：轨迹无法复原「它当时说了什么」，只能复原「说了多长」。
   这是刻意的取舍（§3.4），真要复原看 transcript。
5. **错误码不含「事件类型」**：`tool.run_shell` 的码不分「超时」还是「非零退出」，
   要靠 `detail` 里的 `kind`。若将来要按「失败类别」统计，得另加维度，
   不是改码的生成方式（改了就不稳定了）。

## 5. 回滚

```powershell
cd D:\Halm
git reset --hard s7i-bus-2026-12-29
```

只摘观测、保留总线：`git revert <本刀提交>`。运行态产物 `var/log/` 是
被 gitignore 的普通文件，直接删目录即可。

## 6. 验证输出

```
test_observe.py           可观测测试 31/31: 通过
test_broker.py            TurnBroker 37/37: 通过
test_bus.py               事件总线测试 26/26: 通过
test_silent_audit.py      静默失败审计测试 10/10
test_silent_problem.py    静默失败出声器测试 38/38
test_phone_server.py      手机接入测试 106/106: 通过
test_turn_ctx.py          本轮上下文测试 22/22: 通过
test_write_deny.py        18/18 通过
```

关联 9 支全绿，9s（`test_observer_ui` 是既有的观察窗测试，与本刀无关，一并复绿）。

### 6.1 全量回归

```
全绿：185 个脚本，用时 447s，清掉 79 项测试残留
```

本轮前台没有播放器（S7i 那次有 APlayer，跳过 `test_approval/test_desk/test_see` 三支），
因此是 185 支全跑全绿，而不是「181 绿 + 3 跳」。两轮的口径不一样，别拿数字直接比。
