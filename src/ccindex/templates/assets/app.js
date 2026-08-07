/* Every page here is an empty shell that fetches its JSON:
     index.html   -> index.json, and sessions.json once you search
     s/<id>.html  -> s/<id>.json
   Both share this file and branch on <body data-page>. */
(() => {
  const BODY = document.body;

  // -- helpers --------------------------------------------------------------

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const escRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

  const plural = (n, word) =>
    `${n} ${word}${n === 1 ? "" : /(s|x|z|ch|sh)$/.test(word) ? "es" : "s"}`;

  function fmtDate(iso) {
    const d = new Date(iso);
    if (!iso || isNaN(d)) return "unknown date";
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }

  function fmtTime(iso) {
    const d = new Date(iso);
    if (!iso || isNaN(d)) return "";
    return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  }

  function ago(iso) {
    const d = new Date(iso);
    if (!iso || isNaN(d)) return "";
    const secs = (Date.now() - d.getTime()) / 1000;
    const steps = [[60, "second"], [60, "minute"], [24, "hour"], [7, "day"], [4.35, "week"],
                   [12, "month"], [Infinity, "year"]];
    let value = secs, unit = "second";
    for (const [size, name] of steps) {
      if (Math.abs(value) < size) { unit = name; break; }
      value /= size;
      unit = name;
    }
    const rounded = Math.round(value);
    return rounded <= 0 ? "just now" : `${plural(rounded, unit)} ago`;
  }

  // -- a small markdown subset ---------------------------------------------
  // Everything is HTML-escaped before any formatting is applied, so nothing in
  // a transcript can inject markup into the page.

  function inline(s) {
    return s
      .replace(/`([^`\n]+)`/g, (_, c) => `<code>${c}</code>`)
      .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>")
      .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g,
        '<a href="$2" target="_blank" rel="noopener">$1</a>')
      .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g,
        '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
  }

  function markdown(src) {
    const fences = [];
    let text = String(src ?? "").replace(/```[^\n`]*\n?([\s\S]*?)```/g, (_, code) => {
      fences.push(`<pre><code>${esc(code.replace(/\n+$/, ""))}</code></pre>`);
      return `<FENCE${fences.length - 1}>`;
    });
    text = esc(text);

    const out = [];
    let para = [], list = null;
    const flushPara = () => {
      if (para.length) { out.push(`<p>${inline(para.join(" "))}</p>`); para = []; }
    };
    const flushList = () => { if (list) { out.push(`</${list}>`); list = null; } };

    for (const raw of text.split("\n")) {
      const line = raw.trim();
      let m;
      if (!line) { flushPara(); flushList(); continue; }
      if (/^&lt;FENCE\d+&gt;$/.test(line)) {
        flushPara(); flushList(); out.push(line); continue;
      }
      if ((m = line.match(/^(#{1,6})\s+(.*)$/))) {
        flushPara(); flushList();
        const level = Math.min(m[1].length + 1, 6);
        out.push(`<h${level}>${inline(m[2])}</h${level}>`);
      } else if (/^(-{3,}|\*{3,}|_{3,})$/.test(line)) {
        flushPara(); flushList(); out.push("<hr>");
      } else if ((m = line.match(/^&gt;\s?(.*)$/))) {
        flushPara(); flushList(); out.push(`<blockquote>${inline(m[1])}</blockquote>`);
      } else if ((m = line.match(/^[-*+]\s+(.*)$/))) {
        flushPara();
        if (list !== "ul") { flushList(); out.push("<ul>"); list = "ul"; }
        out.push(`<li>${inline(m[1])}</li>`);
      } else if ((m = line.match(/^\d+[.)]\s+(.*)$/))) {
        flushPara();
        if (list !== "ol") { flushList(); out.push("<ol>"); list = "ol"; }
        out.push(`<li>${inline(m[1])}</li>`);
      } else {
        flushList(); para.push(line);
      }
    }
    flushPara(); flushList();
    return out.join("\n").replace(/&lt;FENCE(\d+)&gt;/g, (_, i) => fences[i]);
  }

  // -- data -----------------------------------------------------------------

  async function load(url) {
    const response = await fetch(url, { cache: "no-cache" });
    if (!response.ok) throw new Error(`${url} → HTTP ${response.status}`);
    return response.json();
  }

  function failure(where, url, error) {
    const offline = location.protocol === "file:";
    where.innerHTML = `<div class="notice">
      <p><strong>Could not load ${esc(url)}</strong></p>
      <p>${esc(error.message)}</p>
      ${offline ? `<p>Browsers refuse to fetch JSON from <code>file://</code>.
        Serve the directory over HTTP instead — <code>ccindex serve</code>,
        or <code>python -m http.server</code> from the output directory.</p>` : ""}
    </div>`;
  }

  /** Every word of a session, for search. Built once, then cached. */
  function haystack(session) {
    if (session._hay === undefined) {
      const parts = [session.title, session.description, session.repo, session.branch];
      for (const message of session.messages || []) {
        for (const block of message.blocks || []) {
          if (block.name) parts.push(block.name);
          if (block.text) parts.push(block.text);
          if (block.input) parts.push(block.input);
        }
      }
      session._raw = parts.filter(Boolean).join("\n");
      session._hay = session._raw.toLowerCase();
    }
    return session._hay;
  }

  function highlight(text, term) {
    if (!term) return esc(text);
    return esc(text).replace(new RegExp(escRe(esc(term)), "gi"), (m) => `<mark>${m}</mark>`);
  }

  /** A window of text around the first hit, plus how many hits there were. */
  function excerpt(session, term) {
    const hay = haystack(session);
    const at = hay.indexOf(term);
    if (at < 0) return null;
    let hits = 0, from = 0;
    while ((from = hay.indexOf(term, from)) >= 0) { hits++; from += term.length; }
    // Offsets come from the lowercased copy; read the text back out of the
    // original so the excerpt keeps its capitals (unless casing changed length).
    const source = session._raw.length === hay.length ? session._raw : hay;
    const start = Math.max(0, at - 60);
    const slice = source.slice(start, at + term.length + 90).replace(/\s+/g, " ").trim();
    return { hits, text: (start > 0 ? "…" : "") + slice + "…" };
  }

  const ICON_SHARED = `<svg class="rowicon" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M8 0a8 8 0 100 16A8 8 0 008 0zM4.5 7.5h7a.5.5 0 010 1h-7a.5.5 0 010-1zm0-2.5h7a.5.5 0 010 1h-7a.5.5 0 010-1zm0 5h4a.5.5 0 010 1h-4a.5.5 0 010-1z"/></svg>`;
  const ICON_PRIVATE = `<svg class="rowicon off" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M4 5V4a4 4 0 118 0v1h.5A1.5 1.5 0 0114 6.5v7A1.5 1.5 0 0112.5 15h-9A1.5 1.5 0 012 13.5v-7A1.5 1.5 0 013.5 5H4zm1.5 0h5V4a2.5 2.5 0 00-5 0v1z"/></svg>`;
  const ICON_SEARCH = `<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M10.7 11.8a6 6 0 111.1-1.1l3.2 3.2a.75.75 0 11-1.1 1.1l-3.2-3.2zM11.5 7a4.5 4.5 0 10-9 0 4.5 4.5 0 009 0z"/></svg>`;

  // -- index page -----------------------------------------------------------

  function indexPage(data) {
    const sessions = data.sessions || [];
    const list = document.getElementById("list");
    const empty = document.getElementById("empty");
    const countEl = document.getElementById("count");
    const query = document.getElementById("q");
    const sort = document.getElementById("sort");
    const status = document.getElementById("status");
    document.querySelector(".searchbox").insertAdjacentHTML("afterbegin", ICON_SEARCH);

    let filter = "all";
    const params = new URLSearchParams(location.search);
    if (params.get("q")) query.value = params.get("q");

    // index.json carries no transcripts. The first search pulls the full
    // archive in behind the list, which by then is already on screen.
    let corpus = null;
    function searchEverything() {
      if (corpus) return corpus;
      status.textContent = "loading transcripts…";
      corpus = load(BODY.dataset.corpus)
        .then((full) => {
          const byId = new Map((full.sessions || []).map((s) => [s.id, s]));
          for (const session of sessions) {
            const complete = byId.get(session.id);
            if (complete) {
              session.messages = complete.messages;
              delete session._hay;
            }
          }
          status.textContent = "";
          render();
        })
        .catch((error) => {
          status.textContent = `transcript search unavailable (${error.message})`;
        });
      return corpus;
    }

    function matches(session, term) {
      if (filter === "shared" && !session.shared) return false;
      if (filter === "private" && session.shared) return false;
      return !term || haystack(session).includes(term);
    }

    const sorters = {
      newest: (a, b) => (b.started_at || "").localeCompare(a.started_at || ""),
      oldest: (a, b) => (a.started_at || "").localeCompare(b.started_at || ""),
      turns: (a, b) => b.turns - a.turns,
      messages: (a, b) => b.message_count - a.message_count,
      title: (a, b) => (a.title || "").localeCompare(b.title || ""),
    };

    function row(session, term) {
      const hit = term ? excerpt(session, term) : null;
      const meta = [
        `<span class="mono">${esc(session.id.replace(/^session_/, "").slice(0, 8))}</span>`,
        `<span class="sep">·</span>`,
        `<span title="${esc(session.started_at)}">${esc(fmtDate(session.started_at))} (${esc(ago(session.started_at))})</span>`,
      ];
      if (session.repo) {
        meta.push(`<span class="sep">·</span><span class="mono">${esc(session.repo)}${
          session.branch ? " @ " + esc(session.branch) : ""}</span>`);
      }
      meta.push(`<span class="sep">·</span><span>${plural(session.turns, "turn")}</span>`);
      if (session.message_count) {
        meta.push(`<span class="sep">·</span><span>${plural(session.message_count, "message")}</span>`);
      }

      const body = hit
        ? `<div class="hit">${plural(hit.hits, "match")} · <span class="mono">${highlight(hit.text, term)}</span></div>`
        : `<div class="snippet">${esc(session.description || "")}</div>`;

      return `<li class="row">
        ${session.shared ? ICON_SHARED : ICON_PRIVATE}
        <div class="rowmain">
          <a class="rowtitle" href="${esc(session.page)}">${highlight(session.title, term)}</a>
          <div class="rowmeta">${meta.join("")}</div>
          ${body}
        </div>
        <div class="rowside">
          ${session.shared
            ? `<a class="pill" href="${esc(session.url)}" target="_blank" rel="noopener">claude.ai ↗</a>`
            : `<span class="pill off">private</span>`}
        </div>
      </li>`;
    }

    function render() {
      const term = query.value.trim().toLowerCase();
      if (term) searchEverything();
      const rows = sessions.filter((s) => matches(s, term)).sort(sorters[sort.value] || sorters.newest);
      list.innerHTML = rows.map((s) => row(s, term)).join("");
      empty.hidden = rows.length > 0;
      countEl.textContent = term || filter !== "all"
        ? `${rows.length} of ${sessions.length} sessions`
        : plural(sessions.length, "session");

      const url = new URL(location.href);
      if (term) url.searchParams.set("q", query.value.trim());
      else url.searchParams.delete("q");
      history.replaceState(null, "", url);
    }

    let timer;
    query.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(render, 90);
    });
    sort.addEventListener("change", render);
    document.querySelectorAll(".segmented button").forEach((button) => {
      button.addEventListener("click", () => {
        filter = button.dataset.filter;
        document.querySelectorAll(".segmented button").forEach((other) =>
          other.setAttribute("aria-pressed", String(other === button)));
        render();
      });
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "/" && document.activeElement !== query) {
        event.preventDefault();
        query.focus();
      }
    });

    render();
  }

  // -- session page ---------------------------------------------------------

  const LABELS = {
    prompt: "You",
    injected: "Injected prompt",
    tool_result: "Tool result",
    reply: "Claude",
  };

  function blockHtml(block) {
    if (block.type === "text") return markdown(block.text);
    if (block.type === "image") return `<p class="clipped">[image]</p>`;
    if (block.type === "thinking") {
      return `<details class="think"><summary>Thinking</summary>
        <div class="msgbody">${markdown(block.text)}</div></details>`;
    }
    if (block.type === "tool_use") {
      return `<details class="tool"><summary><span class="name">${esc(block.name)}</span>
        <span>tool call</span></summary>
        <pre><code>${esc(block.input)}</code></pre>
        ${block.clipped ? `<div class="clipped">${block.clipped.toLocaleString()} more characters not published</div>` : ""}
      </details>`;
    }
    if (block.type === "tool_result") {
      const lines = block.text ? block.text.split("\n").length : 0;
      return `<details class="tool"><summary>
        <span class="name${block.is_error ? " err" : ""}">${block.is_error ? "Error" : "Result"}</span>
        <span>${plural(lines, "line")}</span></summary>
        <pre><code>${esc(block.text)}</code></pre>
        ${block.clipped ? `<div class="clipped">${block.clipped.toLocaleString()} more characters not published</div>` : ""}
      </details>`;
    }
    return "";
  }

  function messageHtml(message) {
    const classes = ["msg", message.role === "user" && message.kind === "prompt" ? "user" : "assistant"];
    if (message.sidechain) classes.push("sidechain");
    const when = message.timestamp
      ? `<span title="${esc(message.timestamp)}">${esc(fmtTime(message.timestamp))}</span>`
      : "";
    return `<article class="${classes.join(" ")}" data-kind="${esc(message.kind)}">
      <div class="msghead">
        <span class="who">${esc(LABELS[message.kind] || message.role)}</span>
        ${message.sidechain ? `<span class="pill off">subagent</span>` : ""}
        <span class="spacer"></span>${when}
      </div>
      <div class="msgbody">${message.blocks.map(blockHtml).join("\n")}</div>
    </article>`;
  }

  function sessionPage(session) {
    const target = document.getElementById("transcript");
    const messages = session.messages || [];
    if (!messages.length) {
      target.innerHTML = `<div class="notice">No transcript was published for this session.
        Either it aged out of the API, or the site was built with <code>--no-transcripts</code>.</div>`;
      return;
    }
    target.innerHTML = messages.map(messageHtml).join("\n");

    const toolbar = document.getElementById("viewer-actions");
    if (toolbar) toolbar.hidden = false;

    const expand = document.getElementById("expand");
    expand?.addEventListener("click", () => {
      const open = expand.dataset.state !== "open";
      target.querySelectorAll("details").forEach((d) => { d.open = open; });
      expand.dataset.state = open ? "open" : "closed";
      expand.textContent = open ? "Collapse tool calls" : "Expand tool calls";
    });

    const toggle = document.getElementById("tools");
    toggle?.addEventListener("click", () => {
      const hidden = toggle.dataset.state !== "hidden";
      target.querySelectorAll('[data-kind="tool_result"]').forEach((el) => { el.hidden = hidden; });
      toggle.dataset.state = hidden ? "hidden" : "shown";
      toggle.textContent = hidden ? "Show tool results" : "Hide tool results";
    });
  }

  // -- boot -----------------------------------------------------------------

  const session = BODY.dataset.page === "session";
  const url = session ? BODY.dataset.transcript : BODY.dataset.index;
  const mount = document.getElementById(session ? "transcript" : "list");
  load(url)
    .then((data) => (session ? sessionPage(data) : indexPage(data)))
    .catch((error) => failure(mount.closest(".panel") || mount, url, error));
})();
