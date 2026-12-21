// Lectern bookmarks data layer — Node test suite.
//
// Pure tests against the helpers exported by src/lectern/web/static/bookmarks.js.
// No DOM, no fetch; we import the source file directly. The bookmarks.js
// IIFE picks globalThis as its host when `window` is undefined, and
// attaches its public API to globalThis.LecternBookmarks (matches the
// tiles.js pattern).
//
// Run:   node tests_js/bookmarks.test.mjs
// Or:    python -m pytest tests/test_bookmarks.py -q   (the pytest
//        wrapper spawns `node --test` against this file).

import test from "node:test";
import assert from "node:assert/strict";

const BM_JS_URL = new URL(
  "../src/lectern/web/static/bookmarks.js",
  import.meta.url,
).href;

// bookmarks.js picks `window` first, falling back to globalThis. Provide
// it before importing so the IIFE attaches to the same namespace.
globalThis.window = globalThis;
const mod = await import(BM_JS_URL);
const SB = globalThis.LecternBookmarks || mod;

// In-memory localStorage stand-in. Same getItem/setItem/removeItem
// surface as window.localStorage but keeps everything in a Map. A
// throwing variant is used in the "storage errors" tests.
function fakeStorage(initial) {
  const map = new Map(Object.entries(initial || {}));
  return {
    getItem(key) { return map.has(key) ? map.get(key) : null; },
    setItem(key, value) { map.set(key, String(value)); },
    removeItem(key) { map.delete(key); },
    _peek(key) { return map.get(key); },
  };
}

// ---------- add + read ----------

test("addBookmark then getBookmarks returns the entry with all fields", () => {
  const s = fakeStorage();
  SB.addBookmark(s, "school", "course", 42, "Math 101", "#/course/42");
  const list = SB.getBookmarks(s, "school");
  assert.equal(list.length, 1);
  assert.equal(list[0].type, "course");
  assert.equal(list[0].id, "42");
  assert.equal(list[0].label, "Math 101");
  assert.equal(list[0].href, "#/course/42");
  assert.ok(typeof list[0].addedAt === "number" && list[0].addedAt > 0);
});

test("addBookmark is idempotent on (type, id)", () => {
  const s = fakeStorage();
  SB.addBookmark(s, "school", "course", 42, "Math 101");
  SB.addBookmark(s, "school", "course", 42, "Math 101 (different label)");
  const list = SB.getBookmarks(s, "school");
  assert.equal(list.length, 1, "duplicate add should not duplicate the entry");
  // The original entry is preserved (not overwritten).
  assert.equal(list[0].label, "Math 101");
});

test("isBookmarked returns true only for matching (type, id)", () => {
  const s = fakeStorage();
  SB.addBookmark(s, "school", "course", 42);
  SB.addBookmark(s, "school", "assignment", 99);
  assert.equal(SB.isBookmarked(s, "school", "course", 42), true);
  assert.equal(SB.isBookmarked(s, "school", "assignment", 99), true);
  assert.equal(SB.isBookmarked(s, "school", "course", 43), false);
  assert.equal(SB.isBookmarked(s, "school", "assignment", 42), false);
  assert.equal(SB.isBookmarked(s, "college", "course", 42), false);
});

// ---------- remove ----------

test("removeBookmark deletes the matching entry and returns true", () => {
  const s = fakeStorage();
  SB.addBookmark(s, "school", "course", 42);
  SB.addBookmark(s, "school", "course", 43);
  assert.equal(SB.removeBookmark(s, "school", "course", 42), true);
  const list = SB.getBookmarks(s, "school");
  assert.equal(list.length, 1);
  assert.equal(list[0].id, "43");
});

test("removeBookmark is a no-op when nothing matches and returns false", () => {
  const s = fakeStorage();
  SB.addBookmark(s, "school", "course", 42);
  assert.equal(SB.removeBookmark(s, "school", "course", 999), false);
  assert.equal(SB.getBookmarks(s, "school").length, 1);
});

// ---------- toggle ----------

test("toggleBookmark flips on then off, returning the new state", () => {
  const s = fakeStorage();
  // off → on
  assert.equal(SB.toggleBookmark(s, "school", "course", 42, "Math 101"), true);
  assert.equal(SB.isBookmarked(s, "school", "course", 42), true);
  // on → off
  assert.equal(SB.toggleBookmark(s, "school", "course", 42, "Math 101"), false);
  assert.equal(SB.isBookmarked(s, "school", "course", 42), false);
});

// ---------- per-instance isolation ----------

test("same id on different instances is independent", () => {
  const s = fakeStorage();
  SB.addBookmark(s, "school", "course", 42);
  SB.addBookmark(s, "college", "course", 42);
  // Each instance has exactly one bookmark.
  assert.equal(SB.getBookmarks(s, "school").length, 1);
  assert.equal(SB.getBookmarks(s, "college").length, 1);
  // Removing from one doesn't affect the other.
  SB.removeBookmark(s, "school", "course", 42);
  assert.equal(SB.getBookmarks(s, "school").length, 0);
  assert.equal(SB.getBookmarks(s, "college").length, 1);
});

test("per-instance keys use distinct localStorage keys", () => {
  const s = fakeStorage();
  SB.addBookmark(s, "school", "course", 42);
  SB.addBookmark(s, "college", "course", 42);
  const stemKey = SB.BOOKMARKS_KEY("school");
  const emsKey = SB.BOOKMARKS_KEY("college");
  assert.notEqual(stemKey, emsKey);
  assert.ok(s._peek(stemKey).includes("Math 101") === false); // not yet — no label
  assert.ok(s._peek(stemKey).includes('"id":"42"'));
  assert.ok(s._peek(emsKey).includes('"id":"42"'));
});

// ---------- corruption / missing storage ----------

test("getBookmarks returns [] when storage is empty (no migration)", () => {
  const s = fakeStorage();
  const list = SB.getBookmarks(s, "school");
  assert.deepEqual(list, []);
});

test("getBookmarks returns [] when stored JSON is corrupt", () => {
  const s = fakeStorage({ [SB.BOOKMARKS_KEY("school")]: "{not json" });
  const list = SB.getBookmarks(s, "school");
  assert.deepEqual(list, []);
});

test("getBookmarks drops entries with missing type or id", () => {
  const s = fakeStorage({
    [SB.BOOKMARKS_KEY("school")]: JSON.stringify([
      { type: "course", id: 1, label: "ok" },
      { type: "course", label: "no id" },        // dropped
      { id: 2, label: "no type" },              // dropped
      null,                                     // dropped
      "string",                                  // dropped
      { type: "course", id: 3, label: "also ok" },
    ]),
  });
  const list = SB.getBookmarks(s, "school");
  assert.equal(list.length, 2);
  // Stored JSON can preserve whatever id shape was written; the filter
  // only requires id != null. Use String() for the comparison so this
  // test is robust to either string or numeric stored ids.
  assert.deepEqual(list.map((b) => String(b.id)), ["1", "3"]);
});

test("getBookmarks returns [] when storage is null/undefined", () => {
  assert.deepEqual(SB.getBookmarks(null, "school"), []);
  assert.deepEqual(SB.getBookmarks(undefined, "school"), []);
});

// ---------- legacy migration ----------

test("migrates legacy pinned_courses:v1:<i> on first read", () => {
  const s = fakeStorage({
    [SB.LEGACY_PIN_KEY("school")]: JSON.stringify(["42", "43"]),
  });
  const list = SB.getBookmarks(s, "school");
  assert.equal(list.length, 2);
  // Both entries are normalised to the typed shape with type:'course'.
  assert.equal(list[0].type, "course");
  assert.equal(list[0].id, "42");
  // Legacy key is deleted after migration so future reads are free.
  assert.equal(s._peek(SB.LEGACY_PIN_KEY("school")), undefined);
  // New key is written.
  assert.ok(s._peek(SB.BOOKMARKS_KEY("school")));
});

test("legacy migration handles empty array (still cleans up the key)", () => {
  const s = fakeStorage({
    [SB.LEGACY_PIN_KEY("school")]: JSON.stringify([]),
  });
  const list = SB.getBookmarks(s, "school");
  assert.deepEqual(list, []);
  assert.equal(s._peek(SB.LEGACY_PIN_KEY("school")), undefined);
});

test("legacy migration ignores corrupt JSON (treats as not present)", () => {
  const s = fakeStorage({
    [SB.LEGACY_PIN_KEY("school")]: "{not json",
  });
  const list = SB.getBookmarks(s, "school");
  assert.deepEqual(list, []);
});

test("legacy migration ignores non-array values and removes the key", () => {
  const s = fakeStorage({
    [SB.LEGACY_PIN_KEY("school")]: JSON.stringify({ not: "an array" }),
  });
  const list = SB.getBookmarks(s, "school");
  assert.deepEqual(list, []);
  // Non-array legacy values get cleaned up so subsequent reads don't
  // re-encounter them.
  assert.equal(s._peek(SB.LEGACY_PIN_KEY("school")), undefined);
});

test("migration runs only once per instance", () => {
  const s = fakeStorage({
    [SB.LEGACY_PIN_KEY("school")]: JSON.stringify(["42"]),
  });
  // First read migrates.
  const first = SB.getBookmarks(s, "school");
  assert.equal(first.length, 1);
  assert.equal(s._peek(SB.LEGACY_PIN_KEY("school")), undefined);
  // Second read does not re-migrate (legacy key is gone).
  const second = SB.getBookmarks(s, "school");
  assert.equal(second.length, 1);
  // addedAt values are stable across reads — no re-migration.
  assert.equal(second[0].addedAt, first[0].addedAt);
});

// ---------- storage error resilience ----------

test("addBookmark is a no-op when storage throws", () => {
  const throwing = {
    getItem: () => { throw new Error("blocked"); },
    setItem: () => { throw new Error("blocked"); },
    removeItem: () => { throw new Error("blocked"); },
  };
  assert.doesNotThrow(() => SB.addBookmark(throwing, "school", "course", 42));
});

test("getBookmarks returns [] when storage throws", () => {
  const throwing = {
    getItem: () => { throw new Error("blocked"); },
    setItem: () => { throw new Error("blocked"); },
    removeItem: () => { throw new Error("blocked"); },
  };
  assert.deepEqual(SB.getBookmarks(throwing, "school"), []);
});

test("isBookmarked returns false when storage throws", () => {
  const throwing = {
    getItem: () => { throw new Error("blocked"); },
    setItem: () => { throw new Error("blocked"); },
    removeItem: () => { throw new Error("blocked"); },
  };
  assert.equal(SB.isBookmarked(throwing, "school", "course", 42), false);
});