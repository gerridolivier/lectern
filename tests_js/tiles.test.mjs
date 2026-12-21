// Lectern tile registry + persistence — Node test suite.
//
// Pure tests against the TileCustomisation helper exported by
// src/lectern/web/static/tiles.js. No DOM; we import the source file
// directly (the tiles.js IIFE uses `typeof window !== "undefined"` to
// choose between browser and Node bindings, so we just define `window`
// as an alias for globalThis in the test harness).
//
// Run:   node tests_js/tiles.test.mjs
// Or:    python -m pytest tests/test_tile_logic.py -q   (the pytest
//        wrapper spawns `node tests_js/tiles.test.mjs` and asserts
//        exit code 0.)

import test from "node:test";
import assert from "node:assert/strict";

const TILES_JS_URL = new URL(
  "../src/lectern/web/static/tiles.js",
  import.meta.url,
).href;

// tiles.js uses `typeof window !== "undefined" ? window : globalThis`
// to pick its host. We're in Node, so it picks globalThis — but
// `window` is the symbol the code reads first. Provide it before
// importing so the IIFE writes to the same global namespace.
globalThis.window = globalThis;
// Importing tiles.js runs its IIFE, which assigns TileCustomisation
// to globalThis. Subsequent reads pick it up.
await import(TILES_JS_URL);
const TC = globalThis.TileCustomisation;

// A representative tile registry used across the tests. We keep the
// shape close to what app.js registers so the tests reflect reality:
// the digest is required + pinned by convention; rhythm and
// recommendation are optional + reorderable.
function sampleTiles() {
  return {
    digest: {
      id: "digest",
      title: "Upcoming deadlines",
      required: true,
      defaultEnabled: true,
      defaultOrder: 1,
      render: () => null,
    },
    rhythm: {
      id: "rhythm",
      title: "Study rhythm",
      required: false,
      defaultEnabled: true,
      defaultOrder: 2,
      render: () => null,
    },
    recommendation: {
      id: "recommendation",
      title: "What to study next",
      required: false,
      defaultEnabled: true,
      defaultOrder: 3,
      render: () => null,
    },
  };
}

// In-memory localStorage stand-in. Same getItem/setItem/removeItem
// surface as window.localStorage but keeps everything in a Map.
function fakeStorage(initial) {
  const map = new Map(Object.entries(initial || {}));
  return {
    getItem(key) { return map.has(key) ? map.get(key) : null; },
    setItem(key, value) { map.set(key, String(value)); },
    removeItem(key) { map.delete(key); },
    _peek(key) { return map.get(key); },
  };
}

// ---------- defaults ----------

test("defaultPrefs returns all tiles enabled, in defaultOrder", () => {
  const tiles = sampleTiles();
  const prefs = TC.defaultPrefs(tiles);
  assert.deepEqual(prefs.order, ["digest", "rhythm", "recommendation"]);
  assert.equal(prefs.enabled.digest, true);
  assert.equal(prefs.enabled.rhythm, true);
  assert.equal(prefs.enabled.recommendation, true);
  assert.deepEqual(prefs.pinned, []);
});

test("orderTiles with defaults follows defaultOrder ascending", () => {
  const tiles = sampleTiles();
  const prefs = TC.defaultPrefs(tiles);
  assert.deepEqual(TC.orderTiles(tiles, prefs), ["digest", "rhythm", "recommendation"]);
});

// ---------- ordering ----------

test("move reorders within prefs.order", () => {
  const tiles = sampleTiles();
  const prefs = TC.defaultPrefs(tiles);
  // Move recommendation (idx 2) above rhythm (idx 1) → rhythm, recommendation
  const next = TC.move(tiles, prefs, 2, 1);
  assert.deepEqual(next.order, ["digest", "recommendation", "rhythm"]);
  assert.equal(TC.orderTiles(tiles, next).indexOf("recommendation"), 1);
});

test("move clamps out-of-range destinations", () => {
  const tiles = sampleTiles();
  const prefs = TC.defaultPrefs(tiles);
  // Move digest (idx 0) past the end → drops to the end.
  const next = TC.move(tiles, prefs, 0, 99);
  assert.deepEqual(next.order, ["rhythm", "recommendation", "digest"]);
});

test("move is a no-op when from === to", () => {
  const tiles = sampleTiles();
  const prefs = TC.defaultPrefs(tiles);
  const next = TC.move(tiles, prefs, 1, 1);
  // The function returns a fresh object, but the order is unchanged.
  assert.deepEqual(next.order, prefs.order);
});

test("orderTiles puts pinned tiles first, then enabled in user order", () => {
  const tiles = sampleTiles();
  const prefs = {
    enabled: { digest: true, rhythm: true, recommendation: true },
    order: ["digest", "rhythm", "recommendation"],
    pinned: ["recommendation"],
  };
  // recommendation is pinned → comes first regardless of its position
  // in the order array.
  assert.deepEqual(TC.orderTiles(tiles, prefs), ["recommendation", "digest", "rhythm"]);
});

// ---------- hide / show ----------

test("setEnabled hides a non-required tile", () => {
  const tiles = sampleTiles();
  const prefs = TC.defaultPrefs(tiles);
  const next = TC.setEnabled(tiles, prefs, "rhythm", false);
  assert.equal(next.enabled.rhythm, false);
  assert.deepEqual(TC.orderTiles(tiles, next), ["digest", "recommendation"]);
});

test("setEnabled cannot hide a required tile", () => {
  const tiles = sampleTiles();
  const prefs = TC.defaultPrefs(tiles);
  const next = TC.setEnabled(tiles, prefs, "digest", false);
  // The function ignores the false and keeps the tile enabled.
  assert.equal(next.enabled.digest, true);
  assert.deepEqual(TC.orderTiles(tiles, next), ["digest", "rhythm", "recommendation"]);
});

test("setEnabled is a no-op for unknown tile ids", () => {
  const tiles = sampleTiles();
  const prefs = TC.defaultPrefs(tiles);
  const next = TC.setEnabled(tiles, prefs, "not-a-tile", false);
  assert.deepEqual(next.enabled, prefs.enabled);
  assert.deepEqual(next.order, prefs.order);
  assert.deepEqual(next.pinned, prefs.pinned);
});

// ---------- pinning ----------

test("setPinned pins a non-required tile to the top", () => {
  const tiles = sampleTiles();
  const prefs = TC.defaultPrefs(tiles);
  const next = TC.setPinned(tiles, prefs, "recommendation", true);
  assert.deepEqual(next.pinned, ["recommendation"]);
  assert.deepEqual(TC.orderTiles(tiles, next), ["recommendation", "digest", "rhythm"]);
});

test("setPinned ignores required tiles (they're pinned by convention)", () => {
  const tiles = sampleTiles();
  const prefs = TC.defaultPrefs(tiles);
  const next = TC.setPinned(tiles, prefs, "digest", true);
  // The required tile doesn't show up in `pinned`; the render order
  // is unaffected.
  assert.deepEqual(next.pinned, []);
  assert.deepEqual(TC.orderTiles(tiles, next), ["digest", "rhythm", "recommendation"]);
});

test("setPinned false removes from the pinned list", () => {
  const tiles = sampleTiles();
  const prefs = { ...TC.defaultPrefs(tiles), pinned: ["recommendation"] };
  const next = TC.setPinned(tiles, prefs, "recommendation", false);
  assert.deepEqual(next.pinned, []);
});

// ---------- persistence ----------

test("savePrefs + loadPrefs round-trip preserves the full record", () => {
  const tiles = sampleTiles();
  const storage = fakeStorage();
  const prefs = {
    enabled: { digest: true, rhythm: false, recommendation: true },
    order: ["recommendation", "digest", "rhythm"],
    pinned: ["recommendation"],
  };
  TC.savePrefs(storage, prefs);
  const loaded = TC.loadPrefs(storage, tiles);
  assert.deepEqual(loaded.enabled, prefs.enabled);
  assert.deepEqual(loaded.order, prefs.order);
  assert.deepEqual(loaded.pinned, prefs.pinned);
});

test("loadPrefs returns defaults when storage is empty", () => {
  const tiles = sampleTiles();
  const storage = fakeStorage();
  const loaded = TC.loadPrefs(storage, tiles);
  const def = TC.defaultPrefs(tiles);
  assert.deepEqual(loaded.enabled, def.enabled);
  assert.deepEqual(loaded.order, def.order);
  assert.deepEqual(loaded.pinned, def.pinned);
});

test("loadPrefs returns defaults when stored JSON is corrupt", () => {
  const tiles = sampleTiles();
  const storage = fakeStorage({ [TC.STORAGE_KEY]: "{not json" });
  const loaded = TC.loadPrefs(storage, tiles);
  assert.deepEqual(loaded.order, ["digest", "rhythm", "recommendation"]);
});

test("loadPrefs ignores unknown tile ids in stored data", () => {
  const tiles = sampleTiles();
  const stored = {
    enabled: { digest: true, rhythm: true, recommendation: true, ghost: true },
    order: ["ghost", "rhythm", "digest", "recommendation"],
    pinned: ["ghost"],
  };
  const storage = fakeStorage({ [TC.STORAGE_KEY]: JSON.stringify(stored) });
  const loaded = TC.loadPrefs(storage, tiles);
  // Unknown ids dropped; known tiles still rendered.
  assert.deepEqual(loaded.enabled, { digest: true, rhythm: true, recommendation: true });
  assert.equal(loaded.order.indexOf("ghost"), -1);
  assert.equal(loaded.pinned.indexOf("ghost"), -1);
});

test("loadPrefs appends newly-registered tiles at the end of order", () => {
  // Stored record from before `recommendation` existed.
  const stored = {
    enabled: { digest: true, rhythm: true },
    order: ["rhythm", "digest"],
    pinned: [],
  };
  const storage = fakeStorage({ [TC.STORAGE_KEY]: JSON.stringify(stored) });
  // Tiles registry now includes recommendation (defaultOrder 3).
  const tiles = sampleTiles();
  const loaded = TC.loadPrefs(storage, tiles);
  // Existing tiles keep their stored order; the new one is appended.
  assert.deepEqual(loaded.order.slice(0, 2), ["rhythm", "digest"]);
  assert.equal(loaded.order[2], "recommendation");
  assert.equal(loaded.enabled.recommendation, true); // default for new tile
});

test("loadPrefs forces required tiles to be enabled regardless of stored value", () => {
  const tiles = sampleTiles();
  const stored = {
    enabled: { digest: false, rhythm: true, recommendation: true },
    order: ["digest", "rhythm", "recommendation"],
    pinned: [],
  };
  const storage = fakeStorage({ [TC.STORAGE_KEY]: JSON.stringify(stored) });
  const loaded = TC.loadPrefs(storage, tiles);
  // User can't hide the required digest via localStorage either.
  assert.equal(loaded.enabled.digest, true);
});

test("clearPrefs removes the storage key", () => {
  const storage = fakeStorage({ [TC.STORAGE_KEY]: JSON.stringify({ x: 1 }) });
  TC.clearPrefs(storage);
  assert.equal(storage.getItem(TC.STORAGE_KEY), null);
});

test("savePrefs is a no-op when storage throws (quota / private mode)", () => {
  const throwing = {
    getItem: () => { throw new Error("blocked"); },
    setItem: () => { throw new Error("blocked"); },
    removeItem: () => { throw new Error("blocked"); },
  };
  // Should not throw — the helpers swallow storage errors so the UI
  // degrades gracefully when persistence is unavailable.
  assert.doesNotThrow(() => TC.savePrefs(throwing, { enabled: {}, order: [], pinned: [] }));
  assert.doesNotThrow(() => TC.loadPrefs(throwing, sampleTiles()));
  assert.doesNotThrow(() => TC.clearPrefs(throwing));
});

// ---------- edge cases ----------

test("orderTiles returns [] when every tile is hidden", () => {
  const tiles = sampleTiles();
  // All non-required tiles disabled; required tile forced-on by
  // loadPrefs but here we're testing orderTiles directly with a
  // hand-built prefs object. Set enabled.digest to false too.
  const prefs = {
    enabled: { digest: false, rhythm: false, recommendation: false },
    order: ["digest", "rhythm", "recommendation"],
    pinned: [],
  };
  assert.deepEqual(TC.orderTiles(tiles, prefs), []);
});

test("orderTiles with empty prefs still returns the registered tiles in defaultOrder", () => {
  const tiles = sampleTiles();
  assert.deepEqual(TC.orderTiles(tiles, null), ["digest", "rhythm", "recommendation"]);
  assert.deepEqual(TC.orderTiles(tiles, undefined), ["digest", "rhythm", "recommendation"]);
  // Empty order array is treated as "no preference", not "no tiles".
  assert.deepEqual(TC.orderTiles(tiles, { enabled: {}, order: [], pinned: [] }), ["digest", "rhythm", "recommendation"]);
});

test("loadPrefs returns defaults when storage itself is null/undefined", () => {
  const tiles = sampleTiles();
  const loaded = TC.loadPrefs(null, tiles);
  assert.deepEqual(loaded.order, ["digest", "rhythm", "recommendation"]);
  const loaded2 = TC.loadPrefs(undefined, tiles);
  assert.deepEqual(loaded2.order, ["digest", "rhythm", "recommendation"]);
});

test("loadPrefs works with a single-tile registry (current reality)", () => {
  const tiles = {
    digest: {
      id: "digest",
      title: "Upcoming deadlines",
      required: true,
      defaultEnabled: true,
      defaultOrder: 1,
      render: () => null,
    },
  };
  const loaded = TC.loadPrefs(fakeStorage(), tiles);
  assert.deepEqual(loaded.order, ["digest"]);
  assert.equal(loaded.enabled.digest, true);
  // Customisation with a single required tile is a trivial case but
  // it should still produce a clean order + enabled state.
  assert.deepEqual(TC.orderTiles(tiles, loaded), ["digest"]);
});

test("digest keeps tasks when the calendar fails, even if no tasks are dated", async () => {
  const task = { name: "Lab report" };
  const result = await TC.resolveDigest(
    { outstanding: [task] }, Promise.reject(new Error("Calendar unavailable"))
  );
  assert.deepEqual(result.todo.outstanding, [task]);
  assert.deepEqual(result.deadlines, []);
  assert.match(result.warning, /Calendar unavailable/);
  assert.equal(result.emptyMessage, null);
});

test("digest keeps deadlines when tasks and course lookup fail", async () => {
  const deadline = { name: "Quiz" };
  const result = await TC.resolveDigest(
    Promise.reject(new Error("Tasks unavailable")), [deadline],
    Promise.reject(new Error("Courses unavailable"))
  );
  assert.deepEqual(result.deadlines, [deadline]);
  assert.deepEqual(result.courses, []);
  assert.match(result.warning, /Tasks unavailable/);
  assert.match(result.warning, /Courses unavailable/);
  assert.equal(result.emptyMessage, null);
});

test("digest can confirm an empty schedule without course metadata", async () => {
  const result = await TC.resolveDigest({ outstanding: [] }, [], Promise.reject(new Error("Offline")));
  assert.match(result.emptyMessage, /Nothing due/);
  assert.match(result.warning, /Offline/);
});

test("digest preserves the existing error view if both schedule sources fail", async () => {
  await assert.rejects(TC.resolveDigest(
    Promise.reject(new Error("Sign in again")), Promise.reject(new Error("Unavailable"))
  ), /Sign in again/);
});

test("digest returns all successful results without a warning", async () => {
  const result = await TC.resolveDigest({ outstanding: [] }, [], [{ id: 1 }]);
  assert.deepEqual(result.courses, [{ id: 1 }]);
  assert.equal(result.warning, "");
  assert.match(result.emptyMessage, /Nothing due/);
});

test("invalid calendar data does not count as an empty calendar", async () => {
  const result = await TC.resolveDigest({ outstanding: [] }, null);
  assert.match(result.warning, /calendar deadlines/);
  assert.equal(result.emptyMessage, null);
});

test("partial task results cannot confirm that nothing is due", async () => {
  const result = await TC.resolveDigest({ outstanding: [], warnings: ["Quiz lookup failed"] }, []);
  assert.match(result.warning, /may be missing/);
  assert.equal(result.emptyMessage, null);
});
