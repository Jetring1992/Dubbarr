(function () {
  "use strict";
  const $ = (s, el) => (el || document).querySelector(s);
  const $$ = (s, el) => Array.from((el || document).querySelectorAll(s));

  function csrf() {
    const m = document.cookie.match(/(?:^|; )dubbarr_csrf=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  function toast(msg, err) {
    let t = $(".toast");
    if (!t) { t = document.createElement("div"); t.className = "toast"; t.setAttribute("role", "status"); document.body.appendChild(t); }
    t.textContent = msg;
    t.classList.toggle("err", !!err);
    t.classList.add("show");
    clearTimeout(t._h);
    t._h = setTimeout(() => t.classList.remove("show"), 3200);
  }

  async function api(path, data, method) {
    const r = await fetch(path, {
      method: method || "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf() },
      body: method === "DELETE" ? undefined : JSON.stringify(data || {}),
      credentials: "same-origin",
    });
    let j = {};
    try { j = await r.json(); } catch (e) { /* empty */ }
    if (!r.ok) throw new Error(j.error || (j.errors ? "Invalid: " + j.errors.join(", ") : "Request failed (" + r.status + ")"));
    return j;
  }
  window.dubbarr = { api, toast };

  // ---------------------------------------------------------- live updates (no manual refresh)
  // Polls /api/status: the top corner shows Working… / Complete, and pages that show results (a show, the library,
  // queue, activity) quietly refresh their content when Dubbarr finishes something.
  (function live() {
    const mode = $(".topmode");
    if (!mode) return;
    const path = location.pathname;
    const isItem = path.startsWith("/item/");
    const isList = /^\/(series|movies|queue|activity|health)/.test(path);
    const isTasks = path.startsWith("/tasks");
    let wasBusy = mode.dataset.busy === "1", lastAct = null, lastSwap = 0, doneTimer = null, swapping = false,
        lastSig = null;

    function paint(st, done) {
      mode.textContent = "";
      if (st.paused) {
        mode.appendChild(el("span", "y", "Paused" + (st.queued ? " (" + st.queued + " queued)" : "")));
        mode.appendChild(document.createTextNode(" · "));
      } else if (st.busy) {
        const t = st.task;
        const what = t ? t.text + (t.total ? " (" + (t.done || 0) + "/" + t.total + ")" : "") : "Working…";
        const w = el("span", "g topwhat", what + (st.queued > 1 ? " · " + (st.queued - 1) + " queued" : ""));
        w.title = "See Tasks";
        mode.appendChild(w);
        mode.appendChild(document.createTextNode(" · "));
      } else if (done) {
        mode.appendChild(el("span", "g", "Complete ✓"));
        mode.appendChild(document.createTextNode(" · "));
      }
      mode.appendChild(st.dry_run ? el("span", "y", "Dry run") : el("span", "g", "Live"));
    }
    function userBusy() {
      return $(".modal-scrim") || $$("input[type=checkbox]:checked").some((c) => c.closest("table, .posters")) ||
        (document.activeElement && document.activeElement.matches("input, select, textarea"));
    }
    async function swap() {
      if (swapping || userBusy()) return;
      swapping = true; lastSwap = Date.now();
      try {
        const r = await fetch(location.href, { credentials: "same-origin" });
        if (!r.ok) return;
        const doc = new DOMParser().parseFromString(await r.text(), "text/html");
        const fresh = doc.querySelector("main.main"), cur = $("main.main");
        if (!fresh || !cur) return;
        const open = new Set($$("details", cur).filter((d) => d.open).map((d) => (d.querySelector("summary h2") || {}).textContent));
        const closed = new Set($$("details", cur).filter((d) => !d.open).map((d) => (d.querySelector("summary h2") || {}).textContent));
        const y = window.scrollY;
        cur.innerHTML = fresh.innerHTML;
        $$("details", cur).forEach((d) => {
          const k = (d.querySelector("summary h2") || {}).textContent;
          if (open.has(k)) d.open = true; else if (closed.has(k)) d.open = false;
        });
        window.scrollTo(0, y);
      } catch (e) { /* try again next time */ } finally { swapping = false; }
    }
    async function tick() {
      let st;
      try {
        const r = await fetch("/api/status", { credentials: "same-origin" });
        if (!r.ok) throw new Error();
        st = await r.json();
      } catch (e) { setTimeout(tick, 15000); return; }
      const finished = wasBusy && !st.busy;
      const changed = lastAct !== null && st.activity !== lastAct;
      if (finished) {
        paint(st, true);
        clearTimeout(doneTimer);
        doneTimer = setTimeout(() => { if (!wasBusy) paint(st, false); }, 8000);
      } else if (st.busy || !doneTimer) {
        paint(st, false);
      }
      if (st.busy) { clearTimeout(doneTimer); doneTimer = null; }
      // a show page refreshes whenever something new is logged; long lists only when the work is done
      // Tasks: refresh when the running task, the queue count, pause or "stopping" changes
      const sig = (st.task ? st.task.label + "|" + (st.task.stopping ? 1 : 0) + "|" + (st.task.done || 0) : "") +
                  "|" + st.queued + "|" + (st.paused ? 1 : 0);
      const tasksChanged = isTasks && lastSig !== null && sig !== lastSig;
      lastSig = sig;
      if ((isItem && (changed || finished) && Date.now() - lastSwap > 4000) || (isList && finished) ||
          tasksChanged || (isTasks && finished)) swap();
      wasBusy = st.busy; lastAct = st.activity;
      setTimeout(tick, document.hidden ? 20000 : (st.busy ? 3000 : 8000));
    }
    setTimeout(tick, 2000);
  })();

  // ---------------------------------------------------------- interactive search (like Sonarr's)
  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function fmtSize(b) {
    if (!b) return "";
    const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0;
    while (b >= 1024 && i < u.length - 1) { b /= 1024; i++; }
    return b.toFixed(i >= 3 ? 1 : 0) + " " + u[i];
  }
  function fmtAge(h) {
    if (h === null || h === undefined) return "";
    if (h < 24) return Math.round(h) + "h";
    const d = Math.round(h / 24);
    return d < 365 ? d + "d" : (d / 365).toFixed(1) + "y";
  }
  async function interactive(btn) {
    const body = { app: btn.dataset.app, item_id: btn.dataset.item,
                   episode_ids: btn.dataset.isearch ? btn.dataset.isearch.split(",") : [] };
    const scrim = el("div", "modal-scrim");
    const box = el("div", "modal");
    box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true");
    const head = el("div", "modal-head");
    head.appendChild(el("h2", "", "Interactive search · " + btn.dataset.label));
    const x = el("button", "ico", "✕"); x.type = "button"; x.setAttribute("aria-label", "Close");
    head.appendChild(x);
    const content = el("div", "modal-body");
    content.appendChild(el("div", "sub", "Searching the indexers through Sonarr/Radarr… this can take up to a minute."));
    box.appendChild(head); box.appendChild(content); scrim.appendChild(box); document.body.appendChild(scrim);
    const close = () => scrim.remove();
    x.addEventListener("click", close);
    scrim.addEventListener("click", (ev) => { if (ev.target === scrim) close(); });
    document.addEventListener("keydown", function esc(ev) { if (ev.key === "Escape") { close(); document.removeEventListener("keydown", esc); } });
    let res;
    try { res = await api("/api/items/releases", body); }
    catch (err) { content.textContent = err.message; return; }
    content.textContent = "";
    const rels = res.releases || [];
    const ln = res.language || "English";
    content.appendChild(el("div", "sub", rels.length + " release" + (rels.length === 1 ? "" : "s") +
      (res.current ? " · you have: " + res.current : "") +
      ". Picking one deletes the current file and grabs it, even if Dubbarr would have skipped it."));
    if (!rels.length) return;
    const wrap = el("div", "tablewrap"), t = el("table"), th = el("thead"), hr = el("tr");
    ["Language", "Release", "Quality", "Size", "Age", "Peers", "Score", ""].forEach((h) => hr.appendChild(el("th", "", h)));
    th.appendChild(hr); t.appendChild(th);
    const tb = el("tbody");
    const TIER = { 3: [ln, "b-ok"], 2: ["Dual Audio", "b-ok"], 1: ["MULTi", "b-wait"], 0: ["Not named", "b-off"] };
    rels.forEach((r) => {
      const tr = el("tr", r.skip ? "dim" : "");
      const tc = el("td"); const tier = TIER[r.tier] || TIER[0];
      tc.appendChild(el("span", "badge " + tier[1], tier[0])); tr.appendChild(tc);
      const nc = el("td", "mono"); nc.style.overflowWrap = "anywhere";
      nc.appendChild(el("div", "", r.title));
      const why = [r.indexer, r.protocol].filter(Boolean).join(" · ");
      nc.appendChild(el("div", "sub", why));
      if (r.skip) nc.appendChild(el("div", "sub warn", "Dubbarr would skip: " + r.skip));
      (r.rejections || []).slice(0, 2).forEach((rj) => nc.appendChild(el("div", "sub", "Sonarr/Radarr: " + rj)));
      tr.appendChild(nc);
      tr.appendChild(el("td", "", r.quality));
      tr.appendChild(el("td", "", fmtSize(r.size)));
      tr.appendChild(el("td", "", fmtAge(r.age)));
      tr.appendChild(el("td", "", r.protocol === "torrent" ? (r.seeders || 0) + "/" + (r.leechers || 0) : ""));
      tr.appendChild(el("td", "", String(r.score || 0)));
      const gc = el("td"); const g = el("button", "btn sm acc", "Grab"); g.type = "button";
      g.addEventListener("click", async () => {
        const warn = r.tier ? "" : "\n\nThe name doesn't mention " + ln + ", Dual or MULTi.";
        if (!confirm("Grab this release?\n\n" + r.title + "\n\nThe current file is deleted first." + warn)) return;
        try {
          await api("/api/items/grab", { app: body.app, item_id: body.item_id, episode_ids: body.episode_ids, guid: r.guid });
          toast("Grabbing: see Activity"); close(); setTimeout(() => location.reload(), 2500);
        } catch (err) { toast(err.message, true); }
      });
      gc.appendChild(g); tr.appendChild(gc);
      tb.appendChild(tr);
    });
    t.appendChild(tb); wrap.appendChild(t); content.appendChild(wrap);
  }

  // ---------------------------------------------------------- side menu (Sonarr-style)
  const menuBtn = $("#menu-btn"), scrim = $("#scrim");
  const mobile = () => window.matchMedia("(max-width:1100px)").matches;
  function store(v) { try { localStorage.setItem("dubbarr-side", v); } catch (e) { /* ignore */ } }
  function stored() { try { return localStorage.getItem("dubbarr-side"); } catch (e) { return null; } }
  if (!mobile() && stored() === "hidden") document.body.classList.add("side-hidden");
  function setOpen(open) {
    document.body.classList.toggle("side-open", open);
    if (scrim) scrim.hidden = !open;
    if (menuBtn) menuBtn.setAttribute("aria-expanded", open ? "true" : "false");
  }
  if (menuBtn) {
    menuBtn.setAttribute("aria-expanded", mobile() ? "false" : String(!document.body.classList.contains("side-hidden")));
    menuBtn.addEventListener("click", () => {
      if (mobile()) setOpen(!document.body.classList.contains("side-open"));
      else {
        const hidden = document.body.classList.toggle("side-hidden");
        store(hidden ? "hidden" : "shown");
        menuBtn.setAttribute("aria-expanded", String(!hidden));
      }
    });
  }
  if (scrim) scrim.addEventListener("click", () => setOpen(false));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && document.body.classList.contains("side-open")) setOpen(false); });
  $$("#side a").forEach((a) => a.addEventListener("click", () => { if (mobile()) setOpen(false); }));

  // ---------------------------------------------------------- selection + bulk actions
  function selected() { return $$(".rowcheck:checked").map((c) => c.value); }
  function refreshSel() {
    const n = selected().length;
    const bar = $(".selbar");
    if (bar) { bar.classList.toggle("show", n > 0); const c = $(".selcount", bar); if (c) c.textContent = n + " selected"; }
    $$(".rowcheck").forEach((c) => c.closest("tr") && c.closest("tr").classList.toggle("sel", c.checked));
  }
  document.addEventListener("change", (e) => {
    const t = e.target;
    if (t.matches("[data-select-all]")) { $$(".rowcheck").forEach((c) => (c.checked = t.checked)); refreshSel(); }
    else if (t.matches(".rowcheck")) refreshSel();
    else if (t.matches(".mon-toggle")) {
      api("/api/items/monitor", { app: t.dataset.app, ids: [t.dataset.id], monitored: t.checked })
        .then(() => toast(t.checked ? "Monitoring: a scan is queued" : "Unmonitored"))
        .catch((err) => { t.checked = !t.checked; toast(err.message, true); });
    } else if (t.matches("[data-nav-select]")) {
      const u = new URL(location.href);
      u.searchParams.set(t.name, t.value);  // keep empty values: they clear the remembered choice
      location.href = u.toString();
    }
  });

  const BULK = {
    monitor: ["/api/items/monitor", (a, ids) => ({ app: a, ids, monitored: true }), "Monitoring"],
    unmonitor: ["/api/items/monitor", (a, ids) => ({ app: a, ids, monitored: false }), "Unmonitored"],
    scan: ["/api/items/scan", (a, ids) => ({ app: a, ids }), "Scan queued"],
    rescan: ["/api/items/scan", (a, ids) => ({ app: a, ids, force: true }), "Full re-check queued"],
    try: ["/api/slots/try", (a, ids) => ({ app: a, ids }), "Searching for releases in your language"],
    reset: ["/api/slots/reset", (a, ids) => ({ app: a, ids }), "Reset: re-checking"],
    stop: ["/api/slots/stop", (a, ids) => ({ app: a, ids }), "Stopped"],
    accept: ["/api/slots/accept", (a, ids) => ({ app: a, ids }), "Marked OK"],
    strip: ["/api/slots/strip", (a, ids) => ({ app: a, ids }), "Stripping queued"],
    stripitems: ["/api/items/strip", (a, ids) => ({ app: a, ids }), "Stripping queued"],
    probe: ["/api/items/probe", (a, ids) => ({ app: a, ids }), "Checking languages (read-only): see Activity"],
  };

  // ---------------------------------------------------------- "+N" language popover
  let pop = null, popBtn = null;
  function closePop() {
    if (pop) { pop.remove(); pop = null; }
    if (popBtn) { popBtn.setAttribute("aria-expanded", "false"); popBtn = null; }
  }
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("button.more[data-langs]");
    if (!btn) { if (pop && !e.target.closest(".langpop")) closePop(); return; }
    e.preventDefault(); e.stopPropagation();
    const same = btn === popBtn;
    closePop();
    if (same) return;
    pop = document.createElement("div");
    pop.className = "langpop"; pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", "All languages");
    const names = btn.dataset.langs.split("|");
    const h = document.createElement("div"); h.className = "h"; h.textContent = names.length + " language" + (names.length === 1 ? "" : "s");
    const list = document.createElement("div");
    names.forEach((n) => { const s = document.createElement("span"); s.className = "lb lo"; s.textContent = n; list.appendChild(s); });
    pop.append(h, list);
    document.body.appendChild(pop);
    const r = btn.getBoundingClientRect();
    const left = Math.min(window.scrollX + r.left, window.scrollX + document.documentElement.clientWidth - pop.offsetWidth - 8);
    pop.style.left = Math.max(8, left) + "px";
    pop.style.top = (window.scrollY + r.bottom + 6) + "px";
    btn.setAttribute("aria-expanded", "true"); popBtn = btn;
  }, true);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && pop) { const b = popBtn; closePop(); if (b) b.focus(); } });
  window.addEventListener("resize", closePop);

  document.addEventListener("click", async (e) => {
    const sb = e.target.closest("[data-season-mon],[data-ep-mon]");
    if (sb) {
      e.preventDefault(); e.stopPropagation();
      const on = sb.dataset.on !== "1";
      const body = { app: sb.dataset.app, item_id: sb.dataset.item, monitored: on };
      if (sb.dataset.seasonMon !== undefined) body.season = sb.dataset.seasonMon;
      else body.episode_ids = sb.dataset.epMon.split(",");
      try {
        await api("/api/items/episodes", body);
        toast(on ? "Monitoring: checking now" : "Not monitored: Dubbarr will leave it alone");
        setTimeout(() => location.reload(), 1200);
      } catch (err) { toast(err.message, true); }
      return;
    }
    // close an open toolbar menu when clicking elsewhere
    $$("details.tbmenu[open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
    // a menu inside a season header: open it without folding the season
    const ms = e.target.closest(".srow-actions details.tbmenu > summary");
    if (ms) { e.preventDefault(); e.stopPropagation(); ms.parentElement.open = !ms.parentElement.open; return; }
    const ta = e.target.closest("[data-toggle-all]");
    if (ta) {
      const all = $$(ta.dataset.toggleAll);
      const open = all.some((d) => !d.open);
      all.forEach((d) => { d.open = open; });
      ta.textContent = open ? "Collapse all" : "Expand all";
      return;
    }
    const sm = e.target.closest("[data-select-mode]");
    if (sm) {
      const on = document.body.classList.toggle("selecting");
      sm.classList.toggle("on", on);
      if (!on) { $$(".pcheck").forEach((c) => (c.checked = false)); refreshSel(); }
      return;
    }
    if (document.body.classList.contains("selecting")) {
      const pa = e.target.closest("a.poster");
      if (pa) {
        e.preventDefault();
        const cb = $(".pcheck", pa);
        if (cb && e.target !== cb) cb.checked = !cb.checked;
        refreshSel();
        return;
      }
    }
    const ss = e.target.closest("[data-search-season]");
    if (ss) {
      e.preventDefault(); e.stopPropagation();
      if (!confirm("Search " + ss.dataset.label + "?\n\nEvery episode in it without the right language (or without a file) gets searched. Where a release is found, that episode's current file is deleted and replaced. Episodes that are already fine are left alone.")) return;
      try {
        await api("/api/items/search-season", { app: ss.dataset.app, item_id: ss.dataset.item, season: ss.dataset.searchSeason });
        toast("Searching " + ss.dataset.label + ": see Activity");
        setTimeout(() => location.reload(), 2500);
      } catch (err) { toast(err.message, true); }
      return;
    }
    const wb = e.target.closest("[data-whisper]");
    if (wb) {
      e.preventDefault();
      const many = !wb.dataset.whisper || wb.dataset.whisper.split(",").length > 1;
      if (many && !confirm("Listen to " + wb.dataset.label + " with Whisper?\n\nTakes about 10–30 seconds per file. Nothing on disk is changed.")) return;
      const om = wb.closest("details.tbmenu"); if (om) om.open = false;
      try {
        await api("/api/items/whisper", { app: wb.dataset.app, item_id: wb.dataset.item,
                                         episode_ids: wb.dataset.whisper ? wb.dataset.whisper.split(",") : [] });
        toast("Listening with Whisper: the page updates when it's done");
      } catch (err) { toast(err.message, true); }
      return;
    }
    const is = e.target.closest("[data-isearch]");
    if (is) { e.preventDefault(); interactive(is); return; }
    const fs = e.target.closest("[data-search]");
    if (fs) {
      e.preventDefault();
      if (!confirm("Search for a new release of " + fs.dataset.label + "?\n\nIf one with the right language is found, the current file is deleted and replaced.")) return;
      try {
        await api("/api/items/search", { app: fs.dataset.app, item_id: fs.dataset.item,
                                         episode_ids: fs.dataset.search ? fs.dataset.search.split(",") : [] });
        toast("Searching " + fs.dataset.label + ": see Activity");
        setTimeout(() => location.reload(), 2500);
      } catch (err) { toast(err.message, true); }
      return;
    }
    const mb = e.target.closest("[data-monitor]");
    if (mb) {
      e.preventDefault();
      try {
        await api("/api/items/monitor", { app: mb.dataset.app, ids: [mb.dataset.id], monitored: mb.dataset.monitor === "1" });
        toast(mb.dataset.monitor === "1" ? "Monitoring: a scan is queued" : "Unmonitored");
        setTimeout(() => location.reload(), 900);
      } catch (err) { toast(err.message, true); }
      return;
    }
    const b = e.target.closest("[data-bulk],[data-act],[data-post]");
    if (!b) return;
    e.preventDefault();
    try {
      if (b.dataset.post) {
        if (b.dataset.confirm && !confirm(b.dataset.confirm)) return;
        await api(b.dataset.post, b.dataset.body ? JSON.parse(b.dataset.body) : {});
        toast(b.dataset.done || "Done");
        if (b.hasAttribute("data-reload")) setTimeout(() => location.reload(), 600);
      } else {
        const kind = b.dataset.bulk || b.dataset.act;
        const ids = b.dataset.bulk ? selected() : (b.dataset.ids ? b.dataset.ids.split(",") : [b.dataset.id]);
        if (!ids.length) return;
        const [path, mk, msg] = BULK[kind];
        let groups = {};
        if (b.dataset.app) groups[b.dataset.app] = ids;
        else $$(".rowcheck:checked").forEach((c) => (groups[c.dataset.app] = groups[c.dataset.app] || []).push(c.value));
        for (const a of Object.keys(groups)) await api(path, mk(a, groups[a]));
        toast(msg);
      }
      if (b.dataset.reload !== "no") setTimeout(() => location.reload(), 900);
    } catch (err) { toast(err.message, true); }
  });

  // ---------------------------------------------------------- Health: Test Whisper
  const tw = $("#test-whisper");
  if (tw) tw.addEventListener("click", async () => {
    const out = $("#whisper-out");
    tw.disabled = true; out.textContent = "Running… (up to a minute the first time)";
    try { const r = await api("/api/checks/whisper"); out.textContent = (r.ok ? "Works: " : "Problem: ") + r.msg; }
    catch (err) { out.textContent = err.message; }
    tw.disabled = false;
  });

  // ---------------------------------------------------------- Settings: Prefer dubbed releases
  $$("[data-cf]").forEach((box) => {
    const a = box.dataset.cf, st = $(".cf-state", box), list = $(".cf-profiles", box);
    const rm = $(".cf-remove", box), ap = $(".cf-apply", box);
    async function load() {
      try {
        const r = await (await fetch("/api/customformat/" + a, { credentials: "same-origin" })).json();
        if (r.error) throw new Error(r.error);
        if (r.supported === false) { st.textContent = "This version has no custom formats (Sonarr needs v4)."; ap.disabled = true; return; }
        const on = r.profiles.filter((p) => p.score > 0);
        st.textContent = r.exists ? (on.length ? "Scored in " + on.length + " profile" + (on.length === 1 ? "" : "s") + "." : "Added, but scored 0 everywhere.") : "Not added yet.";
        rm.hidden = !r.exists;
        list.replaceChildren(...r.profiles.map((p) => {
          const l = el("label", "btn sm", ""); l.style.cursor = "pointer";
          const c = document.createElement("input"); c.type = "checkbox"; c.value = p.id; c.checked = p.score > 0 || !r.exists;
          l.append(c, document.createTextNode(" " + p.name + (p.score ? " (score " + p.score + ")" : "")));
          return l;
        }));
      } catch (err) { st.textContent = "Couldn't read " + a + ": " + err.message; }
    }
    ap.addEventListener("click", async () => {
      ap.disabled = true;
      try {
        const ids = $$("input[type=checkbox]:checked", list).map((c) => c.value);
        const r = await api("/api/customformat/" + a, { profiles: ids, score: $(".cf-score", box).value });
        toast(r.msg); await load();
      } catch (err) { toast(err.message, true); }
      ap.disabled = false;
    });
    rm.addEventListener("click", async () => {
      if (!confirm("Remove Dubbarr's custom format from " + a + " (and its scores)?")) return;
      try { const r = await api("/api/customformat/" + a, { remove: true }); toast(r.msg); await load(); }
      catch (err) { toast(err.message, true); }
    });
    load();
  });

  // ---------------------------------------------------------- filter editor
  const fe = $("#filter-editor");
  if (fe) {
    const tpl = $("#cond-template");
    const list = $("#conds");
    const fields = JSON.parse($("#field-data").textContent);
    let pt;
    function setValueInput(row) {
      const f = $(".c-field", row).value;
      const holder = $(".c-value", row);
      const cur = holder.querySelector("input,select");
      const val = cur ? cur.value : (row.dataset.value || "");
      const opts = fields.options[f];
      let el;
      if (opts && opts.length) {
        el = document.createElement("select");
        el.className = "input";
        el.appendChild(new Option("—", ""));
        opts.forEach((o) => el.appendChild(new Option(o, o.toLowerCase() === String(val).toLowerCase() ? o : o)));
        el.value = opts.find((o) => o.toLowerCase() === String(val).toLowerCase()) || val;
        if (el.value !== val && val) { el.appendChild(new Option(val, val)); el.value = val; }
      } else {
        el = document.createElement("input");
        el.className = "input";
        el.value = val;
        el.placeholder = f === "any_of" ? "comma, separated" : "value";
      }
      el.setAttribute("aria-label", "Value");
      holder.replaceChildren(el);
    }
    function addRow(c) {
      const row = tpl.content.firstElementChild.cloneNode(true);
      if (c) { $(".c-field", row).value = c.field; $(".c-op", row).value = c.op; row.dataset.value = c.value; }
      list.appendChild(row);
      setValueInput(row);
      preview();
    }
    JSON.parse($("#cond-data").textContent).forEach(addRow);
    if (!list.children.length) addRow();
    list.addEventListener("change", (e) => { if (e.target.matches(".c-field")) setValueInput(e.target.closest(".cond")); preview(); });
    list.addEventListener("input", preview);
    list.addEventListener("click", (e) => { if (e.target.closest(".c-del")) { e.target.closest(".cond").remove(); preview(); } });
    $("#add-cond").addEventListener("click", () => addRow());
    $$(".seg button[data-match]", fe).forEach((b) => b.addEventListener("click", () => {
      $$(".seg button[data-match]", fe).forEach((x) => x.classList.toggle("on", x === b)); preview();
    }));
    $$("#f-sec-mode button", fe).forEach((b) => b.addEventListener("click", () => {
      $$("#f-sec-mode button", fe).forEach((x) => x.classList.toggle("on", x === b));
      $("#f-sec-list").style.display = b.dataset.sec === "custom" ? "flex" : "none";
    }));
    function collect() {
      return {
        id: fe.dataset.id || null,
        name: $("#f-name").value,
        app: $("#f-app").value,
        match: ($(".seg button[data-match].on", fe) || {}).dataset.match || "any",
        conditions: $$(".cond", list).map((r) => ({
          field: $(".c-field", r).value, op: $(".c-op", r).value,
          value: ($(".c-value input, .c-value select", r) || {}).value || "",
        })),
        monitor_now: $("#f-monitor-now").checked,
        auto_monitor: $("#f-auto-monitor").checked,
        auto_replace: $("#f-auto-replace").checked,
        whisper: $("#f-whisper").checked,
        pinned: $("#f-pinned").checked,
        scan_on_save: $("#f-scan").checked,
        primary_language: $("#f-primary").value,
        secondary_default: ($("#f-sec-mode button.on") || {}).dataset.sec !== "custom",
        secondary_languages: $$(".f-sec:checked", fe).map((c) => c.value),
        strip: $("#f-strip").checked,
      };
    }
    function preview() {
      clearTimeout(pt);
      pt = setTimeout(async () => {
        try {
          const r = await api("/api/filters/preview", collect());
          $("#f-preview").textContent = r.series + " series and " + r.movies + " movies match";
        } catch (e) { /* ignore */ }
      }, 250);
    }
    fe.addEventListener("change", preview);
    $("#f-save").addEventListener("click", async () => {
      try {
        const r = await api("/api/filters", collect());
        toast("Saved: " + r.matches + " matches");
        setTimeout(() => (location.href = "/filters?id=" + r.id), 700);
      } catch (err) { toast(err.message, true); }
    });
    const del = $("#f-delete");
    if (del) del.addEventListener("click", async () => {
      if (!confirm("Delete this filter? Monitored items stay monitored.")) return;
      await api("/api/filters/" + fe.dataset.id, null, "DELETE");
      location.href = "/filters";
    });
  }

  // ---------------------------------------------------------- settings
  const sf = $("#settings-form");
  if (sf) {
    function gather() {
      const d = {};
      $$("[name]", sf).forEach((el) => {
        if (el.disabled || el.name.startsWith("_")) return;
        if (el.type === "checkbox" && el.dataset.list) { (d[el.name] = d[el.name] || []); if (el.checked) d[el.name].push(el.value); }
        else if (el.type === "checkbox") d[el.name] = el.checked;
        else if (el.type === "radio") { if (el.checked) d[el.name] = el.value; }
        else d[el.name] = el.value;
      });
      return d;
    }
    sf.addEventListener("submit", async (e) => {
      e.preventDefault();
      try { await api("/api/settings", gather()); toast("Settings saved"); setTimeout(() => location.reload(), 700); }
      catch (err) { toast(err.message, true); }
    });
    $$("[data-test]", sf).forEach((b) => b.addEventListener("click", async () => {
      const a = b.dataset.test;
      try {
        const r = await api("/api/settings/test/" + a, { url: $("[name=" + a + "_url]", sf).value, api_key: $("[name=" + a + "_api_key]", sf).value });
        toast(a[0].toUpperCase() + a.slice(1) + " connected (v" + r.version + ")");
      } catch (err) { toast(err.message, true); }
    }));
    const tn = $("#test-notify");
    if (tn) tn.addEventListener("click", async () => {
      try { await api("/api/settings", gather()); const r = await api("/api/settings/test-notify"); toast(r.ok ? "Test sent" : "Nothing sent: check the URLs", !r.ok); }
      catch (err) { toast(err.message, true); }
    });
    $$("[data-copy]", sf).forEach((b) => b.addEventListener("click", async () => {
      const inp = $(b.dataset.copy, sf);
      if (!inp) return;
      let ok = false;
      try { await navigator.clipboard.writeText(inp.value); ok = true; } catch (e) { /* plain http: no clipboard API */ }
      if (!ok) {
        inp.focus(); inp.select(); inp.setSelectionRange(0, inp.value.length);
        try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      }
      toast(ok ? "API key copied" : "Select the key and copy it", !ok);
    }));
    const rk = $("#regen-key");
    if (rk) rk.addEventListener("click", async () => {
      if (!confirm("Make a new API key?\n\nUpdate it afterwards in Subarr (Settings → Dubbarr) and in the Sonarr/Radarr webhook URLs.")) return;
      try { await api("/api/settings/regenerate-key"); location.reload(); } catch (err) { toast(err.message, true); }
    });
    const cr = $("#save-creds");
    if (cr) cr.addEventListener("click", async () => {
      try {
        await api("/api/settings/credentials", { username: $("#cred-user").value, password: $("#cred-pass").value });
        $("#cred-pass").value = ""; toast("Login updated");
      } catch (err) { toast(err.message, true); }
    });
  }
})();
