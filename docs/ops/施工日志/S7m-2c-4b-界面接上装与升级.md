# S7m-2c-4b 界面接上「装 / 升级」（卡上多一行上游、点一下就下）

## 一、目标与判据

**目标**：把 2c-4a 的内核能力接进引擎页——打开页面就问一次上游、卡上说「最新是哪版、共多大、要不要装」，点「安装」后台下完解好并落在 `engines/<name>/<tag>-<variant>/`，全程看得见进度。

**判据**：

1. 没配 `release` 的引擎，卡上**不出现**「上游」这一行（不留空壳）。
2. 配上 `release` 的，开页即问：「正在问上游…」→ `b13806 · 748 MB` / 「问不到 + 重试」。
3. 三种状态分得清：**有新版本**（安装可按）、**已是这版**（按键） 、**已装过这版**（磁盘上已有，不再下一次）。
4. 安装走后台线程，**界面不卡**：进度条（3px）+ `61%` + 速度 + 正在下的包名，标签从「上游」变「下载」。
5. 装完不自动切（与 2c-4a「只装不切」一致）：卡上说「点「切换版本…」切过去」，若引擎正在跑则提醒先「停止」。
6. 失败给人话：原因写在卡上，按钮回「重试」。
7. 关窗时线程收干净：检查线程直接 wait，安装线程置 `stop` 再 wait（不硬 kill）。
8. **不进外网、不刷 API**：单测把 `release.latest` 打成桩；真跑时开页问一次 + 手动「检查更新」，不跟 2s 探活心跳。

## 二、改动清单

| 文件 | 改了什么 |
|---|---|
| `ui/widgets/engine_card.py` | 参数行之后加「升级段」：`up`（`上游` 标签 + 版本值 + 提示 + 安装键）+ `up_bar`（3px 进度）；新 `set_release / set_progress / set_install_done / set_install_failed`；`_rel_info` 记住上游那份，`_draw()` 重画后放回；`ctl` 加 `install` |
| `ui/dialogs/engine_center.py` | 新增 `_CheckReleases`（问两台、判 `newer`/`have_it`）与 `_Install`（后台装、`progress` 回填）；`_check_releases / _on_releases / _install / _on_dl_progress / _on_installed`；顶部加「检查更新」；`shutdown()` 收两条线程 |
| `core/infra/engine/overview.py` | `describe()` 带出 `release`（`mf.release.brief()` 或 `None`）——卡上那一段靠它决定出不出 |
| `tests/test_engine_center.py` | 38 → 61 项：卡片升级段 18 项 + 整页接上游 6 项（打桩，不碰外网） |
| `var/tmp/shot_engine_real.py` | 加 `stub_release()`（渲图不能真打 GitHub）、多渲一张「正在下 61%」的形态 |

## 三、决策与真坑

1. **「上游」那一段得由数据决定出不出**：`set_release()` 里第一件事是 `if not self.brief.get("release")`，但 `overview.describe()` 原本不带 `release` 字段——单测里卡上一直显示「正在问…」，查下来是 `describe()` 少这一行。补上后才连得上。这也是「界面接上」这件事真正的接线点。
2. **重画会把升级段按回初始态**：`_draw()` 每次都重建控件，所以 `set_release` 前先把 info 存进 `self._rel_info`，`_draw()` 末尾回放一次。不然装完调 `_rebuild()` 后卡上又变「正在问上游…」。
3. **进度条要自带数字口径**：`kit.Progress` 设计上「不写数字」，所以百分比与速度放在同一行的文字里（`61%` + `3.1 MB/s · xxx.zip`），条子只负责「还剩多少」。标签在下载中改成「下载」，避免「上游 61%」这种说不通的搭配。
4. **按钮 disabled 也得说人话**：`安装中`（下载中）、`已是这版`、`已装` 三种 disable 态各带一句，别让人对着一颗灰键猜。
5. **API 限额**：GitHub 未认证 60 次/小时。所以开页只问一次（`QTimer.singleShot(0, ...)`）、重问靠顶部「检查更新」或卡上「重试」，**绝不跟 2s 探活心跳**——2s 一次的话一分钟就爆额度。
6. **测试不许打外网**：`_CheckReleases` 在子线程调 `rl.latest`，单测直接改成模块级桩再同步 `run()`（同线程 `done` 直连，不用 exec 事件循环）。渲图脚本同理，否则每张图等 10s 超时。
7. **底部状态栏被一句话顶成两行**：`_muted("")` 默认 `wrap=True`，旁边还有 stretch 抢宽度，「2 台有新版本，点「安装」就下。」被折成两句。改成 `wrap=False` + `foot.add(self.say, 1)` 让它吃满剩余宽度。
8. **关窗顺序**：`_Install.stop` 是给下载器的 `stop_event`，置位后让它自己收尾；硬 wait 拿不到就留着，进程会随窗口退出结束——这比 `terminate()` 安全。

## 四、遗留与风险

- **真装一次还没跑**：748MB + 985MB 的真实下载没点过（用户没发话）。风险点已知两处：sd 的 exe 名（`sd-server.exe` vs 上游的 `sd.exe`）会在装完那一步报「包里没有 sd-server.exe」；GB 级下载中断后续传依赖 `.engine-state.json`，只在 2c-1 的本地 Range 服务上验过。
- **装完不自动切**：这是刻意的（「只装不切」）。但用户可能期待「装了就能用」——文案已写「点「切换版本…」切过去」，是否改成自动切等用户拍板。
- **`prune` 仍无自动调用点**：装第三版时不会自动删最旧的。748MB/985MB 一版，攒几版就是几个 G。
- **一台同时只能装一个**：`_dl` 单例，第二台会提示「上一台还在装」。够用，但没做队列。
- **安装线程没有独立取消入口**：只能靠关窗。卡上「安装中」不能点「停」。

## 五、验证输出

单测（`& .\venv\Scripts\python.exe tests\test_engine_center.py`）：

```
— 升级段：问上游 / 下 / 装完 —
  OK   没配发布源：整段不占地方
  OK   配了发布源：先站着「正在问上游」
  OK   问回来了：报 tag 与大小 — b13806 · 748 MB
  OK   有新版本：提示 + 安装可按
  OK   点「安装」把话说给页面 — ['install']
  OK   已是最新：按钮改「已是这版」且按不动
  OK   磁盘上已有这版：说「已装过」不让人再下一次
  OK   问不到：报原因并给「重试」
  OK   下载中：条子走到 62%
  OK   下载中：文案报百分比与速度
  OK   装完：条子收起、按钮「已装」按不动
  OK   装失败：条子收起、给「重试」
  OK   重画之后上游那一段还在（不回到「正在问」）
— 整页：把上游接到卡上（打桩，不碰外网）—
  OK   检测线程把两台都问回来 — ['llama-server', 'sd-server']
  OK   没装过这版就判成「有新版本」
  OK   整页把上游摆到卡上 — b99999 · 100 MB
全绿：61 项
```

目标子集（`-Only engine,silent,ui_layout`，12 支 30s）全绿；全量见下。

真件图（`var\tmp\audit\`）：`real-engine-center-dark.png` / `-light.png`（1000×900）——llama 一条「上游 b13806 · 748 MB / 有新版本 / 安装（实心蓝）」，sd 一条「下载 61% / 3.1 MB/s · sd-master-…zip / 安装中」+ 蓝色细条。

## 六、回滚

```
git reset --hard s7m2c4b-2026-12-30   # 回到本刀
git reset --hard f2f8641              # 撤掉本刀（回到 S7m-2c-4a）
```

撤掉后：卡上不再有「上游」那一段与安装键，顶部少「检查更新」；`overview.describe()` 少 `release` 字段；引擎页回到「只能手工放包」的 2c-3 状态，内核的 `release.py` 仍在（没有界面入口）。
