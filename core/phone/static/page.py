"""手机端单页：HTML / CSS / JS 全内联，服务层直接吐出。

只依赖浏览器原生能力：EventSource 收流式事件，fetch 发消息与闸门回送。
第二轮（体验版）：Markdown 渲染、智能跟随滚动、消息级操作、顶部快切模型/思考、
上下文与速度胶囊、深浅色与字号、工具进度、代码块复制。
"""
from __future__ import annotations

PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="light" data-fs="md">
<head>
<meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover, interactive-widget=resizes-content">
<meta name="theme-color" content="#ffffff" id="themeMeta">
<title>Agent 手机端</title>
<style>
  :root {
    --bg: #f5f6f8; --card: #fff; --ink: #1c2330; --sub: #6b7484;
    --line: #e6e9ef; --me: #2f6fed; --me-ink: #fff; --bot: #fff;
    --ok: #1e9e6a; --warn: #d9534f; --chip: #eef2f8; --code: #f1f3f7;
    --fs: 15px;
  }
  html[data-theme="dark"] {
    --bg: #0e1116; --card: #171b21; --ink: #e7ebf1; --sub: #8b94a3;
    --line: #262c36; --me: #3d7bf7; --me-ink: #fff; --bot: #171b21;
    --ok: #45d69b; --warn: #ff7b6b; --chip: #1d232b; --code: #0b0e12;
  }
  html[data-fs="sm"] { --fs: 14px; }
  html[data-fs="md"] { --fs: 15px; }
  html[data-fs="lg"] { --fs: 17px; }
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  html, body { height: 100%; }
  html { -webkit-text-size-adjust: 100%; }
  /* 手机键盘：高度跟着「看得见的那块」（visualViewport）走。
     别用 position:fixed 钉 body —— iPhone 上 fixed 的 body 在键盘起落或页面缩放时会错位
     （顶栏被顶出屏幕、按钮跑到边上，收起键盘也不复原）。 */
  body { margin: 0; background: var(--bg); color: var(--ink); font-size: var(--fs);
    font-family: -apple-system, "Microsoft YaHei", "PingFang SC", sans-serif;
    display: flex; flex-direction: column; overflow: hidden;
    height: var(--vvh, 100%);
    touch-action: manipulation; overscroll-behavior: none; }
  .wrap { width: 100%; max-width: 720px; margin: 0 auto; height: 100%; display: flex; flex-direction: column; min-height: 0; }

  /* ── 顶栏 ───────────────────────────────────────── */
  header { flex: 0 0 auto; background: var(--card); border-bottom: 1px solid var(--line);
    padding: 8px 12px 6px; display: flex; flex-direction: column; gap: 6px; }
  .hrow { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .title { flex: 1; min-width: 0; background: none; border: none; padding: 0; text-align: left;
    color: var(--ink); font: inherit; font-weight: 600; font-size: calc(var(--fs) * 1.02);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .title small { color: var(--sub); font-weight: 400; font-size: 12px; margin-left: 6px; }
  .hact { display: flex; align-items: center; gap: 2px; }
  .icon-btn { background: none; border: none; font-size: 18px; color: var(--sub); padding: 4px 6px; }
  .status { font-size: 11px; color: var(--sub); display: flex; align-items: center; gap: 5px; white-space: nowrap;
    flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--sub); flex: 0 0 auto; }
  .dot.busy { background: var(--me); animation: pulse 1.1s infinite; }
  .dot.off { background: var(--warn); }
  @keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: .35; } }
  .chips { display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none; padding-bottom: 1px; min-width: 0; max-width: 100%; }
  .chips::-webkit-scrollbar { display: none; }
  .chip { flex: 0 0 auto; background: var(--chip); border: 1px solid transparent; color: var(--ink);
    border-radius: 999px; padding: 4px 10px; font-size: 12px; font-family: inherit; white-space: nowrap; }
  .chip.ghost { color: var(--sub); background: none; border-color: var(--line); }
  .chip.em { border-color: var(--me); color: var(--me); }
  .chip.task-ok { border-color: var(--ok); color: var(--ok); }
  .chip.task-warn { border-color: var(--warn); color: var(--warn); }
  button.chip:active { opacity: .7; }

  /* ── 消息流 ─────────────────────────────────────── */
  #feed { flex: 1 1 auto; min-height: 0; min-width: 0; overflow-y: auto; overflow-x: hidden; -webkit-overflow-scrolling: touch;
    padding: 12px 12px 22px; display: flex; flex-direction: column; gap: 10px; }
  .msg { display: flex; min-width: 0; }
  .msg.me { justify-content: flex-end; }
  .bubble { max-width: 100%; min-width: 0; padding: 9px 12px; border-radius: 14px; line-height: 1.55;
    word-break: break-word; overflow-wrap: anywhere; }
  .me .bubble { background: var(--me); color: var(--me-ink); border-bottom-right-radius: 4px; white-space: pre-wrap; }
  .bot .bubble { background: var(--bot); border: 1px solid var(--line); border-bottom-left-radius: 4px; width: 100%; }
  /* Markdown 排版 */
  .bubble > :first-child { margin-top: 0; }
  .bubble > :last-child { margin-bottom: 0; }
  .bubble p { margin: 0 0 8px; }
  .bubble h1, .bubble h2, .bubble h3, .bubble h4 { margin: 12px 0 6px; line-height: 1.35; }
  .bubble h1 { font-size: calc(var(--fs) * 1.15); }
  .bubble h2 { font-size: calc(var(--fs) * 1.08); }
  .bubble h3, .bubble h4 { font-size: var(--fs); }
  .bubble ul, .bubble ol { margin: 4px 0 8px; padding-left: 20px; }
  .bubble li { margin: 2px 0; }
  .bubble blockquote { margin: 6px 0; padding: 2px 10px; border-left: 3px solid var(--line); color: var(--sub); }
  .bubble hr { border: none; border-top: 1px solid var(--line); margin: 10px 0; }
  .bubble a { color: var(--me); word-break: break-all; }
  .bubble code { background: var(--code); border-radius: 5px; padding: 1px 4px; font-size: .92em;
    font-family: ui-monospace, Consolas, "Courier New", monospace; }
  .bubble table { border-collapse: collapse; width: 100%; margin: 6px 0; font-size: .95em; display: block; overflow-x: auto; }
  .bubble th, .bubble td { border: 1px solid var(--line); padding: 5px 8px; text-align: left; white-space: nowrap; }
  .bubble th { background: var(--chip); font-weight: 600; }
  .bubble .code { margin: 8px 0; border: 1px solid var(--line); border-radius: 10px; overflow: hidden; max-width: 100%; }
  .code-bar { display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 4px 8px; background: var(--chip); font-size: 11px; color: var(--sub); }
  .code-bar button { background: none; border: none; color: var(--me); font-size: 11px; padding: 2px 6px; font-family: inherit; }
  .bubble pre { margin: 0; padding: 10px; overflow-x: auto; background: var(--code); max-width: 100%; }
  .bubble pre code { background: none; padding: 0; white-space: pre; }

  /* 消息操作条 */
  .ops { display: flex; align-items: center; gap: 4px; margin: 3px 0 0 2px; flex-wrap: wrap; }
  .ops button { background: none; border: 1px solid transparent; color: var(--sub); font-size: 12px;
    padding: 2px 6px; border-radius: 8px; font-family: inherit; }
  .ops button:active { background: var(--chip); }
  .ops .meta { font-size: 11px; color: var(--sub); margin-left: 2px; }
  .msg-col { display: flex; flex-direction: column; min-width: 0; }
  .msg.bot .msg-col { width: 88%; }
  .msg.me .msg-col { align-items: flex-end; max-width: 88%; }

  /* 通用块 */
  .note { align-self: center; font-size: 12px; color: var(--sub); background: var(--chip); padding: 5px 12px; border-radius: 12px; max-width: 92%; }
  .err { color: var(--warn); font-size: 13px; }
  .tool { font-size: 12px; color: var(--sub); background: var(--chip); border-radius: 10px; padding: 6px 10px; }
  .tool b { color: var(--ink); }
  .card { background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: 12px; }
  .card .q { font-size: calc(var(--fs) * .95); margin-bottom: 10px; line-height: 1.5; }
  .card .hint { font-size: 12px; color: var(--sub); margin-top: 6px; word-break: break-all; }
  .opts { display: flex; flex-wrap: wrap; gap: 8px; }
  button.opt, button.act { border: 1px solid var(--line); background: var(--chip); color: var(--ink);
    border-radius: 10px; padding: 8px 12px; font-size: 13px; font-family: inherit; }
  button.opt.on { background: var(--me); color: #fff; border-color: var(--me); }
  button.opt small { display: block; color: var(--sub); font-size: 11px; margin-top: 2px; }
  button.opt.on small { color: rgba(255,255,255,.85); }
  .acts { display: flex; gap: 8px; margin-top: 10px; }
  button.act.primary { background: var(--me); color: #fff; border-color: var(--me); }
  button.act.danger { background: none; color: var(--warn); border-color: var(--warn); }

  /* 产物 / 图片 */
  .artifact { font-size: 13px; }
  .artifact a { color: var(--me); }
  .artifact img.art-img { max-width: 100%; border-radius: 10px; margin-top: 6px; display: block; }
  .artifact audio, .artifact video { width: 100%; margin-top: 6px; border-radius: 10px; }
  .artifact .art-meta { font-size: 12px; color: var(--sub); }
  .artifact a.art-dl { display: inline-block; margin-top: 6px; color: var(--me); font-size: 13px; }
  .images { display: flex; flex-wrap: wrap; gap: 8px; }
  .images .img-cell img { width: 104px; height: 104px; object-fit: cover; border-radius: 10px; display: block; }
  .msg-thumbs { display: flex; flex-wrap: wrap; gap: 6px; justify-content: flex-end; margin-bottom: 4px; }
  .msg-thumbs img { width: 68px; height: 68px; object-fit: cover; border-radius: 10px; }

  /* 思考折叠 */
  .reason { font-size: 12px; color: var(--sub); border-left: 2px solid var(--line); padding-left: 8px; margin: 6px 0; }
  .reason-head { background: none; border: none; padding: 0; font-size: 12px; color: var(--me); opacity: .8;
    cursor: pointer; display: flex; gap: 6px; align-items: center; font-family: inherit; }
  .reason-caret { transition: transform .15s; display: inline-block; }
  .reason.open .reason-caret { transform: rotate(90deg); }
  .reason-body { font-size: 12px; color: var(--sub); white-space: pre-wrap; word-break: break-word; margin-top: 4px; display: none; max-height: 40vh; overflow-y: auto; }
  .reason.open .reason-body { display: block; }

  /* 工具流水 */
  .tool-flow { margin: 2px 0; }
  .tf-head { background: none; border: none; padding: 2px 0; font: inherit; width: 100%; text-align: left;
    color: var(--sub); cursor: pointer; display: flex; gap: 6px; align-items: center; font-size: 12px; }
  .tf-head b { color: var(--ink); }
  .tf-head .tf-fail { color: var(--warn); }
  .tf-head .tf-run { color: var(--me); }
  .tf-body { display: none; flex-direction: column; gap: 8px; margin-top: 6px; }
  .tool-flow.open .tf-body { display: flex; }
  .tool-flow .caret { transition: transform .15s; display: inline-block; }
  .tool-flow.open .caret { transform: rotate(90deg); }
  .tr-result { display: flex; flex-direction: column; }
  .tr-head { background: none; border: none; padding: 0; font: inherit; width: 100%; text-align: left; color: var(--sub); cursor: pointer; font-size: 12px; }
  .tr-head b { color: var(--ink); }
  .tr-body { display: none; white-space: pre-wrap; word-break: break-word; margin-top: 4px; font-size: 12px; line-height: 1.5; max-height: 46vh; overflow-y: auto; }
  .tr-result.open .tr-body { display: block; }
  .tr-result .caret { transition: transform .15s; display: inline-block; }
  .tr-result.open .caret { transform: rotate(90deg); }
  .prog { height: 3px; background: var(--line); border-radius: 2px; overflow: hidden; margin-top: 4px; }
  .prog i { display: block; height: 100%; background: var(--me); width: 0; transition: width .3s; }

  /* 计划卡 */
  .plan { font-size: 13px; }
  .plan .plan-head { font-size: 12px; color: var(--sub); margin-bottom: 6px; }
  .plan .plan-steps { display: flex; flex-direction: column; gap: 5px; }
  .plan .plan-step { display: flex; gap: 8px; line-height: 1.45; }
  .plan .plan-step .mark { flex: 0 0 auto; }
  .plan .plan-step.done, .plan .plan-step.skip { color: var(--sub); }
  .plan .plan-step.doing { color: var(--me); }
  .plan .plan-note { font-size: 12px; color: var(--sub); margin-top: 6px; }

  /* 自治任务：阶段条 / 验收卡 / 护栏条 / 终态卡 */
  .phase { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--sub);
    padding: 1px 2px; flex-wrap: wrap; }
  .phase .ph-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--me); flex: 0 0 auto; }
  .phase.warn .ph-dot { background: var(--warn); }
  .phase.ok .ph-dot { background: var(--ok); }
  .phase b { color: var(--ink); font-weight: 600; }
  .oc { display: flex; flex-direction: column; gap: 6px; }
  .oc .oc-head { display: flex; align-items: center; gap: 8px; font-size: 13px; }
  .oc .stamp { font-size: 11px; border-radius: 999px; padding: 1px 8px; border: 1px solid var(--line); color: var(--sub); }
  .oc .stamp.ok { color: var(--ok); border-color: var(--ok); }
  .oc .stamp.bad { color: var(--warn); border-color: var(--warn); }
  .oc .item { display: flex; gap: 8px; font-size: 12px; line-height: 1.5; padding-top: 6px; border-top: 1px dashed var(--line); }
  .oc .item .ix { color: var(--sub); flex: 0 0 auto; }
  .oc .item .mk { flex: 0 0 auto; }
  .oc .item.ok .mk { color: var(--ok); }
  .oc .item.bad .mk { color: var(--warn); }
  .oc .brief { color: var(--sub); word-break: break-word; overflow-wrap: anywhere; margin-top: 1px; }
  .oc .more { font-size: 12px; color: var(--sub); }
  .card.guard { border-color: var(--warn); }
  .card.guard .g-head { font-size: 13px; color: var(--warn); font-weight: 600; }
  .card.guard .g-body { font-size: 12px; line-height: 1.5; word-break: break-word; margin-top: 4px; }
  .card.done .done-sum { font-size: 13px; line-height: 1.55; }
  .card.done .arts { display: flex; flex-direction: column; gap: 5px; margin-top: 6px; }
  .card.done .arts a, .card.done .arts span { font-size: 12px; color: var(--me); text-decoration: none; word-break: break-all; }

  /* ── 底部输入 ───────────────────────────────────── */
  footer { flex: 0 0 auto; background: var(--card); border-top: 1px solid var(--line);
    padding: 8px 12px calc(8px + env(safe-area-inset-bottom)); }
  .foot-in { max-width: 720px; margin: 0 auto; display: flex; gap: 8px; align-items: flex-end; min-width: 0; }
  textarea { flex: 1 1 auto; min-width: 0; width: 100%; resize: none; border: 1px solid var(--line); border-radius: 12px; padding: 9px 10px;
    font-size: var(--fs); max-height: 34vh; font-family: inherit; background: var(--bg); color: var(--ink); line-height: 1.4; }
  #send { flex: 0 0 auto; background: var(--me); color: #fff; border: none; border-radius: 12px; padding: 9px 15px; font-size: var(--fs); font-family: inherit; }
  #send:disabled { opacity: .5; }
  #stop { flex: 0 0 auto; background: none; color: var(--warn); border: 1px solid var(--warn); border-radius: 12px;
    padding: 9px 13px; font-size: var(--fs); white-space: nowrap; font-family: inherit; }
  #attach { flex: 0 0 auto; background: var(--chip); border: 1px solid var(--line); border-radius: 12px; width: 40px; height: 38px; font-size: 17px; color: var(--ink); }
  /* iPhone：输入控件字号低于 16px 时，Safari 一聚焦就自动放大整页，收起键盘也不还原
     ——表现就是「打完字画面变大、顶栏跑没、得两指缩放才回正常比例」。
     把可聚焦控件的字号兜到 16px，这个自动缩放就不会触发。 */
  @supports (-webkit-touch-callout: none) {
    input, textarea, select { font-size: max(16px, var(--fs)); }
  }
  .thumbs { display: flex; gap: 8px; flex-wrap: wrap; padding: 0 0 8px; }
  .thumbs .thumb { position: relative; width: 62px; height: 62px; }
  .thumbs .thumb img { width: 62px; height: 62px; object-fit: cover; border-radius: 10px; display: block; }
  .thumbs .thumb .rm { position: absolute; top: -6px; right: -6px; width: 18px; height: 18px; border-radius: 50%;
    background: var(--warn); color: #fff; border: none; font-size: 12px; line-height: 18px; padding: 0; }

  /* 回到底部 */
  #jump { position: absolute; right: 14px; bottom: 78px; z-index: 6; background: var(--card);
    border: 1px solid var(--line); color: var(--me); border-radius: 999px; padding: 7px 12px; font-size: 12px;
    box-shadow: 0 2px 10px rgba(0,0,0,.12); display: none; font-family: inherit; }
  #jump.show { display: block; }
  .stage { position: relative; flex: 1 1 auto; min-height: 0; display: flex; }

  /* 抽屉 */
  #mask { position: fixed; inset: 0; background: rgba(10,14,20,.45); z-index: 10; display: none; }
  #mask.open { display: block; }
  .drawer { position: fixed; left: 50%; bottom: 0; width: min(720px, 100%); z-index: 11;
    background: var(--card); border: 1px solid var(--line); border-bottom: none;
    border-radius: 16px 16px 0 0; padding: 14px 16px calc(16px + env(safe-area-inset-bottom));
    display: flex; flex-direction: column; gap: 10px; max-height: 82vh; overflow-y: auto;
    transform: translateX(-50%) translateY(105%); transition: transform .22s ease; }
  .drawer.open { transform: translateX(-50%) translateY(0); }
  .drawer .head { display: flex; align-items: center; justify-content: space-between; position: sticky; top: -14px; background: var(--card); padding-top: 4px; }
  .drawer .head h3 { font-size: 15px; margin: 0; }
  .drawer .close { background: none; border: none; font-size: 20px; color: var(--sub); padding: 2px 8px; }
  .drawer label { font-size: 12px; color: var(--sub); display: flex; flex-direction: column; gap: 4px; }
  .drawer select, .drawer input { width: 100%; border: 1px solid var(--line); border-radius: 10px; padding: 8px;
    font-size: 14px; background: var(--bg); color: var(--ink); font-family: inherit; }
  .drawer .row { display: flex; gap: 8px; }
  .drawer .row button { flex: 1; }
  .drawer .meta { font-size: 12px; color: var(--sub); white-space: pre-wrap; }
  .drawer .meta details { margin-top: 6px; }
  .drawer .meta summary { font-size: 12px; color: var(--sub); cursor: pointer; }
  .drawer .meta .vlist { max-height: 26vh; overflow-y: auto; font-size: 11px; opacity: .82; margin-top: 4px; }
  .drawer .note-err { color: var(--warn); font-size: 12px; min-height: 14px; }
  .drawer .sect { font-size: 12px; color: var(--sub); margin-top: 4px; border-top: 1px dashed var(--line); padding-top: 10px; }
  .sess-list { display: flex; flex-direction: column; gap: 8px; }
  .sess-item { border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px; display: flex; gap: 10px; align-items: center; }
  .sess-item.cur { border-color: var(--me); background: var(--chip); }
  .sess-main { flex: 1; min-width: 0; }
  .sess-title { font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sess-gist { font-size: 12px; color: var(--sub); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 2px; }
  .sess-time { font-size: 11px; color: var(--sub); margin-top: 2px; }
  .sess-del { background: none; border: none; color: var(--warn); font-size: 16px; padding: 4px 8px; }
  .pick { display: flex; flex-direction: column; gap: 6px; }
  .pick button { text-align: left; border: 1px solid var(--line); background: none; color: var(--ink);
    border-radius: 10px; padding: 10px 12px; font-size: 14px; font-family: inherit; }
  .pick button.on { border-color: var(--me); color: var(--me); background: var(--chip); }

  /* 自治任务抽屉 */
  .drawer textarea { width: 100%; min-height: 64px; max-height: 26vh; font-size: 14px; }
  .auto-card { border: 1px solid var(--me); border-radius: 12px; padding: 10px 12px;
    display: flex; flex-direction: column; gap: 8px; background: var(--chip); }
  .auto-card .ac-head { display: flex; align-items: center; gap: 8px; font-size: 14px; min-width: 0; }
  .auto-card .ac-head b { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .auto-card .stamp { flex: 0 0 auto; font-size: 11px; border-radius: 999px; padding: 1px 8px;
    border: 1px solid var(--line); color: var(--sub); }
  .auto-card .stamp.ok { color: var(--ok); border-color: var(--ok); }
  .auto-card .stamp.bad { color: var(--warn); border-color: var(--warn); }
  .auto-card .ac-meta { font-size: 12px; color: var(--sub); }
  .auto-card .row { display: flex; gap: 8px; }
  .auto-card .row button { flex: 1; }
  .auto-acc { display: flex; flex-direction: column; gap: 4px; }
  .auto-acc .ar { display: flex; gap: 6px; font-size: 12px; line-height: 1.45; }
  .auto-acc .ar .ix { flex: 0 0 auto; color: var(--sub); }
  .auto-card .auto-lab { font-size: 12px; color: var(--sub); display: flex; flex-direction: column; gap: 4px; }
  .auto-item { border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px;
    display: flex; gap: 10px; align-items: center; }
  .auto-item.cur { border-color: var(--me); background: var(--chip); }
  .auto-item .ai-main { flex: 1; min-width: 0; }
  .auto-item .ai-t { font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .auto-item .ai-s { font-size: 12px; color: var(--sub); margin-top: 2px; }
  .auto-item .ai-go { flex: 0 0 auto; font-size: 12px; padding: 6px 10px; }
  .auto-item .ai-close { color: var(--warn); border: 1px solid var(--line); background: none; }
  .auto-item .ai-close.dim { opacity: .5; }     /* 没记账：淡着，但点了会说清为什么 */
  .sess-search { width: 100%; margin: 0 0 8px; padding: 8px 10px; border-radius: 10px;
    border: 1px solid var(--line); background: var(--bg); color: var(--ink); font-family: inherit; }
  .sess-group { font-size: 12px; color: var(--sub); padding: 6px 2px 0; }

  #toast { position: fixed; left: 50%; bottom: 96px; transform: translate(-50%, 12px); z-index: 30;
    background: rgba(20,24,32,.92); color: #fff; font-size: 13px; padding: 8px 14px; border-radius: 999px;
    opacity: 0; pointer-events: none; transition: opacity .18s, transform .18s; }
  #toast.show { opacity: 1; transform: translate(-50%, 0); }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="hrow">
      <button class="title" id="titleBtn"><span id="sessTitle">Agent 手机端</span></button>
      <div class="status"><span class="dot" id="dot"></span><span id="stat">连接中…</span></div>
      <div class="hact">
        <button id="autoBtn" class="icon-btn" title="自治任务">🤖</button>
        <button id="sessionsBtn" class="icon-btn" title="会话">☰</button>
        <button id="gear" class="icon-btn" title="设置">⚙</button>
      </div>
    </div>
    <div class="chips">
      <button class="chip ghost" id="chipPersona" title="切换角色">角色</button>
      <button class="chip" id="chipModel" title="切换模型">模型</button>
      <button class="chip ghost" id="chipThink" title="切换思考">思考 自动</button>
      <button class="chip ghost" id="chipTask" style="display:none" title="自治任务">任务</button>
      <span class="chip ghost" id="chipCtx" style="display:none">上下文</span>
      <span class="chip ghost" id="chipPerf" style="display:none">速度</span>
    </div>
  </header>

  <div class="stage">
    <div id="feed"></div>
    <button id="jump">↓ 新内容</button>
  </div>

  <div id="mask"></div>

  <div class="drawer" id="sessions">
    <div class="head"><h3>会话</h3><button class="close" id="closeSessions" title="关闭">×</button></div>
    <input id="sessSearch" class="sess-search" placeholder="搜标题或摘要…" autocomplete="off">
    <div class="sess-list" id="sessList"></div>
    <div class="row"><button class="act primary" id="newSession">＋ 新对话</button></div>
  </div>

  <div class="drawer" id="personaSheet">
    <div class="head"><h3>切换角色</h3><button class="close" id="closePersona" title="关闭">×</button></div>
    <div class="meta" id="personaMeta"></div>
    <div class="pick" id="personaPick"></div>
  </div>

  <div class="drawer" id="modelSheet">
    <div class="head"><h3>切换模型</h3><button class="close" id="closeModel">×</button></div>
    <div class="meta" id="modelMeta"></div>
    <div class="pick" id="modelPick"></div>
  </div>

  <div class="drawer" id="autoSheet">
    <div class="head"><h3>自治任务</h3><button class="close" id="closeAuto" title="关闭">×</button></div>
    <div id="autoCur"></div>
    <div class="sect">开新任务</div>
    <textarea id="autoGoal" rows="3" placeholder="要它独立做完什么？写清产物、怎么算过，越具体越省来回"></textarea>
    <div class="row"><button class="act primary" id="autoGo">开始跑</button></div>
    <div class="sect" id="autoActTitle" style="display:none">未完成 · 可续跑</div>
    <div class="sess-list" id="autoAct"></div>
    <div class="sect" id="autoHisTitle" style="display:none">最近结束</div>
    <div class="sess-list" id="autoHis"></div>
    <div class="note-err" id="autoErr"></div>
  </div>

  <div class="drawer" id="settings">
    <div class="head"><h3>设置</h3><button class="close" id="closeSettings" title="关闭">×</button></div>
    <div class="row">
      <label>外观
        <select id="selTheme">
          <option value="auto">跟随系统</option>
          <option value="light">浅色</option>
          <option value="dark">深色</option>
        </select>
      </label>
      <label>字号
        <select id="selFs">
          <option value="sm">小</option>
          <option value="md">中</option>
          <option value="lg">大</option>
        </select>
      </label>
    </div>
    <div class="sect">模型连接</div>
    <label>服务商
      <select id="selProvider"></select>
    </label>
    <label>模型
      <input id="inModel" list="modelList" autocomplete="off">
      <datalist id="modelList"></datalist>
    </label>
    <div class="row"><button class="act" id="probeModels">探测线上模型</button></div>
    <div class="meta" id="probeMeta"></div>
    <label>接口地址
      <input id="inBase" type="text" autocomplete="off" placeholder="https://… 或 http://127.0.0.1:8080/v1">
    </label>
    <label>API Key
      <input id="inKey" type="password" autocomplete="off" placeholder="留空保持不变">
    </label>
    <div class="row">
      <label>温度<input id="inTemp" type="number" step="0.1" min="0" max="2"></label>
      <label>超时（秒）<input id="inTimeout" type="number" min="10" max="1800"></label>
    </div>
    <label>思考
      <select id="selThink">
        <option value="on">开</option>
        <option value="off">关</option>
        <option value="auto">自动</option>
      </select>
    </label>
    <div class="sect">朗读</div>
    <label>朗读
      <select id="selSpeak">
        <option value="off">关</option>
        <option value="auto">自动朗读新回复</option>
      </select>
    </label>
    <label>朗读方式
      <select id="selMode">
        <option value="auto">自动（有语音用浏览器，否则后端合成）</option>
        <option value="browser">浏览器语音</option>
        <option value="backend">后端合成（离线普通话）</option>
      </select>
    </label>
    <label>语音
      <select id="selVoice">
        <option value="auto">自动（普通话优先）</option>
      </select>
    </label>
    <label>语速
      <select id="selRate">
        <option value="slow">慢</option>
        <option value="normal">正常</option>
        <option value="fast">快</option>
      </select>
    </label>
    <div class="sect">本机启动器</div>
    <div class="meta">点了就交给电脑那边自己起，这儿不等；起没起来看下面的状态（电脑去探端点）。</div>
    <div class="sess-list" id="launchList"><div class="meta">点开设置时读一次…</div></div>
    <div class="row"><button class="act" id="launchReload">刷新状态</button></div>
    <div id="voiceDiag" class="meta"></div>
    <div class="meta" id="setMeta"></div>
    <div class="note-err" id="setErr"></div>
    <div class="row">
      <button class="act primary" id="btnSave">保存</button>
      <button class="act danger" id="btnCancel">取消</button>
    </div>
  </div>

  <footer>
    <div class="thumbs" id="thumbs"></div>
    <div class="foot-in">
      <button id="attach" title="添加图片">📎</button>
      <textarea id="input" rows="1" placeholder="说点什么…"></textarea>
      <button id="stop" style="display:none">停止</button>
      <button id="send">发送</button>
    </div>
  </footer>
  <input type="file" id="file" accept="image/*" multiple hidden>
</div>
<div id="toast"></div>
<script>
const TOKEN = new URLSearchParams(location.search).get("token") || "";
const $ = (id) => document.getElementById(id);
const feed = $("feed"), statEl = $("stat"), dot = $("dot");
const input = $("input"), sendBtn = $("send"), stopBtn = $("stop");
const fileInput = $("file"), attachBtn = $("attach"), thumbs = $("thumbs");
const gearBtn = $("gear"), settingsBox = $("settings"), mask = $("mask");
const closeBtn = $("closeSettings"), sessionsBtn = $("sessionsBtn"), sessionsBox = $("sessions");
const closeSessionsBtn = $("closeSessions"), sessList = $("sessList");
const sessSearch = $("sessSearch");
let sessQuery = "";             // 会话抽屉里的过滤词（纯前端过滤，不打扰服务端）
const modelSheet = $("modelSheet"), modelPick = $("modelPick"), modelMeta = $("modelMeta"), closeModel = $("closeModel");
const personaSheet = $("personaSheet"), personaPick = $("personaPick"), personaMeta = $("personaMeta"), closePersona = $("closePersona");
const chipModel = $("chipModel"), chipThink = $("chipThink"), chipTask = $("chipTask"), chipPersona = $("chipPersona");
const launchList = $("launchList"), launchReload = $("launchReload");
const chipCtx = $("chipCtx"), chipPerf = $("chipPerf");
const sessTitle = $("sessTitle"), titleBtn = $("titleBtn"), jump = $("jump"), toastEl = $("toast");
const selTheme = $("selTheme"), selFs = $("selFs");
const selProvider = $("selProvider"), inModel = $("inModel"), modelList = $("modelList");
const inBase = $("inBase"), inKey = $("inKey"), inTemp = $("inTemp"), inTimeout = $("inTimeout");
const selThink = $("selThink"), selSpeak = $("selSpeak"), selVoice = $("selVoice");
const selRate = $("selRate"), selMode = $("selMode");
const voiceDiag = $("voiceDiag"), setMeta = $("setMeta"), setErr = $("setErr");
const probeBtn = $("probeModels"), probeMeta = $("probeMeta");
let probedModels = [];       // 这次探测捞回来的清单，点「保存」才一起入库

// ── 视口：软键盘弹起/收起时把壳对齐到「看得见的那块」 ──────────
// 手机浏览器弹键盘时 layout viewport 不动、visualViewport 缩小，还会把整页偷偷上推；
// 这里按可视高度写 --vvh，并（只在没缩放时）把页面推回原点，键盘收起后自动复原。
const vv = window.visualViewport;
function fixViewport() {
  const h = Math.round(vv && vv.height ? vv.height : window.innerHeight);
  document.documentElement.style.setProperty("--vvh", h + "px");
  // 页面被缩放时（scale≠1）不能硬归零：那时 fixed/absolute 的基准已经变了，归零只会更错位
  if (!vv || Math.abs((vv.scale || 1) - 1) < 0.01) {
    if (window.scrollX || window.scrollY) window.scrollTo(0, 0);
    const se = document.scrollingElement;
    if (se && (se.scrollTop || se.scrollLeft)) { se.scrollTop = 0; se.scrollLeft = 0; }
  }
}
if (vv) {
  vv.addEventListener("resize", fixViewport);
  vv.addEventListener("scroll", fixViewport);
}
window.addEventListener("resize", fixViewport);
window.addEventListener("orientationchange", () => setTimeout(fixViewport, 260));
// iPhone 键盘起落时 visualViewport 的回调有时晚一拍，聚焦/失焦后再补两次
document.addEventListener("focusin", () => { setTimeout(fixViewport, 120); setTimeout(fixViewport, 420); });
document.addEventListener("focusout", () => { setTimeout(fixViewport, 120); setTimeout(fixViewport, 420); });
// 双指缩放故意不拦：万一页面还是被缩放（系统级的放大手势），留着这个手势让人能自己缩回来。
fixViewport();
const btnSave = $("btnSave"), btnCancel = $("btnCancel"), newSessionBtn = $("newSession");
const autoBtn = $("autoBtn"), autoSheet = $("autoSheet"), closeAuto = $("closeAuto");
const autoCur = $("autoCur"), autoGoal = $("autoGoal"), autoGo = $("autoGo");
const autoAct = $("autoAct"), autoHis = $("autoHis"), autoErr = $("autoErr");
const autoActTitle = $("autoActTitle"), autoHisTitle = $("autoHisTitle");

let busy = false;
let curRaw = "";          // 本轮回复的原文（增量拼）
let curMsg = null;        // 本轮回复的消息容器
let curBubble = null;
let curReason = null;
let curFlow = null;
let pendingImgs = [];
let providers = [];
let personas = [];
let personaKey = "general";
let settings = null;
let currentSid = "";
let roundStart = 0;       // 本轮开始时间，用于「已用 x 秒」
let autoRead = localStorage.getItem("autoRead") === "auto";

// ── 主题 / 字号 ───────────────────────────────────────
const mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
function applyTheme() {
  const pick = localStorage.getItem("theme") || "auto";
  const dark = pick === "dark" || (pick === "auto" && mq && mq.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  const mt = $("themeMeta");
  if (mt) mt.setAttribute("content", dark ? "#0e1116" : "#ffffff");
  selTheme.value = pick;
}
function applyFs() {
  document.documentElement.dataset.fs = localStorage.getItem("fs") || "md";
  selFs.value = document.documentElement.dataset.fs;
}
if (mq && mq.addEventListener) mq.addEventListener("change", applyTheme);
applyTheme(); applyFs();
selTheme.onchange = () => { localStorage.setItem("theme", selTheme.value); applyTheme(); };
selFs.onchange = () => { localStorage.setItem("fs", selFs.value); applyFs(); };

// ── 小工具 ────────────────────────────────────────────
let toastTimer = null;
function toast(msg) {
  toastEl.textContent = msg;
  toastEl.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl.classList.remove("show"), 1400);
}
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, c => (
    {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
async function copyText(t) {
  try { await navigator.clipboard.writeText(t); return true; } catch (_) {}
  const ta = document.createElement("textarea");
  ta.value = t; ta.style.position = "fixed"; ta.style.opacity = "0";
  document.body.appendChild(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (_) {}
  ta.remove();
  return ok;
}

// ── Markdown（够用就好，不做完整解析）────────────────
const CODE_RAW = Object.create(null);
let codeSeq = 0;
function inlineMd(s) {
  s = s.replace(/`([^`\n]+)`/g, (m, c) => `<code>${c}</code>`);
  s = s.replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>");
  s = s.replace(/~~([^~\n]+)~~/g, "<s>$1</s>");
  s = s.replace(/(^|[^*\w])\*([^*\n]+)\*/g, "$1<i>$2</i>");
  s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  return s;
}
function codeBlock(code, lang) {
  const id = "c" + (++codeSeq);
  CODE_RAW[id] = code;
  return `<div class="code"><div class="code-bar"><span>${esc(lang || "代码")}</span>` +
    `<button class="code-copy" data-code="${id}">复制</button></div>` +
    `<pre><code>${code}</code></pre></div>`;
}
function md(src) {
  const lines = String(src == null ? "" : src).replace(/\r/g, "").split("\n");
  let html = "", i = 0, para = [];
  const flush = () => { if (para.length) { html += "<p>" + para.map(inlineMd).join("<br>") + "</p>"; para = []; } };
  while (i < lines.length) {
    const ln = lines[i];
    if (/^```/.test(ln)) {
      flush();
      const lang = ln.slice(3).trim();
      const buf = []; i++;
      while (i < lines.length && !/^```/.test(lines[i])) { buf.push(lines[i]); i++; }
      i++;
      html += codeBlock(esc(buf.join("\n")), lang);
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(ln);
    if (h) { flush(); const lv = Math.min(6, h[1].length); html += `<h${lv}>${inlineMd(esc(h[2]))}</h${lv}>`; i++; continue; }
    if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(ln)) { flush(); html += "<hr>"; i++; continue; }
    if (/^\s*[-*+]\s+/.test(ln)) {
      flush();
      const items = [];
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        items.push(inlineMd(esc(lines[i].replace(/^\s*[-*+]\s+/, ""))));
        i++;
      }
      html += "<ul>" + items.map(t => `<li>${t}</li>`).join("") + "</ul>";
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(ln)) {
      flush();
      const items = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(inlineMd(esc(lines[i].replace(/^\s*\d+[.)]\s+/, ""))));
        i++;
      }
      html += "<ol>" + items.map(t => `<li>${t}</li>`).join("") + "</ol>";
      continue;
    }
    if (/^\s*>\s?/.test(ln)) {
      flush();
      const buf = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        buf.push(inlineMd(esc(lines[i].replace(/^\s*>\s?/, ""))));
        i++;
      }
      html += `<blockquote>${buf.join("<br>")}</blockquote>`;
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(ln)) {
      flush();
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) { rows.push(lines[i]); i++; }
      const cells = (r) => r.replace(/^\s*\|/, "").replace(/\|\s*$/, "").split("|").map(c => c.trim());
      const body = rows.filter(r => !/^\s*\|[\s:\-|]+\|\s*$/.test(r));
      if (body.length) {
        let t = "<table><thead><tr>" + cells(body[0]).map(c => `<th>${inlineMd(esc(c))}</th>`).join("") + "</tr></thead><tbody>";
        body.slice(1).forEach(r => {
          t += "<tr>" + cells(r).map(c => `<td>${inlineMd(esc(c))}</td>`).join("") + "</tr>";
        });
        html += t + "</tbody></table>";
      } else {
        html += "<p>" + rows.map(r => inlineMd(esc(r))).join("<br>") + "</p>";
      }
      continue;
    }
    if (ln.trim() === "") { flush(); i++; continue; }
    para.push(esc(ln));
    i++;
  }
  flush();
  return html;
}

// 代码块复制（事件委托，一次绑定）
feed.addEventListener("click", (e) => {
  const btn = e.target.closest(".code-copy");
  if (!btn) return;
  const code = CODE_RAW[btn.dataset.code] || "";
  copyText(code).then(ok => toast(ok ? "已复制代码" : "复制失败"));
});

// ── 滚动跟随 ──────────────────────────────────────────
let stick = true;
function nearBottom() { return feed.scrollHeight - feed.scrollTop - feed.clientHeight < 90; }
function scrollEnd(force) {
  if (force || stick) feed.scrollTop = feed.scrollHeight;
}
feed.addEventListener("scroll", () => {
  stick = nearBottom();
  jump.classList.toggle("show", !stick);
});
jump.onclick = () => { stick = true; scrollEnd(true); jump.classList.remove("show"); };

// ── 状态栏 ────────────────────────────────────────────
function setBusy(on) {
  busy = on;
  dot.classList.toggle("busy", on);
  dot.classList.remove("off");
  sendBtn.disabled = on;
  sendBtn.style.display = on ? "none" : "";
  stopBtn.style.display = on ? "" : "none";
  if (on) { roundStart = Date.now(); statEl.textContent = "处理中…"; }
  else { statEl.textContent = "空闲"; chipPerf.style.display = "none"; }
  startTicker();
}
let ticker = null;
function startTicker() {
  clearInterval(ticker);
  if (!busy) return;
  ticker = setInterval(() => {
    const s = ((Date.now() - roundStart) / 1000).toFixed(0);
    const base = statEl.textContent.replace(/\s·\s\d+s$/, "");
    statEl.textContent = base + " · " + s + "s";
  }, 1000);
}

// ── 消息渲染 ──────────────────────────────────────────
function addDiv(cls, html) {
  const d = document.createElement("div");
  d.className = cls;
  if (html != null) d.innerHTML = html;
  feed.appendChild(d);
  scrollEnd();
  return d;
}
function opsRow(html) {
  const bar = document.createElement("div");
  bar.className = "ops";
  bar.innerHTML = html;
  return bar;
}
function appendUser(text, urls) {
  const m = document.createElement("div");
  m.className = "msg me";
  const col = document.createElement("div");
  col.className = "msg-col";
  if (urls && urls.length) {
    const th = document.createElement("div");
    th.className = "msg-thumbs";
    th.innerHTML = urls.map(u => `<img src="${u}">`).join("");
    col.appendChild(th);
  }
  if (text) {
    const b = document.createElement("div");
    b.className = "bubble";
    b.textContent = text;
    col.appendChild(b);
  }
  if (text) {
    const ops = opsRow(`<button data-op="copy">复制</button><button data-op="quote">再发一次</button>`);
    ops.querySelector('[data-op="copy"]').onclick = () => copyText(text).then(ok => toast(ok ? "已复制" : "复制失败"));
    ops.querySelector('[data-op="quote"]').onclick = () => {
      input.value = text; autoGrow(); input.focus(); toast("已填回输入框");
    };
    col.appendChild(ops);
  }
  m.appendChild(col);
  feed.appendChild(m);
  scrollEnd();
}
function ensureRound() {
  if (curMsg) return;
  curMsg = document.createElement("div");
  curMsg.className = "msg bot";
  const col = document.createElement("div");
  col.className = "msg-col";
  curBubble = document.createElement("div");
  curBubble.className = "bubble";
  col.appendChild(curBubble);
  curMsg.appendChild(col);
  feed.appendChild(curMsg);
  scrollEnd();
}
function paintBubble() {
  if (!curBubble) return;
  curBubble.innerHTML = md(curRaw);
  scrollEnd();
}
function makeReason() {
  const box = addDiv("reason");
  const head = document.createElement("button");
  head.className = "reason-head";
  head.innerHTML = `<span>思考 · <span class="reason-count">0</span> 字</span><span class="reason-caret">▸</span>`;
  const body = document.createElement("div");
  body.className = "reason-body";
  head.onclick = () => box.classList.toggle("open");
  box.appendChild(head);
  box.appendChild(body);
  return { box, body, count: head.querySelector(".reason-count") };
}
function fileUrl(tok) {
  if (!tok) return "";
  // 正常路径是 cookie 鉴权（换票后 TOKEN 为空，链接不带参数）；
  // 只有「拿入场券直连、还没换票」那一瞬才会带 ?token=。
  return `/file/${encodeURIComponent(tok)}` + (TOKEN ? "?token=" + encodeURIComponent(TOKEN) : "");
}
function renderImages(toks) {
  if (!toks || !toks.length) return;
  const box = addDiv("images");
  box.innerHTML = toks.map(t => {
    const src = fileUrl(t);
    return `<a class="img-cell" href="${src}" target="_blank"><img src="${src}" alt="" onerror="this.closest('.img-cell').remove()"></a>`;
  }).join("");
}

// ── 朗读 ──────────────────────────────────────────────
const Speaker = {
  ok: !!window.speechSynthesis,
  voice: null,
  voiceName: localStorage.getItem("voiceName") || "",
  rate: localStorage.getItem("voiceRate") || "normal",
  mode: localStorage.getItem("speakMode") || "auto",
  _audio: null,
  _pending: false,
  _webRate: {slow: 0.75, normal: 1.0, fast: 1.3},
  _norm(v) { return (v.locale || v.lang || v.name || "").replace(/_/g, "-").toLowerCase(); },
  _cantonese(v) {
    const l = this._norm(v);
    const n = (v.name || "").toLowerCase();
    return /yue/.test(l) || /(^|[-:])(hk|mo|hant|tw)([-:]|$)/.test(l)
      || /粤语|广东话|cantonese/.test(n);
  },
  _mandarin(v) {
    const l = this._norm(v);
    const n = (v.name || "");
    return /cn|sg|hans|cmn|beijing|mandarin/.test(l) || /普通话|中文|国语/.test(n);
  },
  _pick() {
    if (!this.ok) return;
    const vs = speechSynthesis.getVoices() || [];
    if (this.voiceName) {
      const hit = vs.find(v => v.name === this.voiceName);
      if (hit) { this.voice = hit; return; }
      this.voiceName = "";
    }
    this.voice =
      vs.find(v => /zh[-_]cn/i.test(v.locale)) ||
      vs.find(v => this._mandarin(v) && !this._cantonese(v)) ||
      vs.find(v => /^zh/i.test(this._norm(v)) && !this._cantonese(v)) ||
      vs[0] || null;
  },
  useBackend() {
    if (this.mode === "backend") return true;
    if (this.mode === "browser") return false;
    return !this.voice || !this.ok;
  },
  speak(text, onEnd) {
    if (!text) return;
    this.stop();
    if (this.useBackend() || !this.ok) { this._playBackend(text, onEnd); return; }
    const u = new SpeechSynthesisUtterance(text);
    if (this.voice) { u.voice = this.voice; u.lang = this.voice.lang; }
    else u.lang = "zh-CN";
    u.rate = this._webRate[this.rate] || 1.0;
    u.onend = () => onEnd && onEnd();
    u.onerror = () => onEnd && onEnd();
    speechSynthesis.speak(u);
  },
  async _playBackend(text, onEnd) {
    const done = () => { this._pending = false; onEnd && onEnd(); };
    this._pending = true;
    try {
      const r = await postJSON("/api/tts", { text, rate: this.rate });
      const j = await r.json();
      if (!j.ok || !j.file) { done(); return; }
      const a = this._ensureAudio();
      a.src = fileUrl(j.file);
      a.onended = done;
      a.onerror = done;
      a.play().catch(done);
    } catch { done(); }
  },
  _ensureAudio() {
    if (!this._audio) {
      const a = new Audio();
      a.preload = "auto";
      a.style.display = "none";
      document.body.appendChild(a);
      this._audio = a;
    }
    return this._audio;
  },
  stop() {
    this._pending = false;
    if (this.ok) speechSynthesis.cancel();
    if (this._audio) {
      this._audio.pause();
      this._audio.removeAttribute("src");
      this._audio.load();
    }
  },
  speaking() {
    const web = this.ok && speechSynthesis.speaking;
    const be = this._audio && !this._audio.paused;
    return web || be || this._pending;
  }
};
function fillVoiceOptions() {
  if (!Speaker.ok) return;
  const vs = speechSynthesis.getVoices() || [];
  selVoice.innerHTML = "";
  const auto = document.createElement("option");
  auto.value = "auto"; auto.textContent = "自动（普通话优先）";
  selVoice.appendChild(auto);
  vs.forEach(v => {
    const o = document.createElement("option");
    o.value = v.name;
    o.textContent = `${v.name}（${v.locale || v.lang || ""}）`;
    selVoice.appendChild(o);
  });
  selVoice.value = Speaker.voiceName || "auto";
}
function voiceTag(v) {
  if (Speaker._cantonese(v)) return "粤";
  if (Speaker._mandarin(v)) return "普";
  if (/^zh/i.test(Speaker._norm(v))) return "中";
  return "?";
}
function renderVoiceDiag() {
  if (!voiceDiag) return;
  if (!Speaker.ok) { voiceDiag.textContent = "本浏览器不支持语音合成"; return; }
  const vs = speechSynthesis.getVoices() || [];
  const cur = Speaker.voice;
  const zh = vs.filter(v => voiceTag(v) !== "?");
  // 默认只报三行「现状」：68 个语音里绝大多数是本机装的多语种，日常只用普通话那一个，
  // 全铺出来会把抽屉撑成一张长清单，翻设置得滑半天。
  const head = [
    `朗读方式：${Speaker.mode}${Speaker.useBackend() ? "（将走后端合成）" : "（走浏览器语音）"}`,
    `当前选中：${cur ? `${cur.name}（${cur.locale || cur.lang || "?"}）` : "未选到，将用系统默认音"}`,
    `共 ${vs.length} 个语音，其中中文 ${zh.length} 个`
  ];
  const rows = vs.map(v =>
    `· [${voiceTag(v)}] ${esc(v.name)}（${esc(v.locale || v.lang || "?")}）`).join("\n");
  voiceDiag.innerHTML =
    `<div>${head.map(esc).join("\n")}</div>` +
    `<details><summary>看全部 ${vs.length} 个（多语种一大把，日常用不上）</summary>` +
    `<div class="vlist">${rows}</div></details>`;
}
if (Speaker.ok) {
  Speaker._pick();
  fillVoiceOptions();
  renderVoiceDiag();
  speechSynthesis.onvoiceschanged = () => { Speaker._pick(); fillVoiceOptions(); renderVoiceDiag(); };
}
selVoice.onchange = () => {
  Speaker.voiceName = selVoice.value === "auto" ? "" : selVoice.value;
  localStorage.setItem("voiceName", Speaker.voiceName);
  Speaker._pick(); Speaker.stop(); renderVoiceDiag();
};
selRate.value = Speaker.rate;
selRate.onchange = () => {
  Speaker.rate = selRate.value in Speaker._webRate ? selRate.value : "normal";
  localStorage.setItem("voiceRate", Speaker.rate);
  Speaker.stop();
};
selMode.value = Speaker.mode;
selMode.onchange = () => {
  Speaker.mode = ["auto", "browser", "backend"].includes(selMode.value) ? selMode.value : "auto";
  localStorage.setItem("speakMode", Speaker.mode);
  Speaker.stop(); renderVoiceDiag();
};

function mdToPlain(mdText) {
  let t = String(mdText == null ? "" : mdText);
  t = t.replace(/```[\s\S]*?```/g, "（代码略）");
  t = t.replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1");
  t = t.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
  t = t.replace(/^#{1,6}\s*/gm, "");
  t = t.replace(/\*\*([^*]+)\*\*/g, "$1").replace(/\*([^*]+)\*/g, "$1");
  t = t.replace(/`([^`]+)`/g, "$1");
  t = t.replace(/^[-*+]\s+/gm, "");
  t = t.replace(/[#>*_~|]/g, "");
  return t.replace(/[ \t]+/g, " ").replace(/\s+\n/g, "\n").replace(/\n{2,}/g, "\n").trim();
}
function fmtElapsed(e) {
  if (e == null) return "";
  const n = Number(e);
  if (!isFinite(n)) return "";
  return ` · ${n.toFixed(1)}s`;
}
function attachOps(msgEl, rawText, metaText) {
  if (msgEl.querySelector(".ops")) return;
  const bar = opsRow(`<button data-op="copy">复制</button><button data-op="speak">🔊 朗读</button>` +
    (metaText ? `<span class="meta">${esc(metaText)}</span>` : ""));
  const btn = bar.querySelector('[data-op="speak"]');
  const reset = () => { btn.textContent = "🔊 朗读"; btn.classList.remove("on"); };
  bar.querySelector('[data-op="copy"]').onclick = () =>
    copyText(mdToPlain(rawText)).then(ok => toast(ok ? "已复制" : "复制失败"));
  btn.onclick = () => {
    if (Speaker.speaking()) { Speaker.stop(); reset(); return; }
    const txt = mdToPlain(rawText);
    if (!txt) return;
    btn.textContent = "⏹ 停止";
    if (Speaker.useBackend()) { btn.textContent = "⏳ 合成中"; }
    Speaker.speak(txt, reset);
  };
  msgEl.querySelector(".msg-col").appendChild(bar);
}

// ── 工具流水 ──────────────────────────────────────────
function makeFlow() {
  const box = document.createElement("div");
  box.className = "tool-flow";
  const head = document.createElement("button");
  head.className = "tf-head";
  const body = document.createElement("div");
  body.className = "tf-body";
  box.appendChild(head); box.appendChild(body);
  feed.appendChild(box);
  scrollEnd();
  const flow = { box, head, body, total: 0, ok: 0, fail: 0, running: 0, prog: null };
  head.onclick = () => box.classList.toggle("open");
  refreshFlow(flow);
  return flow;
}
function refreshFlow(flow) {
  let st = "";
  if (flow.running > 0) st = ` · <span class="tf-run">进行中 ${flow.running}</span>`;
  if (flow.fail > 0) st += ` · <span class="tf-fail">失败 ${flow.fail}</span>`;
  else if (flow.ok > 0) st += ` · 成功 ${flow.ok}`;
  flow.head.innerHTML = `🔧 <b>${flow.total} 个工具</b>${st} <span class="caret">▸</span>`;
}
function renderToolResult(ev, mount) {
  const box = document.createElement("div");
  box.className = "tr-result";
  const ok = ev.ok ? "成功" : "失败";
  const head = document.createElement("button");
  head.className = "tr-head";
  head.innerHTML = `<b>${esc(ev.name || "?")}</b> · ${ok}${fmtElapsed(ev.elapsed)} <span class="caret">▸</span>`;
  const body = document.createElement("div");
  body.className = "tr-body";
  body.textContent = ev.output || "";
  head.onclick = () => box.classList.toggle("open");
  box.appendChild(head);
  box.appendChild(body);
  (mount || feed).appendChild(box);
}

// ── 产物 / 计划 / 闸门 ───────────────────────────────
function renderArtifact(ev) {
  const box = addDiv("artifact");
  const name = ev.name || ev.file || "产物";
  const kind = ev.kind || "file";
  const src = fileUrl(ev.file);
  let html = `<div class="art-meta">📎 ${esc(name)}</div>`;
  if (kind === "image" && src) html += `<img class="art-img" src="${src}" alt="" onerror="this.remove()">`;
  else if (kind === "audio" && src) html += `<audio controls src="${src}"></audio>`;
  else if (kind === "video" && src) html += `<video controls src="${src}"></video>`;
  else if (src) html += `<a class="art-dl" href="${src}" download="${esc(name)}">下载文件</a>`;
  box.innerHTML = html;
}
const PLAN_MARK = { todo: "○", doing: "◐", done: "●", skip: "–" };
function renderPlan(ev) {
  const steps = ev.steps || [];
  if (!steps.length) return;
  const total = steps.length;
  const done = steps.filter(s => s.state === "done" || s.state === "skip").length;
  const doing = steps.find(s => s.state === "doing");
  let head;
  if (doing) head = `第 ${steps.indexOf(doing) + 1} 步 / 共 ${total} 步 · ${esc(doing.text || "")}`;
  else if (done >= total) head = `${total} 步全做完了`;
  else head = `已做 ${done} 步 / 共 ${total} 步`;
  const box = addDiv("card plan");
  let html = `<div class="plan-head">${esc(head)}</div><div class="plan-steps">`;
  steps.forEach(s => {
    const st = s.state || "todo";
    html += `<div class="plan-step ${esc(st)}"><span class="mark">${PLAN_MARK[st] || "○"}</span><span>${esc(s.text || "")}</span></div>`;
  });
  html += "</div>";
  if (ev.note) html += `<div class="plan-note">↳ ${esc(ev.note)}</div>`;
  box.innerHTML = html;
}
// ── 自治任务：阶段 / 验收 / 护栏 / 终态 ──────────────
const TASK_STATE = {
  idle: ["待启动", ""], planning: ["规划中", ""], awaiting: ["等你确认验收标准", ""],
  running: ["执行中", ""], checking: ["验收中", ""], rework: ["回炉修复", "warn"],
  done: ["已完成", "ok"], blocked: ["被护栏拦停", "warn"],
  stopped: ["已停止", "warn"], failed: ["失败", "warn"]
};
const ACC_KIND = { exit_code: "退出码", tests: "测试", file: "文件", build_exe: "构建" };
const GUARD_KIND = { timeout: "超时", budget: "预算", steps: "步数上限",
  rework: "回炉次数", stuck: "死循环", empty: "空转", stall: "原地打转" };
function taskLabel(state) {
  const hit = TASK_STATE[state];
  return hit ? hit : [state || "进行中", ""];
}
function paintTaskChip(state) {
  const [text, cls] = taskLabel(state);
  chipTask.style.display = "";
  chipTask.textContent = "任务 · " + text;
  chipTask.className = "chip ghost" + (cls === "warn" ? " task-warn" : (cls === "ok" ? " task-ok" : " em"));
}
function renderPhase(ev) {
  paintTaskChip(ev.state);
  const [text, cls] = taskLabel(ev.state);
  const bits = [];
  if (ev.round) bits.push("第 " + ev.round + " 轮");
  if (ev.rework) bits.push("返工 " + ev.rework);
  const line = document.createElement("div");
  line.className = "phase" + (cls ? " " + cls : "");
  line.innerHTML = `<span class="ph-dot"></span><b>${esc(text)}</b>` +
    (bits.length ? `<span>${esc(bits.join(" · "))}</span>` : "") +
    (ev.note ? `<span>· ${esc(ev.note)}</span>` : "");
  feed.appendChild(line);
  scrollEnd();
}
function renderAcceptance(ev) {
  const list = ev.evidence || [];
  const bad = ev.bad || [];
  const ok = !!ev.ok;
  const box = addDiv("card oc");
  let html = `<div class="oc-head"><b>验收</b>` +
    `<span class="stamp ${ok ? "ok" : "bad"}">${ok ? "通过" : "未通过"}</span>` +
    `<span class="more">${list.length} 条判据</span></div>`;
  list.slice(0, 6).forEach(e => {
    const i = Number(e.index || 0) + 1;
    const kind = ACC_KIND[e.kind] || e.kind || "判据";
    const brief = String(e.bad || e.evidence || e.note || "").trim().split("\n")[0].slice(0, 120);
    html += `<div class="item ${e.ok ? "ok" : "bad"}"><span class="ix">#${i}</span>` +
      `<span class="mk">${e.ok ? "✓" : "✗"}</span><div><b>${esc(kind)}</b>` +
      (brief ? `<div class="brief">${esc(brief)}</div>` : "") + `</div></div>`;
  });
  if (list.length > 6) html += `<div class="more">其余 ${list.length - 6} 条略</div>`;
  if (bad.length) html += `<div class="more">坏项：${esc(bad.slice(0, 4).join("；"))}</div>`;
  box.innerHTML = html;
  scrollEnd();
}
function renderGuard(ev) {
  const kind = GUARD_KIND[ev.kind] || ev.kind || "护栏";
  const box = addDiv("card guard");
  box.innerHTML = `<div class="g-head">护栏 · ${esc(kind)}</div>` +
    `<div class="g-body">${esc(ev.note || "命中护栏，已拦停")}</div>` +
    (ev.remaining != null ? `<div class="more">额度剩余 ${esc(ev.remaining)}</div>` : "");
  scrollEnd();
}
function renderTaskDone(ev) {
  paintTaskChip(ev.state);
  const [text, cls] = taskLabel(ev.state);
  const arts = ev.artifacts || [];
  const box = addDiv("card done oc");
  let html = `<div class="oc-head"><b>任务结束</b>` +
    `<span class="stamp ${cls === "ok" ? "ok" : (cls === "warn" ? "bad" : "")}">${esc(text)}</span></div>`;
  if (ev.summary) html += `<div class="done-sum">${md(ev.summary)}</div>`;
  if (arts.length) {
    html += `<div class="more">产物 ${arts.length} 项</div><div class="arts">` + arts.map(a => {
      const nm = a.name || "产物";
      const src = a.file ? fileUrl(a.file) : "";
      const kb = a.size ? ` · ${Math.max(1, Math.round(Number(a.size) / 1024))} KB` : "";
      return src
        ? `<a href="${src}" download="${esc(nm)}">📎 ${esc(nm)}${esc(kb)}</a>`
        : `<span>📎 ${esc(nm)}（已失效）</span>`;
    }).join("") + `</div>`;
  }
  box.innerHTML = html;
  scrollEnd();
}

async function postJSON(path, body) {
  const q = TOKEN ? "?token=" + encodeURIComponent(TOKEN) : "";
  const r = await fetch(path + q, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body || {})
  });
  if (r.status === 401) { addDiv("err", "令牌不对或已失效，重新扫码进入"); }
  return r;
}
function card(ev) {
  const box = document.createElement("div");
  box.className = "card";
  feed.appendChild(box);
  scrollEnd();
  return box;
}
function renderQuestion(ev) {
  const box = card(ev);
  const opts = ev.options || [];
  const multi = !!ev.multi;
  const picks = new Set();
  let html = `<div class="q">${esc(ev.question || "")}</div><div class="opts">`;
  opts.forEach((o, i) => {
    const label = typeof o === "string" ? o : (o.label || o.value || String(i));
    const desc = typeof o === "string" ? "" : (o.description || "");
    html += `<button class="opt" data-i="${i}"><span>${esc(label)}</span>${desc ? `<small>${esc(desc)}</small>` : ""}</button>`;
  });
  html += "</div>";
  if (ev.hint) html += `<div class="hint">${esc(ev.hint)}</div>`;
  box.innerHTML = html;
  box.querySelectorAll(".opt").forEach(btn => {
    btn.onclick = () => {
      const i = Number(btn.dataset.i);
      if (multi) {
        btn.classList.toggle("on");
        if (picks.has(i)) picks.delete(i); else picks.add(i);
      } else {
        box.querySelectorAll(".opt").forEach(b => b.classList.remove("on"));
        btn.classList.add("on");
        picks.clear(); picks.add(i);
      }
    };
  });
  const acts = document.createElement("div");
  acts.className = "acts";
  const ok = document.createElement("button");
  ok.className = "act primary"; ok.textContent = "提交";
  ok.onclick = async () => {
    const labels = [...picks].map(i => typeof opts[i] === "string" ? opts[i] : (opts[i].label || opts[i].value));
    await postJSON("/api/answer", { call_id: ev.call_id, picks: labels });
    box.style.opacity = .6;
  };
  acts.appendChild(ok);
  box.appendChild(acts);
}
function renderApproval(ev) {
  const box = card(ev);
  box.innerHTML = `<div class="q">是否允许执行 <b>${esc(ev.name || "?")}</b>？</div>
    <div class="hint">${esc(JSON.stringify(ev.args || {}))}</div>`;
  const acts = document.createElement("div"); acts.className = "acts";
  const ok = document.createElement("button"); ok.className = "act primary"; ok.textContent = "允许";
  const no = document.createElement("button"); no.className = "act danger"; no.textContent = "拒绝";
  ok.onclick = async () => { await postJSON("/api/approval", { call_id: ev.call_id, allow: true }); box.style.opacity = .6; };
  no.onclick = async () => { await postJSON("/api/approval", { call_id: ev.call_id, allow: false }); box.style.opacity = .6; };
  acts.appendChild(ok); acts.appendChild(no); box.appendChild(acts);
}
function renderGrant(ev) {
  const box = card(ev);
  const verb = ev.action === "grant" ? "放行" : "移除";
  box.innerHTML = `<div class="q">目录授权 · ${verb} <b>${esc(ev.path || "")}</b></div>`;
  const acts = document.createElement("div"); acts.className = "acts";
  const ok = document.createElement("button"); ok.className = "act primary"; ok.textContent = "允许";
  const no = document.createElement("button"); no.className = "act danger"; no.textContent = "拒绝";
  ok.onclick = async () => { await postJSON("/api/grant", { call_id: ev.call_id, allow: true }); box.style.opacity = .6; };
  no.onclick = async () => { await postJSON("/api/grant", { call_id: ev.call_id, allow: false }); box.style.opacity = .6; };
  acts.appendChild(ok); acts.appendChild(no); box.appendChild(acts);
}

// ── 事件 ──────────────────────────────────────────────
let paintPending = false;
function schedulePaint() {
  if (paintPending) return;
  paintPending = true;
  requestAnimationFrame(() => { paintPending = false; paintBubble(); });
}
function fmtK(n) {
  const v = Number(n);
  if (!isFinite(v) || v <= 0) return "";
  return v >= 1000 ? (v / 1000).toFixed(v >= 10000 ? 0 : 1) + "k" : String(v);
}
let lastUsage = null;

function handle(ev) {
  switch (ev.type) {
    case "status":
      if (ev.text) statEl.textContent = ev.text;
      break;
    case "step":
      if (ev.index) statEl.textContent = `第 ${ev.index}${ev.of ? "/" + ev.of : ""} 步`;
      break;
    case "delta": {
      if (!ev.text) break;
      ensureRound();
      curRaw += ev.text;
      schedulePaint();
      break;
    }
    case "reasoning": {
      if (!curReason) curReason = makeReason();
      curReason.body.textContent += ev.text || "";
      curReason.count.textContent = curReason.body.textContent.length;
      break;
    }
    case "tool_call": {
      if (!curFlow) curFlow = makeFlow();
      curFlow.total++;
      curFlow.running++;
      const tCall = document.createElement("div");
      tCall.className = "tool";
      tCall.innerHTML = `<b>${esc(ev.name)}</b> ${esc(JSON.stringify(ev.args || {}))}`;
      curFlow.body.appendChild(tCall);
      refreshFlow(curFlow);
      break;
    }
    case "tool_result": {
      if (!curFlow) curFlow = makeFlow();
      if (curFlow.running > 0) curFlow.running--;
      if (ev.ok) curFlow.ok++; else curFlow.fail++;
      renderToolResult(ev, curFlow.body);
      refreshFlow(curFlow);
      break;
    }
    case "progress": {
      if (ev.total && ev.done != null) {
        const pct = Math.max(0, Math.min(100, Math.round(ev.done / ev.total * 100)));
        statEl.textContent = `${ev.name || "进行中"} ${pct}%`;
        if (ev.text) statEl.textContent += " · " + ev.text;
      }
      break;
    }
    case "metrics": {
      const tps = Number(ev.tps);
      if (isFinite(tps) && tps > 0) {
        chipPerf.style.display = "";
        chipPerf.textContent = `${tps.toFixed(1)} tok/s` + (ev.ttft ? ` · 首字 ${Number(ev.ttft).toFixed(1)}s` : "");
      }
      break;
    }
    case "usage": {
      const u = ev.usage || {};
      const tot = (u.prompt_tokens || 0) + (u.completion_tokens || 0);
      lastUsage = tot || null;
      break;
    }
    case "context": {
      if (ev.budget) {
        chipCtx.style.display = "";
        chipCtx.textContent = `上下文 ${fmtK(ev.tokens) || 0}/${fmtK(ev.budget)}`;
      }
      break;
    }
    case "plan":
    case "task_plan": renderPlan(ev); break;
    case "task_phase": {
      renderPhase(ev);
      if (autoSheet.classList.contains("open")) refreshAuto(true);
      if (ev.state === "awaiting") toast("任务在等你确认验收标准（点 🤖）");
      break;
    }
    case "acceptance":
      renderAcceptance(ev);
      if (autoSheet.classList.contains("open")) refreshAuto(true);
      break;
    case "guard": renderGuard(ev); break;
    case "task_done": {
      renderTaskDone(ev);
      refreshAuto(true);
      setBusy(false);
      break;
    }
    case "question": renderQuestion(ev); break;
    case "approval": renderApproval(ev); break;
    case "grant": renderGrant(ev); break;
    case "deny": {
      // 无人可问时规则替人挡了一刀（后台自治轮）。手机端也要看见这条因果。
      const what = ev.detail || ev.what || "";
      addDiv("note", esc("无人值守拒绝 · " + (ev.name || "") + (what ? " · " + what : "")));
      break;
    }
    case "artifact": renderArtifact(ev); break;
    case "image": renderImages(ev.images); break;
    case "note": addDiv("note", esc(ev.text || "")); break;
    case "error":
      addDiv("err", esc(ev.message || "出错了"));
      resetRound();
      setBusy(false);
      break;
    case "done": {
      paintBubble();
      if (curMsg && curBubble) {
        const meta = [];
        const secs = ((Date.now() - roundStart) / 1000);
        if (roundStart && secs > 0.4) meta.push(secs.toFixed(1) + "s");
        if (lastUsage) meta.push(lastUsage + " tok");
        attachOps(curMsg, curRaw, meta.join(" · "));
        if (autoRead) {
          const txt = mdToPlain(curRaw);
          if (txt) Speaker.speak(txt);
        }
      }
      resetRound();
      setBusy(false);
      break;
    }
    default: break;
  }
}
function resetRound() {
  curRaw = ""; curMsg = null; curBubble = null; curReason = null; curFlow = null; lastUsage = null;
}

// ── 状态加载 ──────────────────────────────────────────
function shortModel(name) {
  if (!name) return "";
  let n = String(name).replace(/\\/g, "/").split("/").pop();
  n = n.replace(/-\d{5}-of-\d{5}\.gguf$/i, "").replace(/\.gguf$/i, "");
  return n.length > 26 ? n.slice(0, 24) + "…" : (n || name);
}
function providerDraft(name) {
  return providers.find(p => p.name === name) || null;
}
function keyHint(p) {
  // 明文不回填：留空就是「不改」。以前这里填的是当前在用的那把 key，
  // 切到别家再保存，别家的真 key 就被这把覆盖成占位了。
  inKey.value = "";
  inKey.placeholder = (p && p.has_key)
    ? ("已存着 …" + (p.key_tail || "") + "，留空不改")
    : "还没配，填一把";
}
function fillProviderForm(name) {
  const p = providerDraft(name);
  modelList.innerHTML = ((p && p.models) || []).map(m => `<option value="${esc(m)}">`).join("");
  if (!p) return;
  inModel.value = p.model || "";
  inBase.value = p.base_url || "";
  keyHint(p);
}
function thinkLabel(v) {
  return v === true || v === "on" ? "开" : (v === false || v === "off" ? "关" : "自动");
}
function applySettings(s) {
  settings = s;
  probedModels = [];
  if (probeMeta) probeMeta.textContent = "";
  providers = s.providers || [];
  selProvider.innerHTML = providers.map(p =>
    `<option value="${esc(p.name)}" ${p.name === s.provider ? "selected" : ""}>${esc(p.label)}</option>`).join("");
  fillProviderForm(s.provider);
  inModel.value = s.model || "";
  inBase.value = s.base_url || "";
  keyHint({has_key: s.has_key, key_tail: s.key_tail});
  inTemp.value = s.temperature != null ? s.temperature : "";
  inTimeout.value = s.request_timeout != null ? s.request_timeout : "";
  selThink.value = s.thinking === true ? "on" : (s.thinking === false ? "off" : "auto");
  setMeta.textContent = `${s.label || ""} · ${shortModel(s.model)}`;
  setErr.textContent = "";
  chipModel.textContent = shortModel(s.model) || "模型";
  chipThink.textContent = "思考 " + thinkLabel(s.thinking);
  chipThink.classList.toggle("em", s.thinking === true || s.thinking === "on");
  if (s.persona) applyPersona(s.persona);
}
// 角色只定「怎么说、按什么流程干」，不改模型、不改工具组
function applyPersona(key) {
  personaKey = key || "general";
  if (settings) settings.persona = personaKey;   // 设置草稿里也跟上，免得点「取消」把胶囊名字倒回去
  const p = personas.find(x => x.key === personaKey);
  chipPersona.textContent = "角色 · " + (personaKey === "none" ? "无" : (p ? p.name : "通用助理"));
  chipPersona.classList.toggle("em", personaKey !== "general" && personaKey !== "none");
  chipPersona.title = (p && p.hint) || "";
}
function fmtTime(epoch) {
  if (!epoch) return "";
  const d = new Date(Number(epoch) * 1000);
  const p = x => String(x).padStart(2, "0");
  return `${p(d.getMonth()+1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function setTitle(sess) {
  if (!sess) { sessTitle.textContent = "Agent 手机端"; return; }
  sessTitle.textContent = sess.title || "新会话";
}
function dayStart(ms) {
  const d = new Date(ms || 0); d.setHours(0, 0, 0, 0); return d.getTime();
}
function sessGroup(updated) {
  const diff = Math.round((dayStart(Date.now()) - dayStart(Number(updated || 0) * 1000)) / 86400000);
  if (diff <= 0) return "今天";
  if (diff === 1) return "昨天";
  if (diff < 7) return "本周";
  if (diff < 30) return "本月";
  return "更早";
}
function renderSessions(metas, curSid) {
  sessList.innerHTML = "";
  let list = metas || [];
  const q = (sessQuery || "").toLowerCase();
  if (q) {
    list = list.filter(m => `${m.title || ""} ${m.gist || ""}`.toLowerCase().includes(q));
    if (!list.length) {
      sessList.innerHTML = `<div class="meta">没有匹配「${esc(sessQuery)}」的会话</div>`;
      return;
    }
  }
  if (!list.length) {
    sessList.innerHTML = `<div class="meta">还没有历史会话</div>`;
    return;
  }
  let lastGroup = "";
  list.forEach(m => {
    const g = sessGroup(m.updated);       // 会话多了以后，靠分组才翻得动
    if (g !== lastGroup) {
      const h = document.createElement("div");
      h.className = "sess-group"; h.textContent = g;
      sessList.appendChild(h);
      lastGroup = g;
    }
    const item = document.createElement("div");
    item.className = "sess-item" + (m.id === curSid ? " cur" : "");
    const main = document.createElement("div");
    main.className = "sess-main";
    main.innerHTML = `<div class="sess-title">${esc(m.title || "未命名")}</div>` +
      (m.gist ? `<div class="sess-gist">${esc(m.gist)}</div>` : "") +
      `<div class="sess-time">${fmtTime(m.updated)}${m.count ? " · " + m.count + " 条" : ""}</div>`;
    main.onclick = () => loadSession(m.id);
    const del = document.createElement("button");
    del.className = "sess-del"; del.title = "删除"; del.textContent = "×";
    del.onclick = (e) => { e.stopPropagation(); deleteSession(m.id); };
    item.appendChild(main);
    item.appendChild(del);
    sessList.appendChild(item);
  });
}
sessSearch.oninput = () => {
  sessQuery = sessSearch.value.trim();
  renderSessions(lastSessions, currentSid);
};
function clearFeed() {
  feed.innerHTML = "";
  resetRound();
}
function renderArtCard(art) {
  const box = addDiv("artifact");
  const name = art.name || "产物";
  const kind = art.kind || "file";
  const src = art.file ? fileUrl(art.file) : "";
  let html = `<div class="art-meta">📎 ${esc(name)}</div>`;
  if (kind === "image" && src) html += `<img class="art-img" src="${src}" alt="" onerror="this.remove()">`;
  else if (kind === "audio" && src) html += `<audio controls src="${src}"></audio>`;
  else if (kind === "video" && src) html += `<video controls src="${src}"></video>`;
  else if (src) html += `<a class="art-dl" href="${src}" download="${esc(name)}">下载文件</a>`;
  box.innerHTML = html;
}
function renderHistory(msgs) {
  clearFeed();
  (msgs || []).forEach(m => {
    if (m.role === "user") {
      appendUser(m.content || "", (m.images || []).map(fileUrl));
    } else if (m.role === "assistant") {
      const wrap = document.createElement("div");
      wrap.className = "msg bot";
      const col = document.createElement("div");
      col.className = "msg-col";
      const bub = document.createElement("div");
      bub.className = "bubble";
      bub.innerHTML = md(m.content || "");
      col.appendChild(bub);
      wrap.appendChild(col);
      feed.appendChild(wrap);
      attachOps(wrap, m.content || "", "");
      renderImages(m.images);
      ((m.ui && m.ui.arts) || []).forEach(renderArtCard);
    } else if (m.role === "note") addDiv("note", esc(m.content || ""));
  });
  stick = true;
  scrollEnd(true);
}
async function refreshSessions() {
  const q = TOKEN ? "?token=" + encodeURIComponent(TOKEN) : "";
  try {
    const r = await fetch("/api/sessions" + q);
    const j = await r.json();
    if (j && j.sessions) { lastSessions = j.sessions; renderSessions(lastSessions, currentSid); }
  } catch (_) {}
}
async function loadSession(sid) {
  Speaker.stop();
  const r = await postJSON("/api/session/load", { sid });
  const j = await r.json().catch(() => ({}));
  if (j.ok) {
    currentSid = j.session.id;
    setTitle(j.session);
    renderHistory(j.history);
    renderSessions(j.sessions, currentSid);
    if (j.persona) applyPersona(j.persona);   // 角色是跟着会话走的
    toggleDrawer(sessionsBox, false);
  } else {
    // 别把错误塞到设置抽屉的错误位里（那儿看不见）：直接弹一句，再把列表按磁盘重画一遍
    toast(j.error || "这条会话打不开");
    refreshSessions();
  }
}
async function deleteSession(sid) {
  Speaker.stop();
  const r = await postJSON("/api/session/delete", { sid });
  const j = await r.json().catch(() => ({}));
  if (j.ok) {
    currentSid = j.session.id;
    renderSessions(j.sessions, currentSid);
    if (j.persona) applyPersona(j.persona);   // 删的是当前会话时角色回全局那一档
    if (sid !== currentSid) return;
    renderHistory(j.history || []);
  } else {
    toast(j.error || "删除失败");
  }
}

// ── 输入区 ────────────────────────────────────────────
function autoGrow() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, Math.round(window.innerHeight * 0.34)) + "px";
}
input.addEventListener("input", autoGrow);
// 键盘弹起来会顶走一大截，等它稳定再把视口校正、把最后一条留在眼前
input.addEventListener("focus", () => setTimeout(() => {
  fixViewport();
  feed.scrollTop = feed.scrollHeight;
}, 320));
function readAsDataURL(f) {
  return new Promise(res => {
    const fr = new FileReader();
    fr.onload = () => res(fr.result);
    fr.onerror = () => res("");
    fr.readAsDataURL(f);
  });
}
attachBtn.onclick = () => fileInput.click();
fileInput.onchange = async () => {
  const files = Array.from(fileInput.files || []).slice(0, 6);
  fileInput.value = "";
  if (!files.length) return;
  for (const f of files) {
    const url = URL.createObjectURL(f);
    const data = (await readAsDataURL(f)).split(",")[1] || "";
    let id = "";
    try {
      const r = await postJSON("/api/attach", { files: [{ name: f.name, data }] });
      const j = await r.json().catch(() => ({}));
      id = (j.images || [])[0] || "";
    } catch (_) {}
    if (id) pendingImgs.push({ id, url, name: f.name });
    else { URL.revokeObjectURL(url); toast("这张没传上去"); }
  }
  renderThumbs();
};
function renderThumbs() {
  thumbs.innerHTML = "";
  pendingImgs.forEach((im, i) => {
    const t = document.createElement("div");
    t.className = "thumb";
    t.innerHTML = `<img src="${im.url}"><button class="rm" title="移除">×</button>`;
    t.querySelector(".rm").onclick = () => {
      URL.revokeObjectURL(im.url);
      pendingImgs.splice(i, 1);
      renderThumbs();
    };
    thumbs.appendChild(t);
  });
}
sendBtn.onclick = async () => {
  const text = input.value.trim();
  const ids = pendingImgs.map(i => i.id);
  const urls = pendingImgs.map(i => i.url);
  if ((!text && !ids.length) || busy) return;
  const keepKb = document.activeElement === input;   // 点发送前键盘是开着的
  Speaker.stop();
  appendUser(text, urls);
  pendingImgs = [];
  renderThumbs();
  input.value = "";
  autoGrow();
  if (keepKb) input.focus();      // 想接着说的话，别让键盘随发送收起来（要在点击同步段里，iOS 才认）
  resetRound();
  setBusy(true);
  stick = true;
  scrollEnd(true);
  const r = await postJSON("/api/chat", { text, images: ids });
  if (r.status !== 200) {
    const j = await r.json().catch(() => ({}));
    addDiv("err", esc(j.error || "发送失败"));
    setBusy(false);
  }
};
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendBtn.click(); }
});

stopBtn.onclick = async () => {
  await postJSON("/api/stop", {});
  setBusy(false);
  toast("已停止");
};

// ── 抽屉 ──────────────────────────────────────────────
const DRAWERS = [settingsBox, sessionsBox, modelSheet, personaSheet, autoSheet];
function toggleDrawer(box, open) {
  const on = open == null ? !box.classList.contains("open") : open;
  DRAWERS.forEach(b => b.classList.remove("open"));
  if (on) box.classList.add("open");
  mask.classList.toggle("open", on);
}
gearBtn.onclick = () => {
  const willOpen = !settingsBox.classList.contains("open");
  toggleDrawer(settingsBox);
  if (willOpen) loadLaunchers(true);      // 展开时顺手读一次启动器状态
};
sessionsBtn.onclick = () => { renderSessions(lastSessions, currentSid); toggleDrawer(sessionsBox); };
titleBtn.onclick = () => { renderSessions(lastSessions, currentSid); toggleDrawer(sessionsBox); };
closeModel.onclick = () => toggleDrawer(modelSheet, false);
closePersona.onclick = () => toggleDrawer(personaSheet, false);
mask.onclick = () => {
  DRAWERS.forEach(b => b.classList.remove("open"));
  mask.classList.remove("open");
};
closeBtn.onclick = () => toggleDrawer(settingsBox, false);
closeSessionsBtn.onclick = () => toggleDrawer(sessionsBox, false);
let lastSessions = [];

// ── 自治任务：抽屉里发起 / 续跑 / 确认验收 ──────────────
const AUTO_TERMINAL = new Set(["done", "blocked", "stopped", "failed"]);
let autoSnap = null;
let autoBusy = false;

function renderAutoCur(t) {
  autoCur.innerHTML = "";
  if (!t || !t.id) return;
  const [text, cls] = taskLabel(t.state);
  const bits = [];
  if (t.round) bits.push("第 " + t.round + " 轮");
  if (t.rework) bits.push("回炉 " + t.rework);
  if (t.updated) bits.push(fmtTime(t.updated));
  const box = document.createElement("div");
  box.className = "auto-card";
  let html = `<div class="ac-head"><b>${esc(t.title || t.goal || "任务")}</b>` +
    `<span class="stamp ${cls === "ok" ? "ok" : (cls === "warn" ? "bad" : "")}">${esc(text)}</span></div>` +
    (bits.length ? `<div class="ac-meta">${esc(bits.join(" · "))}</div>` : "");
  if (t.state === "awaiting") {
    const acc = t.acceptance || [];
    const preCmd = acc.filter(a => a.kind === "exit_code" || a.kind === "tests")
      .map(a => a.cmd || "").filter(Boolean).join("\n");
    const preFiles = acc.filter(a => a.kind === "file" || a.kind === "build_exe")
      .map(a => a.path || "").filter(Boolean).join("\n");
    html += `<div class="ac-meta">验收怎么算过（至少一条，回炉沿用不放宽）：</div>` +
      `<label class="auto-lab">命令（tests，留空不设）` +
      `<input id="accCmd" autocomplete="off" value="${esc(preCmd || "python -m pytest -q")}"></label>` +
      `<label class="auto-lab">产物路径（file，一行一个）` +
      `<textarea id="accFiles" rows="2" placeholder="D:\\agent-work\\out.png">${esc(preFiles)}</textarea></label>`;
  }
  box.innerHTML = html;
  const row = document.createElement("div");
  row.className = "row";
  if (t.state === "awaiting") {
    const ok = document.createElement("button");
    ok.className = "act primary";
    ok.textContent = "确认，开始执行";
    ok.onclick = () => {
      const cmdEl = box.querySelector("#accCmd");
      const fileEl = box.querySelector("#accFiles");
      const cmd = ((cmdEl && cmdEl.value) || "").trim();
      const files = ((fileEl && fileEl.value) || "").split(/\r?\n/)
        .map(s => s.trim()).filter(Boolean);
      const accept = [];
      if (cmd) accept.push({ kind: "tests", cmd, timeout: 120, note: "手机端确认的验收命令" });
      files.forEach(p => accept.push({ kind: "file", path: p }));
      if (!accept.length) { toast("至少填一条：命令或产物路径"); return; }
      autoCall("/api/auto/confirm", { acceptance: accept }, "已确认，开始执行");
    };
    row.appendChild(ok);
  }
  if (!AUTO_TERMINAL.has(t.state)) {
    const stop = document.createElement("button");
    stop.className = "act";
    stop.textContent = "停掉";
    stop.onclick = () => autoCall("/api/auto/stop", {}, "已停");
    row.appendChild(stop);
  }
  if (row.children.length) box.appendChild(row);
  autoCur.appendChild(box);
}

function renderAutoList(box, titleEl, list, cur, resumable) {
  box.innerHTML = "";
  titleEl.style.display = (list && list.length) ? "" : "none";
  (list || []).forEach(m => {
    const [text] = taskLabel(m.state);
    const item = document.createElement("div");
    item.className = "auto-item" + (cur && cur.id === m.id ? " cur" : "");
    const bits = [text];
    if (m.round) bits.push("第 " + m.round + " 轮");
    if (m.rework) bits.push("回炉 " + m.rework);
    if (m.updated) bits.push(fmtTime(m.updated));
    const main = document.createElement("div");
    main.className = "ai-main";
    main.innerHTML = `<div class="ai-t">${esc(m.title || m.goal || "任务")}</div>` +
      `<div class="ai-s">${esc(bits.join(" · "))}</div>`;
    item.appendChild(main);
    if (resumable) {
      const go = document.createElement("button");
      go.className = "act ai-go";
      go.textContent = "接着跑";
      go.onclick = () => {
        if (!confirm("从断点接着推进这条任务？不会重发初始目标。")) return;
        autoCall("/api/auto/resume", { tid: m.id }, "已接着跑");
      };
      item.appendChild(go);
    }
    box.appendChild(item);
  });
}

async function refreshAuto(silent) {
  const q = TOKEN ? "?token=" + encodeURIComponent(TOKEN) : "";
  try {
    const r = await fetch("/api/auto" + q);
    if (r.status === 401) return null;
    autoSnap = await r.json();
  } catch (_) { return null; }
  const cur = autoSnap.current;
  renderAutoCur(cur);
  const active = (autoSnap.active || []).filter(m => !cur || m.id !== cur.id);
  renderAutoList(autoAct, autoActTitle, active, cur, true);
  renderAutoList(autoHis, autoHisTitle, autoSnap.recent || [], cur, false);
  if (cur && cur.id) paintTaskChip(cur.state);
  const live = !!(cur && cur.id && !AUTO_TERMINAL.has(cur.state));
  if (live) { autoBusy = true; setBusy(true); }
  else if (autoBusy) { autoBusy = false; setBusy(false); }
  if (!silent) autoErr.textContent = "";
  return autoSnap;
}

async function autoCall(path, body, okMsg) {
  autoErr.textContent = "";
  const r = await postJSON(path, body || {});
  const j = await r.json().catch(() => ({}));
  if (j.ok) {
    if (okMsg) toast(okMsg);
    await refreshAuto(true);
  } else {
    autoErr.textContent = j.error || "没成功";
    toast(j.error || "没成功");
  }
  return j;
}

autoBtn.onclick = async () => {
  if (autoSheet.classList.contains("open")) { toggleDrawer(autoSheet, false); return; }
  await refreshAuto(true);
  toggleDrawer(autoSheet, true);
};
chipTask.onclick = () => autoBtn.onclick();
closeAuto.onclick = () => toggleDrawer(autoSheet, false);
autoGo.onclick = async () => {
  const goal = autoGoal.value.trim();
  if (!goal) { autoErr.textContent = "先写清要它干什么"; return; }
  autoGo.disabled = true;
  const j = await autoCall("/api/auto/start", { goal }, "已开跑");
  autoGo.disabled = false;
  if (j && j.ok) {
    autoGoal.value = "";
    toggleDrawer(autoSheet, false);
    addDiv("note", "🤖 自治任务已开跑，过程实时推到这里");
    autoBusy = true;
    setBusy(true);
    scrollEnd();
  }
};

// 模型快切
chipModel.onclick = () => {
  const active = settings ? settings.provider : "";
  const p = providerDraft(active) || providers[0];
  const models = (settings && settings.provider === (p && p.name) ? settings.models : null)
    || (p && p.models) || [];
  modelMeta.textContent = models.length
    ? `${p.label || p.name} · 当前 ${shortModel(settings && settings.model)}`
    : "这个服务商没配可选模型，去设置里手填";
  modelPick.innerHTML = models.map(m =>
    `<button data-m="${esc(m)}" class="${settings && settings.model === m ? "on" : ""}">${esc(shortModel(m))}</button>`).join("");
  modelPick.querySelectorAll("button").forEach(b => {
    b.onclick = async () => {
      const r = await postJSON("/api/switch-model", { model: b.dataset.m });
      const j = await r.json().catch(() => ({}));
      if (j.ok && j.settings) {
        applySettings(j.settings);
        toggleDrawer(modelSheet, false);
        toast("已切到 " + shortModel(j.settings.model));
      } else toast(j.error || "切换失败");
    };
  });
  toggleDrawer(modelSheet);
};
// 思考三态
chipThink.onclick = async () => {
  const cur = selThink.value || "auto";
  const next = cur === "on" ? "auto" : (cur === "auto" ? "off" : "on");
  const r = await postJSON("/api/thinking", { value: next });
  const j = await r.json().catch(() => ({}));
  if (j.ok && j.settings) {
    applySettings(j.settings);
    toast("思考已" + thinkLabel(next));
  } else toast(j.error || "切换失败");
};

// 角色快切
chipPersona.onclick = () => {
  personaMeta.textContent = personas.length
    ? "角色只改怎么说、按什么流程干，不动模型、不动工具组。切了下一句生效。"
    : "还没拿到角色清单（连接断了？）";
  personaPick.innerHTML = personas.map(p =>
    `<button data-k="${esc(p.key)}" class="${p.key === personaKey ? "on" : ""}">` +
    `${esc(p.name)}${p.hint ? `<span class="meta"> · ${esc(p.hint)}</span>` : ""}</button>`).join("");
  personaPick.querySelectorAll("button").forEach(b => {
    b.onclick = async () => {
      const r = await postJSON("/api/persona", { key: b.dataset.k });
      const j = await r.json().catch(() => ({}));
      if (j.ok) {
        applyPersona(j.persona);
        toggleDrawer(personaSheet, false);
        toast("角色已切到 " + (j.name || "这档"));
      } else toast(j.error || "切换失败");
    };
  });
  toggleDrawer(personaSheet);
};

// 本机启动器：手机叫醒电脑那边的模型。探活由电脑那侧做——
// 手机上的 127.0.0.1 是手机自己，这儿只管把请求递过去。
const LAUNCH_STATE = { ok: "在线", loading: "正在起", down: "没起", error: "应答不对",
                       other: "跑的是别的档" };
function launchText(l) {
  if (!l.probe) return "没配探活";
  const t = LAUNCH_STATE[l.state] || "看不出来";
  if (l.state === "loading") return l.detail || t;   // 秒数由电脑那侧算好（「正在起，已 N 秒」）
  return l.detail && l.state !== "ok" ? t + " · " + l.detail : t;
}
function renderLaunchers(list) {
  launchList.innerHTML = "";
  if (!list || !list.length) {
    launchList.innerHTML = `<div class="meta">电脑上还没登记启动器（在电脑「设置·插件」里加）</div>`;
    return;
  }
  list.forEach(l => {
    const item = document.createElement("div");
    item.className = "auto-item";
    item.dataset.path = l.path;          // 「正在起」的进度要按路径找回这一行
    item.dataset.state = l.state || "";  // 有「正在起」的，下面会自动再问一次
    const main = document.createElement("div");
    main.className = "ai-main";
    main.innerHTML = `<div class="ai-t">${esc(l.label)}</div>` +
      `<div class="ai-s">${esc(launchText(l))}</div>`;
    const go = document.createElement("button");
    go.className = "act ai-go";
    go.textContent = "启动";
    go.onclick = () => fireLauncher(l, main, go);
    const stop = document.createElement("button");
    const idled = !l.canClose && l.state === "down";   // 端点连不上又没账：它就没在跑
    stop.className = "act ai-go ai-close"
      + ((l.canClose || l.state === "ok" || l.state === "other") ? "" : " dim");   // 端点在线/被别人占着，都能按端口关
    stop.textContent = idled ? "已停" : "关闭";
    stop.title = idled ? "端点连不上，它没在跑"
                       : (l.canClose ? "关掉这次启动的进程（含子进程）"
                                     : "账上没有记录，按这条的探活端口去找它并关掉");
    stop.onclick = () => closeLauncher(l, stop);
    item.appendChild(main); item.appendChild(stop); item.appendChild(go);
    launchList.appendChild(item);
  });
}
async function loadLaunchers(silent) {
  const q = TOKEN ? "?token=" + encodeURIComponent(TOKEN) : "";
  try {
    const r = await fetch("/api/launchers" + q);
    if (r.status === 401) { if (!silent) toast("令牌失效，回电脑重扫码"); return null; }
    const j = await r.json();
    renderLaunchers(j.launchers || []);
    scheduleLoading();
    return j.launchers || [];
  } catch (_) {
    if (!silent) toast("读不到启动器清单（连接断了？）");
    return null;
  }
}
// 有的条目正「在起」：自动再问一次，直到它有个结果。谁看都一样——
// 不是点过启动的那个人也能看到进度，切走再回来同样接得上。
let loadingTick = null;
function scheduleLoading() {
  if (loadingTick) { clearTimeout(loadingTick); loadingTick = null; }
  if (launchWatch) return;             // 自己点的那个已经在盯，别叠一份
  if (!launchList.querySelector('.auto-item[data-state="loading"]')) return;
  loadingTick = setTimeout(() => { loadingTick = null; loadLaunchers(true); }, 2500);
}
// ── 点「启动」之后：一直盯着，端口真应答了才算好 ──
// 以前这里只 toast 一句就撒手，页面靠 4 秒一度的轮询自己变色。躺在床上的人
// 根本盯不住那 8 秒（Q4_K_M 要 60 秒），点完就切过去，正好撞在端口还空着的窗口上，
// 看到的就是「连不上」。所以改成：按钮变计时器、锁住，探到真就绪再自动切到这一档。
let launchWatch = null, launchTimer = null;

function fireLauncher(l, main, btn) {
  if (l.state === "loading") {       // 正在起：再点就是把它杀掉重来，白等
    toast((l.label || "这一条") + " 正在起，再点会把正在加载的杀掉重来，等它");
    return;
  }
  btn.disabled = true;
  btn.textContent = "起…";        // 起完要拍一次进程表记账，别让它静悄悄卡在那
  const cold = l.cold || (l.expect ? 8 : 15);   // 冷启动多久，按档由电脑那侧给
  postJSON("/api/launcher/fire", { path: l.path }).then(async r => {
    const j = await r.json().catch(() => ({}));
    if (!j.ok) {
      btn.disabled = false;
      btn.textContent = "启动";
      toast(j.error || "起不来");
      return;
    }
    if (j.state === "ok") {                   // 已经在应答，不用等
      btn.disabled = false;
      btn.textContent = "启动";
      toast((l.label || "") + " 已就绪");
      loadLaunchers(true);
      adoptProvider(l);
      return;
    }
    toast(j.message || "交给电脑起了，起好了我叫你");
    watchLauncher(l, cold);
  });
}

function finishWatch() {
  launchWatch = null;
  if (launchTimer) { clearInterval(launchTimer); launchTimer = null; }
  loadLaunchers(true);
}

function paintWatch() {
  const w = launchWatch;
  if (!w) return;
  const sec = Math.max(0, Math.round((Date.now() - w.t0) / 1000));
  const item = Array.from(launchList.children).find(x => x.dataset.path === w.path);
  if (!item) return;
  const go = item.querySelector(".ai-go:not(.ai-close)");
  if (go) { go.disabled = true; go.textContent = "起 " + sec + "s…"; }
  const s = item.querySelector(".ai-s");
  if (s) s.textContent = "正在起，已 " + sec + " 秒" +
    (w.cold ? "（这档冷启动约 " + w.cold + " 秒）" : "");
}

function watchLauncher(l, cold) {
  launchWatch = {
    path: l.path, label: l.label || "", provider: l.provider || "", cold: cold || 0,
    t0: Date.now(),
    deadline: Date.now() + ((cold || 15) * 2500 + 30000),   // 冷启动的 2.5 倍，再留半分钟
  };
  if (launchTimer) clearInterval(launchTimer);
  launchTimer = setInterval(paintWatch, 1000);
  paintWatch();
  tickLauncher();
}

function tickLauncher() {
  const w = launchWatch;
  if (!w) return;
  setTimeout(async () => {
    if (!launchWatch || launchWatch.path !== w.path) return;
    if (Date.now() > w.deadline) {
      finishWatch();
      toast((w.label || "它") + " 还没起来——看一眼电脑上 llama.cpp\\logs 里的日志");
      return;
    }
    const list = await loadLaunchers(true);
    const hit = (list || []).find(x => x.path === w.path);
    if (hit && hit.state === "ok") {
      finishWatch();
      const same = !w.provider || (settings && settings.provider === w.provider);
      toast((w.label || "") + " 已就绪" + (same ? "" : "，正在切过去"));
      if (!same) adoptProvider({ provider: w.provider });
      return;
    }
    paintWatch();
    tickLauncher();                   // 2 秒一问：够快看清就绪，也不至于把壳压住
  }, 2000);
}

// 起好了就把当前服务商切到这一条（点启动的人就是要用它）
async function adoptProvider(hit) {
  const want = (hit && hit.provider) || "";
  if (!want) return;
  if (settings && settings.provider === want) return;
  try {
    const r = await postJSON("/api/switch-provider", { name: want });
    const j = await r.json().catch(() => ({}));
    if (j.ok) {
      if (j.settings) applySettings(j.settings);
      toast("已经切到 " + want);
    } else {
      toast("模型起好了，但这轮还在跑，没切过去" + (j.error ? "：" + j.error : ""));
    }
  } catch (_) {
    // 切不过去不影响模型已经起来，不拿这个打扰人
  }
}

async function closeLauncher(l, btn) {
  if (!l.canClose && l.state === "down") {
    toast("它没在跑，不用关");        // 端点连不上、账上又空：确实没有东西可关
    return;
  }
  btn.disabled = true;
  btn.textContent = "关…";
  try {
    const r = await postJSON("/api/launcher/close", { path: l.path });
    const j = await r.json().catch(() => ({}));
    if (!j.ok) { toast(j.error || "关不掉"); return; }
    toast(j.message || "已关掉");
    if (launchWatch && launchWatch.path === l.path) finishWatch();   // 别关完了还追问「就绪没」
    else loadLaunchers(true);
  } finally {
    btn.disabled = false;
    btn.textContent = "关闭";
  }
}
launchReload.onclick = () => { toast("正在探活…"); loadLaunchers(false); };

selProvider.onchange = () => {
  probedModels = [];                     // 换服务商，上一次探的清单作废
  if (probeMeta) probeMeta.textContent = "";
  fillProviderForm(selProvider.value);
};
// 问一句 GET /models（在电脑那侧发请求），把线上清单捞回下拉里
probeBtn.onclick = async () => {
  if (!inBase.value.trim()) { probeMeta.textContent = "先填接口地址，再去问"; return; }
  probeBtn.disabled = true;
  probeBtn.textContent = "正在问…";
  probeMeta.textContent = "";
  try {
    const r = await postJSON("/api/models/probe", {
      provider: selProvider.value,
      base_url: inBase.value.trim(),
      api_key: inKey.value
    });
    const j = await r.json().catch(() => ({}));
    if (!j.ok) { probeMeta.textContent = j.error || "问不到清单"; return; }
    probedModels = j.merged || j.names || [];
    modelList.innerHTML = probedModels.map(m => `<option value="${esc(m)}">`).join("");
    const added = (j.added || []).length;
    probeMeta.textContent = `问到了 ${j.names.length} 个` +
      (added ? `，其中 ${added} 个是新面孔` : "，都在清单里") +
      `；点「保存」才入库。`;
    if (!inModel.value.trim() && j.names[0]) inModel.value = j.names[0];
  } catch (e) {
    probeMeta.textContent = "问的时候断了，再点一次";
  } finally {
    probeBtn.disabled = false;
    probeBtn.textContent = "探测线上模型";
  }
};
selSpeak.value = autoRead ? "auto" : "off";
selSpeak.onchange = () => {
  autoRead = selSpeak.value === "auto";
  localStorage.setItem("autoRead", autoRead ? "auto" : "off");
  if (!autoRead) Speaker.stop();
};
function collectDraft() {
  return {
    provider: selProvider.value,
    model: inModel.value.trim(),
    base_url: inBase.value.trim(),
    api_key: inKey.value,
    temperature: inTemp.value === "" ? null : Number(inTemp.value),
    request_timeout: inTimeout.value === "" ? null : Number(inTimeout.value),
    thinking: selThink.value,
    models: probedModels          // 探过才带；空数组时后端沿用原清单
  };
}
btnSave.onclick = async () => {
  const r = await postJSON("/api/settings/save", collectDraft());
  const j = await r.json().catch(() => ({}));
  if (j.ok && j.settings) {
    applySettings(j.settings);
    toggleDrawer(settingsBox, false);
    toast("已保存");
  } else {
    setErr.textContent = j.error || "保存失败";
  }
};
btnCancel.onclick = () => {
  if (settings) applySettings(settings);
  setErr.textContent = "";
  toggleDrawer(settingsBox, false);
};
newSessionBtn.onclick = async () => {
  Speaker.stop();
  const r = await postJSON("/api/new-session", {});
  const j = await r.json().catch(() => ({}));
  if (j.ok) {
    currentSid = j.session.id;
    lastSessions = j.sessions || [];
    setTitle(j.session);
    renderHistory(j.history || []);
    renderSessions(j.sessions, currentSid);
    if (j.persona) applyPersona(j.persona);   // 新会话按全局那一档开
    setBusy(false);
    toggleDrawer(sessionsBox, false);
  } else {
    toast(j.error || "开新对话失败");
  }
};

async function loadState() {
  const q = TOKEN ? "?token=" + encodeURIComponent(TOKEN) : "";
  const r = await fetch("/api/state" + q);
  if (r.status === 401) { addDiv("err", "令牌不对或已失效"); return; }
  const s = await r.json();
  currentSid = s.session ? s.session.id : "";
  lastSessions = s.sessions || [];
  personas = s.personas || [];
  setTitle(s.session);
  renderHistory(s.history);
  renderSessions(lastSessions, currentSid);
  if (s.settings) applySettings(s.settings);
  setBusy(!!s.busy);
}
function connect() {
  const es = new EventSource("/events" + (TOKEN ? "?token=" + encodeURIComponent(TOKEN) : ""));
  es.onopen = () => { dot.classList.remove("off"); if (!busy) statEl.textContent = "已连接"; };
  es.onmessage = (e) => {
    try { handle(JSON.parse(e.data)); } catch (_) {}
  };
  es.onerror = () => {
    dot.classList.add("off");
    statEl.textContent = "连接断开，重连中…";
  };
}
loadState().then(() => { refreshAuto(true); connect(); });
</script>
</body>
</html>
"""
