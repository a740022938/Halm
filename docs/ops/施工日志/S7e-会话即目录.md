# S7e 会话即目录（D07）

> 日期：2026-12-29　时段：11:05 → 11:20　提交：见下方「提交与回滚」　tag：`s7e-session-dir-2026-12-29`

## 1. 目标与判据

方案 §4.5 / §8 S7e 原文：**会话落盘改「会话即目录 + transcript 追加式」**，判据「追加式写入；删=删目录、导出=打包」。方案 §9 另有一条配套风险处置：**旧 `data/sessions/*.json` 必须 100% 可读，迁移器做旧→新，旧文件移 `var/archive/` 留 30 天**（G1 补的 DoD）。

这一刀的自检清单：

1. `data/sessions/<sid>/` 里有 `state.json` + `transcript.jsonl`（元数据与消息分家）；
2. 再存一次**只追加**，旧行一个字节不动（P1-2 双写的根因在这里被拔掉）；
3. 重试 / 编辑 / 清空都走 `retry` 标记，历史行留着，视图按 `valid_line` + `keep` 重建；
4. 删会话 = 删目录（含 overrides）；列表、检索、摘要对新旧两代档都认；
5. 旧档一读就懒迁成目录，旧文件进 `var/archive/sessions-legacy/`；
6. `overrides.json` 读写可用（D06 的会话级覆盖落地）。

## 2. 改动清单

| 文件 | 改了什么 |
|---|---|
| `core/infra/store.py` | 重写落盘层：`dir_of/path_of/legacy_path_of`、`ARTIFACTS/ATTACH/OVERRIDES` 常量、`replay()` 行重放、`_messages_of_dir()` 有效末行指针、`_atomic_write()`、`save()` 改追加式、`migrate_legacy()/migrate_all()`、`get_overrides()/set_overrides()/drop_overrides()`、`delete()` 改删目录、`_meta_rows()` 统一新旧两代数据源 |
| `scripts/ops/migrate_sessions.py` | **新增**数据迁移器：默认干跑，`--apply` 才转；转完自检「能读 + 条数一致」；回执 JSON |
| `scripts/ops/cutover_to_halm.py` | 真做流程里插一步「会话格式对齐」：母项目拷过来的单文件 JSON 顺手 `migrate_all()`，失败不挡切主（懒迁移接手） |
| `tests/test_session_dir.py` | **新增**护栏 33 项（目录形状 / 追加式 / retry 标记 / 删除 / 旧档迁移 / 坏档隔离） |
| `tests/test_session_claim.py` | 字节快照从「读一个文件」改成「整目录拼哈希」`snap()`（`路径/名字/内容` 全比） |
| `tests/test_sessions.py`·`test_history.py`·`test_secret.py` | 断言从 `p.is_file()` 改 `p.is_dir()`；密钥打码改成读 `transcript.jsonl` |

跑法：

```
.\venv\Scripts\python.exe -X utf8 scripts/ops/migrate_sessions.py            # 干跑
.\venv\Scripts\python.exe -X utf8 scripts/ops/migrate_sessions.py --apply    # 真做
```

## 3. 决策与真坑

**3.1 追加式与「重试/编辑」怎么调和——用公共前缀算 `keep`**
不物理删行，而是先比「新消息表」与「盘上重放出来的旧消息表」的**公共前缀**：

```
keep = _common_prefix(msgs, old)        # 第一条 role 或 content 不同就停
if keep < len(old):  追加 {"type":"retry","keep":keep,"dropped":len(old)-keep}
再追加 msgs[keep:] 里的每一条
```

这样**截断（重试）和改字（编辑）用同一条规则**就能表达，读的时候 `replay()` 按 `keep` 截断再往下加。清空（`clear()`）自然退化成 `keep=0`。老会话里那些行留在盘上，成了审计轨迹。

**3.2 `valid_line` 是「有效末行」，不是「最后一行」**
`state.json` 每次写完带一个 `valid_line`（写到第几行为止算有效视图）。它真正防的是**半批事故**：追加完 N 行、还没写 state 就被杀，下次读的时候按旧的 `valid_line` 截断，那半批不会被当成「用户说过的话」读出来。这是整文件覆盖换追加之后必须补的一层，光有 append 不够。

**3.3 真坑：`_read_lines()` 每存一次都要全量重读**
第一版只想「数已有几条」，结果每条消息都得先扫完整个 transcript 才能算前缀。会话几十 KB、几十条，实测无感（14 支关联测试 14s 跑完，和改之前一样）；真要上千条会话再考虑在 `state.json` 里缓存消息数。

**3.4 撞墙：`artifacts/` 不能真搬进会话目录（**这一刀没搬**）**
方案 §4.5 的目录树里 `artifacts/` 在会话目录内，但现实是 `registry.build_deny()` 把 **`data/sessions/` 整棵设为写禁前缀**（ADR-005 写禁区，连 full 权限也不许工具写）。产物是**工具**写出来的：一旦挪进 `data/sessions/<sid>/artifacts/`，`write_file`/`fsbatch` 立刻会被自己的写禁区拒掉，产物链路当场断。

所以本刀的处理是：会话目录里**建好 `artifacts/` 与 `attachments/` 的位置和 API**（`store.artifacts_dir()` / `store.attachments_dir()`），但 `core/artifacts.dir_of()` **暂时仍指 `data/artifacts/<sid>/`**。要真搬，得先做一层**写禁区豁免**（只放行「当前会话的 `artifacts/` 子目录」），那是一次安全边界变更，得单独一刀 + 单独护栏，不塞进 S7e。已记为遗留 R1。

**3.5 撞墙：附件也没有搬**
现网附件是全局池 `data/attachments/<id>`（150 个文件，跨会话共用 + 引用计数），搬进会话目录要重做 id 解析与 GC，属于「会话可携带」的后半段。本刀只留位置（`attachments/` 目录 + API），全局池照旧。

**3.6 静默失败审计一次给了 +6**
新的读盘兜底（`_read_lines` 两处、`_read_state`、`get_overrides`、`delete` 的旧档 unlink、`migrate_legacy` 的 move）被审计器抓成「新的静默 return/pass」，基线从 229 涨到 235、中风险 64→65。逐条判过：都是「读不到/挪不动就该降级」的位置，全部就地标 `# silent-ok: 理由`，审计回到 10/10。**没有把基线往上调**——涨的是标记前的一瞬间。

**3.7 已迁移的真实数据**
新树 `data/sessions` 原有 3 条单文件会话（10 / 3 / 7 条消息），`migrate_sessions.py --apply` 全部转成目录、条数自检一致，旧档冷备在 `var/archive/sessions-legacy/`（3 个 json）。

**3.8 真坑（当场撞上，R3 从「风险」变成「已发生」）**
重启 GUI 之前那几秒，**跑着旧代码的进程又写了一遍单文件档**（`20261229-095557-f5c1.json`，13 条消息，比刚迁好的目录档多 3 条——它是旧进程内存里的最新状态）。两个后果：

1. **列表会出同名两条**：`_meta_rows()` 同时认目录档和旧档，同一个 id 被列两次。已加判据：**目录档在的时候旧文件一律不当一条会话**（`if (dir_of(sid)/STATE).is_file(): continue`）。
2. **旧档可能比目录档新，不能当垃圾扔掉**：直接删就丢 3 条对话。所以 `migrate_legacy()` 加 `force=True`——把现有目录**整个挪进冷备**（`<sid>.dir-<时间戳>`）再按旧档重建，谁都不撕；`migrate_sessions.py` 加 `--force` 与一条「旧档比目录新（上一代进程残渣）」的提示，默认不动。

实际处置：`--force` 重建那条会话 → 13 条回来，旧目录进冷备，旧 json 也进冷备。教训写在这里：**换落盘格式的那一刀，必须同时重启所有进程**，否则「新格式 + 旧写入」会并存。

## 4. 遗留风险

| 编号 | 风险 | 现状 | 下一步 |
|---|---|---|---|
| R1 | 产物目录仍在外（`data/artifacts/<sid>/`），与方案 §4.5 的树不一致 | 有意为之，见 §3.4：写禁区会挡工具写 | 单独一刀做「写禁区只豁免当前会话 artifacts 子目录」+ 护栏，再搬 |
| R2 | 附件仍是全局池 | 见 §3.5 | 随「会话可携带 / 打包导出」一起做 |
| R3 | **旧进程拿旧代码写会产出单文件残渣** | **已发生并处置**（见 §3.8）：新增「目录在就不列旧档」判据 + `--force` 重建口；真实那条会话 13 条消息已收回 | 本轮已重启 GUI（新 PID 28056 / 23384）；以后换落盘格式的刀必须同时重启进程 |
| R4 | 导出仍是 Markdown 单文件，不是「打包目录」 | 方案判据第二条只到「删=删目录」 | S7i/后续做 zip 打包导出 |
| R5 | 母项目 `data/sessions` 里还有 20 个 json（切主时由 `cutover_to_halm.py` 拷过来再迁移） | 干跑已确认路径 | 三天期满 `--apply` 时由 §2 那一步自动转 |

## 5. 回滚

```
git reset --hard s7c-turnbroker-2026-12-29      # 代码回滚
# 数据回滚：把冷备的 json 拷回去、删掉同名目录
Copy-Item D:\Halm\var\archive\sessions-legacy\*.json D:\Halm\data\sessions\ -Force
Get-ChildItem D:\Halm\data\sessions -Directory | Where-Object { $_.Name -match '^\d{8}-\d{6}-' } | Remove-Item -Recurse -Force
```

旧格式仍被 `load()` 认（懒迁移），所以**只回滚代码不迁数据也能跑**：第一次读到就转回目录。

## 6. 验证输出

- `tests/test_session_dir.py`：**39/39 通过**（含 §3.8 的残渣/`--force` 四条）
- 关联子集（14 支）：`sessions` 24/24、`sessions_ui` 25/25、`session_claim` 24/24、`history` 55/0、`artsession` 36/36、`secret` 26/26、`memmode` 26/26、`phone_server` 106/106、`phone_session_gone` 10/10、`controller` 18/18、`summary` 13/13、`profile` 31/0、`compose_summary` 7/7、`session_dir` 33/33 —— **全绿，14s**
- 形状护栏：`scripts_layout` 全过、`silent_audit` 10/10、`tracked_sources` 7/7、`config_selfcheck` 29/29
- 迁移回执：`{"done": 3, "fail": 0}`，冷备 3 个 json
- 全量回归：`var/tmp/regress-s7e.log` 177 全绿 412s；加完 §3.8 的残渣判据与 `--force` 后复跑 `var/tmp/regress-s7e2.log` —— **177 个脚本全绿，404s**，环境噪声跳过 3 个（test_approval / test_desk / test_see，前台有播放器 APlayer 盖着）
