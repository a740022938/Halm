# S7m-2c-13g · FreeDL 落点与目录自愈

日期：2026-12-30　分支：`feature/ui-tools-2026-12-27`　上一刀：`18747cc`（13f H3 出图）

## 一、目标判据

老板的原话是「下载的也要放到 Halm 自己的下载目录」。但动手前先得把「下载」拆开，
因为它本来有两种，落点不该混在一起：

| 类型 | 落点 | 理由 |
|---|---|---|
| 模型权重（G~几十 G） | `D:\Halm\models` | 壳自己的正式仓，卸引擎不删 |
| 普通下载（视频、音乐、文件） | `~/Downloads` | 它作为通用下载器该干的事 |

判据定成四条，都能实测：

1. 不设 `FREEDL_DATA` / `FREEDL_ROOT` 也能认对数据目录与引擎目录。
2. 模型默认落壳内 `models`，且不写死盘符（换机器靠布局推）。
3. 分片模型下完了要能认出来（`exists` / `size` / `done` 三个都对）。
4. POT、yt-dlp 这类按引擎目录找的东西能找到。

## 二、改动清单

| 文件 | 改了什么 |
|---|---|
| `mcp/freedl/app/job.py` | 新增 `_resolve_dirs()`：目录解析自愈（环境变量 > 认壳内布局 > 原地），导出 `HOST`；新增 `model_root()`：模型根规则单独成函数，可被测试；`load_cfg()` 改调 `model_root()` |
| `mcp/freedl/app/hf.py` | 新增 `local_state(cfg, repo, entry, override, flat_root)`：分片按 parts 逐个查，用总字节对仓库声明判齐；平铺兜底改为「谁更接近满额用谁」 |
| `mcp/freedl/app/api.py` | `/api/models/files` 的「本地是否已有」改用 `hf.local_state()`，删掉原来那段按合并基名 `isfile` 的判断 |
| `mcp/freedl/app/server.py` | 启动打一行 `配置: <路径>`，读不到时明说「全部按默认值跑」 |
| `mcp/freedl_server.py` | 未改（壳本来就设两个环境变量；本轮是给「没设」那条路兜底） |
| `tests/test_freedl_builtin.py` | 新增三节共 14 条：目录自愈、模型落点规则、分片算不算下好了 |
| `tests/test_patch.py` | 修上一轮遗留红：断言口径从「内置+用户 87」改为「内置 85」 |
| `.gitignore` | 锚 `/models/`（只锚根，不吞 `core/models` 这类代码包） |
| `data/freedl/config.json` | `hf_dir`：`E:\AI\AI-Models` → `D:\Halm\models`（原文件备份为 `config.json.bak-20261230`） |

## 三、决策与踩到的坑

### 1. 根因不是「没配 hf_dir」，是「配置根本没读到」

第一轮实测时我把 8.99G 下到了 `C:\Users\卷王\Downloads\FreeDL\`，而 config 里明明写着
`hf_dir = E:\AI\AI-Models`。查下来是一条完整的静默链：

```
从 app 目录启动 → 没设 FREEDL_DATA → BASE = CODE = app 目录
→ CONFIG_PATH = app\config.json（不存在）→ 全部走 DEFAULT_CFG
→ hf_dir = "" → local_dest 回退 download_dir → ~/Downloads/FreeDL
```

**整条链一句报错都没有。** 30G 进系统盘，只有事后看盘才发现——这比报错难查得多。

所以本轮不是「把 hf_dir 填上」，而是**让目录能自己认出来**：壳内布局是固定的
（`<宿主>/mcp/freedl/app` + `<宿主>/data/freedl` + `<宿主>/engines/freedl`），
认得出来就不该逼启动者记得设环境变量。环境变量仍留作最高优先，给壳显式指定用。

### 2. 分片模型为什么「下完还显示未下载」

`/api/models/files` 原来拿仓库页给的 `path`（合并后的基名 `qwen2.5-14b-instruct-q4_k_m`）
去 `isfile`，而真正落盘的是 `-00001-of-00003.gguf` 这种 part 名——**永远 False**。
判据改成：按 parts 逐个查，用**总字节数**对仓库声明的大小判齐。少一片、少一截都算没齐。

### 3. 平铺兜底：判据从「这边有没有」改成「谁更全」

老版本回退 yt-dlp 时会把文件平铺进下载目录，原来只在「归档处完全没有」时才去看平铺。
测出来一个真问题：**归档处留了半截、平铺处是完整的**，照样被判成没下完。改成比较两处的
完成度，谁更接近满额用谁。

### 4. 上一轮遗留的红：`test_patch` 数工具数（同一处错犯了四遍）

`test_patch.py` 断言 `len(registry.REGISTRY) == 87`，实际 88。查清后不是 bug：
`tools.load_all()` = 内置 85 + `tools/` 下用户工具 3（出图 `imagegen.py`、视频 `videogen.py`）。
**口径错了**——用户工具是随需求增删的，拿总数当固定值，加一个功能就红一次，而红的原因
和这条测试毫无关系。改成先 `load_builtin()` 只装内置、记下 `85`，再 `load_all()` 补用户工具。

首轮全量跑完又揪出 `test_conv.py` / `test_desk.py` / `test_av.py` 三处同样的 `== 87`，
一并改成「内置 85 起步」。**这类「把可变总数写进断言」是同一类病，不是一次失误**。

### 5. `.gitignore` 只锚根

写 `/models/` 不写 `models/`：后者会把 `core/models/` 这类代码包一起吞掉。

## 四、遗留风险（说清，不粉饰）

1. **布局与 ComfyUI 分类不齐**。FreeDL 落的是 `<hf_dir>/<作者>__<仓库>/<文件>`（LocModel 风格），
   ComfyUI 认的是 `models/diffusion_models/`、`models/vae/` 这种按类型的目录。**本轮只保证
   「落对地方」，没保证「ComfyUI 直接扫得到」**。统一布局是「模型托管 + 清单」那一刀的事。
2. **E 盘那批旧模型不会被自动认领**。把 `hf_dir` 收到 `D:\Halm\models` 后，界面上去 E 盘找
   就会显示「未下载」。要认领得走一次硬链接登记（同盘可行，跨盘只能搬），下一刀做。
3. **`models/` 没有进卸载白名单**。卸载脚本目前没有针对 `models` 的显式保护；真做「可装可卸」
   时必须先把它列进保护名单，否则卸引擎会连模型一起带走。
4. **`pdd_sigmas` 仍是推断值**（13f 遗留，与本次无关）。

## 五、验证输出

**结构测试 37/37**（`test_freedl_builtin.py`，新增 14 条）：

```
— 目录自愈（不靠环境变量）—
  ok  没设环境变量也认出数据目录（要 'D:\\Halm\\data\\freedl'）
  ok  也认出引擎目录（POT/yt-dlp 靠它）（要 'D:\\Halm\\engines\\freedl'）
  ok  认出宿主根（要 'D:\\Halm'）
  ok  POT 可执行文件按引擎目录找得到
— 模型落点规则 —
  ok  配置留空 → 落壳内 models
  ok  配了个不存在的盘 → 回退壳内
  ok  配了个能用的位置 → 就用它，不硬改
— 分片模型算不算「下好了」—
  ok  一片都没有：没齐
  ok  只下一片：认得出那 100 字节，仍算没齐
  ok  两片齐了：exists/done 都为真
  ok  第二片短了一截：在，但不算齐
  ok  新仓库还没归档：平铺在下载目录的那份认得出来
  ok  归档处残缺、平铺处完整：取更全的那份
```

**真机实测**（ModelScope 热门仓库 `Qwen/Qwen2.5-14B-Instruct-GGUF` Q4_K_M，3 分片 8.99G）：

| 环节 | 结果 |
|---|---|
| 落点 | `D:\Halm\models\Qwen__Qwen2.5-14B-Instruct-GGUF\` ✅（不再进 C 盘） |
| 只下一片时 | `exists=false, size=1006737120, done=false` ✅（旧版这里是 0） |
| 三片齐了 | `exists=true, size=8988110496, done=true` ✅ |
| 字节校验 | 三片合计 **8988110496 = 仓库声明**，零差 |
| 速度 | 单任务 8 线程，22.8～68.4 MB/s，峰值 137 MB/s |
| POT | 启动日志从「缺少 tools/pot/bgutil-pot.exe」→「已启动 v0.8.1」✅ |
| 清理 | 测试模型已删、服务已停、端口 18787 已释放 |

**`test_patch.py` 93/93**（原 92/93）。

**全量回归 209/209 全绿**，用时 **561s**，零 FAIL / 零 RETRY / 零 SUSP。

首轮全量（855s）有两支红，查完都不是功能问题：

| 红的那支 | 查明 | 处理 |
|---|---|---|
| `test_desk.py` 28/29 | 断言「工具数是 87」，实际 88——和 `test_patch` 同一个错，另在 `test_conv.py` / `test_av.py` 各有一处 | 三处一并拨成「内置 85 起步」，`test_desk` 29/29 |
| `test_engine_presets.py` | 单跑 65/65 绿，`-Only engine` 组跑也绿，全量时**两次都红**；本轮没有动过预设相关代码 | 判为并发环境偶发。为了让下次红得查，`regress.ps1` 现在把失败支完整输出落到 `var\tmp\regress-fail-<测试名>.txt`；重跑全量已复现不到 |

关于失败留证这处改动：脚本原本只把最后一行打进终端，`test_engine_presets` 那次红就只剩一句
「有失败（1 个）」，**没有证据、只能猜**。明细既不能落系统 TEMP（收尾会清掉本次新增），
所以固定落仓库 `var\tmp`。

## 六、下一步

1. 跑全量回归（209 支），把 13f 那次没跑的一起补上。
2. 模型布局统一：`<hf_dir>/<repo>/` → 按类型落 `diffusion_models` / `text_encoders` / `vae`，
   让 ComfyUI 直接扫得到；配套一份模型清单（含哈希）进库，实现「重装可复现」。
3. E 盘旧模型硬链接登记（同盘零成本收编）。
4. 卸载白名单里加 `models/`。
