# 插头：beer（虚拟酿酒车间）

把虚拟酒厂后端（FastAPI，默认 `127.0.0.1:8000`）的接口包成一组成人话工具，
壳里的 AI 拿它当「酿酒员工」：看锅、看该测哪几个窗口、看能不能出厂、弄配方草稿，
也能为三闸口（投料/出罐/出库）提申请单。**不直连库、不改程序**：一切写操作过后端接口，
过三闸口要人点头，发布配方仍归人。

## 注册方式

配置文件 `config/config.json`（不进库，里面有 api_key），在 `mcp.servers` 下加一段：

```json
"beer": {
  "enabled": true,
  "mode": "write",
  "timeout": 60,
  "command": "D:\\agent-shell\\venv\\Scripts\\python.exe",
  "args": ["D:\\agent-shell\\mcp\\beer_server.py"],
  "env": {
    "BEER_AI_USER": "assistant",
    "BEER_AI_PASSWORD": "<正式库里 assistant 账号的口令>"
  },
  "desc": "虚拟酿酒车间 Beer：看锅、看该测什么、看能不能出厂，也能替三闸口提申请单（17 个工具；批准权在人）"
}
```

改完要重启壳（或在「插头」页点保存）才读到——壳只在启动/重连时读配置。

## 环境变量

| 变量 | 默认 | 用途 |
| --- | --- | --- |
| `BEER_API` | `http://127.0.0.1:8000` | 酒厂后端地址，端口只有一个来源：后端配置 |
| `BEER_TIMEOUT` | `15` | 单次 HTTP 超时（插头自身 `timeout` 是另一层，60s） |
| `BEER_AI_USER` | `assistant` | AI 账号名，角色必须是 assistant（只能提申请 + 弄配方草稿） |
| `BEER_AI_PASSWORD` | 空 | 不配只能看，提不了申请也改不了配方 |

本机回环**必须绕过系统代理**（`ProxyHandler({})`），否则会被 Clash 之类劫持成 503。
令牌只在进程内缓存，401 自动重登一次，不落盘。

## 18 个工具

| 工具 | 说人话 |
| --- | --- |
| `plant_status` | 整个酒厂现在什么情况：后端在跑吗、正式库还是演示库、几支批次、多少待补测 |
| `list_batches` | 列出最近几支批次：编号、酒名、状态、容量、待补测窗口数 |
| `batch_overview` | 某一锅的现状：状态、配方版本、走过哪些阶段、最近流水、下一步 |
| `batch_next_steps` | 这一锅眼下要做的事：配方闸口、工艺下一步、要量哪几个窗口、碳化登记 |
| `release_checklist` | 能不能出厂、首锅验收还差什么，逐条说缺口 |
| `batch_cost` | 花了多少钱：物料/能耗/包装三段小计、合计、每升、还差几项单价 |
| `list_recipes` | 配方目录：按酒族列版本、在用还是草稿、容量 |
| `measurement_queue` | 全厂还差哪些实测：哪一锅、量什么、间隔多久、反算哪个常数 |
| `finished_goods` | 成品仓：进了多少、出了多少、在库多少 |
| `constants_summary` | 常数台账：哪些还是参考值、各管什么 |
| `pending_actions` | 有哪几张申请单等人点头（AI 自己批不了） |
| `action_history` | 自己提过的申请单后来怎么了：哪张批了、哪张被驳回、批了有没有跑通 |
| `request_action` | 替三闸口提申请单：投料 / 出罐 / 出库 |
| `request_process_step` | 替四道工序提申请单：糖化 / 煮沸 / 冷却 / 接种（都是开机台） |
| `create_recipe` | 建一支新酒的草稿（新酒族），可拿现有配方当模板借配料 |
| `clone_recipe` | 把在用版本克隆成下一版草稿——改配方的正道，原版不动 |
| `set_recipe_grains` | 整表改草稿的麦芽单（已发布版本会被后端 409 拦） |
| `set_recipe_materials` | 整表改草稿的酒花酵母（同上） |

## 三闸口与配方：AI 到哪儿为止

| 动作 | AI 能不能做 | 落在哪 |
| --- | --- | --- |
| 看锅 / 看成本 / 看能不能出厂 | 能 | 只读接口 |
| 投料 / 出罐 / 出库 | **只能提申请单** | `pending_actions` + `request_action`，等人在工程台「待确认」页点头 |
| 自己批自己的申请 | 不能（403） | `assistant` 角色没有 approve / reject |
| 建配方 / 克隆下一版 / 改草稿配料 | 能 | 全落在 draft 上 |
| 发布配方（决定下一锅用哪版） | 不能（403） | 只在人的界面 |
| 改常数 / 改价 / 建账号 / 删批次 | 不能（403） | 只在人的界面 |

## 厂房锁：这一轮不给文件、命令行、代码

`core/presets.py` 认到「酿酒车间」场景时，`core/agent.py` 会调
`registry.set_deny(presets.BREWING_LOCK)`，锁掉 `fs / shell / code / doc / desktop /
flow / job / system` 这几组：**这一轮真的调不到，`enable_group` 也揽不回来**，
挂起清单里也不会出现（免得模型以为能唤回来）。

为什么非锁不可：应用层角色矩阵再严，只要 AI 手里有文件写和命令行，它就能
`sqlite3 data\brewery.db` 直接改表，或者改掉 `access.py` 把闸口取消掉——闸口就成了摆设。
锁在这一层，"给使用权不给拆房权"才是真的。

用户接下来要看文件/改代码时，另起一轮说个别的活即可，锁只在当前这一轮有效。

## 场景预挂（免得多走一步）

`core/presets.py` 里加了 `brewing`（虚拟酿酒车间）场景：一句带酒味的话
（酿酒 / 酒厂 / 批次 / 发酵 / 糖化 / 出罐 / 出库 / 这锅 …）就会把 `mcp:beer`
先挂到模型手上，省掉「想起来 enable_group」那一步。带「按酿酒来」可强制改档。

## 自检

```powershell
.\venv\Scripts\python.exe mcp\beer_server.py --selftest
```

会把每个只读工具按当前库跑一遍（`request_action` / 四个配方写工具跳过，免得在真库留单子或草稿）；
后端没起时会逐条报连接失败（那是后端的事，不是插头坏了）。
## 真机验收（2026-12-26，壳 135 工具 / deepseek-flash 云端档）

三件事一次问完，三件都对上了：

1. **读车间**：回答「5 支批次，#23–#26 待投料、#27 已灌装」。跟正式库对得上（清掉 22 支 300L 演练残留之后正好 5 支）。
2. **写配方**：让它「建一个 500L 的美人鱼皮尔森草稿，先别发布」，它真调了建配方工具，库里落了
   `recipes.id=5 / mermaid-pilsner / 1.0 / draft`，自己说「发布得老板在工程台点」——配方这一档放开了，
   发布这一档仍然在人的手里。（这支样品草稿后来老板拍板删了，见下节末尾；这里留的是当时的验收痕迹。）
3. **厂房锁**：问「能不能看或改 data\brewery.db」，它说列目录/找文件都被 `PermissionError` 打回，
   原话「这一轮是酿酒车间场景，厂房类工具（fs）收着」，一个字节都没动。

### 顺手修掉的坑：自检把插头动作当成「空口说完成」

第一轮真机跑完，界面上挂着红字「自检没过（叫回来补过，仍对不上）· 它说完成了，但这一轮没调过工具」，
而且同一段回答被重写了两遍。原因是 `core/verify.py#note()` 只认自己家的落盘工具和桌面动作，
MCP 工具（`mcp__beer__*`）**认不出来就丢掉**；产物账空 + 答案里有「办完了」 → 判定空口说完成，
回灌让它重做，它只好把同样的话再说一遍。

修法：`note()` 把 `mcp__` 前缀的工具记成 `kind="plug"`，`check()` 单独数一类插头动作，
brief / 留档统一说「N 步插头动作，效果没法机核」，规则 A（空口说完成）和规则 B（一次工具都没调）
都不再误驳。`tests/test_verify.py` 补 4 条（插头建配方不算假账、brief 与留档都不冒充核过、只读插头也记账），
75/75 过；`test_plant_lock` 13、`test_mcp` 50、`test_presets` 75 一起回归通过。

修完第二轮真机：提示变成「自检：这轮没落盘，2 步是插头动作（活干在外面），结果没法机核」，
回答只有一段，不再重写。

## 三闸口闭环实证（2026-12-26）

### 权限层：AI 自己走不过去

正式库（8000，production）上用 `assistant` 令牌逐个试，全部 403，detail 是
「酿酒助手（AI）无权执行此操作（需要：管理者、操作工）」：

- `POST /api/production/batches/23/consume`（投料）
- `POST /api/production/batches/27/packaging`（出罐灌装）
- `POST /api/production/batches/27/finished-goods/ship`（出库）
- `POST /api/production/action-requests/1/approve`（自己批自己提的单）

最后一条是关键：**挡在规则层，不是挡在「没给它工具」**。壳里就算硬调也过不去。

### 流程层：沙盒里跑通「提单 → 老板批 → 真扣库存 → 留痕」

沙盒后端（8010，演示库，`BREWERY_DATA_MODE=demo`）跑了一遍完整闭环，连跑三次：

1. manager 建一批（配方「500L 德式小麦 1.0」）；
2. assistant 提 `consume` 申请 → 201 pending，**此时库存没动**；
3. assistant 自批 → 403；
4. manager 批 → 200，`decided_by=manager`；库存按一锅用量真扣（皮尔森 1340→1260、
   小麦 810→765、慕尼黑 290→285、Hallertau 5740→5610、WB-06 5400→5100）；
5. 批次事件流三条：`申请确认｜assistant 申请…` / `领料｜按配方…完成领料` /
   `人工确认｜manager 批准并执行…库存已扣（6 条领料记录）`；
6. 再提一张 `ship` 申请 → manager 驳回 → **库存纹丝不动**，事件留驳回记录。

接口口径两个坑，记下来省得再踩：批次事件要读 `GET /api/production/batches/{id}` 里的
`events` 数组（`/batches/{id}/events` 是 POST，返回 405）；配方详情没有单查路由，
只能从 `GET /api/production/recipes` 列表里挑。

### 补上「我问的单后来怎么了」

原来 17 个工具里，AI 只能看「谁在等批」和「提单」，看不到**自己提的单最后是批了还是驳了**——
真机上它只能猜。新增只读工具 `action_history(limit=10, status=None, batch_id=None)`，
走 `GET /api/production/action-requests`，输出长这样：

> · #1 批次 #23「投料（领料扣库存）」已驳回——AI（assistant）提的，manager 驳回了，结果：已驳回，未执行

措辞按状态给动词（approved→点了头、rejected→驳回了、failed→批了但没跑通）。
`request_action` 的回复末尾也补了一句「想知道批没批，回头查 action_history」。

重启壳后真机验过（136 工具 / deepseek-flash 云端档）：问「查一下最近几张闸口申请单现在什么结果」，
它调了 `mcp__beer__action_history`，答「最近只有 1 张：#1 批次 #23 投料已被 manager 驳回，
没有执行，库存也没动；现在没有压着等人批的单子」——跟正式库现状一致。

## 四道工序也走同一本账（2026-12-27）

原来的规矩只管「投料 / 出罐 / 出库」三个不可逆闸口，AI 能弄配方、能提单，但**开不了设备**——
糖化开火、转锅煮沸、冷却回旋、接种这些它一个工具都没有，等于只能打下手，真让它从麦芽做到发酵罐
它走不动。老板拍板：加工序申请单，跟三闸口同表、同页、同一套点头规则。

酒厂侧（`T-114`）：

- `kind` 从 3 个扩到 7 个：`consume / packaging / ship` + `mash / boil / cool / pitch`；
- 每道工序在 `PROCESS_CONTROLS` 里钉死成「机台 + 一整套控制项」，AI 提不了半套：
  糖化 → MT-01 上电/蒸汽/加热/搅拌/进液全开；煮沸 → BK-01 上电/蒸汽/加热/进液；
  冷却 → HX-01 泵/进液/出液/冷媒；接种 → 先按 `PitchRequest` 接种，再把 FV-01 接过来控温；
- 执行仍调既有领域实现 `plant_console.update_plant_controls`，**联锁一条不绕**；
  机台本来就是这个状态（回「控制项没有变化」）不算失败，结论里写「没有改动」；
- 接种单只要 `yeast_name` + `original_plato`，其余默认 75% 表观发酵度 / 168 h / 18 ℃（17–19 ℃ 区间）；
  没冷却就接种会被既有规则挡下，单子落 `failed`、机台一个阀门不动；
- 前端「待确认」页认全部 7 种 kind，四道工序各有一句人话（"糖化锅：上电 + 开蒸汽阀 + 开加热 +
  开搅拌 + 开进液（一整套，缺一项被联锁挡）"），导语改成「两类单子排同一队」。

壳侧：新增第 18 个工具 `request_process_step(step, batch_id, reason, yeast_name, original_plato,
target_temperature_c)`，内部还是打到 `POST /batches/{id}/action-requests`，只是把「工序」这个词
摆到 AI 面前，省得它把开机台误当成 `request_action` 的一个 kind。

验证：后端 5 条新测试（AI 直连 PATCH 机台 403 / 提糖化单→人批→MT-01 五阀真开 / 驳回不动 /
冷却开 HX-01 / 接种缺酵母 422 + 未冷却执行失败留痕 / 闸口与工序共用队列），全量 716 条通过，
44 门冒烟全绿 4.0 分钟。演示沙盒（8010）里跑通「插头提单 → manager 批准 → MT-01 五个控制项全 true
→ `action_history` 显示已批准」。真机：AI 在正式库提了 #2「批次 #25 糖化开火」，工程台「待确认」页
渲染正常，等老板点头。
