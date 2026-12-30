/* AgenticIDE Octopus board. Read only: GET requests only, all data rendered with textContent. */
(function () {
  "use strict";

  var COLUMNS = ["requested", "running", "needs_you", "in_review", "ready", "done"];
  var LABELS = {
    requested: "Requested",
    running: "Running",
    needs_you: "Needs you",
    in_review: "In review",
    ready: "Ready",
    done: "Done"
  };
  var EMPTY = {
    requested: "Nothing requested. Create a ticket with: python -m maestro new \"title\"",
    running: "No agent is building right now.",
    needs_you: "Nothing is waiting on you.",
    in_review: "No work waiting for review.",
    ready: "Nothing reviewed and ready yet.",
    done: "Nothing finished yet."
  };
  var KNOWN_ENGINES = ["claude", "codex", "gemini", "demo"];
  var REFRESH_MS = 15000;
  var THEMES = ["auto", "light", "dark"];

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = String(text); }
    return node;
  }

  function str(value) {
    return typeof value === "string" ? value : (value === null || value === undefined ? "" : String(value));
  }

  function engineKey(name) {
    var lower = str(name).toLowerCase();
    for (var i = 0; i < KNOWN_ENGINES.length; i++) {
      if (lower.indexOf(KNOWN_ENGINES[i]) !== -1) { return KNOWN_ENGINES[i]; }
    }
    return "other";
  }

  function engineTag(name, prefix) {
    var span = el("span", "engine");
    span.setAttribute("data-engine", engineKey(name));
    span.textContent = (prefix ? prefix + " " : "") + (str(name) || "unassigned");
    return span;
  }

  function relTime(iso) {
    if (!iso) { return ""; }
    var t = Date.parse(iso);
    if (isNaN(t)) { return ""; }
    var secs = Math.round((Date.now() - t) / 1000);
    if (secs < 0) { secs = 0; }
    if (secs < 60) { return "just now"; }
    if (secs < 3600) { return Math.floor(secs / 60) + " min ago"; }
    if (secs < 86400) { return Math.floor(secs / 3600) + " h ago"; }
    return Math.floor(secs / 86400) + " d ago";
  }

  function clear(node) {
    while (node.firstChild) { node.removeChild(node.firstChild); }
  }

  function getJSON(url) {
    return fetch(url, { method: "GET", credentials: "same-origin", cache: "no-store", headers: { "Accept": "application/json" } })
      .then(function (res) {
        if (!res.ok) { throw new Error(url + " answered " + res.status); }
        return res.json();
      });
  }

  /* ---------- board ---------- */

  function renderCard(card) {
    var li = el("li", "card");
    li.setAttribute("data-engine", engineKey(card.engine));
    var article = el("article");
    article.setAttribute("aria-label", str(card.title) || str(card.id));
    li.appendChild(article);

    article.appendChild(el("h3", null, str(card.title) || "(untitled)"));

    var meta = el("div", "meta");
    if (card.id) { meta.appendChild(el("span", "mono", "#" + str(card.id))); }
    if (card.project) { meta.appendChild(el("span", null, str(card.project))); }
    if (card.kind) { meta.appendChild(el("span", null, str(card.kind))); }
    var when = relTime(card.updated_at);
    if (when) {
      var time = el("time", null, when);
      time.setAttribute("datetime", str(card.updated_at));
      meta.appendChild(time);
    }
    article.appendChild(meta);

    var flags = el("div", "flags");
    // Who actually built and reviewed wins; the router suggestion is labelled as such.
    if (card.built_by) {
      flags.appendChild(engineTag(card.built_by, "built by"));
    } else {
      flags.appendChild(engineTag(card.engine, "suggested build"));
    }
    if (card.reviewed_by) {
      flags.appendChild(engineTag(card.reviewed_by, "reviewed by"));
    } else if (card.reviewer) {
      flags.appendChild(engineTag(card.reviewer, "suggested review"));
    }
    if (card.sha) { flags.appendChild(el("span", "chip mono", str(card.sha).slice(0, 8))); }
    var column = str(card.column) || str(card.status);
    var ok = card.review_ok === true;
    if (column === "in_review" || column === "ready" || column === "done") {
      flags.appendChild(el("span", "chip " + (ok ? "ok" : "warn"), ok ? "review ok" : "review pending"));
    }
    var deps = Array.isArray(card.depends_on) ? card.depends_on : [];
    var blocked = Array.isArray(card.blocked_by) ? card.blocked_by : [];
    if (blocked.length) {
      flags.appendChild(el("span", "chip bad", "blocked by " + blocked.map(str).join(", ")));
    } else if (deps.length) {
      flags.appendChild(el("span", "chip", "depends on " + deps.map(str).join(", ")));
    }
    article.appendChild(flags);

    if (!ok && card.review_reason && (column === "in_review" || column === "ready" || column === "done")) {
      article.appendChild(el("p", "reason", "Not ready: " + str(card.review_reason)));
    }
    if (card.note) { article.appendChild(el("p", "note", str(card.note))); }
    return li;
  }

  function renderBoard(data) {
    var board = document.getElementById("board");
    clear(board);
    var columns = (data && typeof data.columns === "object" && data.columns) ? data.columns : {};
    var total = 0;
    var summary = [];
    COLUMNS.forEach(function (status) {
      var cards = Array.isArray(columns[status]) ? columns[status] : [];
      total += cards.length;
      var section = el("section", "column");
      section.setAttribute("data-status", status);
      var headId = "col-" + status;
      section.setAttribute("aria-labelledby", headId);
      var head = el("div", "column-head");
      var h2 = el("h2", null, LABELS[status]);
      h2.id = headId;
      head.appendChild(h2);
      summary.push({ status: status, count: cards.length });
      var count = el("span", "count", cards.length);
      count.setAttribute("aria-label", cards.length + (cards.length === 1 ? " card" : " cards"));
      head.appendChild(count);
      section.appendChild(head);
      if (cards.length === 0) {
        section.appendChild(el("p", "empty", EMPTY[status]));
      } else {
        var ul = el("ul", "cards");
        cards.forEach(function (card) {
          if (card && typeof card === "object") { ul.appendChild(renderCard(card)); }
        });
        section.appendChild(ul);
      }
      board.appendChild(section);
    });
    board.setAttribute("aria-label", "Kanban board, " + total + (total === 1 ? " ticket" : " tickets"));
    renderSummary(summary);
  }

  /* Count strip: on a phone it jumps to a column, on desktop it is a quick overview. */
  function renderSummary(items) {
    var nav = document.getElementById("summary");
    if (!nav) { return; }
    clear(nav);
    items.forEach(function (item) {
      var btn = el("button", "summary-item", LABELS[item.status] + " " + item.count);
      btn.type = "button";
      btn.setAttribute("data-status", item.status);
      btn.addEventListener("click", function () {
        setView("board");
        var target = document.querySelector('.column[data-status="' + item.status + '"]');
        if (target && target.scrollIntoView) { target.scrollIntoView({ block: "nearest", inline: "start" }); }
      });
      nav.appendChild(btn);
    });
  }

  /* ---------- sessions ---------- */

  function renderSessions(data) {
    var list = document.getElementById("sessions-list");
    var empty = document.getElementById("sessions-empty");
    var sessions = (data && Array.isArray(data.sessions)) ? data.sessions : [];
    clear(list);
    document.getElementById("sessions-count").textContent = String(sessions.length);
    empty.hidden = sessions.length !== 0;
    sessions.forEach(function (s) {
      if (!s || typeof s !== "object") { return; }
      var li = el("li", "session");
      li.appendChild(el("span", "name", str(s.name) || str(s.id) || "(unnamed)"));
      var state = str(s.state) || "unknown";
      var badge = el("span", "state", state);
      badge.setAttribute("data-state", state);
      li.appendChild(badge);
      var sub = el("div", "sub");
      sub.appendChild(engineTag(s.engine));
      if (s.cwd_name) { sub.appendChild(el("span", "mono", str(s.cwd_name))); }
      var when = relTime(s.updated_at);
      if (when) { sub.appendChild(el("span", null, when)); }
      li.appendChild(sub);
      list.appendChild(li);
    });
  }

  /* ---------- problems and status ---------- */

  function renderProblems(items) {
    var box = document.getElementById("problems");
    var list = document.getElementById("problems-list");
    clear(list);
    var seen = {};
    var unique = [];
    items.forEach(function (p) {
      var text = str(p);
      if (text && !seen[text]) { seen[text] = true; unique.push(text); }
    });
    unique.forEach(function (text) { list.appendChild(el("li", null, text)); });
    document.getElementById("problems-summary").textContent =
      unique.length + (unique.length === 1 ? " problem" : " problems") + " while reading state";
    box.hidden = unique.length === 0;
  }

  var lastOk = null;
  function setUpdated(allOk) {
    var node = document.getElementById("updated");
    if (allOk) {
      lastOk = new Date();
      node.textContent = "Updated " + lastOk.toLocaleTimeString();
      node.className = "muted";
    } else {
      node.textContent = lastOk ? "Stale since " + lastOk.toLocaleTimeString() : "Not loaded";
      node.className = "stale";
    }
  }

  var loading = false;
  function refresh() {
    if (loading) { return; }
    loading = true;
    var problems = [];
    var failed = false;
    var boardReq = getJSON("/api/board").then(function (data) {
      renderBoard(data);
      if (data && Array.isArray(data.problems)) { problems = problems.concat(data.problems); }
    }).catch(function (err) {
      failed = true;
      problems.push("board: " + err.message);
      var board = document.getElementById("board");
      if (!board.querySelector(".column")) {
        clear(board);
        board.appendChild(el("p", "empty", "Could not load the board. Is the server still running?"));
      }
    });
    var sessReq = getJSON("/api/sessions").then(function (data) {
      renderSessions(data);
      if (data && Array.isArray(data.problems)) { problems = problems.concat(data.problems); }
    }).catch(function (err) {
      failed = true;
      problems.push("sessions: " + err.message);
    });
    Promise.all([boardReq, sessReq]).then(function () {
      renderProblems(problems);
      setUpdated(!failed);
      loading = false;
    });
  }

  /* ---------- theme ---------- */

  function readTheme() {
    try {
      var t = window.localStorage.getItem("maestro-theme");
      return THEMES.indexOf(t) !== -1 ? t : "auto";
    } catch (e) { return "auto"; }
  }

  function applyTheme(theme) {
    var root = document.documentElement;
    if (theme === "auto") { root.removeAttribute("data-theme"); } else { root.setAttribute("data-theme", theme); }
    var btn = document.getElementById("theme");
    btn.textContent = "Theme: " + theme;
    btn.setAttribute("aria-pressed", theme === "auto" ? "false" : "true");
    btn.setAttribute("aria-label", "Color theme is " + theme + ". Activate to change.");
  }

  function cycleTheme() {
    var next = THEMES[(THEMES.indexOf(readTheme()) + 1) % THEMES.length];
    try { window.localStorage.setItem("maestro-theme", next); } catch (e) { /* storage off */ }
    applyTheme(next);
  }

  /* ---------- views (phone tabs) ---------- */

  function setView(view) {
    document.body.setAttribute("data-view", view);
    document.getElementById("tab-board").setAttribute("aria-pressed", view === "board" ? "true" : "false");
    document.getElementById("tab-sessions").setAttribute("aria-pressed", view === "sessions" ? "true" : "false");
  }

  function loadVersion() {
    getJSON("/api/version").then(function (v) {
      if (v && v.version) { document.getElementById("version").textContent = "AgenticIDE Octopus " + str(v.version); }
    }).catch(function () { /* footer keeps its default */ });
  }

  document.addEventListener("DOMContentLoaded", function () {
    applyTheme(readTheme());
    setView("board");
    document.getElementById("theme").addEventListener("click", cycleTheme);
    document.getElementById("refresh").addEventListener("click", refresh);
    document.getElementById("tab-board").addEventListener("click", function () { setView("board"); });
    document.getElementById("tab-sessions").addEventListener("click", function () { setView("sessions"); });
    document.getElementById("toggle-sessions").addEventListener("click", function () {
      var collapsed = document.body.getAttribute("data-sessions") === "collapsed";
      document.body.setAttribute("data-sessions", collapsed ? "open" : "collapsed");
      this.setAttribute("aria-expanded", collapsed ? "true" : "false");
      this.textContent = collapsed ? "Hide sessions" : "Show sessions";
    });
    loadVersion();
    refresh();
    window.setInterval(function () {
      if (!document.hidden) { refresh(); }
    }, REFRESH_MS);
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) { refresh(); }
    });
  });
})();
