"""工具框架层（L2-framework）：只放"怎么挂工具"的机制，不放任何具体工具。

五件套分工：
    registry  —— 注册表与 Tool 数据结构，call/resolve/schemas/groups 的实现
    dispatch  —— 一次工具调用的路由与并发调度
    validate  —— 参数校验（schema → 实际入参）
    errors    —— 统一的错误分类与消息包装
    loader    —— 装载内置工具域与用户插件目录

分层纪律（与 架构方案-v1.3 §3.1 一致）：
  * 只许依赖标准库、core.infra（L1）、以及本包内的兄弟模块；
  * 严禁 import core.agent（L3）/ ui / core.tools 下的具体工具域 —— 框架不认识业务；
  * 上层一律经 core.tools 门面拿名字（`from core.tools import tool, call`），
    直接摸 _framework 只允许出现在 core/ 内部与测试里。
"""