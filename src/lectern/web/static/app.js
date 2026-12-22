// Lectern dashboard SPA: vanilla JS, no build step, same origin as the API.
// Routing is hash-based: #/<route>/<id>?i=<instance>. Everything user- or
// Moodle-supplied is inserted with textContent (via h()), never innerHTML.
// The Moodle token never reaches the browser; files open via /api/files/proxy.
(function () {
  "use strict";

  const app = document.getElementById("app");

  // ---------- helpers ----------

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // h("div", {class: "x", onclick: fn}, child, "text", ...) -> element
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (k === "class") el.className = v;
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) {
      if (kid == null || kid === false) continue;
      el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }

  const R = window.LecternRouting;

  // ---------- instance resolution (see routing.js — pure + unit-tested) ----------
  // There is exactly one implementation of this rule, in routing.js, asserted
  // by tests_js/routing.test.mjs. Do not re-derive it here.

  function storedInstance() {
    try { return localStorage.getItem(R.INSTANCE_STORE_KEY) || null; } catch (e) { return null; }
  }
  function setStoredInstance(name) {
    try { localStorage.setItem(R.INSTANCE_STORE_KEY, name); } catch (e) { /* private mode */ }
  }

  const DEFAULT_INSTANCE = R.DEFAULT_INSTANCE;
  const INSTANCE_STORE_KEY = R.INSTANCE_STORE_KEY;

  function parseHash() {
    const parsed = R.parseHash(location.hash);
    return { parts: parsed.parts, instance: R.resolveInstance(location.hash, storedInstance()) };
  }

  function currentInstance() { return R.resolveInstance(location.hash, storedInstance()); }

  function link(route) { return R.link(route, currentInstance()); }

  // Remember the instance whenever the hash states one, so a later
  // deep link without `?i=` resolves to the same Moodle.
  function rememberHashInstance() {
    const raw = location.hash.replace(/^#\/?/, "");
    const q = raw.split("?")[1] || "";
    const explicit = new URLSearchParams(q).get("i");
    if (explicit) setStoredInstance(explicit);
  }

  // ---------- bookmarks (typed entries across all object types) ----------
  // The data layer lives in bookmarks.js so it can be unit-tested in
  // Node (tests_js/bookmarks.test.mjs) without standing up a full
  // browser. Per-instance: a course on school is independent of
  // the same id on college. The data layer handles a legacy
  // "pinned_courses:v1:<i>" key by migrating it on first read.
  const SB = window.LecternBookmarks;

  // Thin wrappers that pin the localStorage + current-instance args so
  // call sites don't repeat them. Wrappers also trigger the toast
  // notification the UI expects.
  function getBookmarks(instance) { return SB.getBookmarks(localStorage, instance); }
  function isBookmarked(instance, type, id) { return SB.isBookmarked(localStorage, instance, type, id); }
  function addBookmark(instance, type, id, label, href) { return SB.addBookmark(localStorage, instance, type, id, label, href); }
  function removeBookmark(instance, type, id) { return SB.removeBookmark(localStorage, instance, type, id); }
  function toggleBookmark(instance, type, id, label, href) {
    const wasOn = SB.isBookmarked(localStorage, instance, type, id);
    const result = SB.toggleBookmark(localStorage, instance, type, id, label, href);
    toast(wasOn ? `Removed bookmark: ${label || id}` : `Bookmarked ${label || id}`);
    return result;
  }

  // Tiny in-page toast (auto-dismisses).
  let _toastTimer = null;
  function toast(text) {
    let el = document.getElementById("lectern-toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "lectern-toast";
      el.style.cssText = "position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:var(--ink,#222);color:var(--paper,#fff);padding:8px 14px;border-radius:8px;font-size:13px;opacity:0;transition:opacity .2s;pointer-events:none;z-index:9999";
      document.body.appendChild(el);
    }
    el.textContent = text;
    el.style.opacity = "1";
    clearTimeout(_toastTimer);
    _toastTimer = setTimeout(() => { el.style.opacity = "0"; }, 1800);
  }

  // Build an in-app link that keeps the selected instance.
  function link(path) {
    const inst = currentInstance();
    return "#/" + path + (inst !== DEFAULT_INSTANCE ? "?i=" + encodeURIComponent(inst) : "");
  }

  // ---------- context menu (right-click "Bookmark / Remove bookmark") ----------
  // A single-item popup positioned at the cursor. Suppresses the native
  // menu via preventDefault() in the caller's `contextmenu` handler.
  // Closes on outside click, Escape, or after the user picks an item.
  let _ctxMenuDismiss = null;
  function closeContextMenu() {
    if (!_ctxMenuDismiss) return;
    _ctxMenuDismiss.cleanup();
    _ctxMenuDismiss = null;
  }
  function showBookmarkMenu(x, y, { type, id, label, href }) {
    closeContextMenu();
    const inst = currentInstance();
    const isOn = isBookmarked(inst, type, id);
    const menu = h("div", { class: "ctx-menu", role: "menu" });
    const item = h("button", {
      type: "button",
      class: "ctx-item",
      role: "menuitem",
      onclick: () => {
        toggleBookmark(inst, type, id, label, href);
        closeContextMenu();
      },
    }, isOn ? "Remove bookmark" : "Bookmark");
    menu.append(item);
    // Position the menu; flip if it'd overflow the viewport.
    const PAD = 6;
    menu.style.cssText = "position:fixed;left:" + x + "px;top:" + y + "px;z-index:10000;";
    document.body.append(menu);
    // After mount, measure and clamp into viewport.
    requestAnimationFrame(() => {
      const r = menu.getBoundingClientRect();
      const vw = window.innerWidth, vh = window.innerHeight;
      let nx = x, ny = y;
      if (r.right > vw - PAD) nx = Math.max(PAD, vw - r.width - PAD);
      if (r.bottom > vh - PAD) ny = Math.max(PAD, vh - r.height - PAD);
      menu.style.left = nx + "px";
      menu.style.top = ny + "px";
    });
    const onDocClick = (e) => { if (!menu.contains(e.target)) closeContextMenu(); };
    const onKey = (e) => { if (e.key === "Escape") closeContextMenu(); };
    // Defer the document listener so the very click that opened the menu
    // doesn't immediately close it.
    const onFirstClick = () => { document.removeEventListener("click", onFirstClick); document.addEventListener("click", onDocClick); };
    setTimeout(() => document.addEventListener("click", onFirstClick, { once: true }), 0);
    document.addEventListener("keydown", onKey);
    _ctxMenuDismiss = {
      cleanup() {
        try { menu.remove(); } catch {}
        document.removeEventListener("click", onDocClick);
        document.removeEventListener("keydown", onKey);
        document.removeEventListener("click", onFirstClick);
      }
    };
  }

  // Convenience: attach a right-click handler to a card that bookmarks
  // the given {type, id, label, href} tuple.
  function attachBookmarkContext(el, { type, id, label, href }) {
    el.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      showBookmarkMenu(e.clientX, e.clientY, { type, id, label, href });
    });
  }

  // `opts.resolveInstance: true` deliberately sends NO instance param, so
  // the server resolves which Moodle owns the resource. That only works if
  // we don't stamp one here — the previous build always stamped, which
  // silently disabled the server-side resolver on every route.
  async function api(path, opts = {}) {
    const url = new URL("/api" + path, location.origin);
    const { resolveInstance, ...rest } = opts;
    if (resolveInstance) {
      url.searchParams.delete("instance");
    } else if (!url.searchParams.has("instance")) {
      url.searchParams.set("instance", currentInstance());
    }
    opts = rest;
    const res = await fetch(url, opts);
    let body = null;
    try { body = await res.json(); } catch (e) { /* non-JSON */ }
    if (!res.ok) throw new Error((body && body.error) || `Request failed (${res.status})`);
    return body;
  }

  function formatRelative(t) {
    if (!t) return "";
    return t.relative || (t.iso ? t.iso.slice(0, 10) : "");
  }

  // Moodle does not encode correctness in `stateclass` for every question
  // type ("complete" is returned for graded questions as often as
  // "correct"), so the backend counts a question only when it can actually
  // tell. Whatever it could not classify has to be spelled out here —
  // otherwise the row reads "0 correct of 18" on a graded quiz.
  function quizTallyNote(a) {
    const bits = [];
    if (a.unanswered) bits.push(`${a.unanswered} unanswered`);
    if (a.unclassified) bits.push(`${a.unclassified} not classified by Moodle`);
    return bits.length ? ` (${bits.join(", ")})` : "";
  }
  function formatWhen(t) {
    if (!t) return "";
    const rel = t.relative, iso = t.iso ? t.iso.slice(0, 16).replace("T", " ") : "";
    return rel && iso ? `${iso} (${rel})` : rel || iso;
  }

  // "in 3 days" / "2 hours ago" — the same wording the server's
  // util.fmt_time produces, for payloads that hand us a bare epoch
  // instead of the {epoch, iso, relative} object.
  function relativeWords(deltaSeconds) {
    const future = deltaSeconds >= 0;
    const d = Math.abs(Math.round(deltaSeconds));
    if (d < 60) return "now";
    let n, unit;
    if (d < 3600) { n = Math.floor(d / 60); unit = "minute"; }
    else if (d < 86400) { n = Math.floor(d / 3600); unit = "hour"; }
    else if (d < 86400 * 14) { n = Math.floor(d / 86400); unit = "day"; }
    else if (d < 86400 * 60) { n = Math.floor(d / (86400 * 7)); unit = "week"; }
    else { n = Math.floor(d / (86400 * 30)); unit = "month"; }
    return (future ? "in " : "") + n + " " + unit + (n === 1 ? "" : "s") + (future ? "" : " ago");
  }

  // Raw epoch seconds → the same "2026-10-22 14:00 (in 3 days)" shape
  // formatWhen renders for the fmt_time-backed fields.
  function formatEpoch(epoch) {
    if (!epoch) return "";
    const d = new Date(epoch * 1000);
    if (isNaN(d.getTime())) return "";
    const pad = (n) => String(n).padStart(2, "0");
    const iso = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    return `${iso} (${relativeWords(epoch - Date.now() / 1000)})`;
  }

  // A blank mark never renders as a bare dash: show what the API says about why.
  function formatGrade(row) {
    const parts = [];
    const shown = row.gradeformatted && row.gradeformatted !== "-" ? row.gradeformatted
      : row.graderaw != null ? String(row.graderaw) : null;
    if (shown != null) {
      parts.push(h("strong", null, shown + (row.out_of != null ? ` / ${row.out_of}` : "")));
      if (row.percentageformatted && row.percentageformatted !== "-") parts.push(" ", h("span", { class: "muted" }, row.percentageformatted));
    } else {
      parts.push(h("span", { class: "muted" }, row.grade_status || "No mark and no explanation from Moodle."));
    }
    if (row.grade_source) parts.push(" ", h("span", { class: "chip", title: row.grade_source }, "recovered"));
    return parts;
  }

  function fileHref(fileUrl) {
    return "/api/files/proxy?file_url=" + encodeURIComponent(fileUrl) + "&instance=" + encodeURIComponent(currentInstance());
  }

  // Moodle's HTML ships its own <script> bootstrap (requirejs + MathJax).
  // None of it can work inside our sandboxed frames — there is no Moodle
  // session in the frame, so the fetches 401 and the scripts throw — but
  // they still run, spew console errors, and can postMessage junk our
  // own handlers would forward. Strip them; the only scripts we want are
  // the ones we inject.
  function stripMoodleScripts(html) {
    return String(html || "").replace(/<script\b[\s\S]*?<\/script>/gi, "");
  }

  const loading = () => h("p", { class: "muted" }, "Loading…");
  function showError(container, err) {
    container.replaceChildren(h("div", { class: "error" }, err.message || String(err)));
  }
  function setPage(title, ...content) {
    app.replaceChildren(h("h1", null, title), ...content);
  }

  // Runs `load` and fills `box`, showing loading/error states.
  async function fill(box, load) {
    box.replaceChildren(loading());
    try { box.replaceChildren(...[].concat(await load())); } catch (e) { showError(box, e); }
  }

  // ---------- views ----------

  function bucket(item, now) {
    const due = item.epoch * 1000;
    if (item.closed) return "No longer accepted";
    if (item.overdue || due < now) return "Overdue";
    const endOfToday = new Date(); endOfToday.setHours(23, 59, 59, 999);
    if (due <= endOfToday.getTime()) return "Today";
    if (due <= now + 7 * 864e5) return "This week";
    return "Later";
  }

  async function loadDigest() {
    // Pulls todo + deadlines and groups them into Overdue / Today / This
    // week / Later buckets, mirroring the previous viewToday behaviour.
    // Empty results short-circuit to the same muted "Nothing due…"
    // message users used to see.
    const [todo, deadlines] = await Promise.all([api("/todo"), api("/deadlines?days_ahead=14")]);
    const items = [];
    const seen = new Set();
    for (const t of todo.outstanding || []) {
      seen.add(t.url);
      items.push({ name: t.name, course: t.course, url: t.url, epoch: t.due && t.due.epoch, when: t.due, overdue: t.overdue, closed: t.closed, kind: t.type });
    }
    for (const d of deadlines) {
      if (seen.has(d.url)) continue;
      items.push({ name: d.name, course: d.course, url: d.url, epoch: d.timesort && d.timesort.epoch, when: d.timesort, overdue: false, kind: d.eventtype || "event" });
    }
    const dated = items.filter((i) => i.epoch).sort((a, b) => a.epoch - b.epoch);
    if (!dated.length) return h("p", { class: "muted" }, "Nothing due in the next two weeks.");
    const now = Date.now();
    const out = [];
    for (const name of ["Overdue", "Today", "This week", "Later", "No longer accepted"]) {
      const group = dated.filter((i) => bucket(i, now) === name);
      if (!group.length) continue;
      out.push(h("h2", null, `${name} (${group.length})`));
      for (const i of group) {
        out.push(h("div", { class: "card row" },
          h("div", null, h("a", { href: i.url, target: "_blank", rel: "noopener" }, i.name), h("div", { class: "muted small" }, i.course)),
          h("div", null, h("span", { class: "chip " + (name === "Overdue" ? "warn" : "") }, i.kind), " ",
            h("span", { class: "small" }, formatWhen(i.when)))));
      }
    }
    return out;
  }

  // ---------- home tiles (lectern home page customisation) ----------
  //
  // Each tile registers metadata + a render function. The registry drives
  // both the normal render (viewToday) and the future customisation
  // panel. The TileCustomisation helper in tiles.js holds the pure
  // ordering / persistence logic — app.js is only responsible for
  // building the DOM.

  // Tile registry. Today there is exactly one tile (the digest of
  // upcoming deadlines); future features (study rhythm, what-to-study-
  // next) just append entries here. Required tiles can never be hidden
  // and are pinned by convention — orderTiles treats them as the first
  // row in the render order regardless of `pinned` settings.
  const TILES = {
    digest: {
      id: "digest",
      title: "Upcoming deadlines",
      required: true,
      defaultEnabled: true,
      defaultOrder: 1,
      render: loadDigest,
    },
  };

  async function viewToday() {
    const box = h("div");
    setPage("Today", box);
    await fill(box, async () => {
      const inst = currentInstance();
      const [todo, deadlines, courses] = await Promise.all([
        api("/todo"),
        api("/deadlines?days_ahead=14"),
        // /courses is the source of truth for id<->name; fetch up-front so
        // the pinned strip can show real course names instead of "[id]".
        api("/courses"),
      ]);
      const items = [];
      const seen = new Set();
      for (const t of todo.outstanding || []) {
        seen.add(t.url);
        items.push({ name: t.name, course: t.course, url: t.url, epoch: t.due && t.due.epoch, when: t.due, overdue: t.overdue, closed: t.closed, kind: t.type });
      }
      for (const d of deadlines) {
        if (seen.has(d.url)) continue;
        items.push({ name: d.name, course: d.course, url: d.url, epoch: d.timesort && d.timesort.epoch, when: d.timesort, overdue: false, kind: d.eventtype || "event" });
      }
      const dated = items.filter((i) => i.epoch).sort((a, b) => a.epoch - b.epoch);

      if (!dated.length) {
        return h("p", { class: "muted" }, "Nothing due in the next two weeks.");
      }
      const now = Date.now();
      const out = [];
      for (const name of ["Overdue", "Today", "This week", "Later", "No longer accepted"]) {
        const group = dated.filter((i) => bucket(i, now) === name);
        if (!group.length) continue;
        out.push(h("h2", null, `${name} (${group.length})`));
        for (const i of group) {
          const courseId = (() => {
            const c = (courses || []).find((c) => c.fullname === i.course || c.shortname === i.course);
            return c ? c.id : null;
          })();
          const row = h("div", { class: "card row" },
            h("div", null, h("a", { href: i.url, target: "_blank", rel: "noopener" }, i.name), h("div", { class: "muted small" }, i.course)),
            h("div", null,
              h("span", { class: "chip " + (name === "Overdue" ? "warn" : "") }, i.kind),
              " ",
              h("span", { class: "small" }, formatWhen(i.when))));
          // Right-click bookmarking — course-id-based so the Bookmarks
          // dashboard's "Open" link can route back to #/course/<id>.
          if (courseId != null) {
            attachBookmarkContext(row, {
              type: "course",
              id: courseId,
              label: i.course,
              href: link("course/" + courseId),
            });
          }
          out.push(row);
        }
      }
      return out;
    });
  }

  // ---------- customisation panel + edit-mode state ----------

  // Module-level state for the customisation panel. The panel itself
  // lives inside viewToday's subtree so it disappears on navigation;
  // these flags keep the next visit consistent (always starts in
  // non-edit mode) and let drag handlers share state across rows.
  let editMode = false;
  function isEditMode() { return editMode; }
  function setEditMode(v) { editMode = !!v; }

  // Preference store. currentPrefs / persistPrefs save to localStorage
  // via the TileCustomisation helpers so edits survive a refresh.
  let modulePrefs = TileCustomisation.defaultPrefs(TILES);
  function currentPrefs() {
    // Read from localStorage on every call so the latest stored prefs
    // are reflected without needing to subscribe to storage events.
    // loadPrefs merges stored values with defaults — newly registered
    // tiles appear with their defaults even if the stored record
    // predates them.
    const stored = TileCustomisation.loadPrefs(safeLocalStorage(), TILES);
    modulePrefs = stored;
    return {
      enabled: Object.assign({}, stored.enabled),
      order: stored.order.slice(),
      pinned: stored.pinned.slice(),
    };
  }
  function applyPrefs(prefs) {
    modulePrefs = {
      enabled: Object.assign({}, prefs.enabled),
      order: prefs.order.slice(),
      pinned: prefs.pinned.slice(),
    };
  }
  function persistPrefs(prefs) {
    TileCustomisation.savePrefs(safeLocalStorage(), prefs);
  }
  function resetTilesToDefaults() {
    TileCustomisation.clearPrefs(safeLocalStorage());
    modulePrefs = TileCustomisation.defaultPrefs(TILES);
  }

  // localStorage access can throw in privacy modes. Wrap so the
  // customise panel never crashes the page if storage is unavailable —
  // preferences just revert to defaults each visit, which is the right
  // fallback when persistence isn't possible.
  function safeLocalStorage() {
    try {
      if (typeof localStorage === "undefined") return null;
      // Safari private mode throws on setItem, not just getItem. Probe
      // both directions before returning the real object.
      const probeKey = "__lecternlearn_probe__";
      localStorage.setItem(probeKey, "1");
      localStorage.removeItem(probeKey);
      return localStorage;
    } catch (e) { return null; }
  }

  // Build the customisation panel. Each tile is a row with drag handle,
  // hide/show toggle, pin checkbox, and title.
  function renderCustomisePanel() {
    const prefs = currentPrefs();
    const order = TileCustomisation.orderTiles(TILES, prefs);
    const list = h("ul", { class: "customise-list", role: "list" });
    for (const id of order) list.append(buildCustomiseRow(id, prefs));

    const reset = h("button", {
      type: "button",
      class: "customise-reset",
      onclick: () => {
        resetTilesToDefaults();
        renderTiles();
      },
    }, "Reset to defaults");

    return h("div", null,
      h("p", { class: "muted small" },
        "Drag the rows to reorder. Toggle a row to hide or show it on ",
        "the home page. Pin a row to keep it at the top."),
      list,
      h("div", { class: "customise-actions row" }, reset),
    );
  }

  // Build a single panel row for a tile. The row is the drag source/target
  // and contains: drag handle (left), title (centre), hide toggle (right),
  // pin checkbox (right). Drag/keyboard handlers live below.
  function buildCustomiseRow(id, prefs) {
    const tile = TILES[id];
    const enabled = prefs.enabled[id] !== false;
    const pinned = prefs.pinned.indexOf(id) !== -1 || tile.required === true;

    const dragHandle = h("span", {
      class: "drag-handle",
      "aria-hidden": "true",
      title: "Drag to reorder",
    }, "⋮⋮");

    const title = h("span", { class: "customise-title" }, tile.title,
      tile.required ? h("span", { class: "chip", title: "Always shown" }, "required") : null);

    const hideLabel = h("label", { class: "customise-toggle" },
      h("input", {
        type: "checkbox",
        disabled: tile.required === true,
        checked: enabled,
        "aria-label": "Show " + tile.title + " on the home page",
        onchange: (e) => {
          const next = TileCustomisation.setEnabled(TILES, currentPrefs(), id, e.target.checked);
          applyPrefs(next); persistPrefs(next); renderTiles();
        },
      }),
      h("span", null, enabled ? "Shown" : "Hidden"),
    );

    const pinLabel = h("label", { class: "customise-toggle" },
      h("input", {
        type: "checkbox",
        disabled: tile.required === true,
        checked: pinned,
        "aria-label": "Pin " + tile.title + " to the top",
        onchange: (e) => {
          const next = TileCustomisation.setPinned(TILES, currentPrefs(), id, e.target.checked);
          applyPrefs(next); persistPrefs(next); renderTiles();
        },
      }),
      h("span", null, "Pin"),
    );

    const row = h("li", {
      class: "customise-row",
      "data-tile-id": id,
      draggable: "true",
      tabindex: "0",
      role: "listitem",
      "aria-grabbed": "false",
      "aria-label": tile.title + " — drag to reorder, Space to toggle, P to pin",
      onkeydown: (e) => {
        if (e.key === "ArrowUp" || e.key === "ArrowDown") {
          e.preventDefault();
          moveTileByKey(id, e.key === "ArrowUp" ? -1 : 1);
        } else if (e.key === " ") {
          e.preventDefault();
          toggleEnabledByKey(id);
        } else if (e.key === "p" || e.key === "P") {
          e.preventDefault();
          togglePinnedByKey(id);
        } else if (e.key === "Escape") {
          e.preventDefault();
          setEditMode(false);
          renderTiles();
        }
      },
    }, dragHandle, title, hideLabel, pinLabel);

    // HTML5 drag-and-drop handlers. Source id is captured on dragstart
    // and read on drop. We attach handlers to the row itself; using a
    // small module-level variable keeps the rest of the function
    // readable.
    row.addEventListener("dragstart", (e) => onDragStart(row, e));
    row.addEventListener("dragover", (e) => onDragOver(row, e));
    row.addEventListener("dragleave", (e) => onDragLeave(row, e));
    row.addEventListener("drop", (e) => onDrop(row, e));
    row.addEventListener("dragend", (e) => onDragEnd(row, e));

    // Touch support — pointer events let mobile users long-press to
    // grab a row and release on another. Same end-state as HTML5 dnd.
    attachTouchDrag(row);

    return row;
  }

  // -------- drag-and-drop handlers --------

  let dragSourceId = null;

  function onDragStart(row, e) {
    dragSourceId = row.dataset.tileId;
    row.setAttribute("aria-grabbed", "true");
    try { e.dataTransfer.setData("text/plain", dragSourceId); } catch (_) { /* some browsers throw if no data */ }
    e.dataTransfer.effectAllowed = "move";
    row.classList.add("dragging");
  }

  function onDragOver(row, e) {
    if (!dragSourceId || row.dataset.tileId === dragSourceId) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    row.classList.add("drag-over");
  }

  function onDragLeave(row, e) {
    row.classList.remove("drag-over");
  }

  function onDrop(row, e) {
    e.preventDefault();
    row.classList.remove("drag-over");
    const targetId = row.dataset.tileId;
    if (!dragSourceId || !targetId || dragSourceId === targetId) return;
    commitMove(dragSourceId, targetId);
  }

  function onDragEnd(row, e) {
    row.classList.remove("dragging");
    row.setAttribute("aria-grabbed", "false");
    document.querySelectorAll(".customise-row.drag-over").forEach((el) => el.classList.remove("drag-over"));
    dragSourceId = null;
  }

  // Pointer-event drag for touch devices. A long press (~300 ms) begins
  // a "drag"; the user moves the source row up or down until they
  // release, and we drop on the row under their finger at release.
  function attachTouchDrag(row) {
    let pointerId = null;
    let longPressFired = false;
    let ghost = null;
    const LONG_PRESS_MS = 300;
    let timer = null;

    row.addEventListener("pointerdown", (e) => {
      if (e.pointerType !== "touch" && e.pointerType !== "pen") return;
      if (e.button !== 0) return;
      pointerId = e.pointerId;
      longPressFired = false;
      timer = setTimeout(() => {
        longPressFired = true;
        try { row.setPointerCapture(pointerId); } catch (_) { /* not all browsers support this */ }
        ghost = row.cloneNode(true);
        ghost.classList.add("drag-ghost");
        const rect = row.getBoundingClientRect();
        ghost.style.position = "fixed";
        ghost.style.left = rect.left + "px";
        ghost.style.top = rect.top + "px";
        ghost.style.width = rect.width + "px";
        ghost.style.opacity = "0.85";
        ghost.style.pointerEvents = "none";
        ghost.style.zIndex = "1000";
        document.body.append(ghost);
        dragSourceId = row.dataset.tileId;
        row.classList.add("dragging");
        try { navigator.vibrate && navigator.vibrate(15); } catch (_) {}
      }, LONG_PRESS_MS);
    });

    row.addEventListener("pointermove", (e) => {
      if (!ghost || pointerId !== e.pointerId) return;
      const rect = (ghost.__initRect = ghost.__initRect || row.getBoundingClientRect());
      ghost.style.transform = `translate(${e.clientX - rect.left - 12}px, ${e.clientY - rect.top - 12}px)`;
      const el = document.elementFromPoint(e.clientX, e.clientY);
      const targetRow = el && el.closest && el.closest(".customise-row");
      document.querySelectorAll(".customise-row.drag-over").forEach((r) => r.classList.remove("drag-over"));
      if (targetRow && targetRow !== row) targetRow.classList.add("drag-over");
    });

    function endDrag(e) {
      if (pointerId !== e.pointerId) return;
      clearTimeout(timer);
      if (ghost) {
        const el = document.elementFromPoint(e.clientX, e.clientY);
        const targetRow = el && el.closest && el.closest(".customise-row");
        if (targetRow && targetRow !== row) {
          commitMove(row.dataset.tileId, targetRow.dataset.tileId);
        }
        ghost.remove(); ghost = null;
      }
      if (longPressFired) {
        row.classList.remove("dragging");
        dragSourceId = null;
        document.querySelectorAll(".customise-row.drag-over").forEach((r) => r.classList.remove("drag-over"));
        try { row.releasePointerCapture(pointerId); } catch (_) {}
      }
      pointerId = null;
      longPressFired = false;
    }

    row.addEventListener("pointerup", endDrag);
    row.addEventListener("pointercancel", endDrag);
  }

  // -------- reorder commits (used by drag, touch, keyboard) --------

  function commitMove(sourceId, targetId) {
    const prefs = currentPrefs();
    const from = prefs.order.indexOf(sourceId);
    const to = prefs.order.indexOf(targetId);
    if (from === -1 || to === -1 || from === to) return;
    const next = TileCustomisation.move(TILES, prefs, from, to);
    applyPrefs(next); persistPrefs(next); renderTiles();
  }

  function moveTileByKey(id, delta) {
    const prefs = currentPrefs();
    const from = prefs.order.indexOf(id);
    if (from === -1) return;
    const to = from + delta;
    if (to < 0 || to >= prefs.order.length) return;
    const next = TileCustomisation.move(TILES, prefs, from, to);
    applyPrefs(next); persistPrefs(next); renderTiles();
    requestAnimationFrame(() => {
      const moved = document.querySelector(`.customise-row[data-tile-id="${id}"]`);
      if (moved) moved.focus();
    });
  }

  function toggleEnabledByKey(id) {
    const tile = TILES[id];
    if (tile && tile.required) return;
    const prefs = currentPrefs();
    const next = TileCustomisation.setEnabled(TILES, prefs, id, prefs.enabled[id] === false);
    applyPrefs(next); persistPrefs(next); renderTiles();
    requestAnimationFrame(() => {
      const moved = document.querySelector(`.customise-row[data-tile-id="${id}"]`);
      if (moved) moved.focus();
    });
  }

  function togglePinnedByKey(id) {
    const tile = TILES[id];
    if (tile && tile.required) return;
    const prefs = currentPrefs();
    const isPinned = prefs.pinned.indexOf(id) !== -1;
    const next = TileCustomisation.setPinned(TILES, prefs, id, !isPinned);
    applyPrefs(next); persistPrefs(next); renderTiles();
    requestAnimationFrame(() => {
      const moved = document.querySelector(`.customise-row[data-tile-id="${id}"]`);
      if (moved) moved.focus();
    });
  }

  // Dismiss edit mode when the user navigates away from Today. The panel
  // lives inside viewToday's subtree so it disappears automatically when
  // setPage replaces #app's children, but the module-level flag needs a
  // matching reset so the next visit starts in non-edit mode.
  function dismissTileEditMode() {
    if (isEditMode()) setEditMode(false);
  }

  async function viewGrades() {
    const box = h("div");
    let gradedOnly = false;
    const toggle = h("label", { class: "small" }, h("input", { type: "checkbox", onchange: (e) => { gradedOnly = e.target.checked; load(); } }), " graded items only");
    setPage("Grades", toggle, box);
    async function load() {
      await fill(box, async () => {
        const rows = await api("/grades" + (gradedOnly ? "?graded_only=true" : ""));
        const byCourse = new Map();
        for (const r of rows) {
          const key = r.course || `Course ${r.courseid}`;
          if (!byCourse.has(key)) byCourse.set(key, []);
          byCourse.get(key).push(r);
        }
        if (!byCourse.size) return h("p", { class: "muted" }, "No grade items.");
        const out = [];
        for (const [course, list] of byCourse) {
          out.push(h("h2", null, course));
          out.push(h("table", null,
            h("thead", null, h("tr", null, h("th", null, "Item"), h("th", null, "Mark"), h("th", null, "Feedback"))),
            h("tbody", null, list.map((r) => {
              const tr = h("tr", null,
                h("td", null, r.itemname), h("td", null, formatGrade(r)), h("td", { class: "small" }, r.feedback || ""));
              // Grade items lack a stable per-row id in the API, so use
              // a composite of course id + itemname. Bookmarking these is
              // best-effort: the row label may not be unique across
              // courses, so two grade items named the same in different
              // courses will collide. The dashboard groups by course, so
              // this is rare; documented behaviour.
              const gid = r.id != null ? r.id : (r.courseid != null ? r.courseid + "/" + r.itemname : null);
              if (gid != null) attachBookmarkContext(tr, { type: "grade", id: gid, label: r.itemname, href: link("grades") });
              return tr;
            }))));
        }
        return out;
      });
    }
    load();
  }

  // Which category a course sits in. The nav payload's category objects
  // carry a `coursenumber` (Moodle's category course-code prefix) but
  // the documented payload does not say which category a course belongs
  // to — so the id is used when it IS there (on the course itself, or on
  // the nav payload's own course entries), and the coursenumber prefix
  // is the fallback. A course that matches neither lands in "Other".
  function courseCategory(course, categories, navCategoryOf) {
    const byId = (id) => categories.find((c) => String(c.id) === String(id));
    if (course.categoryid != null) {
      const cat = byId(course.categoryid);
      if (cat) return cat;
    }
    const fromNav = navCategoryOf && navCategoryOf.get(String(course.id));
    if (fromNav != null) {
      const cat = byId(fromNav);
      if (cat) return cat;
    }
    const short = String(course.shortname || "").toUpperCase();
    for (const cat of categories) {
      const cn = String(cat.coursenumber || "").toUpperCase();
      if (cn && (short === cn || short.startsWith(cn))) return cat;
    }
    return null;
  }

  async function viewCourses() {
    const box = h("div");
    setPage("Courses", box);
    await fill(box, async () => {
      const inst = currentInstance();
      // The nav payload is optional: without it the page falls back to
      // the flat, alphabetical list it always showed.
      const [list, nav] = await Promise.all([
        api("/courses"),
        api("/courses/nav").catch(() => null),
      ]);
      // Course id → category id, taken from whichever nav list carries
      // one. /api/courses has no category field today, so this is where
      // the mapping comes from.
      const navCategoryOf = new Map();
      // /api/courses rows carry `categoryid`; Moodle's own recent and
      // timeline lists do NOT expose a category, so the enrolled-course
      // list is the authoritative mapping and goes first.
      for (const c of [].concat(
        Array.isArray(list) ? list : [],
        nav && Array.isArray(nav.recent) ? nav.recent : [],
        nav && nav.timeline && Array.isArray(nav.timeline.all) ? nav.timeline.all : []
      )) {
        if (c && c.categoryid != null && !navCategoryOf.has(String(c.id))) {
          navCategoryOf.set(String(c.id), c.categoryid);
        }
      }
      // Two visible sections: starred courses pinned at the top, all
      // others underneath. Within each section we sort by fullname so
      // the order is stable across renders. The split is the whole point
      // of the star — a course that you star should immediately and
      // obviously leave the regular list.
      const starred = list.filter((c) => c.isfavourite).sort(
        (a, b) => (a.fullname || "").localeCompare(b.fullname || "")
      );
      const others = list.filter((c) => !c.isfavourite).sort(
        (a, b) => (a.fullname || "").localeCompare(b.fullname || "")
      );
      const renderRow = (c) => {
        // Star button — toggles the course's `isfavourite` field via the
        // POST /api/courses/{id}/favourite endpoint. Local state is the
        // optimistic copy; on failure we revert and show the reason.
        // After a successful toggle we re-render the whole page so the
        // course moves between the two sections immediately (the
        // in-place glyph flip is a nice-to-have but the cross-section
        // move is what the user asked for).
        const star = h("button", {
          type: "button",
          "aria-label": c.isfavourite ? "Unstar this course" : "Star this course",
          "aria-pressed": c.isfavourite ? "true" : "false",
          class: "fav-star" + (c.isfavourite ? " on" : ""),
          title: c.isfavourite ? "Starred — click to remove from Starred" : "Click to star",
          onclick: async () => {
            const next = !c.isfavourite;
            star.disabled = true;
            try {
              await api(`/courses/${c.id}/favourite`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ favourite: next }),
              });
              // Refetch + rerender so the course visibly moves between
              // sections. The local c.isfavourite is now stale; the
              // fresh list from /api/courses is the new truth.
              const fresh = await api("/courses");
              await fill(box, async () => renderCourses(fresh));
            } catch (e) {
              // Revert + show reason via the title tooltip so the user
              // sees the error without losing the rest of the page.
              star.title = e.message;
            } finally {
              star.disabled = false;
            }
          },
        }, c.isfavourite ? "★" : "☆");
        const row = h("div", { class: "card row" },
          star, " ",
          h("a", { href: link("course/" + c.id) }, c.fullname),
          h("span", { class: "chip" }, c.shortname));
        // Right-click bookmarking — the row's star button is the Moodle
        // favourite feature (c.isfavourite), which is unrelated to the
        // localStorage-backed bookmarks list. Right-click adds the course
        // to the Bookmarks dashboard without touching Moodle's star.
        attachBookmarkContext(row, {
          type: "course",
          id: c.id,
          label: c.fullname,
          href: link("course/" + c.id),
        });
        return row;
      };
      // Sibling of viewCourses's inline render — pulled out so the
      // star click handler can re-invoke it after a toggle. The list
      // passed in is expected to already carry the up-to-date
      // isfavourite from the most recent /api/courses response.
      function renderCourses(allCourses) {
        const s = allCourses.filter((c) => c.isfavourite).sort(
          (a, b) => (a.fullname || "").localeCompare(b.fullname || "")
        );
        const o = allCourses.filter((c) => !c.isfavourite).sort(
          (a, b) => (a.fullname || "").localeCompare(b.fullname || "")
        );
        const sections = [];
        // Starred section: always rendered when there's at least one
        // starred course. Empty state ("No starred courses yet") is
        // suppressed — the user can see their unstarred list below;
        // a "nothing here" message would just add visual noise.
        if (s.length > 0) {
          sections.push(
            h("section", { class: "courses-section starred" },
              h("h2", { class: "section-head" },
                h("span", { class: "section-icon" }, "★"),
                " Starred ",
                h("span", { class: "section-count muted small" }, `(${s.length})`)),
              s.map(renderRow))
          );
        }
        // Recently accessed — Moodle's own "recently viewed courses".
        // A compact strip of links, not another list of cards.
        const recent = nav && Array.isArray(nav.recent) ? nav.recent : [];
        if (recent.length) {
          sections.push(
            h("section", { class: "courses-section" },
              h("h2", { class: "section-head" },
                h("span", { class: "section-icon" }, "↻"),
                " Recently accessed ",
                h("span", { class: "section-count muted small" }, `(${recent.length})`)),
              h("div", { class: "course-recent" },
                recent.map((r) => h("a", { class: "course-recent-link", href: link("course/" + r.id) },
                  r.shortname || r.fullname))))
          );
        }
        sections.push(
          h("section", { class: "courses-section" },
            h("h2", { class: "section-head" },
              h("span", { class: "section-icon" }, "☆"),
              " All courses ",
              h("span", { class: "section-count muted small" }, `(${o.length})`)),
            o.length > 0
              ? renderCourseList(o)
              : h("p", { class: "muted small" }, "No courses — enrol in one on Moodle and it'll appear here."))
        );
        return sections;
      }
      // The list, grouped under small category sub-headings. With no
      // nav data the list stays flat and alphabetical, exactly as it was
      // before — the grouping is an addition, not a replacement.
      function renderCourseList(courses) {
        const cats = nav && Array.isArray(nav.categories)
          ? nav.categories.filter((c) => c.visible !== false)
          : [];
        if (!cats.length) return courses.map(renderRow);
        const decorated = courses.map((c) => ({ course: c, cat: courseCategory(c, cats, navCategoryOf) }));
        decorated.sort((a, b) => {
          const ao = a.cat && a.cat.sortorder != null ? a.cat.sortorder : 1e9;
          const bo = b.cat && b.cat.sortorder != null ? b.cat.sortorder : 1e9;
          if (ao !== bo) return ao - bo;
          const an = a.cat ? a.cat.name : "";
          const bn = b.cat ? b.cat.name : "";
          if (an !== bn) return an.localeCompare(bn);
          return (a.course.fullname || "").localeCompare(b.course.fullname || "");
        });
        // When no course could be placed in a category the grouping adds
        // nothing but a heading — fall back to the flat list.
        if (!decorated.some((d) => d.cat)) return courses.map(renderRow);
        const nodes = [];
        let last = null;
        for (const d of decorated) {
          const name = d.cat ? d.cat.name : "Other";
          if (name !== last) {
            nodes.push(h("h3", { class: "course-group-head" },
              name,
              d.cat && d.cat.coursenumber ? h("span", { class: "muted small" }, ` (${d.cat.coursenumber})`) : null));
            last = name;
          }
          nodes.push(renderRow(d.course));
        }
        return nodes;
      }
      return renderCourses(list);
    });
  }

  // ---------- activity content (Moodle's own HTML, sandboxed) ----------
  //
  // A course page lists modules but you cannot open them, and the
  // assignments list wants the same content. Both go through
  // GET /api/courses/activity?cmid=<id> and render Moodle's HTML in a
  // SANDBOXED iframe (srcdoc + sandbox="allow-scripts") — never injected
  // into the dashboard's DOM, where Moodle's markup and styles would
  // fight the dashboard's CSS.
  //
  // This mirrors the quiz-attempt iframe (see buildQuestionCard): a
  // <base href> pointing at the Moodle origin so relative images and
  // links resolve against Moodle, Moodle's own <script> bootstrap
  // stripped (the frame has no Moodle session, so requirejs/MathJax only
  // throw and spew console errors), and a resize script that posts the
  // content height back so the frame grows with its content instead of
  // clipping it.

  // The Moodle base URL for an instance, cached per instance. Needed for
  // the frame's <base href>; best-effort — without it the content still
  // renders, but relative images and links resolve against lectern-web's
  // origin instead of Moodle's.
  const _activityBaseUrls = new Map();
  async function activityBaseUrl(inst) {
    if (_activityBaseUrls.has(inst)) return _activityBaseUrls.get(inst);
    let url = null;
    try {
      const r = await api(`/instance-base-url?instance=${encodeURIComponent(inst)}`);
      if (r && r.base_url) url = r.base_url;
    } catch (e) {
      // No base URL configured for this instance — carry on without one.
    }
    _activityBaseUrls.set(inst, url);
    return url;
  }

  // Activity images point at /pluginfile.php/…, which authenticates off
  // the browser's MoodleSession cookie — and the frame has no session, so
  // every diagram 401s (the same trap the quiz question renderer hit).
  // /api/moodle-file fetches it SERVER-side with the token the server
  // already holds, so the token never reaches the browser.
  //
  // Two rules, both learned the hard way:
  //   - the rewritten URL must be ABSOLUTE. The frame carries a
  //     <base href="https://moodle…">, and a src beginning with "/"
  //     resolves against the BASE's origin — a root-relative
  //     /api/moodle-file would be fetched from Moodle and 404.
  //   - only the pluginfile.php/… part of the URL is kept; the proxy
  //     rejects anything that is not a pluginfile path.
  // URLs that already point at the proxy are left alone, so this is a
  // no-op when the service rewrites them server-side.
  function rewritePluginFiles(html, instance) {
    return String(html || "").replace(
      /(\bsrc\s*=\s*)(["'])([^"']*pluginfile\.php\/[^"']*)\2/gi,
      (m, attr, q, url) => {
        if (url.indexOf("/api/moodle-file") !== -1) return m;
        const start = url.indexOf("pluginfile.php/");
        let path = url.slice(start);
        const cut = path.search(/[?#]/);
        if (cut !== -1) path = path.slice(0, cut);
        return `${attr}${q}${location.origin}/api/moodle-file?path=${encodeURIComponent(path)}&instance=${encodeURIComponent(instance)}${q}`;
      }
    );
  }

  // Build the srcdoc for one activity. Same three pieces as the quiz
  // frame: the base tag, Moodle's compiled theme CSS, and an injected
  // script that reports the content height and drops the icon glyphs
  // whose webfont the sandboxed frame cannot load.
  function activityDoc(html, baseHref, key, instance) {
    const baseTag = baseHref ? `<base href="${baseHref}">` : "";
    // The revision segment is REQUIRED on Moodle 4.x —
    // /theme/styles.php/remui/all 404s, which left every quiz question
    // unstyled until it was added. -1 means "current revision".
    const stylesheetTags = baseHref
      ? `<link rel="stylesheet" href="${baseHref}/theme/styles.php/remui/-1/all">`
      : "";
    const compatCss = `<style>
  /* remui is a full site theme: it stretches html/body to fill the
     viewport and assumes a wide page. Inside a narrow auto-sized frame
     that hides parts of the content and makes the frame's own height
     feed back into the measurement. Force content height.
     (No backticks in here: this whole block lives inside a JS template
     literal.) */
  html,body{background:#fff;color:#1f2430;margin:0;padding:0;height:auto!important;min-height:0!important}
  body{padding:12px 14px;font-size:15px;line-height:1.55;overflow-wrap:break-word}
  img,svg,video{max-width:100%;height:auto}
  table{max-width:100%}
  /* remui draws its icons as ::before/::after glyphs from an icon
     webfont. The sandboxed frame cannot load that font (CORS: the frame
     has an opaque origin), so each glyph falls back to a normal serif
     and the private-use codepoint renders as a stray LETTER. The
     runtime pass below tags those, and this rule removes them; the
     text label next to each one is untouched. */
  .lectern-broken-before::before{content:none!important;display:none!important}
  .lectern-broken-after::after{content:none!important;display:none!important}
</style>`;
    const script = `<script>
  (function(){
    // Measure the BODY's child boxes — never documentElement.scrollHeight.
    // Inside an iframe that is at least the VIEWPORT height, so once the
    // parent grows the frame to fit, that growth becomes the next
    // measurement and the frame could then only ever grow.
    function report(){
      try {
        var bottom = 0;
        var kids = document.body.children;
        for (var i = 0; i < kids.length; i++) {
          var el = kids[i];
          var r = el.getBoundingClientRect();
          if (r.height === 0 && r.width === 0) continue;
          var mb = parseFloat(getComputedStyle(el).marginBottom) || 0;
          if (r.bottom + mb > bottom) bottom = r.bottom + mb;
        }
        var h = Math.ceil(bottom) + 8;
        parent.postMessage({kind:'lectern-activity-resize', key:'${key}', height: Math.max(h, 120)}, '*');
      } catch(e){}
    }
    report();
    window.addEventListener('load', report);
    if (document.images) Array.from(document.images).forEach(function(img){
      if (!img.complete) img.addEventListener('load', report);
    });
    try { new ResizeObserver(report).observe(document.body); } catch(e){}
    // Drop icon glyphs whose webfont failed to load. Pseudo-element
    // content is invisible to textContent, so this has to be read back
    // off getComputedStyle.
    //
    // Chrome serialises a pseudo-element's content as the RESOLVED
    // characters in quotes — a private-use codepoint comes back as the
    // character itself, not as a "\f0e7" escape — so the test has to be
    // on the codepoint, not on a hex escape in the string.
    function dropBrokenIcons(){
      var els = document.querySelectorAll('*');
      for (var i = 0; i < els.length; i++) {
        var el = els[i];
        if (el.classList && (el.classList.contains('lectern-broken-before')
              || el.classList.contains('lectern-broken-after'))) continue;
        var props = ['::before', '::after'];
        for (var j = 0; j < props.length; j++) {
          var c;
          try { c = getComputedStyle(el, props[j]).content; } catch (e) { continue; }
          if (!c || c === 'none' || c === 'normal') continue;
          var hit = false;
          if (c.length === 3 && (c.charAt(0) === '"' || c.charAt(0) === "'")) {
            var cp = c.charCodeAt(1);
            hit = cp >= 0xE000 && cp <= 0xF8FF;
          }
          // Moodle's custom radio draws a LITERAL one-character ::after —
          // content "K", not a codepoint. It is never meaningful text, so
          // drop it too.
          if (!hit) {
            var tag = (el.tagName || '').toLowerCase();
            hit = tag === 'input' && /^["'][^"']{1,2}["']$/.test(c.trim());
          }
          if (hit && el.classList) {
            el.classList.add(props[j] === '::before' ? 'lectern-broken-before' : 'lectern-broken-after');
          }
        }
      }
    }
    dropBrokenIcons();
    window.addEventListener('load', dropBrokenIcons);
    if (document.fonts && document.fonts.ready && document.fonts.ready.then) {
      try { document.fonts.ready.then(dropBrokenIcons); } catch(e){}
    }
  })();
</script>`;
    return `<!DOCTYPE html><html><head><meta charset="utf-8">${baseTag}${stylesheetTags}${compatCss}</head><body>${stripMoodleScripts(rewritePluginFiles(html, instance))}${script}</body></html>`;
  }

  // One activity, rendered as a sandboxed iframe. Returns null when
  // Moodle sent no HTML — the caller falls back to the plain-text
  // `text` field then.
  function activityFrame(activity, key, baseHref, instance) {
    const html = activity.content_html || "";
    if (!html) return null;
    return h("iframe", {
      // allow-same-origin is deliberately NOT set. Combining it with
      // allow-scripts on a srcdoc frame (which inherits the parent
      // origin) is the textbook sandbox escape: any script in the frame
      // can reach parent.document and defeat the isolation entirely.
      // Without it the frame gets an opaque origin, which still loads
      // cross-origin CSS fine.
      sandbox: "allow-scripts",
      srcdoc: activityDoc(html, baseHref, key, instance),
      style: "width:100%;border:1px solid var(--line);border-radius:6px;height:200px;display:block;background:#fff;",
      "data-activity-key": String(key),
      title: activity.name || "Activity",
    });
  }

  // Activity frames auto-size: the injected script posts its content
  // height and the parent resizes the matching frame. Registered once at
  // module scope because activity frames live in more than one view
  // (the course page and the assignments list).
  window.addEventListener("message", (ev) => {
    if (!ev.data || ev.data.kind !== "lectern-activity-resize") return;
    const key = String(ev.data.key);
    if (!/^\d+$/.test(key)) return;
    document.querySelectorAll(`iframe[data-activity-key="${key}"]`).forEach((f) => {
      f.style.height = `${ev.data.height}px`;
    });
  });

  // The route's `meta` object carries whatever extra the service found
  // (completion status and friends). Render the scalar entries as small
  // key/value pairs; anything nested is left alone rather than dumped
  // as JSON.
  function activityMeta(activity) {
    const meta = activity.meta;
    if (!meta || typeof meta !== "object" || Array.isArray(meta)) return null;
    const entries = Object.entries(meta).filter(([, v]) =>
      v != null && ["string", "number", "boolean"].includes(typeof v));
    if (!entries.length) return null;
    return h("div", { class: "activity-meta small muted" },
      entries.map(([k, v]) => h("span", { class: "activity-meta-item" }, `${k}: ${v}`)));
  }

  // Fetch one activity and render it into `host`. A failed fetch shows
  // the reason — the activity route answers 404 with {"error": reason},
  // and api() puts that reason in the message.
  async function loadActivity(host, cmid, instance, modname) {
    const inst = instance || currentInstance();
    host.replaceChildren(loading());
    try {
      const activity = await api(`/courses/activity?cmid=${encodeURIComponent(cmid)}&instance=${encodeURIComponent(inst)}`);
      const base = await activityBaseUrl(inst);
      const frame = activityFrame(activity, cmid, base, inst);
      const meta = activity.meta && typeof activity.meta === "object" ? activity.meta : {};
      // A `url` activity has no content of its own — the point of it is
      // the page it links to, which the service reports in the meta.
      const external = meta.externalurl || meta.url || null;
      // replaceChildren() stringifies a null argument into the literal
      // text "null", so the optional parts are filtered out first.
      host.replaceChildren(...[
        h("div", { class: "activity-head" },
          h("strong", null, activity.name || "Activity"),
          activity.modname ? h("span", { class: "chip" }, activity.modname) : null,
          activity.url ? h("a", { href: activity.url, target: "_blank", rel: "noopener", class: "small" }, "Open in Moodle") : null),
        frame,
        // No Moodle HTML → the plain-text fallback, which is the only
        // content this activity has.
        !frame && activity.text ? h("p", { class: "body" }, activity.text) : null,
        !frame && !activity.text ? h("p", { class: "muted small" }, "Moodle returned no content for this activity.") : null,
        !frame && external ? h("p", null, h("a", { href: external, target: "_blank", rel: "noopener" }, "Open the linked page")) : null,
        activityMeta(activity),
        // The write actions for this activity — a poll's options to vote
        // in, and the private "mark complete" toggle.
        activityActions(activity.modname || modname, cmid, inst),
      ].filter(Boolean));
    } catch (e) {
      showError(host, e);
    }
  }

  // The write actions for one activity. Everything in here WRITES to
  // Moodle, so it only appears once the student opens the activity —
  // and the ones other people can see ask first.
  //
  // The actions are deliberately per-module: a poll offers a vote, a
  // workshop offers a submission box, and everything gets the private
  // "mark complete" toggle.
  function activityActions(modname, cmid, instance) {
    const box = h("div", { class: "activity-actions" });

    if (modname === "choice") {
      const list = h("div", { class: "poll-options" });
      const note = h("p", { class: "muted small" }, "Loading the options…");
      list.append(note);
      box.append(h("h4", { class: "activity-actions-title" }, "Your vote"), list);
      api(`/polls/${encodeURIComponent(cmid)}`)
        .then((poll) => {
          note.remove();
          const options = poll.options || [];
          if (!options.length) {
            list.append(h("p", { class: "muted small" }, "This poll has no options."));
            return;
          }
          const done = h("p", { class: "muted small" });
          list.append(done);
          for (const opt of options) {
            const votes = opt.votes != null ? ` (${opt.votes})` : "";
            const btn = h("button", { type: "button", class: "poll-option" },
              `${opt.text}${votes}`);
            btn.addEventListener("click", async () => {
              // A vote is visible to the class, and it cannot be taken
              // back quietly — so it asks first.
              if (!window.confirm(`Vote for "${opt.text}"?\n\nYour vote is visible to the class.`)) return;
              btn.disabled = true;
              try {
                const r = await api(`/polls/${encodeURIComponent(cmid)}/vote`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ option_id: opt.id }),
                });
                done.textContent = r && r.status === "ok"
                  ? "Your vote is recorded."
                  : (r && r.reason) || "Moodle refused the vote.";
              } catch (e) {
                done.textContent = e.message || "The vote could not be recorded.";
                btn.disabled = false;
              }
            });
            list.append(h("div", { class: "poll-row" },
              btn,
              opt.selected ? h("span", { class: "chip ok" }, "your vote") : null));
          }
        })
        .catch((e) => {
          note.textContent = (e && e.message) || "Could not load the poll.";
        });
    }

    // Marking an activity complete is private to the student and
    // reversible, so it gets no confirmation dialog.
    const markBtn = h("button", { type: "button", class: "ghost" }, "Mark complete");
    markBtn.addEventListener("click", async () => {
      markBtn.disabled = true;
      try {
        const r = await api(`/activities/${encodeURIComponent(cmid)}/complete`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ completed: true }),
        });
        markBtn.textContent = r && r.status === "ok" ? "Marked complete" : "Marking complete is not available here";
        if (r && r.status !== "ok") markBtn.disabled = false;
      } catch (e) {
        markBtn.textContent = (e && e.message) || "Could not mark this complete.";
        markBtn.disabled = false;
      }
    });
    box.append(h("h4", { class: "activity-actions-title" }, "Actions"), markBtn);

    return box;
  }

  // A panel that opens one activity's content. Inline, so the course
  // section's <details> keeps working: collapsing the section folds the
  // panel away with it. Returns the button and the body separately, so
  // a caller can place the button wherever it reads best.
  function activityPanel(cmid, instance, modname) {
    const body = h("div", { class: "activity-body", hidden: true });
    const button = h("button", { type: "button", class: "activity-toggle", "aria-expanded": "false" }, "Open activity");
    let loaded = false;
    button.addEventListener("click", async () => {
      const open = body.hidden;
      body.hidden = !open;
      button.setAttribute("aria-expanded", open ? "true" : "false");
      button.textContent = open ? "Hide activity" : "Open activity";
      if (open && !loaded) {
        loaded = true;
        await loadActivity(body, cmid, instance, modname);
      }
    });
    return { button, body };
  }

  // What the student has actually done in an activity, as a chip. The
  // six states come from /api/courses/{id}/state — the same vocabulary
  // the server uses, so a chip never renders an undefined word.
  //
  // "unknown" is deliberately NOT shown: Moodle's generic completion
  // tracking is off for most of these courses, so plenty of activities
  // legitimately have no state. A chip saying nothing is noise.
  const ACTIVITY_STATE_LABELS = {
    graded: { text: "Graded", cls: "ok" },
    submitted: { text: "Submitted", cls: "" },
    completed: { text: "Done", cls: "ok" },
    in_progress: { text: "In progress", cls: "warn" },
    not_started: { text: "Not started", cls: "" },
  };

  function activityStateChip(state) {
    const meta = ACTIVITY_STATE_LABELS[state];
    if (!meta) return null;
    return h("span", { class: "chip state " + meta.cls }, meta.text);
  }

  function moduleNode(m, hosts) {
    const files = (m.files || []).map((f) => {
      const isPdf = (f.mimetype || "").includes("pdf") || /\.pdf$/i.test(f.filename || "");
      const holder = h("div");
      const row = h("li", null,
        h("a", { href: fileHref(f.fileurl), target: "_blank", rel: "noopener" }, f.filename),
        " ", h("span", { class: "muted small" }, f.filesize ? Math.round(f.filesize / 1024) + " KB" : ""),
        isPdf ? [" ", h("button", { type: "button", onclick: (e) => {
          if (holder.firstChild) { holder.replaceChildren(); e.target.textContent = "Preview"; return; }
          holder.append(h("iframe", { class: "preview", src: fileHref(f.fileurl), title: f.filename }));
          e.target.textContent = "Hide";
        } }, "Preview")] : null,
        holder);
      return row;
    });
    // The course-contents payload's module id IS the course module id
    // (cmid) — there is no separate activity instance id in it — so it
    // is what /api/courses/activity?cmid= expects.
    const panel = m.id != null ? activityPanel(m.id, currentInstance(), m.modname) : null;
    // The student's own state in this activity. It arrives later than the
    // page does, so the chip lives in a host element that is filled in
    // when the state comes back.
    const chipHost = h("span", { class: "state-host" });
    const detailLine = h("div", { class: "body small muted" });
    if (hosts && m.id != null) hosts.set(String(m.id), { chip: chipHost, detail: detailLine });
    return h("div", { class: "card" },
      h("div", { class: "row" },
        h("div", null,
          m.url ? h("a", { href: m.url, target: "_blank", rel: "noopener" }, m.name) : h("span", null, m.name),
          m.description ? h("div", { class: "body small muted" }, m.description) : null,
          detailLine),
        h("div", { class: "row-actions" },
          chipHost,
          h("span", { class: "chip" }, m.modname),
          panel ? panel.button : null)),
      files.length ? h("ul", { class: "plain" }, files) : null,
      panel ? h("div", { class: "activity-panel" }, panel.body) : null);
  }

  async function viewCourse(id) {
    const head = h("div");
    const box = h("div");
    setPage("Course", head, box);
    // Everything loads per course, on open.
    fill(head, async () => {
      const [courses, progress, ann, forums] = await Promise.all([
        api("/courses"), api(`/courses/${id}/progress`).catch(() => null),
        api(`/courses/${id}/announcements`).catch(() => null), api(`/courses/${id}/forums`).catch(() => null)]);
      const c = courses.find((x) => String(x.id) === String(id));
      document.querySelector("h1").textContent = c ? c.fullname : `Course ${id}`;
      return [
        progress ? h("p", { class: "small" }, progress.total ? `Progress: ${progress.completed} of ${progress.total} activities complete` : progress.note) : null,
        h("p", null,
          h("a", { href: link(`course/${id}/announcements`) }, `Announcements${ann ? ` (${ann.length})` : ""}`), " · ",
          h("a", { href: link(`course/${id}/forums`) }, `Forums${forums ? ` (${forums.length})` : ""}`)),
      ];
    });
    fill(box, async () => {
      const sections = await api(`/courses/${id}/contents`);
      const inst = currentInstance();
      // cmid -> the element that will hold the state chip. The chip is
      // filled in when the state arrives, so the page itself is not held
      // up by it — reading a course's per-activity state can take a few
      // seconds, and the student should see the course meanwhile.
      const hosts = new Map();
      // Which sections are open is remembered PER COURSE PER INSTANCE
      // (see course-sections.js). First visit folds everything.
      const open = LecternCourseSections.resolveOpen(localStorage, inst, id);
      const nodes = [];
      const details = [];

      for (const sec of sections) {
        const mods = sec.modules || [];
        const name = (sec.name || "").trim() || "General";
        const body = h("div", { class: "course-section-body" },
          sec.summary ? h("div", { class: "body small muted" }, sec.summary) : null,
          mods.length ? mods.map((m) => moduleNode(m, hosts))
                      : h("p", { class: "small muted" }, "No activities in this section."));
        const head = h("summary", { class: "course-section-head" },
          h("span", { class: "course-section-name" }, name),
          h("span", { class: "course-section-count" },
            `${mods.length} activit${mods.length === 1 ? "y" : "ies"}`));
        const det = h("details", { class: "course-section" }, head, body);
        det.open = open.has(String(sec.id));
        det.dataset.sectionId = String(sec.id);
        // Attached AFTER the initial state is set, so restoring the
        // stored state does not immediately rewrite it.
        det.addEventListener("toggle", () => {
          const set = LecternCourseSections.resolveOpen(localStorage, inst, id);
          LecternCourseSections.save(localStorage, inst, id,
            LecternCourseSections.withOpen(set, sec.id, det.open));
        });
        details.push(det);
        nodes.push(det);
      }

      const setAll = (openIt) => {
        for (const det of details) det.open = openIt;
        LecternCourseSections.save(localStorage, inst, id,
          openIt ? LecternCourseSections.allOpenState(sections) : new Set());
      };
      const expandAll = h("button", { type: "button", onclick: () => setAll(true) }, "Expand all");
      const collapseAll = h("button", { type: "button", onclick: () => setAll(false) }, "Collapse all");
      const count = h("span", { class: "small muted" },
        `${sections.length} section${sections.length === 1 ? "" : "s"}`);

      // The per-activity state is fetched AFTER the page is on screen and
      // patched in when it lands. Reading it can take several seconds
      // (Moodle wants one call per quiz), and the student should be
      // looking at the course while that happens. A failure is silent:
      // the course still renders, just without the chips.
      api(`/courses/${id}/state`).then((state) => {
        for (const row of ((state && state.activities) || [])) {
          if (!row || row.state === "unknown") continue;
          const host = hosts.get(String(row.cmid));
          if (!host) continue;
          const chip = activityStateChip(row.state);
          if (chip) host.chip.replaceChildren(chip);
          if (row.detail) host.detail.textContent = row.detail;
        }
      }).catch(() => { /* the course still renders without the chips */ });

      return [h("div", { class: "course-section-controls" }, expandAll, " ", collapseAll, " ", count), ...nodes];
    });
  }


  async function viewAnnouncements(id) {
    const box = h("div");
    setPage("Announcements", h("p", null, h("a", { href: link("course/" + id) }, "← Course")), box);
    await fill(box, async () => {
      const list = await api(`/courses/${id}/announcements`);
      if (!list.length) return h("p", { class: "muted" }, "No announcements.");
      return list.map((a) => h("div", { class: "card" },
        h("div", { class: "row" }, h("strong", null, a.name), h("span", { class: "muted small" }, `${a.author || ""} · ${formatRelative(a.timemodified)}`)),
        h("div", { class: "body" }, a.message)));
    });
  }

  async function viewForums(id) {
    const box = h("div");
    setPage("Forums", h("p", null, h("a", { href: link("course/" + id) }, "← Course")), box);
    await fill(box, async () => {
      const list = await api(`/courses/${id}/forums`);
      if (!list.length) return h("p", { class: "muted" }, "No forums.");
      return list.map((f) => h("div", { class: "card" },
        h("a", { href: link("forum/" + f.id + "?c=" + id) }, f.name), " ", h("span", { class: "chip" }, f.type),
        f.intro ? h("div", { class: "body small muted" }, f.intro) : null));
    });
  }

  async function viewForum(id) {
    const box = h("div");
    const newTopicStatus = h("span", { class: "small muted" });
    const subjectInput = h("input", { type: "text", placeholder: "Subject", class: "search-input" });
    const messageInput = h("textarea", { rows: 4, placeholder: "Message…", class: "reply-input" });
    const submitTopic = async () => {
      const subject = subjectInput.value;
      const message = messageInput.value;
      if (!subject.trim() || !message.trim()) {
        newTopicStatus.textContent = "Subject and message are required.";
        return;
      }
      newTopicStatus.textContent = "Posting…";
      subjectInput.disabled = true;
      messageInput.disabled = true;
      try {
        const r = await api(`/forums/${id}/discussions`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ subject, message }),
        });
        if (r.status === "error") {
          newTopicStatus.textContent = r.reason || "Failed to create topic";
        } else {
          newTopicStatus.textContent = "Topic created — opening it…";
          // Hop straight into the new discussion so the user lands on
          // their post. router() rebuilds the page; we just call it with
          // the new id.
          location.hash = "#/discussion/" + r.discussion_id + "/" + id;
        }
      } catch (e) {
        newTopicStatus.textContent = e.message;
      } finally {
        subjectInput.disabled = false;
        messageInput.disabled = false;
      }
    };
    setPage("Discussions",
      // New-topic form sits ABOVE the discussion list so the affordance is
      // visible without scrolling. Collapsed into a tight form so it
      // doesn't dwarf the list.
      h("section", { class: "reply-form" },
        h("h3", null, "New topic"),
        subjectInput, " ", messageInput,
        h("p", null, h("button", { type: "button", onclick: () => submitTopic() }, "Post topic"), " ", newTopicStatus)),
      box);
    await fill(box, async () => {
      const list = await api(`/forums/${id}/discussions`);
      if (!list.length) return h("p", { class: "muted" }, "No discussions.");
      return list.map((d) => {
        const row = h("div", { class: "card row" },
          h("a", { href: link(`discussion/${d.id}/${d.forum_id || id}`) }, d.name),
          h("span", { class: "muted small" }, `${d.userfullname || ""} · ${formatRelative(d.timemodified)} · ${d.numreplies || 0} replies`));
        attachBookmarkContext(row, { type: "discussion", id: d.id, label: d.name, href: link(`discussion/${d.id}/${d.forum_id || id}`) });
        return row;
      });
    });
  }

  async function viewDiscussion(id, forumId) {
    const status = h("span", { class: "small muted" });
    const setMute = async (action) => {
      status.textContent = "…";
      try {
        const r = await api(`/discussions/${id}/${action}?forum_id=${encodeURIComponent(forumId)}`, { method: "POST" });
        status.textContent = r.warning ? r.warning : r.muted ? "Muted" : "Not muted (notifications on)";
      } catch (e) { status.textContent = e.message; }
    };
    const replyStatus = h("span", { class: "small muted" });
    const replyBox = h("textarea", { rows: 4, placeholder: "Write a reply…", class: "reply-input" });
    const submitReply = async () => {
      const message = replyBox.value;
      if (!message.trim()) { replyStatus.textContent = "Reply cannot be empty."; return; }
      replyStatus.textContent = "Sending…";
      replyBox.disabled = true;
      try {
        const r = await api(`/discussions/${id}/posts`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message }),
        });
        if (r.status === "error") {
          replyStatus.textContent = r.reason || "Reply failed";
        } else {
          replyStatus.textContent = "Replied — refreshing…";
          replyBox.value = "";
          // Re-render the post list so the new reply shows up.
          const fresh = await api(`/discussions/${id}/posts`);
          await fill(box, async () => fresh.map((p) => h("div", { class: "card" },
            h("div", { class: "row" }, h("strong", null, p.subject), h("span", { class: "muted small" }, `${p.author || ""} · ${formatRelative(p.timecreated)}`)),
            h("div", { class: "body" }, p.message))));
          replyStatus.textContent = "Replied.";
        }
      } catch (e) {
        replyStatus.textContent = e.message;
      } finally {
        replyBox.disabled = false;
      }
    };
    const box = h("div");
    setPage("Discussion",
      h("p", null, h("button", { type: "button", onclick: () => setMute("mute") }, "Mute"), " ",
        h("button", { type: "button", onclick: () => setMute("unmute") }, "Unmute"), " ", status),
      box,
      // Reply form lives BELOW the post list so the conversation reads
      // top-to-bottom: existing posts first, then the new-reply box. The
      // optimistic update strategy is "don't update local state on send;
      // refetch the canonical post list on success" so a race with another
      // browser tab posting to the same thread can't desync the UI.
      h("section", { class: "reply-form" },
        h("h3", null, "Reply"),
        replyBox,
        h("p", null, h("button", { type: "button", onclick: () => submitReply() }, "Post reply"), " ", replyStatus)));
    await fill(box, async () => {
      const posts = await api(`/discussions/${id}/posts`);
      if (posts[0]) document.querySelector("h1").textContent = posts[0].subject || "Discussion";
      return posts.map((p) => h("div", { class: "card" },
        h("div", { class: "row" }, h("strong", null, p.subject), h("span", { class: "muted small" }, `${p.author || ""} · ${formatRelative(p.timecreated)}`)),
        h("div", { class: "body" }, p.message)));
    });
  }

  async function viewQuizzes() {
    const box = h("div");
    setPage("Quizzes", box);
    // quiz instance id -> the line that will hold its best grade.
    const bestLines = new Map();
    await fill(box, async () => {
      const list = await api("/quizzes");
      if (!list.length) return h("p", { class: "muted" }, "No quizzes.");
      // The best grade per quiz arrives AFTER the list, and is patched in.
      // /api/quizzes/state reads every enrolled course, so on a cold cache
      // it is slow — and blocking the list on it would hold the whole
      // view hostage. Each card gets a placeholder line that is filled in
      // when the grades come back.
      return list.map((q) => {
        const detail = h("div");
        const state = q.in_progress ? "in progress" : q.finished ? `${q.finished} finished` : "not attempted";
        // Start / Resume / Results buttons — only show Results when the
        // user has finished at least one attempt (the showResults fetch
        // is read-only so it's safe to expose everywhere). Start/Resume
        // routes the user into the in-progress view where they can
        // answer, save, and submit.
        //
        // Resume carries the existing attempt id so the attempt view
        // can call GET /attempts/{id} instead of POST start — important
        // because every POST creates a new attempt row on Moodle's
        // side. The attempt view reads `resume_attempt` from the hash
        // when present.
        //
        // Defensive guard: only enable Start/Resume when `q.id` is a
        // positive integer. The previous build would happily build the
        // hash as `#/quiz-attempt/undefined` and dispatch
        // viewQuizAttempt("undefined") if any quiz row was missing its
        // id, which then POSTed `/api/quizzes/undefined/attempts` and
        // returned 405 from the server. The user clicked Start on a
        // Week 9 quiz and saw exactly that. The fallback below renders
        // a non-clickable label so the user sees "no Start" instead
        // of a silent failure.
        // Stash the full quiz row so the attempt view can render a proper
        // breadcrumb + title (the URL hash only carries the cmid, not the
        // display name + course name). The attempt view falls back to
        // fetching /api/quizzes if the stash is missing (e.g. user
        // deep-linked or refreshed), but the common path lands here first.
        const goTo = (extra) => {
          window.__lecternQuizUrl = q.url;
          window.__lecternQuiz = q;
          window.__lecternQuizInstance = currentInstance();
          // Built by routing.quizHref, which is unit-tested — a bare
          // "#/quiz-attempt/<id>" is how the instance used to get lost.
          location.hash = R.quizHref(q.id, extra, currentInstance());
        };
        // Three states, three destinations. A quiz that is already
        // submitted has no in-progress attempt, so it used to fall
        // through to "Start attempt" -> a bare hash with no resume id,
        // which left the attempt page with nothing to load (a silent
        // blank card) AND offered to start a brand-new attempt on a
        // quiz the user had already done. Send them to their review.
        // Four states. A finished quiz gets BOTH actions, not one:
        // Moodle allows unlimited re-attempts on these (the topic
        // quizzes report attempts_allowed = 0), so hiding the retake
        // forced the user into Moodle's own UI to redo one. The retake
        // routes to the attempt page rather than POSTing directly, so
        // the write still needs an explicit click.
        const attemptBtn = q.in_progress
          ? h("button", { type: "button", onclick: () => goTo("?resume=" + q.in_progress_attempt_id) },
              "Resume attempt")
          : q.finished_attempt_id
          ? h("span", { class: "quiz-btn-pair" },
              h("button", { type: "button", onclick: () => goTo("?review=" + q.finished_attempt_id) },
                  "View review"),
              h("button", { type: "button", class: "btn-secondary",
                            onclick: () => goTo("") }, "Retake"))
          : h("button", { type: "button", onclick: () => goTo("") }, "Start attempt");
        // If q.id isn't a positive integer (missing from the API
        // response — happens when the user is running a stale lectern
        // where list_quizzes pre-dates the id field), fall back to a
        // disabled label rather than navigating to
        // `#/quiz-attempt/undefined` and POSTing a 405. The user still
        // gets the Results button for finished quizzes.
        const hasUsableId = Number.isInteger(q.id) && q.id > 0;
        const safeAttemptBtn = hasUsableId
          ? attemptBtn
          : h("span", { class: "muted small", title: "Start attempt unavailable — pull the latest lectern and restart lectern-web." }, "Start unavailable");
        // The best grade Moodle holds for this quiz, when it holds one.
        // A quiz with no retrievable mark (the lecturer disabled review)
        // simply has no best grade — that is expected, not a failure.
        // The line is created empty and filled in when the grades land.
        const bestLine = h("div", { class: "muted small" });
        bestLines.set(String(q.id), bestLine);
        const card = h("div", { class: "card" },
          h("div", { class: "row" }, h("a", { href: q.url, target: "_blank", rel: "noopener" }, q.name), h("span", { class: "chip" }, state)),
          h("div", { class: "muted small" }, `${q.course} · opens ${formatWhen(q.opens) || "–"} · closes ${formatWhen(q.closes) || "–"} · ${q.attempts_taken}/${q.attempts_allowed || "∞"} attempts`),
          bestLine,
          h("div", { class: "quiz-actions" },
            safeAttemptBtn,
            q.finished ? h("button", { type: "button", onclick: () => showResults(q, detail) }, "Results") : null),
          detail);
        attachBookmarkContext(card, { type: "quiz", id: q.id, label: q.name, href: q.url });
        return card;
      });
    });

    // The best grades are fetched after the list is on screen and patched
    // in when they land.
    api("/quizzes/state").then((states) => {
      for (const row of ((states && states.quizzes) || [])) {
        if (!row || row.instance == null || row.best_grade == null) continue;
        const line = bestLines.get(String(row.instance));
        if (!line) continue;
        line.textContent = `Best ${row.best_grade}${row.max_grade != null ? "/" + row.max_grade : ""}`;
      }
    }).catch(() => { /* the list still renders without the best grades */ });
  }

  async function showResults(q, detail) {
    await fill(detail, async () => {
      const r = await api(`/quizzes/results?quiz=${q.id}&course_id=${q.course_id}`);
      const quiz = (r.quizzes || [])[0];
      if (!quiz) return h("p", { class: "muted" }, "No results returned.");
      return quiz.attempts.map((a) => {
        const qs = a.questions || [];
        return h("div", { class: "card" },
          a.error ? h("div", null, h("strong", null, `Attempt ${a.attempt_id}`)) :
          h("div", null, h("strong", null, `Attempt ${a.attempt_id}: ${a.grade != null ? a.grade : "?"} / ${quiz.out_of ?? "?"}`),
            " ", h("span", { class: "muted small" }, formatRelative(a.finished))),
          h("div", { class: "small muted" }, `${a.correct} correct, ${a.partial} partial, ${a.incorrect} incorrect of ${a.questions_total} questions${quizTallyNote(a)}`),
          qs.length ? h("table", null,
            h("thead", null, h("tr", null, h("th", null, "#"), h("th", null, "Type"), h("th", null, "Status"), h("th", null, "Max"))),
            h("tbody", null, qs.map((x) => h("tr", null, h("td", null, x.number ?? ""), h("td", null, x.type), h("td", null, x.status || ""), h("td", null, x.max_mark ?? "")))) ) : null);
      });
    });
  }

  // In-progress quiz attempt view. Handles four concerns:
  //   1. start OR resume (depending on whether the user already has an
  //      in-progress attempt — Moodle returns the same data either way)
  //   2. render each question with the right input control for its type
  //   3. debounced save (every change triggers a PATCH after 500ms idle)
  //   4. explicit submit with a confirm dialog; on submit the page
  //      shows the grade and a way back to the quiz list.
  //
  // The "no auto-submit on tab close" rule is enforced passively: we
  // never attach a beforeunload POST. The save is on every change so
  // closing the tab loses at most one in-flight keystroke.
  //
  // Layout (revised in response to the user's screenshot of how the
  // Moodle attempt page looks — they wanted a breadcrumb + page title
  // at the top, a styled "Back" button inside an outer card, and
  // each question rendered as a two-column card with the number +
  // status + grade on the left and the question body on the right):
  //
  //   Quizzes / Course / Quiz-name     ← breadcrumb (course link, then
  //                                       the quiz name as terminal)
  //   <icon> Quiz-name                 ← h1 with clipboard icon
  //   ┌─────────────────────────────┐
  //   │ [ Back ]                     │
  //   │  ┌─────┬─────────────────┐  │
  //   │  │ Q N │   <iframe>      │  │ ← per-question card, two-column
  //   │  │ St  │    <Answer:>    │  │
  //   │  │ Gr  │   [input]       │  │
  //   │  └─────┴─────────────────┘  │
  //   │  ─── Page 2 of 3 ───         │ ← divider when a quiz spans pages
  //   │  ┌─────┬─────────────────┐  │
  //   │  │ Q N+│   <iframe>      │  │
  //   │  └─────┴─────────────────┘  │
  //   │ [ Submit ]  [ Save in Moodle → ] │
  //   └─────────────────────────────┘
  //
  // The breadcrumb + title use the quiz row stashed on the Start/Resume
  // click (window.__lecternQuiz). When the user lands here without going
  // through /quizzes first (refresh, deep link), we re-fetch
  // /api/quizzes and patch the breadcrumb/title in place.
  async function viewQuizAttempt(quizId) {
    // Moodle's raw ws errors are unreadable end-user copy. Map the ones
    // this flow actually hits onto something that explains what to do.
    function quizErrorText(reason) {
      const s = String(reason || "");
      if (/not allowed to attempt this quiz|attempterror/i.test(s))
        return "This quiz is closed — Moodle only serves the live attempt page while the quiz window is open. Your saved answers are safe on Moodle.";
      if (/already finished|attemptalreadyclosed/i.test(s))
        return "This attempt has already been submitted.";
      if (/invalidparameter/i.test(s))
        return "Moodle rejected the request parameters.";
      if (/noattemptsallowed|attempt limit/i.test(s))
        return "You have no attempts left on this quiz.";
      // Moodle refuses the attempt review when the LECTURER disabled
      // review for that quiz (`noreview`), or when the token's role
      // lacks mod/quiz:reviewmyattempts (`nopermissions`). Neither is
      // fixable from here, and the gradebook column is usually hidden
      // too — so say that plainly instead of echoing Moodle's text.
      if (/noreview|not allowed to review|review this quiz/i.test(s))
        return "Your lecturer has turned off review for this quiz, so the "
             + "questions and per-question marks can't be shown. If a mark "
             + "was recorded it will show on the Grades page.";
      if (/nopermissions|permissions to do that|reviewmyattempts/i.test(s))
        return "Your account isn't allowed to review attempts on this quiz. "
             + "Your marks are still on the Grades page.";
      return reason || "Something went wrong.";
    }
    const status = h("span", { class: "small muted", role: "status" });
    const questionsBox = h("div");
    const submitBtn = h("button", { type: "submit" }, "Submit");
    const startBtn = h("button", { type: "button" }, "Start attempt");
    // "Back" — styled pill link (was a tiny "← Quizzes" text link
    // before; too easy to miss against the question cards). The
    // user-shared reference screenshot shows a similar outlined pill
    // button in the top-left of the outer card.
    const backBtn = h("a", { href: link("quizzes"), class: "quiz-back-btn" }, "Back");
    // Save in Moodle button: shown only when the WS autosave fails.
    // Opens the quiz URL in a new tab where the user's session cookie
    // makes the legacy AJAX endpoint (which Moodle's own UI uses)
    // work. This is the pragmatic workaround for the
    // mod_quiz_save_attempt WS being intermittently broken on this
    // Moodle instance — see the comment in flushSave().
    const saveInMoodleBtn = h("a", {
      href: "#",
      target: "_blank",
      rel: "noopener",
      class: "muted small",
      style: "display:none",
      onclick: (e) => {
        e.preventDefault();
        // Stash the quiz URL when the user clicked Start/Resume, so
        // this button can open the right page in a new tab. Falls
        // back to /quizzes if no URL was stashed (e.g. user landed
        // here via deep link without going through /quizzes first).
        const url = window.__lecternQuizUrl || "/quizzes";
        window.open(url, "_blank");
      },
    }, "Save in Moodle →");

    // Live "N of M answered" tracker. Moodle only reports an exact
    // `totalunanswered` on quizzes that track it, so fall back to
    // counting the per-question stateclasses we already have rather
    // than showing a misleading blank.
    const progressText = h("span", { class: "quiz-progress-text" }, "");
    const progressBar = h("div", { class: "quiz-progress", style: "display:none" },
      progressText);
    function renderProgress(summ) {
      if (!summ || summ.status === "error") { progressBar.style.display = "none"; return; }
      const total = summ.questions_total || 0;
      const unanswered = summ.totalunanswered;
      progressBar.style.display = total ? "" : "none";
      if (!total) { progressText.textContent = ""; return; }
      if (unanswered == null) {
        const answered = (summ.by_state || {});
        const done = Object.entries(answered)
          .filter(([k]) => k !== "notyetanswered" && k !== "unknown")
          .reduce((n, [, v]) => n + v, 0);
        progressText.textContent = `${done} of ${total} answered`;
      } else {
        progressText.textContent = `${total - unanswered} of ${total} answered · ${unanswered} left`;
      }
    }
    async function refreshSummary() {
      if (!attemptId) return;
      try {
        renderProgress(await api(`/quizzes/attempts/${attemptId}/summary?instance=${inst}`));
      } catch (e) {
        progressBar.style.display = "none";   // closed quiz, or offline
      }
    }
    const form = h("form", {
      onsubmit: (e) => { e.preventDefault(); confirmAndSubmit(); },
    }, progressBar, questionsBox, h("p", { class: "quiz-actions" }, submitBtn, " ", saveInMoodleBtn, " ", status));

    // Defensive guard: if the route arrives here with a non-numeric
    // quizId (e.g. the literal string "undefined" when the caller
    // didn't validate `q.id` before navigating), refuse to fire any
    // API calls. Show a clear message + a back link instead of
    // POSTing `/api/quizzes/undefined/attempts` and getting 405 from
    // the server. The viewQuizzes button is the right gate; this is
    // the belt-and-braces fallback.
    //
    // Coerce to Number first — URL hash parts arrive as strings, so
    // Number.isInteger("8816") is false even though "8816" is a
    // perfectly valid positive integer. (This was the bug behind
    // the user's "still get This quiz is missing an id" report:
    // the route dispatched viewQuizAttempt("8816") with the
    // string, the guard rejected it without coercing, and the user
    // saw the misleading "missing an id" message despite the
    // underlying data being perfectly valid.)
    const quizIdNum = Number(quizId);
    if (!Number.isInteger(quizIdNum) || quizIdNum <= 0) {
      startBtn.disabled = true;
      startBtn.style.display = "none";
      status.textContent = "This quiz is missing an id — pull the latest lectern and restart lectern-web to fix the underlying data.";
      status.className = "small quiz-error";
      // Early return — the rest of the function references `attemptId`
      // and friends; bail before declaring them so the function
      // terminates cleanly.
      return;
    }

    // Pull the quiz row stashed on Start/Resume click (if any) so we
    // can render a proper breadcrumb + page title. Only use the
    // stash when it matches the current quizId — a stale stash from
    // a previous quiz would mislead the user about which quiz they're
    // attempting. The guard above has already validated quizIdNum.
    const stashed = (window.__lecternQuiz && Number(window.__lecternQuiz.id) === quizIdNum)
      ? window.__lecternQuiz : null;
    let quizMeta = stashed; // {id, name, course, course_id, url} | null

    // buildBreadcrumb / buildTitleNodes — pure functions over the meta
    // so we can rebuild them after the best-effort fetch when the
    // user deep-linked here without a stash.
    function buildBreadcrumb(meta) {
      const parts = [h("a", { href: link("quizzes") }, "Quizzes")];
      if (meta && meta.course) {
        parts.push(h("span", { class: "quiz-breadcrumb-sep" }, "/"));
        if (meta.course_id) {
          parts.push(h("a", { href: link("course/" + meta.course_id) }, meta.course));
        } else {
          parts.push(h("span", null, meta.course));
        }
      }
      parts.push(h("span", { class: "quiz-breadcrumb-sep" }, "/"));
      parts.push(h("span", { class: "quiz-breadcrumb-current" },
                   (meta && meta.name) || "Quiz attempt"));
      return h("div", { class: "quiz-breadcrumb" }, ...parts);
    }
    // A node, NOT an <h1>: setPage() wraps whatever it is given in an
    // <h1>, so returning one here produced <h1><h1>…</h1></h1> — two
    // <h1> landmarks and invalid markup on every quiz page.
    function buildTitle(meta) {
      const name = (meta && meta.name) || "Quiz attempt";
      return h("span", null,
        h("span", { class: "quiz-title-icon", "aria-hidden": "true" }, "📋"),
        " ", name);
    }

    // Render the initial breadcrumb + title with whatever meta we
    // have (may be null on deep-link). The fetch below patches them
    // in place if we didn't have the stash.
    const breadcrumbNode = buildBreadcrumb(quizMeta);
    const titleNode = buildTitle(quizMeta);
    // Outer card wrapping back button + questions + submit row. The
    // form still wraps questionsBox so the Submit button (type=submit)
    // fires the confirm path.
    const outerCard = h("div", { class: "quiz-attempt-card" }, backBtn, form);
    setPage(titleNode, breadcrumbNode, outerCard, h("p", null, startBtn, " ", status));
    // Hide the form until an attempt has started — the user has to
    // explicitly click Start (which calls POST /quizzes/{id}/attempts
    // and seeds the attempt data). This is the only way a write
    // happens without a click; without it the user lands here but no
    // attempt row exists on Moodle yet.
    form.style.display = "none";
    // Use the coerced number for every subsequent reference. The
    // string `quizId` arg is kept around for the few places that
    // interpolate into a URL path (Moodle's REST endpoints accept
    // either).
    let attemptId = null;
    let questionData = [];

    const hashNow = (location.hash || "").split("?")[1] || "";
    const hashParams = new URLSearchParams(hashNow);
    const resumeId = hashParams.get("resume");
    const reviewId = hashParams.get("review");

    // Which Moodle this quiz lives on. NEVER trust the hash alone:
    // `currentInstance()` falls back to school when `i=` is missing,
    // and a stale hash (a deep link, a reload, or any hash written before
    // the instance was ever in the URL) then posts an college quiz to
    // school and fails with "not accessible". Preference order:
    //   1. the instance we were navigated from (window.__lecternQuizInstance)
    //   2. `i=` in the hash
    //   3. ask the server which instance owns this quiz id
    // Never block page render on guessing which Moodle this is. The
    // stash wins, then `i=` from the hash; the START call sends NO
    // instance at all and lets the server resolve it authoritatively
    // (see _explicit_instance in web/app.py), so a stale hash cannot
    // post to the wrong Moodle even when this guess is wrong.
    // An explicit `?i=` in the hash is the user's current choice and must
    // win over any leftover stash — `window.__lecternQuizInstance` was set when
    // the quizzes list was rendered and was never cleared, so after an
    // instance switch it pinned the page to the OLD Moodle (wrong base URL
    // => wrong theme CSS inside the question iframes).
    const explicitInstance = hashParams.get("i");
    const inst = explicitInstance || window.__lecternQuizInstance || currentInstance();

    // Say what we're doing — but ONLY when we are about to do something.
    // Saying "Loading…" on the Start-attempt path was misleading: there
    // is nothing to load until the user clicks, and it read as a hang.
    if (resumeId || reviewId) {
      status.textContent = "Loading attempt…";
      status.className = "small muted";
    } else {
      status.textContent = "Click Start attempt to begin. Nothing has been sent to Moodle yet.";
      status.className = "small muted";
    }

    // Best-effort: when we didn't have the stash (deep link, refresh,
    // etc.), fetch the quiz list and patch the breadcrumb + title in
    // place. Non-fatal — the page still works without the meta.
    //
    // Deliberately NOT awaited. `/api/quizzes` is the slowest endpoint in
    // the app — it fans out one `mod_quiz_get_user_attempts` call per
    // quiz, so with dozens of quizzes it can take many seconds. The
    // attempt itself does not depend on it, and awaiting it first left
    // the page sitting on "Loading attempt…" with an empty card and a
    // generic title until the whole quiz list came back. Fire and forget;
    // the breadcrumb/title patch in whenever it lands.
    if (!quizMeta) {
      void (async () => {
        try {
          const list = await api("/quizzes");
          const match = (list || []).find((q) => Number(q.id) === quizIdNum);
          if (match) {
            quizMeta = match;
            breadcrumbNode.replaceWith(buildBreadcrumb(quizMeta));
            titleNode.replaceWith(buildTitle(quizMeta));
          }
        } catch (e) {
          // Non-fatal — proceed with the generic title.
        }
      })();
    }

    // Fetch the Moodle base URL for this instance so the question
    // iframes can render with a <base href> pointing at Moodle —
    // otherwise their relative CSS/image paths 404 against lectern-web's
    // origin and the question appears unstyled. Best-effort: if the
    // fetch fails we render without the base tag (the existing
    // behaviour) — the question is still functional, just ugly.
    try {
      const base = await api(`/instance-base-url?instance=${inst}`);
      if (base && base.base_url) {
        window.__lecternInstanceBaseUrl = base.base_url;
      }
    } catch (e) {
      // Non-fatal — proceed without base href.
    }

    // resumeId / reviewId were parsed above (next to the loading state).
    // `?resume=<id>` fetches the live attempt via GET /attempts/{id}
    // instead of POSTing a brand-new start — without it every click on
    // Resume would create an attempt row on Moodle the user then has to
    // abandon. `?review=<id>` opens a submitted attempt's graded review.

    // Put the attempt id in the URL without re-rendering. `location.hash`
    // would fire hashchange and re-enter this view from the top; replaceState
    // updates the address bar only. Without this, starting an attempt and
    // then reloading (or bookmarking, or hitting back) landed on a bare
    // `#/quiz-attempt/<id>` with no resume id, so the page had no idea which
    // attempt was open and told the user to click Start again.
    function pinAttemptToUrl(aid) {
      if (!aid) return;
      try {
        history.replaceState(null, "", R.quizHref(quizIdNum, "?resume=" + aid, currentInstance()));
      } catch (e) { /* older browsers */ }
    }

    const start = async () => {
      startBtn.disabled = true;
      status.textContent = "Starting…";
      try {
        const result = await api(`/quizzes/${quizIdNum}/attempts`, { method: "POST", resolveInstance: true });
        if (result.status === "error") {
          status.textContent = quizErrorText(result.reason);
          status.className = "small quiz-error";
          startBtn.disabled = false;
          return;
        }
        attemptId = result.attemptid;
        questionData = result.questions || [];
        pinAttemptToUrl(attemptId);
        status.textContent = `Started · attempt ${attemptId}`;
        status.className = "small muted";
        startBtn.style.display = "none";
        form.style.display = "";
        renderQuestions();
        void refreshSummary();
      } catch (e) {
        // Network-level failures (route unreachable, fetch threw) —
        // surface with the error styling so the user sees the red
        // box, not a tiny muted status line that's easy to miss.
        status.textContent = e.message;
        status.className = "small quiz-error";
        startBtn.disabled = false;
      }
    };
    startBtn.onclick = start;

    // resume(): fetch an existing in-progress attempt (when the user
    // arrived here from "Resume attempt" on /quizzes) and seed the
    // form with its current draft. Identical UI to a fresh start;
    // the only difference is the data source.
    const resume = async () => {
      startBtn.style.display = "none";
      status.textContent = "Resuming…";
      try {
        const result = await api(`/quizzes/attempts/${resumeId}?instance=${inst}`);
        if (result.status === "error" || !result.attemptid) {
          const why = String(result.reason || "");
          // A finished attempt is not an error — it's the review. Moodle
          // refuses get_attempt_data with [attemptalreadyclosed], so fall
          // back to the review and show what the user actually scored.
          if (/attemptalreadyclosed|already (been )?(submitted|finished)/i.test(why)) {
            await showReview(resumeId);
            return;
          }
          status.textContent = quizErrorText(result.reason);
          status.className = "small quiz-error";
          // The existing attempt may be stale (e.g., quiz closed since
          // the user last opened it). Offer Start as a fallback.
          startBtn.style.display = "";
          startBtn.textContent = "Start a new attempt";
          return;
        }
        attemptId = result.attemptid;
        questionData = result.questions || [];
        pinAttemptToUrl(attemptId);
        status.textContent = `Resumed · attempt ${attemptId}`;
        form.style.display = "";
        renderQuestions();
        void refreshSummary();
      } catch (e) {
        status.textContent = e.message;
        status.className = "small quiz-error";
        startBtn.style.display = "";
        startBtn.textContent = "Start a new attempt";
      }
    };

    if (reviewId) {
      void showReview(reviewId);
    } else if (resumeId) {
      void resume();
    }

    // A submitted attempt, read-only. Same question cards as an
    // in-progress attempt, but the side panel reports the mark instead of
    // "Not graded" and there is no Submit button.
    async function showReview(aid) {
      startBtn.style.display = "none";
      status.textContent = "Loading review…";
      try {
        const rev = await api(`/quizzes/attempts/${aid}/review?instance=${inst}`);
        if (rev.status === "error") {
          status.textContent = quizErrorText(rev.reason);
          status.className = "small quiz-error";
          startBtn.style.display = "";
          startBtn.textContent = "Start a new attempt";
          return;
        }
        questionData = rev.questions || [];
        form.style.display = "";
        submitBtn.style.display = "none";
        submitBtn.disabled = true;
        renderQuestions({ review: rev });
        const tally = [rev.correct && `${rev.correct} correct`]
          .concat([rev.partial && `${rev.partial} partial`, rev.incorrect && `${rev.incorrect} incorrect`,
                   rev.unanswered && `${rev.unanswered} unanswered`,
                   rev.unclassified && `${rev.unclassified} not classified by Moodle`])
          .filter(Boolean).join(", ");
        status.textContent = `Submitted · ${rev.grade != null ? `grade ${rev.grade}` : "no grade shown"}`
          + (tally ? ` · ${tally}` : "");
        status.className = "small muted";
      } catch (e) {
        status.textContent = e.message;
        status.className = "small quiz-error";
      }
    }

    function renderQuestions(opts = {}) {
      // Build a flat list of nodes — per-question cards interleaved
      // with page dividers when the quiz spans more than one page.
      // mod_quiz_get_attempt_data tags each question with `_page` (set
      // by moodle_service.get_quiz_attempt's loop); the divider fires
      // whenever `_page` advances. Single-page quizzes never trigger
      // the divider — a quiz with 5 questions on 1 page renders as 5
      // cards with no divider, matching the "all questions visible"
      // expectation behind the user's "There are also multiple
      // questions" report.
      const nodes = [];
      let lastPage = null;
      questionData.forEach((q, i) => {
        const page = q._page;
        if (lastPage !== null && page !== lastPage && page != null) {
          // Show "Page 2" rather than "Page 2 of 3" because we already
          // know which page we're on; the page_count is exposed via
          // the API but the per-page divider reads cleaner with just
          // the local page number. Users who care about the total
          // can see it in the submit confirmation summary.
          nodes.push(h("div", { class: "quiz-page-divider" },
            `Page ${(page ?? 0) + 1}`));
        }
        lastPage = page;
        nodes.push(buildQuestionCard(q, i, opts.review));
      });
      questionsBox.replaceChildren(...nodes);
      // Listen for input changes bubbling up from the iframes so the
      // debounced save path can fire (the WS save_attempt may still
      // reject our params, but if it works the user gets autosave).
      // When the WS save fails, the user can click "Save in Moodle"
      // below to open the quiz URL in a new tab and use the working
      // legacy AJAX endpoint.
      window.addEventListener("message", (ev) => {
        if (!ev.data) return;
        // Auto-size handler — the iframe's injected ResizeObserver
        // posts its scrollHeight whenever content changes (images
        // load, mathjax typesets, etc.). Resize the iframe to fit.
        if (ev.data.kind === "lectern-quiz-resize") {
          const slot = Number(ev.data.slot);
          // Find the iframe that sent this — the slot is unique per
          // question so we can match by data-slot attribute.
          document.querySelectorAll(`iframe[data-slot="${slot}"]`).forEach((f) => {
            f.style.height = `${ev.data.height}px`;
          });
          return;
        }
        if (ev.data.kind === "lectern-quiz-context") {
          // Hidden sequencecheck fields, harvested when the question
          // rendered. Moodle discards a submission without them while
          // still answering {status: true}, so a missing sequencecheck
          // means the answer silently never saves.
          for (const f of ev.data.fields || []) contextFields.set(f.name, f.value);
          return;
        }
        if (ev.data.kind !== "lectern-quiz-input") return;
        // Key pending answers by Moodle FIELD NAME, not by slot. One
        // slot can own several inputs — a multianswer question has
        // q<uid>:1_sub1_answer, _sub2_answer, _sub3_answer all under
        // slot 1 — so keying by slot silently dropped every sub-question
        // but the last one the user touched.
        pendingAnswers.set(ev.data.name, ev.data.value);
        scheduleSave();
      });
    }

    // Builds the two-column per-question card. Extracted from
    // renderQuestions so the page-divider logic above can stay clean
    // and the question-rendering details (iframe srcdoc, status
    // label, fallback input) live in one focused function. The
    // returned DOM shape:
    //   <div class="quiz-question-card">
    //     <div class="quiz-side-card">
    //       <div class="quiz-side-num">Question N</div>
    //       <div class="quiz-side-status">Not yet answered / Saved / ...</div>
    //       <div class="quiz-side-grade">Mark: Not graded / 1.0 / ...</div>
    //     </div>
    //     <div class="quiz-question-body">
    //       <iframe sandbox="..." srcdoc="..."> ← or a fallback input
    //     </div>
    //   </div>
    function buildQuestionCard(q, i, review) {
      const slot = q.slot ?? i;
      const type = (q.type || "").toLowerCase();
      // Prefer Moodle's own question HTML when present — it has the
      // correct input field names, validation, file-upload widgets,
      // and any inline behaviour the question type expects. We
      // sandbox it so scripts can't reach into the parent window and
      // the parent can't reach into the iframe's DOM. The injected
      // script below posts a custom message on every input event so
      // the parent's debounced save path still fires.
      const slotStr = String(slot);
      // Moodle's question engine validates page sequencing against a hidden
// `q<uid>:<slot>_:sequencecheck` input. Omit it and the engine DISCARDS
// the whole submission — mod_quiz_save_attempt still answers
// `{status: true}`, so the answer silently never saves. Verified live:
// answer-only -> "Not yet answered"; answer + sequencecheck -> "Answer saved".
//
// Hidden inputs never fire `input` events, so the handler below can't
// see them. Post them up front instead, on load.
const injectedScript = `<script>
  document.addEventListener('input', function(e){
    var el = e.target;
    if (!el || !el.name) return;
    if (el.name.endsWith('_:flagged')) return;              // never write flags back
    if (el.value === '-1') return;                          // "no answer" sentinel
    parent.postMessage({kind:'lectern-quiz-input', slot:${slotStr}, name:el.name, value:el.value}, '*');
  });
  (function(){
    // Only sequencecheck. Deliberately NOT the flagged inputs — writing
    // those back would silently clear the user's flags.
    var ctx = [];
    document.querySelectorAll('input[type=hidden][name$="_:sequencecheck"]').forEach(function(el){
      ctx.push({name: el.name, value: el.value});
    });
    if (ctx.length) parent.postMessage({kind:'lectern-quiz-context', slot:${slotStr}, fields: ctx}, '*');
  })();
  // Submit support. mod_quiz_process_attempt rebuilds $_POST from the data
  // we send and re-runs the question engine for the current page — so a
  // submit that carries only the user's recent edits ERASES everything
  // else on that page and finalises it blank. The parent asks for the
  // full current state of every field before it submits.
  // Remove icon glyphs whose webfont failed to load. Pseudo-element
  // content is invisible to textContent, so this has to read it back off
  // getComputedStyle. Runs again after load in case the theme CSS
  // arrives late and starts emitting more.
  function dropBrokenIcons(){
    var els = document.querySelectorAll('*');
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      if (el.classList && (el.classList.contains('lectern-broken-before')
            || el.classList.contains('lectern-broken-after'))) continue;
      var props = ['::before', '::after'];
      for (var j = 0; j < props.length; j++) {
        var c;
        try { c = getComputedStyle(el, props[j]).content; } catch (e) { continue; }
        if (!c || c === 'none' || c === 'normal') continue;
        // Chrome serialises a pseudo-element's content as the RESOLVED
        // characters in quotes — a private-use codepoint comes back as the
        // character ITSELF, not as a "\f0e7" escape — so the test has to
        // be on the codepoint, not on a hex escape in the string. The old
        // hex regex could therefore never match, and only the
        // literal-letter-on-an-input branch ever fired.
        var hit = false;
        if (c.length === 3 && (c.charAt(0) === '"' || c.charAt(0) === "'")) {
          var cp = c.charCodeAt(1);
          hit = cp >= 0xE000 && cp <= 0xF8FF;
        }
        if (!hit) {
          // Moodle's custom radio draws a LITERAL one-character ::after —
          // content "K", not a codepoint. With the icon font unavailable it
          // renders as a stray letter floating beside the control. It is
          // never meaningful text, so drop it.
          var tag = (el.tagName || '').toLowerCase();
          hit = tag === 'input' && /^["'][^"']{1,2}["']$/.test(c.trim());
        }
        if (hit && el.classList) {
          el.classList.add(props[j] === '::before' ? 'lectern-broken-before' : 'lectern-broken-after');
        }
      }
    }
  }
  dropBrokenIcons();
  window.addEventListener('load', dropBrokenIcons);
  if (document.fonts && document.fonts.ready && document.fonts.ready.then) {
    try { document.fonts.ready.then(dropBrokenIcons); } catch(e){}
  }

  window.addEventListener('message', function(ev){
    if (!ev.data || ev.data.kind !== 'lectern-quiz-collect') return;
    var out = [];
    document.querySelectorAll('[name]').forEach(function(el){
      var n = el.name;
      if (!n || n.indexOf('sequencecheck') >= 0) return;  // sent separately
      if (n.indexOf('questionflagpostdata') >= 0 || n.endsWith('_:flagged')) return;
      // Moodle ships a hidden value="-1" on a multichoice meaning
      // "no answer yet". Sending it back writes a literal -1 as the
      // student's answer — and then the save verifier correctly reports
      // the slot as lost, because Moodle will not keep a -1.
      if (el.value === '-1') return;
      var t = (el.type || '').toLowerCase();
      if ((t === 'checkbox' || t === 'radio') && !el.checked) return;
      if (t === 'file') return;
      out.push({name: n, value: el.value});
    });
    parent.postMessage({kind:'lectern-quiz-collected', slot:${slotStr}, fields: out}, '*');
  });
</script>`;
      // Moodle's question HTML ships its own <script> bootstrap (requirejs +
      // MathJax). None of it can work here — there is no Moodle session in the
      // iframe, so the fetches 401 and the scripts throw — but they still run,
      // spew console errors, and can postMessage junk our save path would
      // forward to Moodle. Strip them; the only scripts we want are the two
      // injected below. stripMoodleScripts() lives at module scope now —
// the activity frames need the same treatment.

// Base tag so relative assets (/theme/image.php/…, /question/type/…/…)
// resolve against Moodle instead of lectern-web's 127.0.0.1 origin, where
// they 404 and the question renders as unstyled soup.
const baseHref = window.__lecternInstanceBaseUrl;
const baseTag = baseHref ? `<base href="${baseHref}">` : '';
// Moodle's compiled theme CSS plus the quiz module's own sheet.
// Cross-origin <link> is allowed inside a sandboxed iframe, so these load
// fine without exposing a token or a session. Moodle 4.5 maths is native
// MathML, so formulas render with no JS at all.
const stylesheetTags = baseHref
  ? `<link rel="stylesheet" href="${baseHref}/mod/quiz/styles.css">` +
    // The revision segment is REQUIRED on Moodle 4.x:
    // /theme/styles.php/<theme>/<rev>/<type>. Without it the two-segment
    // form 404s, so every question rendered with no Moodle theme CSS at
    // all. -1 means "whatever the current revision is". Verified 200 on
    // both instances (2.4 MB, browser-cached after the first load).
    `<link rel="stylesheet" href="${baseHref}/theme/styles.php/remui/-1/all">`
  : '';
// remui is a full site theme: it assumes a wide page and hides elements
// outside its own container. Inside a ~700px iframe that collapses
// inputs to zero width and hides the flag/info blocks. These overrides
// undo the parts that only make sense on the real Moodle page.
const compatCss = `<style>
  /* remui stretches html/body to fill the viewport. Inside an
     auto-sized iframe that makes body exactly as tall as the frame, so
     measuring it just echoes the current height back and the frame can
     only ever grow. Force content height. (No backticks in here: this
     whole block lives inside a JS template literal.) */
  html,body{background:#fff;color:#1f2430;margin:0;padding:0;height:auto!important;min-height:0!important}
  body{padding:10px 12px;font-size:15px;line-height:1.55;overflow-wrap:break-word}
  .que .info{display:flex;flex-wrap:wrap;gap:.75rem;align-items:flex-start}
  .que .info h3.no{font-size:.8rem;font-weight:600;color:#5b6474;margin:0}
  .que .content{margin:.4rem 0 0}
  .que .state,.que .grade{font-size:.85rem;color:#5b6474}
  .que .formulation{display:block}
  .que input[type=text],.que textarea,.que select{max-width:100%;box-sizing:border-box}
  .que .answer input[type=text]{min-width:220px}
  .que label{display:inline-block;margin-right:1rem;cursor:pointer}
  /* remui sizes the flag glyph via a theme class we don't inherit —
     without this it renders at its natural size and dominates the card */
  .que .questionflag .questionflagimage,
  .que img.questionflagimage{width:16px;height:16px;vertical-align:middle}
  .que .questionflag{display:inline-flex;align-items:center;gap:.4rem;font-size:.85rem}
  img,svg,video{max-width:100%;height:auto}
  /* remui draws its icons as ::before/::after glyphs from an icon webfont.
     The sandboxed iframe cannot load that font (CORS: the frame has an
     opaque origin), so each glyph falls back to a normal serif and the
     private-use codepoint renders as a stray LETTER — the "K" beside
     "Remove flag", the "L" beside "Flag question". The runtime pass
     below tags those, and this rule removes them; the text label next
     to each one is untouched. */
  /* Per-pseudo, so the OTHER pseudo-element on the same element survives —
     Moodle's custom radio draws its circle from ::before and was losing it
     when both were collapsed. */
  .lectern-broken-before::before{content:none!important;display:none!important}
  .lectern-broken-after::after{content:none!important;display:none!important}

  /* Once those icon glyphs are gone there is nothing left drawing the
     radio/checkbox, and the control becomes invisible — you cannot see
     which option is selected. Put the NATIVE control back. It is plain,
     works everywhere, and does not depend on a webfont we cannot load. */
  .que input[type="radio"]{-webkit-appearance:radio;appearance:radio;
    width:16px;height:16px;min-width:16px;margin:0 .45em 0 0;vertical-align:middle;flex:0 0 auto}
  .que input[type="checkbox"]{-webkit-appearance:checkbox;appearance:checkbox;
    width:15px;height:15px;min-width:15px;margin:0 .45em 0 0;vertical-align:middle;flex:0 0 auto}
  .que label{cursor:pointer}
  .multianswer .subquestion{display:block;margin-bottom:.5rem}
  .feedback,.outcome{margin-top:.6rem;padding:.5rem .75rem;border-radius:6px;
    background:#f6f7f9;border-left:3px solid #c9cfda;font-size:.9rem}
</style>`;
      // Auto-size: an injected ResizeObserver measures documentElement
      // scrollHeight and posts to the parent; the parent then sets
      // the iframe's height. Without this the iframe shows only the
      // first 140px (the min-height) and the question text below the
      // header is clipped. The first measurement is sent immediately
      // so the iframe resizes from the get-go; subsequent ones fire
      // when images / mathjax load and reflow.
      const resizeScript = `<script>
        (function(){
          // Measure the BODY's box, never documentElement.scrollHeight.
          //
          // Inside an iframe, documentElement.scrollHeight is at least the
          // VIEWPORT height. So once the parent grows the iframe to fit,
          // that growth becomes the next measurement — the height can then
          // only ever increase, never shrink. It is a feedback loop, and it
          // stranded one question at 2431px around 575px of content.
          //
          // body is height:auto, so its border box tracks the CONTENT and
          // is immune to the current viewport height. Shrink works again.
          function report(){
            try {
              // Union of the body's CHILD boxes. Their real heights are
              // independent of how tall the frame currently is, so the
              // measurement is stable in both directions.
              var bottom = 0;
              var kids = document.body.children;
              for (var i = 0; i < kids.length; i++) {
                var el = kids[i];
                var r = el.getBoundingClientRect();
                if (r.height === 0 && r.width === 0) continue;
                var mb = parseFloat(getComputedStyle(el).marginBottom) || 0;
                if (r.bottom + mb > bottom) bottom = r.bottom + mb;
              }
              var h = Math.ceil(bottom) + 8;
              parent.postMessage({kind:'lectern-quiz-resize', slot:${slotStr},
                                  height: Math.max(h, 120)}, '*');
            } catch(e){}
          }
          report();
          window.addEventListener('load', report);
          if (document.images) Array.from(document.images).forEach(function(img){
            if (!img.complete) img.addEventListener('load', report);
          });
          try { new ResizeObserver(report).observe(document.body); } catch(e){}
        })();
      </script>`;
      const iframe = q.html
        ? h("iframe", {
            // allow-same-origin is deliberately NOT set. Combining it
            // with allow-scripts on a srcdoc frame (which inherits the
            // parent origin) is the textbook sandbox escape: any script
            // in the frame can reach parent.document and defeat the
            // isolation entirely. Without it the frame gets an opaque
            // origin, which still loads cross-origin CSS fine.
            sandbox: "allow-scripts",
            srcdoc: `<!DOCTYPE html><html><head><meta charset="utf-8">${baseTag}${stylesheetTags}${compatCss}</head><body>${stripMoodleScripts(q.html)}${injectedScript}${resizeScript}</body></html>`,
            style: "width:100%;border:0;height:240px;display:block;",
            "data-slot": slotStr,
            title: `Question ${i + 1}`,
          })
        : null;
      // Fallback: when Moodle doesn't return html (rare; happens for
      // some question types or older backends), synthesise a plain
      // input keyed by the slot.
      const fallbackInput = (!q.html)
        ? h("input", { type: "text", id: `q-${slot}`, name: `q-${slot}`, placeholder: "answer" })
        : null;
      if (fallbackInput) {
        fallbackInput.addEventListener("input", () => {
          pendingAnswers.set(fallbackInput.name, fallbackInput.value);
          scheduleSave();
        });
      }
      // Two-column layout matching Moodle's quiz attempt page:
      //   ┌─────────────┬──────────────────────────────────┐
      //   │ Question N   │   <iframe with question body>   │
      //   │ Not answered │                                  │
      //   │ Not graded   │                                  │
      //   │ Flag question│                                  │
      //   └─────────────┴──────────────────────────────────┘
      // The stateclass on each question (e.g. "notyetanswered",
      // "answersaved", "correct", "incorrect") tells us the current
      // status. Without the iframe we'd have no question text; with
      // it we don't need to duplicate Moodle's status logic.
      const stateClass = q.stateclass || "";
      // Moodle reports stateclass "notyetanswered" for EVERY question on an
      // UNSUBMITTED attempt, answered or not — it only grades once the
      // attempt is finished. Trusting it made the side panel say "Not yet
      // answered" on questions the student had answered. The question's own
      // HTML is the truth: it carries the current value, and checked radios
      // carry `checked`.
      // Only REAL answer inputs count. Two things match a naive
      // "any checked input" test and are not answers:
      //   - the Flag-question checkbox, and
      //   - Moodle's sr-only value="-1" "no answer yet" radio, which
      //     ships on every multichoice and is checked by default.
      // Either one made an empty question read "Answered".
      const htmlHasAnswer = (() => {
        const h = q.html || "";
        const real = [...h.matchAll(/<input\b[^>]*>/gi)]
          .map((m) => m[0])
          .filter((tag) => {
            const name = (tag.match(/name="([^"]*)"/) || [])[1] || "";
            if (!name || name.endsWith("_:flagged") || name.endsWith("_:sequencecheck")) return false;
            if (name.includes("questionflagpostdata")) return false;
            if (/\bvalue="-1"/i.test(tag)) return false;       // "no answer" sentinel
            return true;
          });
        if (real.some((t) => /type="(?:radio|checkbox)"/i.test(t) && /\bchecked\b/i.test(t))) return true;
        const tv = real.find((t) => /type="text"/i.test(t));
        if (tv) {
          const v = (tv.match(/\bvalue="([^"]*)"/) || [])[1] || "";
          if (v.trim()) return true;
        }
        const ta = h.match(/<textarea\b[^>]*>([\s\S]*?)<\/textarea>/i);
        if (ta && ta[1].trim()) return true;
        return /<select\b/i.test(h);
      })();
      const looksUnanswered = stateClass === "notyetanswered" || stateClass === "notanswered";
      // "Answered" for anything not graded and not empty, so this agrees
      // with refreshSideLabels() after a save. Previously render said
      // "Saved" where the refresher said "Answered", and the card changed
      // wording the moment you touched it.
      const statusLabel =
        stateClass.includes("correct") ? "Correct" :
        stateClass.includes("incorrect") ? "Incorrect" :
        stateClass.includes("partiallycorrect") ? "Partial" :
        (looksUnanswered && !htmlHasAnswer) ? "Not yet answered" :
        "Answered";
      // In a review, the per-question mark lives in the HTML Moodle
      // rendered ("Mark 4.00 out of 4.00"); the WS `status` is only a
      // coarse word like "Complete". Prefer the status when it is
      // specific, else report the mark as Moodle showed it.
      const st = (q.status || "").toLowerCase();
      let gradeLabel;
      if (!review) {
        gradeLabel = q.grade ?? "Not graded";
      } else if (st === "correct") gradeLabel = "Correct";
      else if (st === "partially correct" || st === "partly correct") gradeLabel = "Partial";
      else if (st === "incorrect") gradeLabel = "Incorrect";
      else gradeLabel = "Marked";
      const statusEl = h("div", { class: "quiz-side-status" }, statusLabel);
      // Remember it so a save can refresh the label in place. Re-rendering
      // the whole card would tear down the iframe and lose the user's
      // cursor, so this updates text only.
      sideStatusEls.set(slot, statusEl);
      const leftCard = h("div", { class: "quiz-side-card" },
        h("div", { class: "quiz-side-num" }, `Question ${i + 1}`),
        statusEl,
        h("div", { class: "quiz-side-grade" }, `Mark: ${gradeLabel}`));
      return h("div", { class: "quiz-question-card" },
        leftCard,
        h("div", { class: "quiz-question-body" }, iframe || fallbackInput));
    }

    // Autosave. Moodle's `mod_quiz_save_attempt` is upsert-by-field-name,
    // so a partial PATCH is safe and we only ever ship changed fields.
    //
    // Keyed by field NAME, never by slot: a single slot can own several
    // inputs (multianswer -> _sub1/_sub2/_sub3), so a slot key loses
    // answers. One shared debounce covers the whole form — a 500ms
    // window per field is pointless when they all land in one PATCH.
    const pendingAnswers = new Map(); // name -> value  (user edits)
    const contextFields = new Map();   // name -> value  (hidden sequencecheck)
    const sideStatusEls = new Map();   // slot -> the "Answered"/"Not yet answered" node
    let saveTimer = null;

    function scheduleSave() {
      if (saveTimer) clearTimeout(saveTimer);
      saveTimer = setTimeout(() => { saveTimer = null; void flushSave(); }, 500);
    }

    // Refresh the side-panel labels after a save. They were rendered once
    // from Moodle's stateclass and never touched again, so they stayed
    // byte-identical while the user answered questions — "Not yet
    // answered" on a question that was now saved.
    const SLOT_RE = /^q\d+:(\d+)_/;
    function refreshSideLabels(fields) {
      const answeredBySlot = new Map();
      for (const f of fields || []) {
        const name = f.name || "";
        if (name.endsWith("_:sequencecheck") || name.endsWith("_:flagged")) continue;
        const m = SLOT_RE.exec(name);
        if (!m) continue;
        const slot = Number(m[1]);
        if (String(f.value ?? "") !== "") answeredBySlot.set(slot, true);
      }
      for (const [slot, el] of sideStatusEls) {
        const cur = (el.textContent || "").trim();
        // Never downgrade a graded verdict (Correct / Incorrect / Partial).
        if (/^(Correct|Incorrect|Partial)$/.test(cur)) continue;
        el.textContent = answeredBySlot.has(slot) ? "Answered" : "Not yet answered";
      }
    }

    // The Moodle-native `{name, value}` shape. `slot` is deliberately
    // omitted — the service prefers `name` when both are present, and
    // the name is the only thing Moodle actually keys on.
    function answerPayload() {
      const out = [...pendingAnswers.entries()].map(([name, value]) => ({ name, value: String(value) }));
      // Carry the hidden sequencecheck fields on every write. They are
      // constant per question render, so they are not "pending" — they
      // just have to be present or Moodle drops the submission.
      const seen = new Set(out.map((a) => a.name));
      for (const [name, value] of contextFields) {
        if (!seen.has(name)) out.push({ name, value: String(value) });
      }
      return out;
    }

    // Ask every rendered question for its full current field state.
    // Submit MUST use this rather than pendingAnswers: Moodle rebuilds
    // $_POST from the data we send and re-runs the question engine for
    // the page in progress, so sending only the recent edits would clear
    // every other answer on that page and then finalise it blank.
    // Ask every rendered question for its FULL current field state.
    //
    // This is not an optimisation, it is a correctness requirement.
    // mod_quiz_save_attempt rebuilds $_POST from the payload we send and
    // re-runs the question engine across EVERY page. A payload carrying
    // only the field just edited therefore blanks every other answered
    // question on the attempt — silently, while the API still reports
    // {"status":"saved"}. Sending everything is the only safe shape.
    //
    // Returns {fields, complete}. `complete` is false if any iframe did
    // not answer in time; a partial answer is NOT safe to send, because
    // the questions that failed to report would be wiped exactly as if
    // we had sent only one field.
    function collectAllAnswers(timeoutMs = 2500) {
      const frames = Array.from(document.querySelectorAll("iframe[data-slot]"));
      const merged = new Map(contextFields);
      for (const [k, v] of pendingAnswers) merged.set(k, v);
      const shape = () => [...merged.entries()].map(([name, value]) => ({ name, value: String(value) }));

      if (!frames.length) return Promise.resolve({ fields: shape(), complete: true });

      return new Promise((resolve) => {
        let outstanding = frames.length;
        let settled = false;
        const done = (complete) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          window.removeEventListener("message", onCollected);
          resolve({ fields: shape(), complete });
        };
        const timer = setTimeout(() => done(outstanding <= 0), timeoutMs);
        const onCollected = (ev) => {
          if (!ev.data || ev.data.kind !== "lectern-quiz-collected") return;
          // Live iframe state wins over our mirror.
          for (const f of ev.data.fields || []) merged.set(f.name, f.value);
          if (--outstanding <= 0) done(true);
        };
        window.addEventListener("message", onCollected);
        for (const f of frames) {
          try { f.contentWindow.postMessage({ kind: "lectern-quiz-collect" }, "*"); } catch (e) { /* frame gone */ }
        }
      });
    }

    async function flushSave(finish = false, explicitAnswers = null) {
      if (saveTimer) { clearTimeout(saveTimer); saveTimer = null; }
      if (!attemptId) return;
      let answers = explicitAnswers;
      if (!answers) {
        const gathered = await collectAllAnswers();
        if (!gathered.complete) {
          // Sending a partial payload is what destroys answers, so stop.
          status.textContent = "Not saving — couldn't read every question. "
            + "Reload the attempt and try again.";
          status.className = "small quiz-error";
          return null;
        }
        answers = gathered.fields;
      }
      if (!answers.length && !finish) return;
      try {
        const r = await api(`/quizzes/attempts/${attemptId}?instance=${inst}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ answers, finish }),
        });
        if (r && r.status === "error") {
          // The service now reads back and refuses to claim success when
          // Moodle discarded the answer. Surface it — a green "Saved" on a
          // discarded answer is worse than an error.
          saveInMoodleBtn.style.display = "";
          throw new Error(r.reason || "Save failed");
        }
        pendingAnswers.clear();   // persisted — don't re-send on submit
        refreshSideLabels(answers);
        if (finish) return r;
        status.textContent = `Saved · ${new Date().toLocaleTimeString()}`;
        status.className = "small muted";
        return r;
      } catch (e) {
        // Previously this blamed Moodle ("the WS is intermittently
        // broken" / "use Save in Moodle"). The actual cause was ours:
        // we sent `data` as a JSON string and passed a `finish` param
        // that does not exist, and Moodle rejected that at parameter
        // validation. Now a real failure here is a real Moodle problem.
        status.textContent = `Autosave failed: ${e.message}`;
        status.className = "small quiz-error";
        saveInMoodleBtn.style.display = "";
        return null;
      }
    }

    function confirmAndSubmit() {
      // Modal-style confirm via window.confirm — synchronous, no extra
      // DOM, matches the existing app's "no extra UI framework" rule.
      // The user can cancel and continue editing; once confirmed we
      // flush pending saves and call submit.
      if (!window.confirm("Submit your attempt? You won't be able to change answers after this.")) return;
      submitBtn.disabled = true;
      status.textContent = "Submitting…";
      status.className = "small muted";
      (async () => {
        try {
          // One PATCH with finish:true. The service saves every pending
          // answer and then finalises via mod_quiz_process_attempt, so
          // this is the whole submit — the old code issued a separate
          // POST /submit afterwards, which double-finalised the attempt.
          //
          // The old body mapped pendingAnswers as
          // `([slot, value]) => ({slot, value})`, but its values are
          // now `{name, value}` objects — so `value` was an OBJECT and
          // Moodle stored the stringified map instead of the answer.
          const full = await collectAllAnswers();
          if (!full.complete) {
            status.textContent = "Not submitting — couldn't read every question. "
              + "Reload the attempt and try again.";
            status.className = "small quiz-error";
            submitBtn.disabled = false;
            return;
          }
          const r = await flushSave(true, full.fields);
          if (!r) { submitBtn.disabled = false; return; }
          if (r.status === "error") {
            status.textContent = quizErrorText(r.reason);
            status.className = "small quiz-error";
            submitBtn.disabled = false;
            return;
          }
          renderSubmitted(r);
        } catch (e) {
          status.textContent = e.message;
          status.className = "small quiz-error";
          submitBtn.disabled = false;
        }
      })();
    }

    function renderSubmitted(r) {
      const gradeLine = (r.grade != null && r.grade !== "")
        ? h("div", null, h("strong", null, `Grade: ${r.grade}`))
        : h("p", { class: "muted small" }, "Submitted. No grade is shown here yet — the detailed review has it.");
      questionsBox.replaceChildren(
        h("div", { class: "card" },
          h("h3", null, "Submitted"),
          gradeLine,
          h("p", null, h("a", { href: link("quizzes") }, "← Back to quizzes"))),
      );
      submitBtn.style.display = "none";
      status.textContent = "Submitted.";
      status.className = "small muted";
      // Refresh the unanswered tracker — everything should read 0 now.
      void refreshSummary();
    }
  }

  // ---------- bookmarks dashboard ----------
  // Lists every bookmarked item grouped by type, sorted by addedAt desc
  // within each group. Empty state shows a hint about right-click. The
  // "Open" link uses the stored href (preserves the original surface
  // — Moodle external URL, internal #/route/, etc.). "Remove" calls
  // removeBookmark + refetches to re-render.
  const BOOKMARK_TYPE_LABEL = {
    course: "Courses",
    assignment: "Assignments",
    quiz: "Quizzes",
    calendar: "Calendar events",
    discussion: "Discussions",
    grade: "Grade items",
  };
  const BOOKMARK_TYPE_ORDER = ["course", "assignment", "quiz", "calendar", "discussion", "grade"];

  async function viewBookmarks() {
    const box = h("div");
    setPage("Bookmarks", box);
    await fill(box, async () => {
      const list = getBookmarks(currentInstance());
      if (!list.length) {
        return h("p", { class: "muted" }, "Nothing bookmarked yet. Right-click any card to bookmark it.");
      }
      const byType = {};
      for (const b of list) (byType[b.type] ??= []).push(b);
      // Sort each group newest-first.
      for (const t of Object.keys(byType)) byType[t].sort((a, b) => (b.addedAt || 0) - (a.addedAt || 0));
      const out = [];
      for (const type of BOOKMARK_TYPE_ORDER) {
        const group = byType[type];
        if (!group) continue;
        out.push(h("h2", null, `${BOOKMARK_TYPE_LABEL[type] || type} (${group.length})`));
        for (const b of group) {
          const row = h("div", { class: "card row" },
            h("div", null,
              h("strong", null, b.label || b.id),
              " ", h("span", { class: "chip small" }, type),
              " ", h("span", { class: "muted small" }, new Date(b.addedAt || 0).toLocaleString())),
            h("div", null,
              b.href ? h("a", { href: b.href, ...(b.href.startsWith("#") || b.href.startsWith("/") ? {} : { target: "_blank", rel: "noopener" }) }, "Open") : null,
              " ",
              h("button", { type: "button", class: "small ghost", onclick: () => {
                removeBookmark(currentInstance(), b.type, b.id);
                viewBookmarks();
                refreshBookmarksBadge();
              } }, "Remove")));
          out.push(row);
        }
      }
      // Any unknown types (forward-compat) still render.
      for (const type of Object.keys(byType)) {
        if (BOOKMARK_TYPE_ORDER.includes(type)) continue;
        const group = byType[type];
        out.push(h("h2", null, `${type} (${group.length})`));
        for (const b of group) {
          out.push(h("div", { class: "card row" },
            h("div", null, h("strong", null, b.label || b.id)),
            h("button", { type: "button", onclick: () => { removeBookmark(currentInstance(), b.type, b.id); viewBookmarks(); refreshBookmarksBadge(); } }, "Remove")));
        }
      }
      return out;
    });
  }

  async function viewNotifications() {
    const box = h("div");
    const status = h("span", { class: "small muted" });
    const markAll = async () => {
      status.textContent = "…";
      try {
        await api("/notifications/mark-all-read", { method: "POST" });
        status.textContent = "All marked read — refreshing…";
        // Re-render so the unread state is gone from the list (the list
        // is sorted by timecreated; marking read doesn't move items, it
        // just clears them on the next /api/notifications fetch).
        const fresh = (await api("/notifications?limit=50")).sort(
          (a, b) => (b.timecreated?.epoch || 0) - (a.timecreated?.epoch || 0)
        );
        await fill(box, async () => renderNotifications(fresh));
        status.textContent = "Done.";
      } catch (e) { status.textContent = e.message; }
    };
    setPage("Notifications",
      h("p", null, h("button", { type: "button", onclick: () => markAll() }, "Mark all read"), " ", status),
      box);
    await fill(box, async () => {
      const list = (await api("/notifications?limit=50")).sort(
        (a, b) => (b.timecreated?.epoch || 0) - (a.timecreated?.epoch || 0)
      );
      return renderNotifications(list);
    });
  }

  // Sibling of the inline render in viewNotifications — pulled out so the
  // mark-all-read button can re-render without duplicating the card layout.
  function renderNotifications(list) {
    if (!list.length) return h("p", { class: "muted" }, "No notifications.");
    return list.map((n) => h("div", { class: "card" },
      h("div", { class: "row" }, h("strong", null, n.subject), h("span", { class: "muted small" }, formatRelative(n.timecreated))),
      h("div", { class: "body small muted" }, n.fullmessage)));
  }

  async function viewSiteSettings() {
    const connections = h("div");
    const add = h("a", { href: "/setup", class: "setup-action" }, "Add instance");
    setPage("Site settings",
      h("section", { class: "card site-connections" },
        h("h2", null, "Moodle connections"),
        h("p", { class: "small muted" }, "Signing out disconnects that instance from this dashboard. You can sign in again from setup."),
        connections, add)
    );

    async function loadConnections() {
      const [names, labels] = await Promise.all([api("/instances", { resolveInstance: true }), instanceLabels()]);
      if (!names.length) return h("p", { class: "muted" }, "No Moodle instances connected.");
      const status = h("p", { class: "error", role: "alert", hidden: true });
      const pending = h("fieldset", { class: "connection-list", "aria-label": "Connected instances" });
      const rows = names.map((id) => {
        const label = labels.get(id) || id;
        const button = h("button", {
          type: "button", "aria-label": "Sign out of " + label,
          onclick: async () => {
            status.hidden = true;
            pending.disabled = true;
            button.textContent = "Signing out…";
            try {
              const { instances } = await api("/setup/sign-out", {
                method: "POST", resolveInstance: true,
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ site: id }),
              });
              if (!instances.length) {
                location.replace("/setup");
                return;
              }
              const current = currentInstance();
              const next = instances.includes(current) ? current : instances[0];
              setStoredInstance(next);
              history.replaceState(null, "", "#/site-settings?i=" + encodeURIComponent(next));
              location.reload();
            } catch (error) {
              status.textContent = error.message;
              status.hidden = false;
              pending.disabled = false;
              button.textContent = "Sign out";
              button.focus();
            }
          },
        }, "Sign out");
        return h("li", { class: "row" }, h("strong", null, label), button);
      });
      pending.append(h("ul", { class: "plain" }, rows));
      return [pending, status];
    }
    await fill(connections, loadConnections);
  }

  async function viewSettings() {
    const box = h("div");
    const filter = h("input", { type: "search", placeholder: "Filter preferences", oninput: () => draw() });
    let prefs = [];
    setPage("Settings",
      h("p", null, h("a", { href: link("site-settings") }, "Manage Moodle connections and integrations in Site settings")),
      h("p", { class: "small muted" }, "Notification and other Moodle preferences. Editing a value and leaving the field writes it to your account."), filter, box);
    const subStatus = h("span", { class: "small muted", role: "status" });
    const urlBox = h("input", { type: "text", readonly: true, class: "search-input", "aria-label": "Calendar feed URL" });
    subscriptionUrl().then((u) => { urlBox.value = u || "(not configured: set LECTERN_ICAL_TOKEN in .env and restart lectern-web)"; }).catch((e) => { urlBox.value = e.message; });
    filter.before(h("h2", null, "Calendar subscription"),
      h("p", { class: "small muted" }, "Feed URL for your events and deadlines. Treat it like a password: anyone with it can read your calendar. Rotate it by changing LECTERN_ICAL_TOKEN. The dashboard listens on 127.0.0.1 only, so hosted calendars (Google) cannot reach it; desktop apps on this machine can."),
      urlBox, " ", h("button", { type: "button", onclick: () => copySubscription(subStatus) }, "Copy"), " ", subStatus,
      h("ul", { class: "small" },
        h("li", null, "Apple Calendar: File → New Calendar Subscription…, paste the URL."),
        h("li", null, "Thunderbird: New Calendar → On the Network → iCalendar (ICS), paste the URL."),
        h("li", null, "Outlook: Add calendar → Subscribe from web, paste the URL.")),
      h("h2", null, "Preferences"));
    function draw() {
      const q = filter.value.toLowerCase();
      box.replaceChildren(h("table", null,
        h("thead", null, h("tr", null, h("th", null, "Name"), h("th", null, "Value"), h("th", null, "Result"))),
        h("tbody", null, prefs.filter((p) => p.name.toLowerCase().includes(q)).map((p) => {
          const result = h("span", { class: "small" });
          const input = h("input", { type: "text", value: p.value ?? "", "aria-label": p.name, onchange: async () => {
            result.textContent = "saving…";
            try {
              const r = await api("/preferences", { method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ preferences: [{ name: p.name, value: input.value }] }) });
              if (r.rejected && r.rejected.length) result.textContent = "rejected: " + (r.note || "Moodle ignored this name");
              else { result.textContent = "applied"; p.value = input.value; }
            } catch (e) { result.textContent = e.message; }
          } });
          return h("tr", null, h("td", { class: "small" }, p.name), h("td", null, input), h("td", null, result));
        }))));
    }
    await fill(box, async () => { prefs = await api("/preferences"); draw(); return box.childNodes.length ? [...box.childNodes] : []; });
  }

  // ---------- calendar ----------

  const calState = { y: null, m: null, filter: "all", cache: new Map(), sel: null };
  const CAL_FILTERS = [["all", "All"], ["assign", "Assignments"], ["quiz", "Quizzes"], ["user", "User events"]];

  function eventKind(e) {
    if (e.modulename === "assign") return "assign";
    if (e.modulename === "quiz") return "quiz";
    if (e.eventtype === "user") return "user";
    if (e.eventtype === "site") return "site";
    if (e.eventtype === "course" || e.eventtype === "group" || e.eventtype === "category") return "course";
    return e.modulename ? "course" : "user";
  }

  // Months are fetched one at a time and cached per instance + month.
  async function loadMonth(y, m) {
    const key = `${currentInstance()}:${y}-${m}`;
    if (!calState.cache.has(key)) {
      const start = Math.floor(new Date(y, m, 1).getTime() / 1000);
      const end = Math.floor(new Date(y, m + 1, 1).getTime() / 1000) - 1;
      calState.cache.set(key, api(`/calendar?start=${start}&end=${end}`).catch((e) => { calState.cache.delete(key); throw e; }));
    }
    return calState.cache.get(key);
  }

  // Fetch the iCal feed URL (null when LECTERN_ICAL_TOKEN is not configured).
  async function subscriptionUrl() {
    const d = await api("/calendar/subscription");
    return d.configured ? d.url : null;
  }

  async function copySubscription(status) {
    try {
      const url = await subscriptionUrl();
      if (!url) { status.textContent = "Set LECTERN_ICAL_TOKEN in .env and restart lectern-web to enable the feed."; return; }
      await navigator.clipboard.writeText(url);
      status.textContent = "Copied — paste into your calendar app's 'Subscribe to calendar' field.";
    } catch (e) { status.textContent = "Could not copy: " + (e.message || e); }
  }

  async function viewCalendar() {
    const now = new Date();
    if (calState.y == null) { calState.y = now.getFullYear(); calState.m = now.getMonth(); }
    const head = h("div", { class: "cal-head" });
    const body = h("div");
    const panel = h("div", { class: "card", hidden: true });
    const subStatus = h("span", { class: "small muted", role: "status" });
    const subscribe = h("p", null, h("button", { type: "button", onclick: () => copySubscription(subStatus) }, "Subscribe in your calendar app"), " ", subStatus);
    setPage("Calendar", subscribe, head, body, panel);
    calState.sel = null;

    function shift(d) {
      const t = new Date(calState.y, calState.m + d, 1);
      calState.y = t.getFullYear(); calState.m = t.getMonth();
      draw();
    }
    function showEvent(e, btn) {
      body.querySelectorAll(".cal-ev.sel").forEach((x) => x.classList.remove("sel"));
      btn.classList.add("sel");
      const links = [];
      if (e.url) links.push(h("a", { href: e.url, target: "_blank", rel: "noopener" }, "Open in Moodle"));
      panel.hidden = false;
      panel.replaceChildren(...[
        h("strong", null, e.name), " ", h("span", { class: "chip" }, e.modulename || e.eventtype || "event"),
        h("div", { class: "small" }, formatWhen(e.timestart) + (e.timeduration ? ` · ${Math.round(e.timeduration / 60)} min` : "")),
        e.course ? h("div", { class: "muted small" }, e.course) : null,
        e.description ? h("p", { class: "body small" }, e.description) : null,
        links.length ? h("div", null, links) : null,
      ].filter(Boolean));
    }
    async function draw() {
      const { y, m } = calState;
      panel.hidden = true;
      head.replaceChildren(
        h("button", { onclick: () => shift(-1), "aria-label": "Previous month" }, "‹"),
        h("h2", null, new Date(y, m, 1).toLocaleString(undefined, { month: "long", year: "numeric" })),
        h("button", { onclick: () => shift(1), "aria-label": "Next month" }, "›"),
        h("button", { onclick: () => { calState.y = now.getFullYear(); calState.m = now.getMonth(); draw(); } }, "Today"),
        h("span", { class: "cal-chips" }, CAL_FILTERS.map(([k, label]) =>
          h("button", { class: calState.filter === k ? "on" : "", onclick: () => { calState.filter = k; draw(); } }, label))));
      body.replaceChildren(loading());
      let events;
      try { events = await loadMonth(y, m); } catch (e) { if (y === calState.y && m === calState.m) showError(body, e); return; }
      if (y !== calState.y || m !== calState.m) return; // user already navigated on
      const byDay = new Map();
      for (const e of events) {
        if (calState.filter !== "all" && eventKind(e) !== calState.filter) continue;
        const d = new Date(e.timestart.epoch * 1000);
        const k = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
        if (!byDay.has(k)) byDay.set(k, []);
        byDay.get(k).push(e);
      }
      const first = new Date(y, m, 1);
      const lead = (first.getDay() + 6) % 7; // Monday first
      const days = new Date(y, m + 1, 0).getDate();
      const cells = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => h("div", { class: "cal-dow" }, d));
      for (let i = 0; i < lead; i++) cells.push(h("div", { class: "cal-day out" }));
      for (let d = 1; d <= days; d++) {
        const isToday = y === now.getFullYear() && m === now.getMonth() && d === now.getDate();
        const evs = (byDay.get(`${y}-${m}-${d}`) || []).sort((a, b) => a.timestart.epoch - b.timestart.epoch);
        cells.push(h("div", { class: "cal-day" + (isToday ? " today" : "") }, h("div", { class: "num" }, d),
          evs.map((e) => {
            const btn = h("button", { class: "cal-ev k-" + eventKind(e), title: e.name, type: "button" }, e.name);
            btn.addEventListener("click", () => showEvent(e, btn));
            if (e.id != null) attachBookmarkContext(btn, { type: "calendar", id: e.id, label: e.name, href: e.url || ("#/calendar/" + e.id) });
            return btn;
          })));
      }
      while (cells.length % 7) cells.push(h("div", { class: "cal-day out" }));
      body.replaceChildren(h("div", { class: "cal-grid" }, cells),
        ...(events.length ? [] : [h("p", { class: "muted" }, "No events this month.")]));
    }
    await draw();
  }

  // ---------- assignments + submit ----------

  const humanSize = (n) => (n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB");

  // The submission state (graded / submitted / draft / not submitted),
  // the mark and the feedback come from /api/assignments/detail. That
  // payload carries no assignment id, so it is joined onto the plain
  // /api/assignments list — which does carry the id the internal
  // #/assignment/<id> page and its Submit… button need — on the only
  // key both payloads share: course id + name.
  const ASSIGNMENT_STATE = {
    graded: { label: "Graded", chip: "ok" },
    submitted: { label: "Submitted", chip: "" },
    draft: { label: "Draft", chip: "" },
    not_submitted: { label: "Not submitted", chip: "" },
  };

  function assignmentData(legacy, detail) {
    const dueEpoch = detail && detail.due != null ? detail.due
      : legacy && legacy.duedate ? legacy.duedate.epoch : null;
    return {
      id: legacy ? legacy.id : null,
      cmid: detail ? detail.cmid : null,
      name: (detail && detail.name) || (legacy && legacy.name) || "",
      course: (detail && detail.course) || "",
      courseid: detail && detail.courseid != null ? detail.courseid : legacy ? legacy.courseid : null,
      dueEpoch,
      dueText: legacy && legacy.duedate ? formatWhen(legacy.duedate) : dueEpoch ? formatEpoch(dueEpoch) : "",
      submitted: detail ? !!detail.submitted : null,
      submittedAt: detail ? detail.submitted_at : null,
      grade: detail ? detail.grade : null,
      maxgrade: detail ? detail.maxgrade : null,
      feedback: detail ? detail.feedback : null,
      state: detail ? detail.state : null,
      url: (detail && detail.url) || null,
    };
  }

  // The join key for the two assignment payloads. They spell the same
  // name differently — the legacy list carries Moodle's HTML-escaped
  // "&amp;", the detail list the decoded "&" — so the key is the
  // decoded, whitespace-collapsed, lower-cased name.
  function assignmentKey(courseid, name) {
    const n = String(name || "")
      .replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"').replace(/&#39;/g, "'")
      .replace(/\s+/g, " ").trim().toLowerCase();
    return `${courseid == null ? "" : courseid}|${n}`;
  }

  async function loadAssignmentRows() {
    const [legacyResult, detailResult] = await Promise.allSettled([
      api("/assignments"),
      api("/assignments/detail"),
    ]);
    // Both endpoints down means something is genuinely wrong — let the
    // first reason surface instead of showing an empty list.
    if (legacyResult.status === "rejected" && detailResult.status === "rejected") {
      throw legacyResult.reason;
    }
    const legacy = legacyResult.status === "fulfilled" ? (legacyResult.value || []) : [];
    const detailBody = detailResult.status === "fulfilled" ? detailResult.value : null;
    // The detail route answers 200 with {"status": "error", "reason": …}
    // when the service fails — that is not a list, so it is ignored here
    // and the legacy list carries the page on its own.
    const detail = detailBody && Array.isArray(detailBody.assignments) ? detailBody.assignments : [];
    const rows = [];
    const seen = new Set();
    for (const d of detail) {
      const k = assignmentKey(d.courseid, d.name);
      seen.add(k);
      rows.push(assignmentData(legacy.find((a) => assignmentKey(a.courseid, a.name) === k) || null, d));
    }
    // Legacy rows the detail payload did not cover (it may leave some
    // assignments out) still belong in the list.
    for (const a of legacy) {
      const k = assignmentKey(a.courseid, a.name);
      if (seen.has(k)) continue;
      rows.push(assignmentData(a, null));
    }
    return rows;
  }

  function assignmentCard(a) {
    const late = a.dueEpoch != null && a.dueEpoch * 1000 < Date.now();
    const state = a.state ? ASSIGNMENT_STATE[a.state] : null;
    // The internal #/assignment/<id> page needs the assignment id; when
    // only the detail payload has the row, link straight to Moodle.
    const title = a.id != null
      ? h("a", { href: link("assignment/" + a.id) }, a.name)
      : a.url
        ? h("a", { href: a.url, target: "_blank", rel: "noopener" }, a.name)
        : h("span", null, a.name);
    const mark = a.grade != null
      ? h("strong", null, a.maxgrade != null ? `${a.grade} / ${a.maxgrade}` : String(a.grade))
      : null;
    const panel = a.cmid != null ? activityPanel(a.cmid, currentInstance()) : null;
    const row = h("div", { class: "card" },
      h("div", { class: "row" },
        h("div", null,
          title,
          h("div", { class: "muted small" }, a.course || (a.courseid != null ? `Course ${a.courseid}` : "")),
          h("div", { class: "small" + (late ? " warn-text" : "") }, a.dueText || "no due date")),
        h("div", { class: "row-actions" },
          state ? h("span", { class: "chip " + (state.chip || "") + (a.state === "not_submitted" && late ? " warn" : "") }, state.label) : null,
          a.state === "submitted" ? h("span", { class: "small muted" }, "awaiting mark") : null,
          mark)),
      a.submittedAt ? h("div", { class: "small muted" }, `Submitted ${formatEpoch(a.submittedAt)}`) : null,
      a.feedback ? h("div", { class: "assignment-feedback" }, a.feedback) : null,
      panel ? h("div", { class: "activity-panel" }, panel.button, panel.body) : null);
    attachBookmarkContext(row, {
      type: "assignment",
      id: a.id != null ? a.id : a.cmid != null ? "cmid:" + a.cmid : a.name,
      label: a.name,
      href: a.id != null ? link("assignment/" + a.id) : a.url || link("assignments"),
    });
    return row;
  }

  async function viewAssignments() {
    const box = h("div");
    setPage("Assignments", box);
    await fill(box, async () => {
      const rows = await loadAssignmentRows();
      if (!rows.length) return h("p", { class: "muted" }, "No assignments.");
      // Soonest due first; assignments without a due date sink to the
      // bottom.
      rows.sort((a, b) => (a.dueEpoch || Infinity) - (b.dueEpoch || Infinity));
      return rows.map(assignmentCard);
    });
  }

  async function viewAssignment(id) {
    const box = h("div");
    setPage("Assignment", h("p", null, h("a", { href: link("assignments") }, "← All assignments")), box);
    await fill(box, async () => {
      const a = (await api("/assignments")).find((x) => String(x.id) === String(id));
      if (!a) throw new Error("Assignment not found.");
      return [
        h("h2", null, a.name),
        h("p", { class: "small" }, "Due: ", a.duedate ? formatWhen(a.duedate) : "no due date",
          a.cutoffdate ? " · Cut-off: " + formatWhen(a.cutoffdate) : ""),
        a.intro ? h("p", { class: "body" }, a.intro) : null,
        h("button", { onclick: () => openSubmitModal(a) }, "Submit…"),
      ].filter(Boolean);
    });
  }

  // Modal: text or file, then a mandatory confirmation step before anything is sent.
  function openSubmitModal(a) {
    const prev = document.activeElement;
    let mode = "text", file = null, finalize = true;
    const textarea = h("textarea", { rows: 8, "aria-label": "Answer text", class: "submit-text" });
    const fileInfo = h("div", { class: "muted small" }, "No file chosen.");
    const picker = h("input", { type: "file", "aria-label": "Choose file", onchange: () => setFile(picker.files[0]) });
    const drop = h("div", { class: "drop", tabindex: 0 }, "Drop a file here or ", picker, fileInfo);
    const tabText = h("button", { type: "button", onclick: () => setMode("text") }, "Write text");
    const tabFile = h("button", { type: "button", onclick: () => setMode("file") }, "Upload file");
    const result = h("div", { class: "small", role: "status" });
    const body = h("div");
    const box = h("div", { class: "modal card", role: "dialog", "aria-modal": "true", "aria-label": "Submit " + a.name });
    const overlay = h("div", { class: "overlay" }, box);

    function close() { overlay.remove(); document.removeEventListener("keydown", onKey); if (prev && prev.focus) prev.focus(); }
    function onKey(e) { if (e.key === "Escape") close(); }
    function setFile(f) { file = f || null; fileInfo.textContent = file ? `${file.name} (${humanSize(file.size)})` : "No file chosen."; }
    drop.addEventListener("dragover", (e) => e.preventDefault());
    drop.addEventListener("drop", (e) => { e.preventDefault(); setFile(e.dataTransfer.files[0]); });
    function setMode(m) {
      mode = m; result.textContent = "";
      tabText.classList.toggle("on", m === "text"); tabFile.classList.toggle("on", m === "file");
      body.replaceChildren(m === "text" ? textarea : drop);
    }
    function ready() {
      if (mode === "text" && !textarea.value.trim()) { result.textContent = "Write something first."; return false; }
      if (mode === "file" && !file) { result.textContent = "Choose a file first."; return false; }
      return true;
    }
    function showConfirm() {
      const detail = mode === "text" ? "your written answer" : `the file ${file.name} (${humanSize(file.size)})`;
      box.replaceChildren(
        h("h2", null, "Are you sure?"),
        h("p", null, `Are you sure you want to submit ${a.name}? This will overwrite any previous submission. You are sending ${detail}.`),
        h("label", { class: "small" }, h("input", { type: "checkbox", checked: finalize, onchange: (e) => { finalize = e.target.checked; } }),
          " Turn in for grading (untick to save as a draft only)"),
        result,
        h("div", { class: "row" }, h("button", { type: "button", onclick: showForm }, "Cancel"),
          h("button", { type: "button", class: "primary", onclick: send }, "Confirm submit")));
    }
    async function send(ev) {
      const btn = ev.currentTarget; btn.disabled = true; result.textContent = "Submitting…";
      try {
        const base = `/assignments/${encodeURIComponent(a.id)}/submit`;
        const r = mode === "text"
          ? await api(base, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: textarea.value, finalize }) })
          : await api(`${base}?filename=${encodeURIComponent(file.name)}&finalize=${finalize}`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file });
        result.replaceChildren(h("strong", null, "Status: " + r.status), r.submission_id ? ` (submission ${r.submission_id})` : "",
          ...(r.warnings || []).map((w) => h("div", { class: "warn-text" }, typeof w === "string" ? w : w.message || JSON.stringify(w))));
        btn.replaceWith(h("button", { type: "button", onclick: close }, "Close"));
      } catch (e) { result.textContent = e.message; btn.disabled = false; }
    }
    function showForm() {
      result.textContent = "";
      box.replaceChildren(h("h2", null, "Submit: " + a.name), h("div", null, tabText, " ", tabFile), body, result,
        h("div", { class: "row" }, h("button", { type: "button", onclick: close }, "Cancel"),
          h("button", { type: "button", class: "primary", onclick: () => { if (ready()) showConfirm(); } }, "Submit…")));
      setMode(mode);
    }
    document.addEventListener("keydown", onKey);
    document.body.append(overlay);
    showForm();
    textarea.focus();
  }

  // ---------- messages (read-only; opening a conversation marks its unread messages read) ----------

  async function viewMessages() {
    const box = h("div");
    setPage("Messages", box);
    await fill(box, async () => {
      const list = await api("/messages/conversations");
      if (!list.length) return h("p", { class: "muted" }, "No conversations.");
      return list.map((c) => h("div", { class: "card row" },
        h("div", null,
          h("a", { href: link("messages/" + c.id) }, c.user_fullname || c.name || "Conversation"),
          h("div", { class: "muted small" }, (c.last_message || "").slice(0, 120))),
        h("div", { class: "small" }, c.unread_count ? h("span", { class: "badge" }, c.unread_count) : null, " ",
          formatRelative(c.last_message_time))));
    });
  }

  async function viewConversation(id) {
    const box = h("div");
    setPage("Conversation", h("p", null, h("a", { href: link("messages") }, "← All conversations")), box);
    await fill(box, async () => {
      const [convs, msgs] = await Promise.all([api("/messages/conversations"), api(`/messages/conversations/${encodeURIComponent(id)}`)]);
      const conv = convs.find((c) => String(c.id) === String(id));
      // Only received messages can be marked read; the newest `unread_count` of them are the unread ones.
      const unread = conv ? conv.unread_count : 0;
      if (unread) {
        msgs.filter((m) => !m.sent_by_me).slice(-unread).forEach((m) => {
          api(`/messages/${m.id}/read`, { method: "POST" }).then(refreshMessageBadge, () => {});
        });
      }
      if (!msgs.length) return h("p", { class: "muted" }, "No messages.");
      return [h("h2", null, (conv && conv.user_fullname) || "Conversation"), ...msgs.map((m) =>
        h("div", { class: "card" },
          h("div", { class: "small muted" }, (m.sent_by_me ? "You" : m.user_fullname_from || "Them") + " · " + formatWhen(m.time_created)),
          h("p", { class: "body" }, m.text || "")))];
    });
  }

  // Unread badge on the nav link; stays hidden if messaging is disabled or errors.
  async function refreshMessageBadge() {
    const a = document.querySelector('nav a[data-route="messages"]');
    if (!a) return;
    a.querySelector(".badge")?.remove();
    try {
      const total = (await api("/messages/conversations")).reduce((n, c) => n + (c.unread_count || 0), 0);
      if (total) a.append(" ", h("span", { class: "badge" }, total));
    } catch (e) { /* messaging disabled on this site */ }
  }

  // Bookmarks badge: shows the total bookmark count next to the
  // Bookmarks nav link. Always local — no API call needed since
  // bookmarks live entirely in localStorage.
  function refreshBookmarksBadge() {
    const el = document.getElementById("bookmarks-count");
    if (!el) return;
    const n = getBookmarks(currentInstance()).length;
    el.textContent = n ? `(${n})` : "";
  }

  // Non-dismissible banner when the current instance's Moodle token is
  // expired/missing — reads `/api/health/token` (a thin reader of the
  // probe state file written by `moodle_service.probe_moodle_token` and
  // refreshed by the background task in app.py's lifespan). Re-running
  // on every hashchange keeps the banner correct when the user switches
  // instances — the instance selector is local, not a URL change, so a
  // plain `hashchange` listener wouldn't catch it on its own; the
  // selector's change handler also calls this.
  async function checkTokenBanner() {
    const box = document.getElementById("token-banner");
    if (!box) return;
    const inst = currentInstance();
    try {
      const data = await api("/health/token?instance=" + encodeURIComponent(inst));
      const tokenStatus = data && data.status;
      if (tokenStatus !== "expired" && tokenStatus !== "missing") {
        box.replaceChildren();
        return;
      }
      box.replaceChildren(
        h("div", null,
          h("strong", null, `Moodle token ${tokenStatus}.`), " ",
          "This Moodle connection needs to be renewed. ",
          h("a", { href: "/setup?site=" + encodeURIComponent(inst) }, "Reconnect Moodle"))
      );
    } catch (e) {
      // The endpoint itself is unreachable (probe hasn't completed yet,
      // /healthz hasn't landed, etc.) — don't show a banner about a
      // token problem when the real problem might be something else
      // entirely.
      box.replaceChildren();
    }
  }

  // ---------- search ----------

  // Wrap query terms in <mark> by building nodes, so nothing is ever parsed as HTML.
  function highlight(text, terms) {
    const words = terms.filter(Boolean).map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    if (!words.length || !text) return [text || ""];
    return String(text).split(new RegExp("(" + words.join("|") + ")", "gi")).map((part, i) => (i % 2 ? h("mark", null, part) : part));
  }

  async function viewSearch() {
    const params = new URLSearchParams(location.hash.split("?")[1] || "");
    const q = (params.get("q") || "").trim();
    const course = params.get("course") || "";
    const results = h("div", { class: "search-results" });
    const input = h("input", { type: "search", name: "q", value: q, class: "search-input", placeholder: "Search across your courses — assignments, files, sections", "aria-label": "Search query" });
    const select = h("select", { name: "course", "aria-label": "Course filter" }, h("option", { value: "" }, "All courses"));
    const go = () => {
      const p = new URLSearchParams();
      if (input.value.trim()) p.set("q", input.value.trim());
      if (select.value) p.set("course", select.value);
      const inst = currentInstance();
      if (inst !== DEFAULT_INSTANCE) p.set("i", inst);
      const qs = p.toString();
      const target = "#/search" + (qs ? "?" + qs : "");
      if (location.hash === target) render(); else location.hash = target;
    };
    const form = h("form", { class: "search-form", onsubmit: (e) => { e.preventDefault(); go(); } },
      input, select, h("button", { type: "submit" }, "Search"));
    setPage("Search", form, results);

    api("/courses").then((list) => {
      select.append(...list.map((c) => h("option", { value: String(c.id) }, c.shortname || c.fullname)));
      select.value = course;
    }).catch(() => { /* filter is optional */ });
    if (!q) return;

    results.classList.add("dim");
    await fill(results, async () => {
      const qs = new URLSearchParams({ q });
      if (course) qs.set("course", course);
      const data = await api("/search?" + qs.toString());
      results.classList.remove("dim");
      const out = [];
      if (data.warnings && data.warnings.length) {
        out.push(h("details", { class: "card" }, h("summary", null, "Note: some sources were not searched"),
          h("ul", null, data.warnings.map((w) => h("li", null, w))), data.note ? h("p", { class: "muted small" }, data.note) : null));
      }
      if (!data.results.length) {
        out.push(h("p", null, `No matches for '${q}'. Try a different term or broaden the scope.`),
          h("p", { class: "muted small" }, "Search covers titles, descriptions, and assignment briefs — not the inside of PDFs or slides."));
        return out;
      }
      out.push(h("p", { class: "muted small" }, `${data.total} match${data.total === 1 ? "" : "es"}` + (data.total > data.results.length ? ` (showing ${data.results.length})` : "")));
      const terms = q.split(/\s+/);
      for (const r of data.results) {
        out.push(h("div", { class: "card" },
          h("div", { class: "row" }, h("span", { class: "muted small" }, `${r.course} · ${r.type}`),
            r.url ? h("a", { href: r.url, target: "_blank", rel: "noopener" }, "open") : null),
          h("div", null, h("strong", null, highlight(r.name, terms))),
          r.snippet ? h("div", { class: "small muted" }, highlight(r.snippet, terms)) : null));
      }
      return out;
    });
    results.classList.remove("dim");
  }

  // ---------- health ----------

  function healthTime(iso) {
    const elapsed = Math.floor((Date.now() - Date.parse(iso)) / 1000);
    if (!Number.isFinite(elapsed)) return "Unknown";
    const seconds = Math.max(0, elapsed);
    const [size, unit] = [[86400, "d"], [3600, "h"], [60, "m"], [1, "s"]]
      .find(([size]) => seconds >= size || size === 1);
    return h("time", { datetime: iso, title: new Date(iso).toLocaleString() }, Math.floor(seconds / size) + unit + " ago");
  }

  function viewHealth() {
    const panel = h("div", null, loading());
    setPage("Health", panel);
    async function refresh() {
      if (!panel.isConnected) return;
      try {
        const report = await api("/health");
        const statusClass = { healthy: "status-ok", degraded: "status-warn", unhealthy: "status-bad" };
        const names = { moodle_token: "Moodle token" };
        const rows = Object.entries(report.checks).map(([key, check]) => {
          const [icon, color] = check.status === "ok" ? ["✓", "status-ok"]
            : check.status === "unknown" ? ["·", "status-unknown"]
            : key === "moodle_token" ? ["✗", "status-bad"] : ["⚠", "status-warn"];
          return h("tr", null,
            h("td", null, names[key] || key),
            h("td", { class: color }, h("span", { "aria-hidden": "true" }, icon), " ", check.status),
            h("td", null, healthTime(check.lastCheckedAt)),
            h("td", null, check.details));
        });
        panel.replaceChildren(
          h("p", null, "Overall: ", h("strong", { class: statusClass[report.status] }, report.status),
            " · version ", report.version, " · checked ", healthTime(report.checkedAt)),
          h("table", { class: "health-table", "aria-label": "Health checks" },
            h("thead", null, h("tr", null, ["Check", "Status", "Last checked", "Details"].map(
              (heading) => h("th", { scope: "col" }, heading)))),
            h("tbody", null, rows)));
      } catch (err) {
        showError(panel, err);
      }
      if (panel.isConnected) setTimeout(refresh, 30000);
    }
    void refresh();
  }

  // ---------- router + instance switcher ----------

  // An unconfigured dashboard can still load the diagnostic shell at /health.
  if (location.pathname === "/health" && !location.hash) {
    const instance = new URLSearchParams(location.search).get("instance");
    history.replaceState(null, "", "#/health" + (instance ? "?i=" + encodeURIComponent(instance) : ""));
  }

  const moreNav = document.getElementById("nav-more");
  const moreSummary = moreNav.querySelector("summary");
  moreNav.addEventListener("click", (event) => {
    if (event.target.closest("a")) {
      moreNav.open = false;
      moreSummary.focus({ preventScroll: true });
    }
  });
  document.addEventListener("click", (event) => {
    if (moreNav.open && !moreNav.contains(event.target)) moreNav.open = false;
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !moreNav.open) return;
    const restoreFocus = moreNav.contains(document.activeElement);
    moreNav.open = false;
    if (restoreFocus) moreSummary.focus({ preventScroll: true });
  });

  const ROUTES = {
    today: viewToday, calendar: viewCalendar, assignments: viewAssignments, messages: viewMessages, grades: viewGrades, courses: viewCourses, search: viewSearch, quizzes: viewQuizzes,
    bookmarks: viewBookmarks,
    notifications: viewNotifications, settings: viewSettings, "site-settings": viewSiteSettings, health: viewHealth,
  };

  function render() {
    const { parts } = parseHash();
    const [route = "today", a, b, c] = parts;
    document.querySelectorAll("nav a").forEach((el) => {
      const r = el.dataset.route;
      const active = r === route || (r === "courses" && ["course", "forum", "discussion"].includes(route)) || (r === "assignments" && route === "assignment");
      el.classList.toggle("active", active);
      if (active) el.setAttribute("aria-current", r === route ? "page" : "location");
      else el.removeAttribute("aria-current");
    });
    moreNav.classList.toggle("has-active", !!moreNav.querySelector("a.active"));
    const activeTab = document.querySelector(".nav-primary a.active");
    if (activeTab && activeTab.parentElement.scrollWidth > activeTab.parentElement.clientWidth) {
      activeTab.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
    // Leaving the Today route dismisses the tile customisation panel so
    // it can't bleed into Courses / Grades / etc. (The panel DOM is
    // inside viewToday's subtree so it's already gone, but the
    // module-level flag and any in-flight drags need the same reset.)
    if (route !== "today") dismissTileEditMode();
    let view;
    if (route === "messages" && a) view = viewConversation(a);
    else if (ROUTES[route]) view = ROUTES[route]();
    else if (route === "assignment" && a) view = viewAssignment(a);
    else if (route === "course" && a && b === "announcements") view = viewAnnouncements(a);
    else if (route === "course" && a && b === "forums") view = viewForums(a);
    else if (route === "course" && a) view = viewCourse(a);
    else if (route === "forum" && a) view = viewForum(a);
    else if (route === "discussion" && a) view = viewDiscussion(a, b || "");
    else if (route === "quiz-attempt" && a) view = viewQuizAttempt(a);
    else view = setPage("Not found", h("p", null, h("a", { href: link("today") }, "Back to Today")));
    return view;
  }

  async function instanceLabels() {
    const { sites } = await api("/setup/list", { resolveInstance: true }).catch(() => ({ sites: [] }));
    const counts = new Map();
    for (const { label } of sites) counts.set(label, (counts.get(label) || 0) + 1);
    return new Map(sites.map(({ id, label, baseUrl }) => [
      id, counts.get(label) > 1 ? label + " (" + (baseUrl?.replace(/^https:\/\//, "") || id) + ")" : label,
    ]));
  }

  async function initInstances() {
    const sel = document.getElementById("instance");
    try {
      const [names, labels] = await Promise.all([api("/instances"), instanceLabels()]);
      const { parts, params } = R.parseHash(location.hash);
      if (names.length && !names.includes(currentInstance()) && !params.has("i")) {
        params.set("i", names.includes(DEFAULT_INSTANCE) ? DEFAULT_INSTANCE : names[0]);
        history.replaceState(null, "", "#/" + (parts.join("/") || "today") + "?" + params);
      }
      // If only the dev fallback exists, the nav <select> is hidden
      // (one option is meaningless UI). When there are 0 saved sites
      // AND no env-var fallback, the server should already have
      // redirected to /setup, so reaching this branch implies >= 1.
      sel.replaceChildren(...names.map((n) => h("option", { value: n }, labels.get(n) || n)));
      sel.value = currentInstance();
      sel.hidden = names.length <= 1;
      document.getElementById("brand-name").hidden = !sel.hidden;
      sel.addEventListener("change", () => {
        // Persist the choice HERE, not by reading it back off the hash.
        // Switching TO the default produces "#/grades" with no `i=`, so
        // rememberHashInstance() has nothing to record and the stored
        // instance kept its previous value — every call after the switch
        // went to the OLD Moodle while the page title said the new one.
        setStoredInstance(sel.value);
        // Keep the FULL route. The old handler kept only parts[0], so
        // switching instance on /quiz-attempt/8401?review=830518 produced
        // /quiz-attempt?i=... — no quiz id, no review param, "Not found".
        const { parts } = parseHash();
        // Per-instance leftovers must not follow the user to the new Moodle.
        delete window.__lecternQuiz;
        delete window.__lecternQuizUrl;
        delete window.__lecternQuizInstance;
        location.hash = R.switchHref(parts, sel.value);
        updateBrandFromInstance(sel.value);
        // The instance selector swap is the only way to change instances
        // without triggering a hashchange (the location.hash rewrite
        // above does fire hashchange, but only after we re-check, so
        // calling this directly avoids a flash of the old instance's
        // banner). checkTokenBanner is idempotent.
        checkTokenBanner();
        refreshBookmarksBadge();
      });
      updateBrandFromInstance(sel.value);
    } catch (e) { sel.hidden = true; }
  }

  // When the user picks a different saved site (or the page first
  // loads with one selected), pull the connected site's display name
  // from /api/site-info?i=<id> and use it as both the page <title>
  // and the nav brand. Falls back to the project's neutral name
  // ("lectern") if the call fails — never to a hardcoded institution
  // string.
  async function updateBrandFromInstance(inst) {
    if (!inst) return;
    let info;
    try {
      info = await api("/site-info?i=" + encodeURIComponent(inst));
    } catch (e) {
      // Don't show "Lectern" or "school" as a fallback. Show the
      // project's neutral name and the failing instance id.
      document.title = "lectern";
      const brand = document.getElementById("brand-name");
      if (brand) {
        brand.textContent = "lectern";
        brand.removeAttribute("title");
      }
      return;
    }
    const siteName = info && typeof info.siteName === "string" && info.siteName ? info.siteName : "lectern";
    document.title = siteName;
    const brand = document.getElementById("brand-name");
    if (brand) {
      brand.textContent = siteName;
      brand.title = siteName;
    }
  }

  // Nav links keep the current instance.
  function syncNav() {
    document.querySelectorAll("nav a").forEach((el) => { if (el.dataset.route) el.href = link(el.dataset.route); });
    const sel = document.getElementById("instance");
    if (sel.options.length) {
      sel.value = currentInstance();
      sel.title = sel.selectedOptions[0]?.textContent || "";
    }
  }

  window.addEventListener("hashchange", () => { rememberHashInstance(); syncNav(); render(); refreshMessageBadge(); refreshBookmarksBadge(); checkTokenBanner(); });
  initInstances().then(() => { rememberHashInstance(); syncNav(); render(); refreshMessageBadge(); refreshBookmarksBadge(); checkTokenBanner(); });
  void escapeHtml; // kept for any future innerHTML use; all current output goes through h()
})();
