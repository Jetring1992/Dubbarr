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
      if (t.value) u.searchParams.set(t.name, t.value); else u.searchParams.delete(t.name);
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
        await api(b.dataset.post, {});
        toast(b.dataset.done || "Done");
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
    const rk = $("#regen-key");
    if (rk) rk.addEventListener("click", async () => {
      if (!confirm("Make a new API key? Update the webhook URLs in Sonarr/Radarr afterwards.")) return;
      try { await api("/api/settings/regenerate-key"); location.reload(); } catch (err) { toast(err.message, true); }
    });
    const dg = $("#run-diag");
    if (dg) dg.addEventListener("click", async () => {
      const box = $("#diag-out");
      box.textContent = "Running… (Whisper can take up to a minute the first time)";
      dg.disabled = true;
      try {
        const r = await api("/api/diagnostics");
        box.replaceChildren(...r.checks.map((c) => {
          const row = document.createElement("div");
          row.className = "row"; row.style.padding = "4px 0"; row.style.alignItems = "flex-start";
          const b = document.createElement("span");
          b.className = "badge " + (c.ok ? "b-ok" : "b-miss"); b.textContent = c.ok ? "OK" : "Problem";
          const t = document.createElement("span"); t.className = "t";
          const n = document.createElement("span"); n.textContent = c.name;
          const m = document.createElement("small"); m.textContent = c.msg; m.style.overflowWrap = "anywhere";
          t.append(n, m); row.append(b, t); return row;
        }));
      } catch (err) { box.textContent = err.message; }
      dg.disabled = false;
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
