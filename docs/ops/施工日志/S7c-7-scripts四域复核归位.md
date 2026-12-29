# S7c-7 `scripts/` 四域复核归位（锚点 + 跑法 + 归位）

- **编号**：S7c-7（S7c 目录树对齐最后一刀）
- **日期**：2026-12-29
- **状态**：已完成（173 跑 / 全绿，环境噪声跳过 3）
- **依据**：`docs/architecture/架构方案-v1.3-定稿-2026-12-29.md` §6 目标树（`scripts/{dev,bench,shots,ops}`）

## 一、目标

`scripts/` 在 S2 就切成了 `dev / bench / shots / ops` 四域，但只是**文件挪了架**，三件配套的事没做完：

1. **锚点**：脚本自己不知道仓库根在哪；
2. **跑法**：注释里写的命令路径还是老位置；
3. **归位**：`tests/` 里混着三支手动脚本（演练 / 对照 / 冒烟），让人分不清「回归件」和「人按的脚本」。

这一刀把三件事一次收掉，并加一条护栏钉死，防下次再漂。

## 二、改动清单

### 1. 锚点统一（真 bug，不只是洁癖）

| 形状 | 影响 | 处置 |
|---|---|---|
| `ROOT = Path(__file__).resolve().parents[1]`（6 处：`bench/stress_save_as` `bench/stress_target` `bench/stress_uia_type` `dev/heal_target` `dev/try_disk` `dev/try_watchdog`） | `parents[1]` 是 `scripts/`，`sys.path.insert` 进的是 `scripts/` → `from core import …` 必然 `ModuleNotFoundError` | 一律改 `parents[2]` |
| `sys.path.insert(0, ".")`（15 处） | 只在「cwd 恰好是仓库根」时活；从别的目录敲就是 100% 挂 | 改 `ROOT = parents[2]` + `sys.path.insert(0, str(ROOT))`，按需补 `from pathlib import Path` |
| `os.path.dirname(os.path.dirname(os.path.abspath(__file__)))`（2 处：`dev/add_flash` `dev/try_vision_agent`） | 同样指到 `scripts/` | 同上 |
| `ROOT = Path(r"D:\Halm")`（`dev/probe_cmp`） | 写死本机盘符，换机器/换目录即废 | 改 `parents[2]` |

### 2. 跑法路径校准（63 个文件）

脚本注释里的示例命令统一改成「真实位置 + POSIX 分隔」：

```
改前：venv\Scripts\python.exe scripts\check_moved.py --rev HEAD~1
改后：venv\Scripts\python.exe scripts/dev/check_moved.py --rev HEAD~1
```

两轮做：

- **第一轮按自身名**改（每个文件改自己的引用，含 `scripts\` / `scripts\\` / `scripts/` 三种写法）；
- **第二轮按 basename 查表跨文件改**（`try_selfcheck.py` 注释里提的是别人的路径 `scripts/try_verify.py`）。

为什么必须改成 POSIX 分隔：单反斜杠写法落在非 raw 字符串里，`\d`（`scripts\dev`）、`\b`（`bench`）、`\s`（`shots`）、`\t`（`try_*`）全都是**非法转义**——改完 `compileall` 当场吐 `SyntaxWarning: invalid escape sequence '\d'`。所以 16 个文件里的 12 处路径又统一成 `/` 分隔。

### 3. `tests/` 归位

`git mv` 三支手动脚本进 `scripts/dev/`：

| 原位置 | 新位置 | 为什么不进回归 |
|---|---|---|
| `tests/live_msi_drill.py` | `scripts/dev/live_msi_drill.py` | 真装真卸 msi、动 HKCU、调 msiexec |
| `tests/probe_cmp.py` | `scripts/dev/probe_cmp.py` | 需要真模型端点，跑一组要几十分钟 |
| `tests/smoke_ui.py` | `scripts/dev/smoke_ui.py` | 手动冒烟（起窗看 87 工具零加载错误） |

搬完 `tests/` 只剩 `test_*.py`（176 件）+ `regress.ps1` + `assets/` + `fixtures/`。

### 4. `regress.ps1 -Smoke` 路径修正（静默很久的真 bug）

```powershell
# 改前
$smokePy  = Join-Path $root "scripts\try_smoke_live.py"
$smokeName = "scripts\try_smoke_live.py"
# 改后
$smokePy  = Join-Path $root "scripts\dev\try_smoke_live.py"
$smokeName = "scripts\dev\try_smoke_live.py"
```

S2 搬目录之后这个文件已经在 `scripts\dev\` 下面，`-Smoke` 一按就是 `python 不存在的路径`（退出码 2 → 判 FAIL）。之所以一直没人发现：**全量回归默认不带 `-Smoke`**，那一行整条路径都不经过。

### 5. 新护栏 `tests/test_scripts_layout.py`（10 项）

只做静态检查、不 import 业务模块，任何机器秒跑：

1. `scripts/` 下正好四个域（`dev/bench/shots/ops`）；
2. 根下没有裸 `.py`；
3. 四个域各有脚本（`dev 75 / bench 5 / shots 13 / ops 4`，共 97）；
4. 每个脚本锚点都是 `parents[2]`，无 `parents[1]` / `parent.parent` / `dirname(dirname(...))` / `sys.path.insert(0, ".")`；
5. 脚本里写到的 `scripts/<域>/x.py` **必须真实存在**（跑法不许 404）；
6. 脚本里不许写死本机仓库根（`D:\Halm` 一类）；
7. `tests/` 下没有非 `test_*.py` 的手动脚本；
8. `tests/` 下没有多余的非 `.py/.ps1` 文件；
9. `regress.ps1` 还在原位；
10. 脚本总数没塌方（>60，现 97）。

### 6. 文档

- `docs/architecture/架构.md`：目录树里 `tests\` / `scripts\` 两行改成四域形状；正文 4 处「在册脚本」路径（`try_autonomy_exception_live` / `dl_gguf` / `try_offline_drill` / `try_office_live`）改成 `scripts/dev/…`；新增**封板 262 条**（脚本自己锚根，不靠 cwd）。
- `docs/ops/施工日志/README.md`：S7c-7 行从「未开始」改「已完成」。
- `docs/architecture/目录树-现状与目标对照-2026-12-29.md`：重扫（脚本 97、回归 176）。

**刻意不动**：`docs/archive/**`（封板记录、压测报告）里的老路径一律不追改——那是历史留档，改了就成了伪造；只在 `架构.md` 这种「活文档」里更新在册位置。

## 三、决策与真坑

1. **「搬目录」和「改锚点」必须同一刀做，且要扫一遍不是自己的引用。** 六处 `parents[1]` 是 S2 留下的账，静默了三周：S2 之后没人跑过 `stress_save_as` 这类压测脚本；`-Smoke` 更是只在「要真窗口」时才按。教训同 S7c-3a 的「搬家必须检查 `Path(__file__).parent` 锚点」——**这次是同一类错的第二批**，所以直接上护栏，而不是再靠人记得。
2. **改路径注释会顺带踩转义坑。** `scripts\dev\x.py` 写进非 raw 字符串 → `\d` 非法转义；`compileall` 只报警告不报错（退出码仍 0），要靠读输出才发现。所以跑法注释一律 POSIX 分隔，既是规矩也是消警告。
3. **`silent-ok` 标记的位置是硬的：必须写在 `except` 行或 body 语句行的行尾。** 我第一版把理由单独写成一行注释放在 `pass` 上面——审计器只认 `node.lineno` 和 `[st.lineno for st in node.body]`，注释不行；于是 `test_silent_audit` 判 229→230 超基线。改成 `pass  # silent-ok: …` 后回到 228（≤229）。
4. **`tests/` 变成审计盲区之外的「新地盘」。** `audit_silent.SCAN_DIRS = ["core","ui","mcp","scripts"]` 不含 `tests/`；把 `live_msi_drill.py` 从 `tests/` 搬进 `scripts/dev/` 的瞬间，它那两处 `pass` / `continue` 就进了审计视野——这就是基线从 229 涨到 230 的唯一原因。归位本身没错，代价是**原本「躲在盲区里的账」现在要正面结清**。

## 四、遗留风险

1. **`sys.path.insert` 依赖 `__file__` 的路径深度。** 现在全部是 `parents[2]` = 两层的 `scripts/<域>/x.py`。哪天有人在 `scripts/` 下再建一层（`scripts/dev/sub/x.py`），锚点又得改——护栏会红（断言里没有 `parents[3]` 豁免），算是提醒。
2. **跑法注释只验「文件存在」，不验「这命令跑起来对不对」。** 参数、前置条件（比如要先起引擎）不在护栏范围。
3. **`dev/` 里 75 支 `try_*` 是历史资产，不是回归资产。** 它们不会被任何自动化跑到，锈掉没人知道；本轮只保证「路径和锚点是对的」。
4. **`D:\agent-work` 这类外部工作目录仍是写死的**（`stress_save_as` / `make_fail_job` / 十余个 `try_cloud_*`）——那是用户自己的草稿区，不是仓库根，本轮按「不越界」原则没动。

## 五、回滚

```powershell
cd D:\Halm
git reset --hard s7c6-mcp-manifest-2026-12-29   # 上一刀（e427984）
# 若只回滚本刀新增的护栏：
git rm --cached tests/test_scripts_layout.py
```

## 六、验证输出

```
scripts 形状测试（tests/test_scripts_layout.py）
  ok   scripts/ 下正好四个域 ['bench','dev','ops','shots']
  ok   scripts/ 根下没有裸 .py
  ok   四个域各有脚本（{'dev': 75, 'bench': 5, 'shots': 13, 'ops': 4}）
  ok   脚本总数没塌方（97）
  ok   每个脚本都锚到仓库根 parents[2]，无相对 cwd 兜底
  ok   脚本里引用的每个 scripts/…/x.py 都真实存在
  ok   脚本里没有写死 D:\Halm 一类的仓库根
  ok   tests/ 下没有非 test_*.py 的手动脚本
  ok   tests/ 下没有多余的非 .py/.ps1 文件
  ok   regress.ps1 还在原位
  全过

冒烟（锚点真能起窗）：
  venv\Scripts\python.exe scripts\dev\smoke_ui.py   → 加载错误: 无 / UI OK
  venv\Scripts\python.exe scripts\ops\audit_silent.py → 正常输出清单（退出 0）

静态：
  python -m compileall -q scripts                    → 0 警告（改前有 \d 非法转义警告）
  全仓 scripts/<域>/x.py 引用存在性扫描              → 缺失 0 条

全量回归：173 个脚本，全绿，环境噪声跳过 3（test_approval / test_desk / test_see：播放器在跑）
  用时 395s / 清掉 68 项测试残留 → 见 var/tmp/regress-s7c7.log、regress-s7c7b.log
```

## 七、这一刀之后 `scripts/` 的形状

```
scripts/
├─ dev/     75  try_* 演练 / 一次性改造 / 手动冒烟 / msi 演练 / 三底座对照
├─ bench/    5  bench_window / stress_save_as / stress_target / stress_uia / stress_uia_type
├─ shots/   13  live_shot / shot_ui / shot_{approval,attach,jobs,live,mcp,mcp_kernel,plan,plug_pages,settings,tasks,tools}
└─ ops/      4  audit_silent / backup_local / make_icon / takeover_local
```

S7c 目录树对齐到此 7/7 全收（S7c-1…S7c-7）。下一段是 S6 切主：等「安全项做完 + 真用三天」两条都满足再谈覆盖母项目。
