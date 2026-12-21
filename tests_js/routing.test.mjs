// Node tests for the pure instance-routing module. Run: node --test tests_js/routing.test.mjs
//
// These exist because the bug they guard was SILENT: a hash with no `?i=`
// fell through to a hardcoded default, and since api() stamps the instance
// on every request, the dashboard served the other university's courses,
// grades and notifications at HTTP 200 with no error anywhere. A test that
// only checks for an error would never have caught it.
import { test } from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const R = require("../src/lectern/web/static/routing.js");

test("explicit ?i= in the hash wins over everything", () => {
  assert.equal(R.resolveInstance("#/quizzes?i=college", "school"), "college");
  assert.equal(R.resolveInstance("#/quizzes?i=school", "college"), "school");
});

test("a hash with no ?i= resolves to the PERSISTED instance, not the default", () => {
  // The regression. A deep link or reload without ?i= must land on the
  // user's last choice, never silently on school.
  assert.equal(R.resolveInstance("#/quizzes", "college"), "college");
  assert.equal(R.resolveInstance("#/quiz-attempt/8401", "college"), "college");
  assert.equal(R.resolveInstance("#/grades?limit=20", "college"), "college");
});

test("the hardcoded default is used only when nothing else is known", () => {
  assert.equal(R.resolveInstance("#/quizzes", null), "default");
  assert.equal(R.resolveInstance("#/quizzes", undefined), "default");
  assert.equal(R.resolveInstance("", null), "default");
  assert.equal(R.DEFAULT_INSTANCE, "default");
});

test("parseHash splits path from query and tolerates odd input", () => {
  const h = R.parseHash("#/course/8302?i=college&x=1");
  assert.deepEqual(h.parts, ["course", "8302"]);
  assert.equal(h.params.get("i"), "college");
  assert.deepEqual(R.parseHash("#/quizzes").parts, ["quizzes"]);
  assert.deepEqual(R.parseHash("").parts, []);
  assert.deepEqual(R.parseHash("#/a/b/c?i=x").parts, ["a", "b", "c"]);
});

test("link() omits the instance only for the default", () => {
  assert.equal(R.link("quizzes", "default"), "#/quizzes");
  assert.equal(R.link("quizzes", "college"), "#/quizzes?i=college");
  assert.equal(R.link("course/8302", "college"), "#/course/8302?i=college");
  // leading slashes must not produce "#//quizzes"
  assert.equal(R.link("/quizzes", "college"), "#/quizzes?i=college");
});

test("quizHref merges the instance with resume/review params", () => {
  assert.equal(
    R.quizHref(8401, "?review=830518", "college"),
    "#/quiz-attempt/8401?review=830518&i=college"
  );
  assert.equal(
    R.quizHref(8403, "?resume=830635", "college"),
    "#/quiz-attempt/8403?resume=830635&i=college"
  );
  assert.equal(R.quizHref(8402, "", "default"), "#/quiz-attempt/8402");
  // a bare quiz link must never drop a non-default instance
  const href = R.quizHref(8402, "", "college");
  assert.match(href, /i=college/);
});

test("quizHref does not let an `i` in `extra` contradict the instance", () => {
  // Defence in depth: if a caller passes ?i=school while the page is
  // college, the explicit page instance must win.
  const href = R.quizHref(8401, "?i=school&review=1", "college");
  const params = new URLSearchParams(href.split("?")[1]);
  assert.equal(params.get("i"), "college");
  assert.equal(params.get("review"), "1");
});

test("switchHref keeps the WHOLE route (the dropdown bug)", () => {
  // The original bug truncated to parts[0], turning "/grades/dept/2024"
  // into "/grades". Instance-scoped detail routes are now dropped on
  // purpose (see below); everything else must survive intact.
  assert.equal(R.switchHref(["grades", "dept", "2024"], "default"), "#/grades/dept/2024");
  assert.equal(R.switchHref(["grades", "dept", "2024"], "college"), "#/grades/dept/2024?i=college");
});

test("switchHref encodes path segments and defaults to today", () => {
  assert.equal(R.switchHref([], "default"), "#/today");
  assert.equal(R.switchHref(null, "college"), "#/today?i=college");
  // `course/<id>` is instance-scoped and now drops — use a non-scoped one
  assert.equal(R.switchHref(["quizzes", "a b"], "college"), "#/quizzes/a%20b?i=college");
});

test("apiInstance returns null only when the caller opts into server resolution", () => {
  assert.equal(R.apiInstance({ resolveInstance: true }), null);
  assert.equal(R.apiInstance({}), undefined);
  assert.equal(R.apiInstance(undefined), undefined);
  assert.equal(R.apiInstance({ instance: "college" }), "college");
});

// ---- instance switching (added 2026-10-19) -------------------------------
// Switching the top-right selector left every API call pointed at the
// OLD instance: switching TO the default emits "#/grades" with no `i=`,
// so the hash carried nothing to record and the persisted instance kept
// its previous value. Verified before the fix:
//   switch to school -> /api/grades?instance=college

test("switching to the default instance emits no i= (implicit)", () => {
  assert.equal(R.switchHref(["grades"], "default"), "#/grades");
  assert.equal(R.switchHref(["grades"], "college"), "#/grades?i=college");
});

test("switching drops an instance-scoped detail id", () => {
  // 8401 is an COLLEGE quiz; carrying it to school asked school
  // about an id it has never heard of, and the page offered to start it.
  assert.equal(R.switchHref(["quiz-attempt", "8401"], "default"), "#/quizzes");
  assert.equal(R.switchHref(["quiz-attempt", "8401"], "college"), "#/quizzes?i=college");
  assert.equal(R.switchHref(["course", "8302"], "default"), "#/courses");
  assert.equal(R.switchHref(["forum", "7578"], "college"), "#/courses?i=college");
  assert.equal(R.switchHref(["discussion", "83619"], "default"), "#/courses");
});

test("switching keeps instance-agnostic routes whole", () => {
  assert.equal(R.switchHref(["quizzes"], "college"), "#/quizzes?i=college");
  assert.equal(R.switchHref(["grades"], "college"), "#/grades?i=college");
  assert.equal(R.switchHref([], "college"), "#/today?i=college");
});

test("the fallback table covers the detail routes that carry ids", () => {
  for (const r of ["quiz-attempt", "course", "forum", "discussion"]) {
    assert.ok(R.INSTANCE_SCOPED_FALLBACK[r], r);
  }
});
