# 文档索引

先说结论：**只想搞懂怎么用 → 读根目录 `README.md`；想搞懂怎么改 → 读这里。**

## 按用途找

| 你要干什么 | 看哪 |
|---|---|
| 日常使用、快捷键、权限档、手机端 | 根目录 `README.md` |
| 项目为什么长这样、依赖方向、被否决的方案 | `architecture/ADR-001-六阶分层.md` |
| 现网模块地图（谁调用谁、边界在哪） | `architecture/架构.md` |
| 搬家与新架构施工的口径、阶段、验收、回滚 | `ops/迁移方案-Halm.md` |
| 现在做到哪一步了 | `ops/施工日志/README.md`（看板） |
| 某一阶段到底改了啥、怎么验证的 | `ops/施工日志/S*.md` |
| 还没修的问题 | `ops/待修清单.md` |
| 插头（MCP server）怎么接 | `architecture/架构.md` 里那张插头表 + 程序内「设置 · MCP」页 |
| 角色手册（语气与工作协议） | `personas/` |
| 历史施工过程、封板记录、长程验收 | `archive/`（过程证据，不是现行口径） |

## 现行口径 vs 过程档案

`archive/` 里的 19 篇施工方案 + 6 篇长程验收 + 封板记录 + 压测报告 + 静默失败审计，是"当时怎么修的"证据，**不要当现行规范读**。现行口径只有三处：根 `README.md`、`architecture/`、`ops/`。

## 图与源

- `architecture/架构概念图-A-分层六阶.png` —— 目标形态（已采纳）
- `architecture/架构概念图-B-内核总线.png` —— 备选形态（能力总线降为 L3 内部实现，留作参考）
- `architecture/src/` —— 上面两张图的 HTML 源，改字重出用：

```powershell
& "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --headless `
  --window-size=1600,1088 --force-device-scale-factor=1.75 `
  --user-data-dir=$env:TEMP\edge-shot2 `
  --screenshot="D:\Halm\docs\architecture\A-layered.png" `
  "file:///D:/Halm/docs/architecture/src/A-layered.html"
```
