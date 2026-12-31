/* 手机端 v2 的 Markdown：够用就好，不做完整解析。
   口径与老页（static/page.py 里那套）完全一致——
   先 esc 再 inline（只放行白名单标签），代码块原文进 <pre>，
   表格/引用/列表/标题/分隔线各认一种写法。只依赖 document。 */
(function () {
  "use strict";

  const CODE_RAW = Object.create(null);
  let codeSeq = 0;

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function inlineMd(s) {
    s = s.replace(/`([^`\n]+)`/g, function (m, c) { return "<code>" + c + "</code>"; });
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
    return '<div class="code"><div class="code-bar"><span>' + esc(lang || "代码") + "</span>" +
      '<button class="code-copy" data-code="' + id + '">复制</button></div>' +
      "<pre><code>" + code + "</code></pre></div>";
  }

  function md(src) {
    const lines = String(src == null ? "" : src).replace(/\r/g, "").split("\n");
    let html = "", i = 0, para = [];
    const flush = function () {
      if (para.length) { html += "<p>" + para.map(inlineMd).join("<br>") + "</p>"; para = []; }
    };
    while (i < lines.length) {
      const ln = lines[i];
      if (/^```/.test(ln)) {
        flush();
        const lang = ln.slice(3).trim();
        const buf = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i])) { buf.push(lines[i]); i++; }
        i++;
        html += codeBlock(esc(buf.join("\n")), lang);
        continue;
      }
      const h = /^(#{1,6})\s+(.*)$/.exec(ln);
      if (h) {
        flush();
        const lv = Math.min(6, h[1].length);
        html += "<h" + lv + ">" + inlineMd(esc(h[2])) + "</h" + lv + ">";
        i++;
        continue;
      }
      if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(ln)) { flush(); html += "<hr>"; i++; continue; }
      if (/^\s*[-*+]\s+/.test(ln)) {
        flush();
        const items = [];
        while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
          items.push(inlineMd(esc(lines[i].replace(/^\s*[-*+]\s+/, ""))));
          i++;
        }
        html += "<ul>" + items.map(function (t) { return "<li>" + t + "</li>"; }).join("") + "</ul>";
        continue;
      }
      if (/^\s*\d+[.)]\s+/.test(ln)) {
        flush();
        const items = [];
        while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
          items.push(inlineMd(esc(lines[i].replace(/^\s*\d+[.)]\s+/, ""))));
          i++;
        }
        html += "<ol>" + items.map(function (t) { return "<li>" + t + "</li>"; }).join("") + "</ol>";
        continue;
      }
      if (/^\s*>\s?/.test(ln)) {
        flush();
        const buf = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          buf.push(inlineMd(esc(lines[i].replace(/^\s*>\s?/, ""))));
          i++;
        }
        html += "<blockquote>" + buf.join("<br>") + "</blockquote>";
        continue;
      }
      if (/^\s*\|.*\|\s*$/.test(ln)) {
        flush();
        const rows = [];
        while (i < lines.length && /^\s*\|/.test(lines[i])) { rows.push(lines[i]); i++; }
        const cells = function (r) {
          return r.replace(/^\s*\|/, "").replace(/\|\s*$/, "").split("|")
            .map(function (c) { return c.trim(); });
        };
        const body = rows.filter(function (r) { return !/^\s*\|[\s:\-|]+\|\s*$/.test(r); });
        if (body.length) {
          let t = "<table><thead><tr>" +
            cells(body[0]).map(function (c) { return "<th>" + inlineMd(esc(c)) + "</th>"; }).join("") +
            "</tr></thead><tbody>";
          body.slice(1).forEach(function (r) {
            t += "<tr>" + cells(r).map(function (c) {
              return "<td>" + inlineMd(esc(c)) + "</td>";
            }).join("") + "</tr>";
          });
          html += t + "</tbody></table>";
        } else {
          html += "<p>" + rows.map(function (r) { return inlineMd(esc(r)); }).join("<br>") + "</p>";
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

  function copy(t) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(t).then(function () { return true; },
        function () { return fallback(t); });
    }
    return Promise.resolve(fallback(t));
  }

  function fallback(t) {
    const ta = document.createElement("textarea");
    ta.value = t;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }

  /* 代码块复制：事件委托，一个容器绑一次。say 是外部的 toast。 */
  function bindCopy(root, say) {
    root.addEventListener("click", function (e) {
      const btn = e.target.closest ? e.target.closest(".code-copy") : null;
      if (!btn) return;
      const code = CODE_RAW[btn.dataset.code] || "";
      copy(code).then(function (ok) {
        if (say) say(ok ? "已复制代码" : "复制失败");
      });
    });
  }

  window.MD = { md: md, esc: esc, copy: copy, bindCopy: bindCopy };
})();
