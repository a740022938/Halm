# Halm

**本机桌面 Agent 工作台。** 左边对话，右边把每一步工具调用摊开给你看——入参、耗时、返回、成败。模型可以跑在本机（llama.cpp），也可以接云端 OpenAI 兼容接口；手机连同一个 Wi-Fi 就能远程盯着任务、批审批、收产物。

版本 `1.1.6` ｜ Windows 10/11 ｜ 纯 Python + PySide6 ｜ 内核不含 Qt 代码，可以脱离界面单独跑

---

## 它解决什么

大多数聊天式 Agent 的问题是「黑箱」：它说做完了，你不知道它读了什么、动了哪个文件、哪一步失败了。Halm 把执行过程当主界面——每一步都看得见，改错了能定位，跑歪了能中断。

## 能干什么

**对话与执行**

- 多步任务：拆步骤 → 调工具 → 自检 → 汇报，全程右侧实时可见
- 权限两档：标准 / 完全；危险操作（删文件、跑命令、改系统）默认要点确认
- 会话、轨迹、产物全部落盘，可回看、可导出

**动手能力**

- 文件：PDF / Word / Excel / 图片 / 压缩包 / 快捷方式；本地 OCR 认字（Windows 自带引擎）
- 桌面：截图、鼠标、键盘、窗口枚举、剪贴板——纯 ctypes 直调 Win32，不带外部依赖
- 浏览器：内置浏览器页 + 自动化，内核走本地 `engines\webview`
- 下载：内置 `freedl`，多线程、断点续传、分片
- 出图 / 出视频 / 配音 / 音乐：接本地引擎（`sd-server`、`comfyui`），不吃云端额度

**多端**

- 手机端：同一局域网打开 `http://<本机IP>:8765`，扫码即连。看任务队列、发消息、传图、批审批
- 手机端是独立的 `v2` 前端，与桌面端共享后端会话

**插件（MCP）**

- `mcp\` 下每个 `*_server.py` 是一台 MCP server，走 stdio 协议，零外部依赖；一台 = 一个外挂进程 = 一组工具
- 设置里的 **MCP** 页管全部：三堆并列——内置能力（随壳发行：浏览器 / 磁盘 / 下载器 / 酿酒车间）、我装的、示例
- 内置那堆能停用、不能卸（跟着仓库走）；我装的随你增删改；接完「探测工具」拿到真实清单再配权限
- 插头可以随时拔掉，不影响主界面启动

## 界面

| 页 | 干什么 |
|---|---|
| 对话 | 主界面：左侧会话、中间消息流、右侧工具轨迹 |
| 任务 | 排队 / 在跑 / 待批 / 结束，四段 |
| 产物 | 本轮产出的文件，可直接打开或定位 |
| 设置 · 存储 | 附件、浏览器档案、日志体积；「恢复默认 / 恢复出厂」 |
| 设置 · 能力 | 模型档位、角色、思考档 |
| 设置 · 工具 | 工具与分组开关 |
| 设置 · MCP | 全部工具插头：内置能力 / 我装的 / 示例——接/卸、探测工具、配权限 |
| 设置 · 下载 | freedl 下载队列 |
| 设置 · 出图 / 出视频 | 本地引擎参数 |
| 设置 · 浏览器 | webview 内核状态 |
| 设置 · 观测 | 事件流、每轮指标、错误码 |
| 设置 · 计划 / 自主任务 | 长任务与定时 |

## 从源码跑

前提：Windows 10/11 + Python 3.13。

```powershell
# 1. 建 venv（本机做法是用自带基座解释器做基座，别借宿主客户端的运行时）
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 启动（自动切到项目 venv）
.\启动.bat
```

首次启动注意：

- 默认 provider 是 `local`，指向 `http://127.0.0.1:8686/v1`（本机 llama.cpp）。**没起模型服务也能开界面**，只是对话发不出去——去「设置 · 能力」切云端 provider，或先把模型服务拉起来。
- `config\defaults.json` 是出厂模板，`config\config.json` 是你自己的。**升级不会覆盖 config.json**，新增键由壳在首次启动时合并补齐。

## 目录

```
Halm\
├─ app.py               入口：自动切 venv；打包态兼任插头解释器；单实例锁
├─ 启动.bat             双击启动（pythonw）
├─ config\              config.json（你的） + defaults.json（模板） + 清单
├─ core\                内核，不含 Qt，可单独跑
│   ├─ agent\           Agent 主循环：拆解、工具调用、自检、汇报
│   ├─ autonomous\      自主任务：长程计划与后台推进
│   ├─ infra\           基础设施：配置、家目录、单实例、出厂重置、引擎运行时
│   ├─ phone\           手机端后端（HTTP + 静态前端 v2）
│   ├─ runtime\         可观测：事件流、指标、错误码
│   └─ tools\           工具实现
├─ ui\                  界面：shell / views（13 页）/ widgets / dialogs / theme
├─ mcp\                 插件插头（stdio）：browser / disk / demo / beer / freedl（media 为可选预设）
├─ engines\             本地引擎（不进库，按需下载）：llama-server / sd-server / comfyui / webview / freedl
├─ models\              模型权重（不进库）：llm / checkpoints / loras / text_encoders …
├─ data\                运行时产物（不进库）：会话、附件、备份、浏览器档案
├─ tests\               257 支自检 + regress.ps1 全量回归
├─ packaging\           halm.spec / freedl.spec / build.ps1（打 exe）
├─ scripts\             bench / dev / ops / shots
├─ docs\                架构、指南、运维、角色手册、历史档案
└─ var\                 日志、缓存、临时（不进库）
```

## 测试

```powershell
cd tests
pwsh -NoProfile -File regress.ps1
```

257 支，全量约 10 分钟。单支：

```powershell
.\venv\Scripts\python.exe -X utf8 tests\test_<name>.py
```

## 打包

```powershell
pwsh -NoProfile -File packaging\build.ps1
```

产物 `build\exe\dist\Halm\`：`Halm.exe` + `_internal\` + `freedl\` + `python\`（母本解释器）+ 用户层骨架，约 334 MB。

- 母本解释器 `python\` **必须随包走**：打包态没有外部 Python，插头靠它拉起，建 venv 也靠它
- 升级只覆盖 `Halm.exe`、`_internal\`、`mcp\*.py`，`config\ data\ models\ engines\ tools\` 一律不动
- 安装器：`packaging\installer.nsi`（NSIS）

## 文档

| 想干什么 | 看哪 |
|---|---|
| 改代码前搞懂分层 | `docs\architecture\ADR-001-六阶分层.md` |
| 模块地图 | `docs\architecture\架构.md` |
| 打包与验收节奏 | `docs\ops\打包与验收节奏.md` |
| 还没修的问题 | `docs\ops\待修清单.md` |
| 插件怎么接 | `docs\guides\` |
| 角色手册 | `docs\personas\` |

`docs\archive\` 是历史施工证据（方案、验收、封板记录），**不是现行规范**。

## 许可

[Apache License 2.0](LICENSE)。

可以商用、可以改、可以闭源分发，保留版权与许可声明即可；附带专利授权——贡献者不能反过来拿专利起诉使用者。


---

**已知边界**：只支持 Windows；手机端走局域网，需同网段且放行 8765 入站；本地引擎吃显存，出图/出视频在小卡上要排队轮转，别指望并行。
