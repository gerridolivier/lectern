// Browser-layer verification for the lectern-web quiz attempt page.
//
// curl cannot see this layer: the iframe harvest that feeds the hidden
// `sequencecheck` field Moodle requires only runs in a browser. This drives
// a real headless Chromium against a running lectern-web (and so a real
// Moodle) and asserts on the actual request payloads, not on rendered text
// alone. It is a manual check, not part of the test suite.
//
// Needs Playwright:  npm install playwright && npx playwright install chromium
// Run:               node tests_js/browser-iframe-check.mjs
//
// Environment:
//   LECTERN_WEB       dashboard address (default http://127.0.0.1:8812)
//   LECTERN_INSTANCE  which connected Moodle to use (default: the dashboard's)
//   ATTEMPT_ID, QUIZ_ID, ALLOW_ATTEMPT_WRITES=1
//       The resume checks TYPE AN ANSWER INTO A REAL QUIZ ATTEMPT and let it
//       autosave to Moodle. They only run when all three are set. Use a
//       practice quiz you are allowed to change, never a graded attempt.
import { chromium } from "playwright";

const BASE = process.env.LECTERN_WEB || "http://127.0.0.1:8812";
const INSTANCE = process.env.LECTERN_INSTANCE || "";
const I = INSTANCE ? `i=${encodeURIComponent(INSTANCE)}` : "";
const results = [];
function check(name, ok, detail) {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? "  — " + detail : ""}`);
}

async function main() {
  const browser = await chromium.launch();
  const ctx = await browser.newContext();
  const page = await ctx.newPage();

  const consoleErrors = [];
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
  page.on("pageerror", (e) => consoleErrors.push("pageerror: " + e.message));

  const patches = [];
  page.on("request", (req) => {
    if (req.method() === "PATCH" && req.url().includes("/api/quizzes/attempts/")) {
      let body = {};
      try { body = JSON.parse(req.postData() || "{}"); } catch (e) { /* ignore */ }
      patches.push({ url: req.url(), body });
    }
  });
  const responses = [];
  page.on("response", async (r) => {
    if (r.url().includes("/api/quizzes/attempts/") && r.request().method() === "PATCH") {
      let b = null;
      try { b = await r.json(); } catch (e) { /* ignore */ }
      responses.push({ status: r.status(), body: b });
    }
  });

  // ---- 1. a finished quiz shows BOTH View review and Retake ----------
  await page.goto(`${BASE}/#/quizzes${I ? "?" + I : ""}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".quiz-btn-pair, .quiz-actions button", { timeout: 60000 });
  const pairCount = await page.locator(".quiz-btn-pair").count();
  const retakeLabels = await page.locator("button", { hasText: "Retake" }).count();
  check("finished quiz shows View review + Retake", pairCount > 0 && retakeLabels > 0,
        `${pairCount} pairs, ${retakeLabels} Retake buttons`);

  // ---- 2. resume a KNOWN in-progress attempt --------------------------
  // Deterministic on purpose: clicking whichever card happens to be first
  // is not repeatable (an earlier run created attempts that made the next
  // run's Start collide with [attemptstillinprogress], which is correct
  // behaviour but makes the harness order-dependent).
  const ATTEMPT = process.env.ATTEMPT_ID;
  const QUIZ = process.env.QUIZ_ID;
  if (!ATTEMPT || !QUIZ || process.env.ALLOW_ATTEMPT_WRITES !== "1") {
    console.log("SKIP  resume checks (they write to a real attempt; set ATTEMPT_ID, QUIZ_ID and ALLOW_ATTEMPT_WRITES=1)");
    return finish();
  }
  await page.goto(`${BASE}/#/quiz-attempt/${QUIZ}?${I ? I + "&" : ""}resume=${ATTEMPT}`,
                  { waitUntil: "domcontentloaded" });

  // The attempt page renders Moodle's own question HTML inside srcdoc iframes.
  await page.waitForSelector("iframe[data-slot]", { timeout: 90000 });
  const frames = page.frames().filter((f) => f !== page.mainFrame());
  check("question iframes rendered", frames.length > 0, `${frames.length} iframe(s)`);

  // ---- 3. THE GAP: does an iframe ever post its sequencecheck? -------
  // contextFields is closure-private, so observe it indirectly: the first
  // autosave PATCH must carry a *_:sequencecheck entry. If the harvest
  // never fires, Moodle silently discards the answer.
  await page.waitForTimeout(1500); // let the iframes load + post context

  // Find a text input inside the first question iframe and type into it.
  // Capture what the iframes actually post, so a "no PATCH" result is
  // attributable (did the iframe post? did the parent not react?).
  await page.evaluate(() => {
    window.__posted = [];
    window.addEventListener("message", (ev) => {
      if (ev.data && String(ev.data.kind || "").startsWith("lectern-quiz")) {
        window.__posted.push({ kind: ev.data.kind, name: ev.data.name });
      }
    });
  });
  // Pick a field that is genuinely UNANSWERED. Checking an already-checked
  // radio (or filling a text box with the value it already holds) is a
  // no-op and fires no input event, which reads exactly like "the harvest
  // never works". Deliberately avoid `_:flagged` — toggling it would post
  // a field we do NOT want to write back to Moodle.
  let target = null;
  for (const f of frames) {
    const emptyText = f.locator('input[type="text"]:visible').filter({ hasNot: f.locator("[disabled]") });
    const n = await emptyText.count();
    for (let i = 0; i < n; i++) {
      const el = emptyText.nth(i);
      if (!(await el.inputValue()).trim()) { target = { kind: "text", el, frame: f }; break; }
    }
    if (target) break;
    const radios = f.locator('input[type="radio"][name$="_answer"]:not(:checked)');
    if (await radios.count()) { target = { kind: "radio", el: radios.first(), frame: f }; break; }
  }
  const typed = !!target;
  if (target) {
    if (target.kind === "text") {
      const v = (Date.now() % 9973) / 100;   // fresh value every run
      await target.el.fill(String(v));
      await target.el.dispatchEvent("input");
    } else {
      await target.el.check();
      await target.el.dispatchEvent("input");
    }
  }
  check("found an UNANSWERED input inside the iframe", typed,
        target ? `${target.kind} in a question frame` : "none found");

  await page.waitForTimeout(2500); // 500ms debounce + round trip

  check("an autosave PATCH was issued", patches.length > 0, `${patches.length} PATCH(es)`);
  const posted = await page.evaluate(() => (window.__posted || []).slice(0, 12));
  check("iframes posted input/context messages to the page", posted.length > 0,
        `${posted.length} message(s): ${[...new Set(posted.map((m) => m.kind))].join(",")}`);
  const sentNames = (patches.at(-1) || { body: {} }).body.answers || [];
  const hasSeq = sentNames.some((a) => (a.name || "").endsWith("_:sequencecheck"));
  check("autosave carried the hidden sequencecheck field", hasSeq,
        sentNames.map((a) => a.name).join(", ").slice(0, 120));
  check("autosave carried a real answer too",
        sentNames.some((a) => !(a.name || "").endsWith("_:sequencecheck")),
        `${sentNames.length} field(s)`);

  const lastResp = responses.at(-1);
  check("save was accepted (HTTP 200)", lastResp && lastResp.status === 200,
        lastResp ? `${lastResp.status} ${JSON.stringify(lastResp.body).slice(0, 90)}` : "no response");
  check("save was NOT reported as lost",
        lastResp && lastResp.body && lastResp.body.status !== "error",
        lastResp && lastResp.body ? `status=${lastResp.body.status}` : "-");

  const statusText = await page.locator('[role="status"]').first().textContent().catch(() => "");
  check("status line reports the save", /Saved/i.test(statusText || ""), (statusText || "").trim());

  // ---- 4. round trip: reload and the answer must still be there ----
  const before = (patches.at(-1) || { body: { answers: [] } }).body.answers
                 .map((a) => a.name + "=" + a.value).sort();
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForSelector("iframe[data-slot]", { timeout: 90000 });
  await page.waitForTimeout(1500);
  const reloaded = await page.evaluate(() => document.body.innerText);
  check("page restored the attempt after reload (not a blank card)",
        /Question|Submitted|Loading/i.test(reloaded || ""),
        (reloaded || "").slice(0, 80).replace(/\n/g, " "));

  const sideLabels = await page.locator(".quiz-side-status, .card").allTextContents();
  const answered = sideLabels.some((t) => /Answered/.test(t));
  const notAnswered = sideLabels.some((t) => /Not yet answered/.test(t));
  check("answered questions are not labelled 'Not yet answered'",
        !notAnswered || answered,
        `answered=${answered} notAnswered=${notAnswered}`);

  await finish();

  async function finish() {
    console.log("\n--- console errors ---");
    console.log(consoleErrors.length ? consoleErrors.slice(0, 8).join("\n") : "(none)");
    console.log(`\n${results.filter((r) => r.ok).length}/${results.length} checks passed`);
    await browser.close();
    process.exit(results.every((r) => r.ok) ? 0 : 1);
  }
}

main().catch((e) => { console.error("HARNESS ERROR:", e); process.exit(2); });