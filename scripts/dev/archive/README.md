# scripts/dev/archive 归档说明

2027-01-01 收尾阶段 B3 归档。这里是一次性探活脚本（try_*.py），共 63 个。

- 这些脚本是 S7~S9 施工期间用来「探活」某个能力是否跑通的临时脚本，
  跑通后其逻辑已并入 core/ 正式模块，脚本本身不再需要。
- 归档（而非删除）是为了可追溯：以后查「某个能力当年是怎么验证的」可回看。
- 如需恢复：Move-Item scripts\dev\archive\try_xxx.py scripts\dev\
- 保留在 scripts/dev/ 的非 try_ 脚本（add_*/apply_*/dl_gguf/live_msi_drill/
  probe_cmp/serve_slow/smoke_ui/gen_phone_tokens 等）是仍在使用的 dev 工具，
  其中 live_msi_drill.py 用于安装链路终验(D3)、probe_cmp.py 用于性能对照(D2)、
  gen_phone_tokens.py 被 test_phone_v2.py 硬引用，均不可归档。
