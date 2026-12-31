# S9-2-手机端对话Tab

- 阶段：S9
- 日期：2026-12-31
- 状态：已完成
- 执行：助手 · 拍板：用户（「好，那你继续」）

## 1. 目标

S9-1 只把壳立起来，发消息还是弹 toast。这一片把**对话 Tab 接到真链路**上：
手机上打一句话，电脑那头的 Agent 真收到；Agent 干活的过程（思考、调工具、要你批、
出文件）能一条条流回来；历史刷新不重复画；随时能停。

开工先查了一个根因：**SSE 每次都全量回填**。`_sse` 不管三七二十一，把
`RemoteAgent._buffer` 里的历史事件全推一遍，而页面同时用 `/api/state.history`
画历史——刷新一次就画两遍。要真接流，先得给事件流一个游标。

## 2. 改动清单

| 类型 | 路径 | 说明 |
|---|---|---|
| 新增 | `core/phone/static/v2/js/md.js` | 158 行。口径**照搬老页**：先 `esc()` 再处理行内（只放行白名单标签），代码块原文进 `<pre>`；支持标题/列表/引用/表格/hr；导出 `window.MD={md,esc,copy,bindCopy}`，`bindCopy(root,say)` 用事件委托，复制成功的反馈由 app.js 传 toast 进来 |
| 重写 | `core/phone/static/v2/js/app.js` | 188 → 744 行。新增对话流状态机（`appendUser`/`appendBot`/`ensureRound`/`schedulePaint`/`makeReason`/`makeFlow`/`renderToolResult`/`imagesBox`/`artLinkInto`/`addLine`/`cardQ`/`actsInto`/`renderApproval`/`renderGrant`/`renderQuestion`/`renderArtifact`/`renderImages`/`finishRound`/`resetRound`/`setBusy`）、`handle(ev)` 全事件分发、`renderHistory`、`send`/`stopNow`、boot 改成「先拿 seq 再连 SSE」；顶栏拆成连接线（`connKind/connText`）与干活线（`workText`），`paintStat()` 让干活那句优先 |
| 修改 | `core/phone/static/v2/js/api.js` | 40 → 44 行。`sse(onEvent,onState,opt)` 支持 `opt.since`，URL 拼 `?since=` |
| 修改 | `core/phone/static/v2/css/app.css` | 280 → 603 行。对话流全部样式（`.msg/.msg.me/.msg-col/.bubble/.code/.reason/.tool-flow/.tf-*/.tool/.tr-*/.card.q/.opts/.opt/.acts/.act.primary/.act.danger/.hint/.images/.img-cell/.art-link/.line/.send.stop/.jump`），并修三处真机暴露的布局缺陷（见 §3.4） |
| 修改 | `core/phone/static/v2/index.html` | 107 → 112 行。加 `#jump`「↓ 最新」、`#stop`「停下」、`<script src="/v2/js/md.js">`（顺序必须 api → md → app） |
| 修改 | `core/phone/remote.py` | 710 → 725 行。新增 `last_seq` 只读属性（取 `_buffer[-1]["seq"]`，空则 0，带兜底） |
| 修改 | `core/phone/server.py` | 892 → 908 行。`/api/state` 带 `seq`；`_sse` 解析 `?since=N`（`parse_qs` + `ValueError` 容错），只补 `seq > N` 的事件 |
| 修改 | `tests/test_phone_v2.py` | 52 → 99 项。见 §3.1 |

## 3. 验证命令与真实输出

### 3.1 形状测试（99 项）

```
$ .\venv\Scripts\python.exe -X utf8 tests\test_phone_v2.py
手机端 v2 形状测试：99 通过 / 0 失败

$ node --check core\phone\static\v2\js\app.js
（无输出即通过）
```

新增的断言都是**接线检查**，不是「文件里有这行字」：脚本顺序 api→md→app、
`#jump`/`#stop` 存在、五个写接口锚点（`/api/chat|approval|answer|grant|stop`）、
12 个事件 `case`、`markSeen`、`since: since`、`/file/`、`MD.md(`/`MD.esc(`、
md.js 导出、「先 esc 再进 pre」、app.css 的 12 个类。

顺手改了一处**假红线**：原来「无外链」是裸搜 `https?://`，而 md.js 里解析链接的
正则本身就含这个字样 → 误判。改成精确正则
`(?:src|href)\s*=\s*["']?https?://|url\(\s*["']?https?://`，只认真的外链引用。

### 3.2 事件流游标（真起服务）

起一次真的 `PhoneServer`（127.0.0.1:8802），往 `_buffer` 里塞两条带 `seq`
的历史事件（9001/9002），看 `?since=` 到底补多少：

```
  ok   last_seq 是末尾那条的 seq  (got=9002 want=9002)
  ok   /events?since=0 状态 200  (got=200 want=200)
  ok   since=0 会把过去补回来  (got=True want=True)
       收到 140 字节：'data: {"type": "note", "text": "OLD-1", ... "seq": 9001}\n\n...'
  ok   /events?since=9002 状态 200  (got=200 want=200)
  ok   since=末尾时一条都不补  (got=True want=True)
       收到 0 字节：''
  ok   /events?since=9001 只补后面那条  (got=True want=True)
  ok   脏参数 since=abc 不崩  (got=200 want=200)
  ok   脏参数当成 0（补全部）  (got=True want=True)
  ok   /api/state 带 seq  (got=9002 want=9002)
  ok   /api/state 带 pending_count  (got=True want=True)
  ok   /api/state 带 running_count  (got=True want=True)
  ok   无票连 /events 401  (got=401 want=401)
  ok   stop 之后端口已关  (got='连接被拒' want='连接被拒')

全过
```

`since=末尾 → 0 字节` 这一条就是本片的**核心不变式**：刷新页面不再重画一遍。
另外 401 那条保证了游标不会被当成鉴权后门。

写这个冒烟时踩了两个坑，留档免得下个人再踩：

- `resp.read(4096)` 会**等满 4096 字节**才返回，读到 0 字节流时会挂到超时 → 用 `read1`。
- `conn.sock` 在 `getresponse()` 之后是 `None`，超时不能设在那儿 → 由
  `HTTPConnection(timeout=)` 承担。

### 3.2b 全量回归抓到的真 bug（重要）

第一遍全量回归红了两支，其中 `test_phone_server.py` 在「3. SSE 事件回流」超时。
不是环境抖动，是我第一版 `since` 过滤写坏了：

```python
if int(ev.get("seq") or 0) <= since:   # ← 毛病在这行
    continue
```

没带 `seq` 的事件被当成 0，而 `since` 默认也是 0 → `0 <= 0` 成立 → **整段历史被吞光**。
真实事件的 `seq` 由总线注入，所以浏览器里看是好的；但测试桩、以及任何不走总线的
推送（第三方、老代码路径）全都收不到，SSE 直接哑掉。

改成「since 只对带 seq 的事件生效」，并且顺手把两处 `try/except` 一起去掉
（不吞异常、不猜值）：

```python
# server.py
for ev in remote.events_history():
    seq = ev.get("seq")
    if since > 0 and isinstance(seq, int) and seq <= since:
        continue
    watched(ev)

# remote.py
seq = (tail or {}).get("seq")
return seq if isinstance(seq, int) else 0
```

另一支红的 `test_silent_audit.py` 是同一改动带来的副作用：新加的 `except` 让
待看数从 229 涨到 231、中风险 64 → 65。去掉这两处 `try` 之后**回到 229 / 64，持平**。

同一条链上的两条复验：

```
$ .\venv\Scripts\python.exe -X utf8 tests\test_phone_server.py
手机接入测试 106/106: 通过

$ .\venv\Scripts\python.exe -X utf8 scripts\ops\audit_silent.py
静默失败候选：229 处，分布在 93 个文件
  高风险 0 · 中 64 · 低（收尾/探测）165　（另有 157 处已判定合理静默）
```

这个 bug 值一条教训：**过滤条件要有「不知道就不动」的第三种结果**。
只看 `<=` 的两值判断，会把「缺字段」和「字段等于 0」混成一件事，
在向后兼容的地方必炸。


### 3.3 前端语法

```
$ node --check core\phone\static\v2\js\app.js
$ node --check core\phone\static\v2\js\md.js
$ node --check core\phone\static\v2\js\api.js
（三个都无输出，node v22.23.2）
```

### 3.4 真机 headless 截图（抓出三个布局缺陷）

Edge 159.0.4402.78，`--headless=new` + `--screenshot`，要的是 390×844 手机尺寸。
第一版截图就暴露出三个问题，都不是「样式不好看」，是**东西放不下**：

1. **态势带 `hidden` 了却还展开**。`display:grid` 压过 UA 的 `[hidden]{display:none}`
   → 补 `.strip-body[hidden]{display:none}`。
2. **输入框把整行撑宽**。`textarea` 自带固有宽度（cols），flex 里不加 `min-width:0`
   就会顶出去 → 补 `#input{min-width:0}` 与 `.composer{min-width:0}`。
3. **右上状态点与第 4 个 Tab 被推到屏幕外**。这一条查了两轮才对上：

   - 先怀疑「我的」Tab 丢了。`--dump-dom` 抓下来看，DOM 里 4 个 Tab 都在
     （chat/tasks/products/me），不是丢元素。
   - 真正原因在**截图工具**：headless 有个最小窗口宽度（500 上下），把
     `--window-size=390,844` 吃掉了，页面按 500+ 排、图按 390 裁 —— 于是右边
     一列 Tab 和右上状态点总在裁切区外。**布局本身没问题，量错了。**

   验证办法是临时在页面里加一行测量脚本，把真值打到 `document.title`：

   ```
   <title>M|vw=756|doc=756|body=756|tabs=732|12:180,196:180,380:180,564:180</title>
   ```

   4 个 Tab 各 180、总宽 732，layout 完全正常（那次没传 window-size，所以 vw=756）。
   改用 2 倍设备比截图：窗口 780×1688 + `--force-device-scale-factor=2`，
   CSS 视口正好 390×844、出图 1560×3376。重截后：右上「● 连接中…」在、
   态势带折成一行「0 件待你批 / 0 个在跑」、底部 4 个 Tab 齐。

   测量脚本测完已从 `index.html` 删除（112 行里不含它）。

截图里顶栏停在「连接中…」是正常的：`--dump-dom`/`--screenshot` 是 load 时刻的快照，
异步的 `/api/state` 还没回来。真机上会跳到「已连接」。

### 3.5 全量回归

```
$ cd D:\Halm\tests; pwsh -NoProfile -File regress.ps1
...
  ok    test_phone_v2.py  手机端 v2 形状测试：99 通过 / 0 失败
  ok    test_phone_server.py  手机接入测试 106/106: 通过
  ok    test_silent_audit.py  静默失败审计测试 10/10，失败 0

全绿：223 个脚本，用时 575s，清掉 94 项测试残留
```

223 与 S9-1 持平（本片没新增脚本，只把 `test_phone_v2` 从 52 项扩到 99 项）。
日志原文落 `var\tmp\regress-s9-2.log`。

**第一遍是红的**，两处都记在 §3.2b：`test_phone_server` 的 SSE 回流超时
（`since` 把无 `seq` 的事件吞了）、`test_silent_audit` 待看数 229 → 231。
改完重跑才拿到上面这段绿。

## 4. 遗留与风险

- **任务/产物两个 Tab 还是占位**，S9-3 做。
- **发图仍走 toast**（点 `＋` 提示「产物那一片接进来」）。发图要用 `/api/attach`，
  与产物页一起做更顺。
- **没有「复制/朗读」操作条**。老页有，这一片刻意不做——手机上长按选择已经够用，
  等真机上用两天再决定要不要加。
- **`plan`/`acceptance`/`guard`/`task_done` 只落一句灰字**（「去任务页看」），
  详细卡留给 S9-3 的任务页。
- **没有会话切换**。`/api/sessions` 那套界面前端没接，排在设置页（S9-4）。
- **待修 #20 未动**：`PhoneServer.stop()` 仍不清 `_httpd`/`_thread`、不 join。
- **新登记待修 #21**：客户端关页面/截图进程退出时，服务端 `_send`/`_json` 的
  `wfile.write` 抛 `ConnectionAbortedError [WinError 10053]`，socketserver 把整段
  栈打穿到控制台。属「客户端断开未捕获」，本片按攒批规矩登记不修。
- **客户端去重表上限 3000 条**（`markSeen`）。超长会话后 EventSource 自动重连理论上
  可能重放极老事件，实际单轮事件量远小于此，先这样。

## 5. 回滚方式

```
git checkout core/phone/remote.py core/phone/server.py
git checkout core/phone/static/v2/index.html core/phone/static/v2/css/app.css
git checkout core/phone/static/v2/js/app.js core/phone/static/v2/js/api.js
rm core/phone/static/v2/js/md.js
git checkout tests/test_phone_v2.py
```

回滚后 `/v2` 退化为 S9-1 状态：壳还在、三档外观还在、态势带还在，只是发消息弹 toast。
`/` 与老页全程没动。
