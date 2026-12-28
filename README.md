# AI-Agent（新树 · 迁移中）

> **这棵树还不能直接跑。** 目前只有文档骨架，代码将在 S1 阶段从母项目整棵复制进来。

## 现在是什么状态

- 已建：目录骨架 + 全套文档（`docs/`）
- 未建：`core/` `ui/` `mcp/` `tools/` `tests/`（S1 复制）、`venv/`（S3 重建）、`engines/` `runtime/`（S5）
- 母项目 `D:\agent-shell` 仍是**唯一可运行入口**，桌面快捷方式指向它

## 先读什么

1. `docs/ops/迁移方案-AI-Agent.md` —— 阶段、清单、验收、回滚（唯一权威口径）
2. `docs/ops/施工日志/README.md` —— 现在做到哪一步
3. `docs/architecture/ADR-001-六阶分层.md` + 两张概念图 —— 为什么长这样

## 验证期禁令

S1–S5 期间**不许**在本树启动 GUI 或手机服务：8765 端口唯一、`data/browser-profile` 是单实例锁、scheduler 会各跑各的、会话会双写。只允许跑测试与命令行验证。

## 目录约定

包名 `core` / `ui` / `mcp` / `tools` **冻结不改**（全仓 500+ 处 import）；`venv` 本轮不改名 `.venv`；`docs/personas/` 位置不动（`core/personas.py` 硬编码指向）。
