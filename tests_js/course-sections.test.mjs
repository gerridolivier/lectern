// Node tests for the per-course section open/closed state.
// Run: node --test tests_js/course-sections.test.mjs
//
// The key MUST include the instance: a data-science course and a CS course are
// different worlds, and one shared toggle would fold the wrong course.
// Corrupt storage must degrade to "no preference" (fold everything)
// rather than throwing on a page load.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const S = require("../src/lectern/web/static/course-sections.js");

// Minimal localStorage stand-in.
function store(initial = {}) {
  const data = { ...initial };
  return {
    data,
    getItem: (k) => (k in data ? data[k] : null),
    setItem: (k, v) => { data[k] = String(v); },
    removeItem: (k) => { delete data[k]; },
  };
}

test("the key is scoped to instance AND course", () => {
  assert.equal(S.KEY("college", "8302"), "lectern-web:course-sections:v1:college:8302");
  assert.notEqual(S.KEY("college", "8302"), S.KEY("school", "8302"));
  assert.notEqual(S.KEY("college", "8302"), S.KEY("college", "8401"));
});

test("no stored preference means null, not an empty set", () => {
  // null = "never opened this course" -> fold everything.
  // An empty Set would mean "the user explicitly folded everything",
  // which is a different (and wrong) thing to conflate.
  assert.equal(S.load(store(), "college", "8302"), null);
});

test("load returns the stored open sections", () => {
  const st = store({ "lectern-web:course-sections:v1:college:8302": '["1","3"]' });
  const got = S.load(st, "college", "8302");
  assert.deepEqual([...got].sort(), ["1", "3"]);
});

test("corrupt storage degrades to null instead of throwing", () => {
  const st = store({ "lectern-web:course-sections:v1:college:8302": "{not json" });
  assert.equal(S.load(st, "college", "8302"), null);
  const st2 = store({ "lectern-web:course-sections:v1:college:8302": '{"a":1}' });
  assert.equal(S.load(st2, "college", "8302"), null);   // not an array
});

test("a storage that throws is tolerated", () => {
  const hostile = {
    getItem() { throw new Error("blocked"); },
    setItem() { throw new Error("blocked"); },
  };
  assert.equal(S.load(hostile, "college", "8302"), null);
  assert.equal(S.save(hostile, "college", "8302", new Set(["1"])), false);
});

test("save then load round-trips", () => {
  const st = store();
  S.save(st, "college", "8302", new Set(["83418", "83419"]));
  assert.deepEqual([...S.load(st, "college", "8302")].sort(), ["83418", "83419"]);
});

test("instances do not share state", () => {
  const st = store();
  S.save(st, "college", "8302", new Set(["a"]));
  S.save(st, "school", "8302", new Set(["b"]));
  assert.deepEqual([...S.load(st, "college", "8302")], ["a"]);
  assert.deepEqual([...S.load(st, "school", "8302")], ["b"]);
});

test("withOpen adds and removes", () => {
  let set = new Set();
  set = S.withOpen(set, "7", true);
  assert.deepEqual([...set], ["7"]);
  set = S.withOpen(set, "7", false);
  assert.deepEqual([...set], []);
});

test("withOpen does not mutate the set it is given", () => {
  const original = new Set(["1"]);
  const next = S.withOpen(original, "2", true);
  assert.deepEqual([...original], ["1"]);
  assert.deepEqual([...next].sort(), ["1", "2"]);
});

test("allOpenState covers every section", () => {
  const got = S.allOpenState([{ id: 1 }, { id: 2 }, { id: 3 }]);
  assert.deepEqual([...got].sort(), ["1", "2", "3"]);
});

test("resolveOpen folds everything on a first visit", () => {
  const st = store();
  const open = S.resolveOpen(st, "college", "8302");
  assert.equal(open.size, 0);
});

test("resolveOpen honours a stored preference", () => {
  const st = store({ "lectern-web:course-sections:v1:college:8302": '["5"]' });
  assert.deepEqual([...S.resolveOpen(st, "college", "8302")], ["5"]);
});
