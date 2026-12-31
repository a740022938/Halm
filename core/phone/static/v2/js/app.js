/* 手机端 v2 骨架：外观三档、键盘高度、Tab 切换、态势带、连接状态。
   这一片（S9-1）只负责「壳」：能打开、能切页、能选外观、能看到电脑在忙什么。
   消息流、任务、产物在 S9-2/S9-3 接进来。 */
(function () {
  "use strict";

  // ── 外观：三档（跟随系统 / 暗色 / 浅色）────────────────────
  const THEME_KEY = "phone_theme";
  const MQ = window.matchMedia("(prefers-color-scheme: dark)");

  function themePref() {
    const v = localStorage.getItem(THEME_KEY);
    return (v === "dark" || v === "light") ? v : "auto";
  }

  function applyTheme(pref, save) {
    const v = (pref === "dark" || pref === "light") ? pref : "auto";
    document.documentElement.dataset.theme = v;
    if (save) {
      try { localStorage.setItem(THEME_KEY, v); } catch (e) { /* 隐私模式下就只活这一次 */ }
    }
    document.querySelectorAll("[data-pref]").forEach(function (b) {
      b.classList.toggle("on", b.dataset.pref === v);
    });
    const note = document.getElementById("themeNote");
    if (note) {
      note.textContent = v === "auto"
        ? (MQ.matches ? "正跟随系统（现在系统是暗色）" : "正跟随系统（现在系统是浅色）")
        : (v === "dark" ? "已锁定暗色" : "已锁定浅色");
    }
    // 安卓状态栏跟着走，别在深色页顶一条白
    const meta = document.getElementById("themeMeta");
    if (meta) {
      const bg = getComputedStyle(document.documentElement)
        .getPropertyValue("--c-bg").trim();
      if (bg) meta.setAttribute("content", bg);
    }
  }

  // ── 键盘：高度跟着「看得见的那块」走 ───────────────────────
  function bindViewport() {
    const vv = window.visualViewport;
    if (!vv) return;
    const fix = function () {
      document.documentElement.style.setProperty("--vvh", vv.height + "px");
    };
    vv.addEventListener("resize", fix);
    vv.addEventListener("scroll", fix);
    fix();
  }

  // ── toast ─────────────────────────────────────────────────
  let toastTimer = 0;
  function toast(text) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = text;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, 1800);
  }

  // ── Tab 切换 ───────────────────────────────────────────────
  function showTab(name) {
    document.querySelectorAll(".view").forEach(function (v) {
      v.hidden = v.dataset.view !== name;
    });
    document.querySelectorAll(".tab").forEach(function (t) {
      t.classList.toggle("on", t.dataset.tab === name);
    });
  }

  // ── 态势带 ─────────────────────────────────────────────────
  function bindStrip() {
    const strip = document.getElementById("strip");
    const body = document.getElementById("stripBody");
    if (!strip || !body) return;
    strip.addEventListener("click", function () {
      const open = strip.getAttribute("aria-expanded") === "true";
      strip.setAttribute("aria-expanded", String(!open));
      body.hidden = open;
    });
  }

  // ── 连接状态与态势数字 ─────────────────────────────────────
  function setDot(kind, text) {
    const dot = document.getElementById("dot");
    const stat = document.getElementById("stat");
    if (dot) {
      dot.classList.toggle("on", kind === "on");
      dot.classList.toggle("err", kind === "err");
    }
    if (stat && text) stat.textContent = text;
  }

  function paintState(s) {
    const wait = Number(s && s.pending_count) || 0;
    const run = Number(s && s.running_count) || 0;
    const waitEl = document.getElementById("stripWait");
    const runEl = document.getElementById("stripRun");
    const pdot = document.getElementById("pdot");
    if (waitEl) waitEl.textContent = wait + " 件待你批";
    if (runEl) runEl.textContent = run + " 个在跑";
    if (pdot) pdot.classList.toggle("zero", !wait);
    const host = document.getElementById("hostNote");
    if (host) {
      const s2 = (s && s.settings) || {};
      const bits = [];
      if (s2.provider) bits.push(s2.provider);
      if (s2.model) bits.push(s2.model);
      if (s2.base_url) bits.push(s2.base_url);
      host.textContent = bits.length ? bits.join(" · ") : "还没读到";
    }
  }

  let refreshing = false;
  let refreshAgain = false;

  async function refreshState() {
    if (refreshing) { refreshAgain = true; return; }
    refreshing = true;
    try {
      const s = await API.get("/api/state");
      setDot("on", "已连接");
      paintState(s);
    } catch (e) {
      setDot("err", e && e.message ? e.message : "连不上");
    } finally {
      refreshing = false;
      if (refreshAgain) { refreshAgain = false; refreshState(); }
    }
  }

  // 事件一来就刷新，但别把电脑问爆：300ms 合并一次
  let bounce = 0;
  function scheduleRefresh() {
    clearTimeout(bounce);
    bounce = setTimeout(refreshState, 300);
  }

  // ── 启动 ───────────────────────────────────────────────────
  function boot() {
    applyTheme(themePref(), false);
    bindViewport();
    bindStrip();
    showTab("chat");

    MQ.addEventListener("change", function () {
      if (themePref() === "auto") applyTheme("auto", false);
    });

    document.querySelectorAll("[data-pref]").forEach(function (b) {
      b.addEventListener("click", function () {
        applyTheme(b.dataset.pref, true);
        toast("外观已切到「" + b.textContent.trim() + "」");
      });
    });

    document.querySelectorAll(".tab").forEach(function (t) {
      t.addEventListener("click", function () { showTab(t.dataset.tab); });
    });

    const send = document.getElementById("send");
    if (send) {
      send.addEventListener("click", function () {
        toast("发送链路在下一片接进来（这一片只到骨架）");
      });
    }
    const attach = document.getElementById("attach");
    if (attach) {
      attach.addEventListener("click", function () {
        toast("发图在下一片接进来");
      });
    }

    refreshState();
    API.sse(function () { scheduleRefresh(); }, function (alive) {
      if (alive) { setDot("on", "已连接"); scheduleRefresh(); }
      else { setDot("err", "重连中…"); }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
