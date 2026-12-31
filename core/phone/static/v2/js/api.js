/* 手机端 v2 的请求层：凭据、错误、SSE 一处解决。
   凭据走 cookie（第一次带 ?token= 进来时服务端已经换成 cookie 并跳到干净地址），
   所以这里不需要自己管 token。 */
(function () {
  "use strict";

  async function req(path, opt) {
    const o = Object.assign({ credentials: "same-origin" }, opt || {});
    const r = await fetch(path, o);
    if (r.status === 401) throw new Error("链接已失效，请回电脑重新扫码");
    const ct = r.headers.get("content-type") || "";
    if (ct.indexOf("application/json") >= 0) {
      const j = await r.json();
      if (j && j.ok === false && j.error) throw new Error(j.error);
      return j;
    }
    return r.text();
  }

  window.API = {
    get: (p) => req(p, { method: "GET" }),
    post: (p, body) => req(p, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    }),
    /* 事件流：onEvent(ev) 收事件，onState(alive) 报连接死活。 */
    sse: function (onEvent, onState) {
      const es = new EventSource("/events");
      es.onopen = function () { if (onState) onState(true); };
      es.onerror = function () { if (onState) onState(false); };
      es.onmessage = function (m) {
        let ev = null;
        try { ev = JSON.parse(m.data); } catch (e) { return; }
        if (onEvent) onEvent(ev);
      };
      return es;
    },
  };
})();
