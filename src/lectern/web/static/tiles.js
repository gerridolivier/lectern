// Lectern tile registry + ordering logic — pure (no DOM).
//
// This module is loaded as a plain script before app.js and exposes a
// global `TileCustomisation` object. Splitting it out of app.js keeps the
// ordering + persistence logic pure and unit-testable under Node, and keeps
// the home-page render code in app.js focused on DOM construction.
//
// Design notes:
//
//   * Each tile registers metadata: id, title, defaultEnabled, defaultOrder,
//     and a `render` function that returns the DOM subtree for that tile.
//     The digest (todo + deadlines) is the only tile registered today; the
//     registry pattern is forward-compatible — future tiles (study rhythm,
//     what-to-study-next, …) just append an entry.
//
//   * "Required" tiles (e.g. digest) can never be hidden. The customisation
//     panel surfaces them as on / locked rather than off / hidden.
//
//   * Preferences live in a single localStorage record keyed
//     `lectern.homeTiles.v1` with the shape
//       { enabled: { id: bool }, order: [id, …], pinned: [id, …] }
//     The `.v1` suffix is a schema version. If a future change is
//     incompatible, bump to `.v2` and write a migration.
//
//   * Ordering rule (applied in orderTiles):
//       1. Pinned tiles first, in user-specified order (stable).
//       2. Non-pinned enabled tiles next, in user-specified order.
//       3. Disabled / required-but-hidden tiles never render.
//
//   * The storage backend is injected (loadPrefs/savePrefs take a storage
//     object) so tests can swap in an in-memory map. The browser passes
//     a small wrapper around `localStorage`.

(function (root) {
  "use strict";

  const STORAGE_KEY = "lectern.homeTiles.v1";

  // Default preference shape used when storage is empty / corrupt / older
  // schema version. `order` follows `defaultOrder` ascending. `enabled`
  // defaults to `defaultEnabled` per tile. `pinned` is empty.
  function defaultPrefs(tiles) {
    const enabled = {};
    const order = [];
    const pinned = [];
    const byOrder = Object.values(tiles)
      .slice()
      .sort((a, b) => (a.defaultOrder || 0) - (b.defaultOrder || 0));
    for (const t of byOrder) {
      enabled[t.id] = !!t.defaultEnabled;
      order.push(t.id);
    }
    return { enabled: enabled, order: order, pinned: pinned };
  }

  // Read prefs from storage, merging with defaults for any missing tile.
  // Returns a defensive deep copy so callers can't accidentally mutate
  // the in-memory cached value.
  function loadPrefs(storage, tiles) {
    const fallback = defaultPrefs(tiles);
    if (!storage || typeof storage.getItem !== "function") return fallback;
    let raw;
    try { raw = storage.getItem(STORAGE_KEY); } catch (e) { return fallback; }
    if (!raw) return fallback;
    let parsed;
    try { parsed = JSON.parse(raw); } catch (e) { return fallback; }
    if (!parsed || typeof parsed !== "object") return fallback;

    // Capture the fallback arrays BEFORE we start reassigning — `out`
    // and `fallback` are the same object, so `out.order = []` would
    // also nuke `fallback.order` and break the append-new-tiles step.
    const fallbackOrder = fallback.order;
    const fallbackEnabled = fallback.enabled;

    // Start from a fresh object so we don't accidentally mutate the
    // fallback (callers reading defaults elsewhere shouldn't see this
    // request's edits). The merge below layers stored values on top.
    const out = {
      enabled: Object.assign({}, fallbackEnabled),
      order: fallbackOrder.slice(),
      pinned: [],
    };
    if (parsed.enabled && typeof parsed.enabled === "object") {
      for (const id of Object.keys(parsed.enabled)) {
        if (id in tiles) out.enabled[id] = !!parsed.enabled[id];
      }
    }
    if (Array.isArray(parsed.order)) {
      // Preserve stored order, drop unknown ids, append any
      // newly-registered ids at the end in defaultOrder.
      const seen = new Set();
      out.order = [];
      for (const id of parsed.order) {
        if (id in tiles && !seen.has(id)) { out.order.push(id); seen.add(id); }
      }
      for (const id of fallbackOrder) if (!seen.has(id)) out.order.push(id);
    }
    if (Array.isArray(parsed.pinned)) {
      const seen = new Set();
      out.pinned = [];
      for (const id of parsed.pinned) {
        if (id in tiles && !seen.has(id) && tiles[id].required !== true) {
          // Required tiles are always pinned conceptually; no need to
          // list them explicitly. Skip duplicates.
          out.pinned.push(id); seen.add(id);
        }
      }
    }
    // Required tiles can never be hidden.
    for (const id of Object.keys(tiles)) {
      if (tiles[id].required) out.enabled[id] = true;
    }
    return out;
  }

  // Persist preferences. Silently no-ops if storage.setItem throws (e.g.
  // quota exceeded, private mode in some browsers) — preferences just
  // revert to defaults next load, which is the right fallback.
  function savePrefs(storage, prefs) {
    if (!storage || typeof storage.setItem !== "function") return;
    try { storage.setItem(STORAGE_KEY, JSON.stringify(prefs)); }
    catch (e) { /* swallow */ }
  }

  function clearPrefs(storage) {
    if (!storage || typeof storage.removeItem !== "function") return;
    try { storage.removeItem(STORAGE_KEY); } catch (e) { /* swallow */ }
  }

  // Compute the render order for the home page. Returns an array of tile
  // ids. Pinned first (in their pinned order), then enabled non-pinned
  // (in their user order). Disabled tiles are omitted entirely.
  //
  // If `prefs` is null/undefined, or its order array is empty, falls
  // back to the default ordering — this makes the helper safe to call
  // before loadPrefs has had a chance to run (e.g. on a fresh install
  // where no preferences have ever been stored).
  function orderTiles(tiles, prefs) {
    const order = [];
    const seen = new Set();
    const pinned = (prefs && Array.isArray(prefs.pinned)) ? prefs.pinned : [];
    for (const id of pinned) {
      if (id in tiles && !seen.has(id)) { order.push(id); seen.add(id); }
    }
    const list = (prefs && Array.isArray(prefs.order) && prefs.order.length > 0)
      ? prefs.order
      : defaultPrefs(tiles).order;
    const enabled = (prefs && prefs.enabled) || {};
    for (const id of list) {
      if (id in tiles && !seen.has(id) && enabled[id] !== false) {
        order.push(id); seen.add(id);
      }
    }
    return order;
  }

  // Toggle the enabled flag for a tile. Required tiles are always enabled
  // and the toggle is a no-op for them — returns the same prefs object.
  function setEnabled(tiles, prefs, id, value) {
    if (!(id in tiles)) return prefs;
    if (tiles[id].required) value = true;
    const next = {
      enabled: Object.assign({}, prefs.enabled),
      order: prefs.order.slice(),
      pinned: prefs.pinned.slice(),
    };
    next.enabled[id] = !!value;
    return next;
  }

  // Toggle the pinned flag for a tile. Required tiles are always pinned
  // conceptually — adding / removing them from `pinned` is harmless
  // because orderTiles treats them the same way either way; we still
  // keep them out of the explicit `pinned` array for clarity.
  function setPinned(tiles, prefs, id, value) {
    if (!(id in tiles)) return prefs;
    const next = {
      enabled: Object.assign({}, prefs.enabled),
      order: prefs.order.slice(),
      pinned: prefs.pinned.slice(),
    };
    if (tiles[id].required) {
      // Required tiles are not listed in `pinned`; their pin state is
      // implied by `required: true`. Don't mutate next.pinned.
      return next;
    }
    const idx = next.pinned.indexOf(id);
    if (value && idx === -1) next.pinned.push(id);
    else if (!value && idx !== -1) next.pinned.splice(idx, 1);
    return next;
  }

  // Move a tile from one position to another in `prefs.order`. `from` and
  // `to` are 0-based indices into the *current* order array. Out-of-range
  // inputs are clamped / no-op so the UI can't corrupt state.
  function move(tiles, prefs, from, to) {
    const order = prefs.order.slice();
    if (from < 0 || from >= order.length) return prefs;
    to = Math.max(0, Math.min(order.length - 1, to));
    if (from === to) return prefs;
    const [id] = order.splice(from, 1);
    order.splice(to, 0, id);
    return {
      enabled: Object.assign({}, prefs.enabled),
      order: order,
      pinned: prefs.pinned.slice(),
    };
  }

  // Course metadata enables bookmarks but says nothing about what is due.
  async function resolveDigest(todoRequest, deadlinesRequest, coursesRequest = []) {
    // api() can return null for a successful response without JSON.
    async function checked(request, valid) {
      const value = await request;
      if (!valid(value)) throw new Error("Unexpected response.");
      return value;
    }
    const [todo, deadlines, courses] = await Promise.allSettled([
      checked(todoRequest, (data) => Array.isArray(data?.outstanding)),
      checked(deadlinesRequest, Array.isArray),
      checked(coursesRequest, Array.isArray),
    ]);
    if (todo.status === "rejected" && deadlines.status === "rejected") {
      throw todo.reason;
    }

    const warnings = [];
    if (todo.status === "rejected") warnings.push("Could not load tasks. " + todo.reason.message);
    if (deadlines.status === "rejected") warnings.push("Could not load calendar deadlines. " + deadlines.reason.message);
    if (todo.value?.warnings?.length) {
      warnings.push("Some tasks or completion details may be missing. Check Moodle for updates.");
    }
    const complete = warnings.length === 0;
    if (courses.status === "rejected") warnings.push("Course bookmarks unavailable. " + courses.reason.message);

    return {
      todo: todo.value || {},
      deadlines: deadlines.value || [],
      courses: courses.value || [],
      warning: warnings.join(" "),
      emptyMessage: complete ? "Nothing due in the next two weeks." : null,
    };
  }

  root.TileCustomisation = {
    resolveDigest: resolveDigest,
    STORAGE_KEY: STORAGE_KEY,
    defaultPrefs: defaultPrefs,
    loadPrefs: loadPrefs,
    savePrefs: savePrefs,
    clearPrefs: clearPrefs,
    orderTiles: orderTiles,
    setEnabled: setEnabled,
    setPinned: setPinned,
    move: move,
  };
})(typeof window !== "undefined" ? window : globalThis);