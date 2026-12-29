# S7o-9b 跑表护栏：坏任务只响一声

> 事故驱动的一刀。不是换皮，是把「任务账被写脏 → 每秒炸通知」这条路从根上堵死。
> 起因是助手自己的调试脚本往真实 `data/jobs.json` 里种了几条 `when.type=weekly`
> 的演示任务，用户开着壳，调度器每秒执行一次、每秒弹一条失败通知，喇叭「登登」连响。

## 一、目标与判据

**目标**：任何一条「时间表算不出来」或「引用的流程已经不在了」的任务，都不能变成
每秒一次的执行 + 每秒一条通知；坏掉之后要**安静地停用并说清原因**，只播一次。

**判据**（每条都要有测试盯着）：

1. `next_ts=0` 不再等于「马上跑」——`daily/every` 能重算就重排，算不出就停用；
   时间表类型根本不认识的（`weekly` 这类）一律停用 + 写原因 + 只播一次。
2. `once` 且还没定时间（接力任务的挂起态）仍然照旧跑一次，跑完自动关：不能
   把「接力」误伤成「时间表坏了」。
3. 流程被删掉后，任务不再每秒重试：停用 + 写原因 + 只播一次。
4. 同一句话的失败播报 5 分钟内只出去一条；换一条任务照常播（去重 ≠ 静音）；
   成功/完成类不去重。
5. 测试与调试脚本不再有机会写进用户真实的 `data/flows`。

## 二、改动清单

| 文件 | 改动 |
|---|---|
| `core/jobs.py` | `Scheduler.__init__` 加 `self._fail_seen`；`_emit()` 对 `kind=="fail"` 做 300s 同句去重（键 `(jid, text[:200])`），账上最多留 60 条、只回传最近 20 条；`tick()` 在分发前加时间表护栏（三分支：`daily/every` 重排 / `once` 无时间照旧跑一次 / 其他类型停用只播一次）；`_run_flow()` 开头校验 `flows.load(name)`，流程不在就停用 + 只播一次 |
| `core/flows.py` | `DIR` 认 `FLOWS_DIR` 环境变量，没设才回落 `ROOT/data/flows`；`import os` |
| `tests/regress.ps1` | 设完 `AGENT_LOG_DIR` 后再设 `FLOWS_DIR=$logTmp\flows` 并建目录 |
| `tests/test_jobs_guard.py` | 新增，13 项四组（见上判据 1–4） |

护栏的三分支为什么这么分（真坑写在这儿免得下次又踩）：

- **`daily/every`** 的 `next_time()` 永远返回未来时间，正常不会走到这里；走到就是
  账被手改过。重排一次比停用更友好，所以先试重排。
- **`once` 且 `next_ts=0`** 是 `_trigger_next()` 的接力挂起态：甲成功后才轮到乙，
  此时乙的 `enabled=True` 但还没有时间。旧护栏把它判成「时间表看不懂」直接停用，
  回归里 `test_jobs 甲成功后乙被启用` 当场红。现在这种情形放行——它跑一次后
  `once` 分支会把 `enabled` 关掉，本身就只跑一次，没有刷屏风险。
- **其他类型**（`weekly` 这类 `next_time()` 不认的）才是真正的炸弹：跑完 `next_ts`
  还是 0、`enabled` 还是 True，下一秒继续跑。必须停用。

## 三、决策与真坑

1. **去重键用 `(jid, text[:200])` 而不是整段文本**：同一条任务的失败文案里常带
   时间戳/路径，截 200 字够认出「这是同一件事」，又不至于因一个字节差漏去重。
2. **去重作用在 `_emit`，不在 `_run_flow`**：失败可能来自流程跑挂、时间表无效、
   流程被删三条路，收在播报口一处最省心；`push_pending` 与回调仍照走，界面上的
   「失败」行不会因此不刷新。
3. **`FLOWS_DIR` 走环境变量而不是测试里手动改模块属性**：`core/flows.py` 的 `DIR`
   是模块级常量，测试里改得越早越好，但很多脚本是「先 import 再改」，顺序一错就
   写进真实目录。环境变量在 import 时就决定，测试与调试脚本都能受益。
4. **真坑：`weekly` 是当年「想加没加」的时间表类型**。`next_time()` 只认
   `daily/every/once`，写 `weekly` 不会报错，只会返回 0 —— 静默降级成「每秒跑」。
   这条已写进禁用清单，别再用。
5. **真坑：调试脚本写真实账本会被运行中的壳当真执行**。抓图/演示脚本必须先把
   `AGENT_LOG_DIR` 指到临时目录（`DATA`/`jobs.json`/`jobs_pending.json` 都跟着走），
   这次事故就是漏了这一步。

## 四、遗留与风险

- 通知中心里堆着的几百条历史失败通知仍在（Windows 通知库），用户按 `Win+A`
  「全部清除」即可；助手不再代劳。
- `test_tasks_panel.py` 仍保留自己的备份/还原逻辑（现在 `FLOWS_DIR` 已改道，
  备份的是临时目录，等于空转，后续可以删掉这段）。
- `_fail_seen` 只在内存里，重启后清零：这是有意的，重启后第一次失败应该能听见。
- 时间表只认 `daily/every/once` 这条限制本身没动（要不要支持「每周」是产品决策，
  不在本刀范围）。

## 五、验证输出

关联子集（`-Only jobs,jobs_brief,jobs_guard,flows,tasks_panel,heal,plan`）：

```
  ok    test_flows.py  41 通过 / 0 失败
  ok    test_heal.py  22 通过 / 0 失败
  ok    test_jobs_brief.py  jobs_brief 测试：14 通过 / 0 失败
  ok    test_jobs_guard.py  13 通过 / 0 失败
  ok    test_jobs.py  80 通过 / 0 失败
  ok    test_plan.py  计划测试 32/32: 通过
  ok    test_plant_lock.py  13 通过 / 0 失败
  ok    test_tasks_panel.py  60 通过 / 0 失败
```

全量回归（`cd D:\Halm; & .\tests\regress.ps1`）：

```
全绿：192 个脚本，用时 403s，清掉 81 项测试残留
```

新增 `test_jobs_guard.py` 后脚本数 191 → 192。

## 六、回滚

```
git reset --hard s7o9b-jobs-guard-2026-12-29   # 回到事故处置后的状态
git reset --hard s7o9-rightpane-2026-12-29     # 连护栏一起撤掉，回到 S7o-9
```

账本已经清空（`data/jobs.json` 与 `data/jobs_pending.json` 均为 `[]`），事故现场
备份留在 `var/tmp/jobs-broken-174900.json`，需要复盘可随时取。
