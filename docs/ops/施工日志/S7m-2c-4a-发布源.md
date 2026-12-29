# S7m-2c-4a 发布源（问上游最新版 + 多资产合并装一版）

## 一、目标与判据

**目标**：把「上游最新是哪一版、装它要下哪几个包、装到哪个目录」做成内核可测的一层，让界面能一键装——不再靠人手动去 GitHub 找 zip 再解压改名。

**判据**：

1. manifest 的 `release` 段能读能校验，坏段指名道姓地拒（repo 形状 / tag 正则 / 资产为空 / variant 为空）。
2. 资产名模板支持 `${TAG}`（整串）与 `${TAIL}`（tag 最后一段）——sd.cpp 的包名用的是 tag 尾段 `400a530`，不是 `master-1352-400a530`。
3. `latest()` 跳过 draft、跳过不认的 tag、**跳过资产不齐的版本**，认第一个齐全的；直连不通自动走镜像；两头都不通要说「问不到」。
4. 下载顺序是「镜像在前、原生垫底」——实测原生 23 KB/s、镜像 3 MB/s。
5. `install()` 下多个资产 → **合并解压**成一版（cudart 包不能把 bin 包解出来的东西删掉），装完删下载包、校验 exe 在、**不动激活指针**。
6. 真机上问得出两台引擎的最新版本与资产清单。

## 二、改动清单

| 文件 | 改了什么 |
|---|---|
| `core/infra/engine/release.py` | 新增：`Release`（repo/tag_re/assets/variant/mirrors）、`parse`、`release_list`（直连→镜像）、`latest`、`urls_for`、`newer`、`_extract_merge`、`install` |
| `core/infra/engine/manifest.py` | 加 `release` 字段（坏段包成 `ManifestError`）、`brief()` 带出 release、字段表补说明 |
| `core/infra/engine/__init__.py` | 导出 `Release/ReleaseError/install/latest/newer` |
| `manifests/llama-server.json` | 加 release（ggml-org/llama.cpp，`^b\d+$`，两个资产）；`exe` 的目录名从 `engines/llama/` 改成 `engines/llama-server/`（与引擎名对齐） |
| `manifests/sd-server.json` | 加 release（leejet/stable-diffusion.cpp，两个资产，用 `${TAIL}`）；`exe` 目录名同步对齐 |
| `tests/test_engine_release.py` | 新增 45 项：parse/模板/顺序/newer/latest（含 prerelease 与镜像回退）/多资产合并装/三种失败 |

## 三、决策与真坑

1. **`prerelease` 不能跳过（真坑，差点整刀作废）**：第一版按「跳过 draft 与 prerelease」筛，真机一问 llama.cpp 直接报「没有资产齐全的版本」——因为它的日常 build（`b13806` 这种）在 GitHub 上**全标着 prerelease**。改成默认 `allow_pre=True`，draft 仍一律跳过（那才是真没做完的），并留 `allow_pre=False` 的口子。
2. **sd.cpp 的资产名是 tag 尾段**：`sd-master-400a530-bin-win-cuda12-x64.zip` 对的是 tag `master-1352-400a530`——用整串 tag 拼永远对不上。所以模板要两个占位：`sd-master-${TAIL}-bin-win-cuda12-x64.zip`。
3. **一版要下两个包，而且必须合并解压**：llama 的 CUDA 版是 `llama-<tag>-bin-win-cuda-12.4-x64.zip`（375MB）＋`cudart-llama-bin-win-cuda-12.4-x64.zip`（373MB，CUDA 运行时）。少了第二个起进程会缺 `cudart64_*.dll`。而 2c-1 的 `extract_zip` 会**先删目标目录再改名**——第二个包直接把第一个包的产物删掉。所以另写 `_extract_merge`（解到临时目录后逐文件搬、同名才覆盖），测试用两个包放同名 `lib.txt` 验覆盖方向。
4. **镜像排前面，原生垫底**：实测（2026-12-30 本机）GitHub 资产直连 23 KB/s、`gh-proxy.com` 3 MB/s；`ghfast.top` 当天直接连不上（返回 000）。所以 `urls_for` 是「mirrors + [原生]」——慢总比没有强，原生留作兜底。
5. **sha256 用 release 资产自带的 `digest`**：GitHub 的 release 资产从 2024 起带 `digest: sha256:…`，直接拿来喂 `download_engine` 的 `sha256`，不用另外维护一份校验表。
6. **进度要自己补两头**：downloader 的 `on_tick` 每 0.35s 一次，几 MB 的小包会在两次心跳之间就下完，进度条会一直停在 0。所以 `install` 在每个资产开始前和结束后各补一次回调（测试就是这条抓出来的）。
7. **install 只装不切**：指针不动，装完由调用方决定要不要 `activate`。装和切是两件事，混在一起会让「装坏了把当前能用的那版顶掉」变成可能。
8. **不让界面自己反复问 API**：GitHub 未认证 60 次/小时。`latest()` 一次拿一份清单，装的时候用这份清单（`info` 参数），不二次请求。

## 四、遗留与风险

- **本刀没接界面**：卡上还没有「有新版本 b13806」那一行与安装按钮，留给 2c-4b（UI 那一刀要后台线程 + 进度条 + 限流保护：只在打开页面/手动点时问一次）。
- **装完的磁盘占用没管**：llama 748MB + sd 985MB，`downloads/` 里的包装完即删，但版本目录会累积——靠 `manager.prune(keep=2)`，本刀没自动调。
- **sd 的 exe 名没核实**：manifest 写 `sd-server.exe`，若上游包实际是 `sd.exe`，装完会报「包里没有 sd-server.exe」（报错是人话，不会默默装坏）。等真装一次再定。
- **限流没做退避**：真被限流时只报「多半是被限流了，等一会儿再试」，没有自动退避重试。低频手动点击够用。
- **`${TAIL}` 的语义只在 tag 含 `-` 时成立**：llama 的 `b13806` 没有连字符，`${TAIL}` 就等于整串——两份 manifest 里 llama 用 `${TAG}`、sd 用 `${TAIL}`，各按自己的真名写。

## 五、验证输出

真机问上游（`var\tmp\probe_release.py`）：

```
清单：['llama-server', 'sd-server']　错误：[]

llama-server  ←  ggml-org/llama.cpp　variant=cuda-12.4　镜像=['https://gh-proxy.com/']
  最新 b13806　共 748 MB
    · llama-b13806-bin-win-cuda-12.4-x64.zip  375 MB  sha256=c68c41eb99be…
    · cudart-llama-bin-win-cuda-12.4-x64.zip  373 MB  sha256=8c79a9b226de…
  当前：None　要更新：True
  第一个资产的下法：https://gh-proxy.com/https://github.com/ggml-org/llama.cpp/releases/download/b13806/llam…

sd-server  ←  leejet/stable-diffusion.cpp　variant=cuda12　镜像=['https://gh-proxy.com/']
  最新 master-1352-400a530　共 985 MB
    · sd-master-400a530-bin-win-cuda12-x64.zip  447 MB  sha256=5418d1f04722…
    · cudart-sd-bin-win-cu12-x64.zip  537 MB  sha256=fe20366827d3…
  当前：None　要更新：True
```

目标子集（`& .\tests\regress.ps1 -Only engine,silent,ui_layout`，12 支 31s）：

```
  test_engine_release.py     全绿：45 项
  test_engine_params.py      全绿：54 项
  test_engine_center.py      全绿：38 项
  test_engine_downloader.py  全绿：15/15
  test_engine_manager.py     20/20
  test_engine_manifest.py    33/33（加了 release 字段后仍过）
  test_engine_runtime.py     10/10
  test_engine.py             27
  test_dlengine.py           31/31
  test_silent_audit.py       10/10（新代码 5 处兜底全标 silent-ok）
  test_silent_problem.py     38/38
  test_ui_layout.py          全过
```

## 六、回滚

```
git reset --hard s7m2c4a-release-2026-12-30   # 回到本刀
git reset --hard 521827c                       # 撤掉本刀（回到 S7m-2c-3）
```

撤掉后：`release.py` 与它的测试消失，manifest 少 `release` 字段（两份 json 的 release 段作废，只剩手工放包），界面上不会出现「有新版本」。
