import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import { isSameSite, normaliseAddress } from "../../site/js/core/address.js";
import { route, setMoodleName } from "../../site/js/core/dom.js";
import { explain, MoodleError } from "../../site/js/core/errors.js";
import { md5 } from "../../site/js/core/md5.js";
import { createClient, fileAddress, flatten, READ_FUNCTIONS, WRITE_FUNCTIONS } from "../../site/js/core/moodle.js";
import { safeFileName } from "../../site/js/core/files.js";
import { isTangled } from "../../site/js/core/sanitize.js";
import { canConnect } from "../../site/js/core/automatic.js";
import { makePhoneCode, openPhoneLink, takePhoneLink } from "../../site/js/core/phone.js";
import { qrCode } from "../../site/js/core/qr.js";
import { beginBrowserSignIn, finishBrowserSignIn, forgetSignIn, lookUpSite, rememberKeep, unfinishedSignIn, readHandoff, signInWithPassword } from "../../site/js/core/signin.js";
import { activeSite, loadSites, removeSite, savedFor, saveSite, loadFont, loadTheme, saveFont, saveTheme } from "../../site/js/core/storage.js";
import { epoch, htmlToText, plain, positiveInt, textToHtml } from "../../site/js/core/text.js";
import { countVisits, mayCount, visitId } from "../../site/js/core/visits.js";
import { headers } from "./serve.mjs";

const BASE = "https://moodle.example.edu";
const TOKEN = "a".repeat(32);
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

test("addresses are reduced to the HTTPS root", () => {
  for (const [input, want] of [
    ["moodle.example.edu", BASE], [" https://Moodle.Example.edu/ ", BASE],
    [BASE + "/course/view.php?id=3#x", BASE], [BASE + "/my/", BASE],
    ["example.edu/moodle/login/index.php", "https://example.edu/moodle"],
    ["https://example.edu:8443/moodle", "https://example.edu:8443/moodle"],
  ]) assert.equal(normaliseAddress(input), want);
  for (const bad of ["", "http://moodle.example.edu", "javascript:alert(1)", "https://user:pw@moodle.example.edu",
    "ftp://moodle.example.edu", "localhost", "a b.com", "https://example.edu/a%2fb", "https://example.edu\\@evil.example"]) {
    assert.throws(() => normaliseAddress(bad), bad);
  }
});

test("same-site check is exact", () => {
  assert.ok(isSameSite(BASE + "/", BASE));
  for (const bad of ["http://moodle.example.edu", BASE + ".evil.example", BASE + "/other", "https://moodle.example.edu@evil.example", null]) {
    assert.ok(!isSameSite(bad, BASE), String(bad));
  }
});

test("md5 matches Node's at every padding boundary", () => {
  for (const text of ["", "abc", ...[54, 55, 56, 57, 63, 64, 65, 119, 120, 200].map((n) => "é".repeat(3) + "x".repeat(n))]) {
    assert.equal(md5(text), createHash("md5").update(text).digest("hex"));
  }
});

test("parameters use Moodle's bracket format with 1/0 booleans", () => {
  assert.deepEqual(flatten({ ids: [1, 2], o: { a: true, b: [false] }, skip: null }),
    [["ids[0]", "1"], ["ids[1]", "2"], ["o[a]", "1"], ["o[b][0]", "0"]]);
});

test("the token travels only in the body, with redirects refused", async () => {
  const seen = [];
  const client = createClient({ base: BASE, token: TOKEN, fetch: async (url, init) => (seen.push([url, init]), json([])) });
  await client.call("core_enrol_get_users_courses", { userid: 7 });
  await client.file(BASE + "/pluginfile.php/1/mod_resource/content/0/notes.pdf?token=old&forcedownload=1");
  for (const [url, init] of seen) {
    assert.ok(!url.includes(TOKEN) && !url.includes("?"), url);
    assert.ok(init.body.toString().includes(TOKEN));
    assert.equal(init.method, "POST");
    assert.equal(init.redirect, "error");
    assert.equal(init.credentials, "omit");
    assert.equal(init.cache, "no-store");
    assert.equal(init.referrerPolicy, "no-referrer");
    assert.equal(init.headers, undefined);
  }
  assert.equal(seen[1][0], BASE + "/webservice/pluginfile.php/1/mod_resource/content/0/notes.pdf");
});

// Adding a function here is a security decision: it must not change anything.
test("the read-only list is exactly this", () => {
  assert.deepEqual([...READ_FUNCTIONS].sort(), [
    "core_calendar_get_action_events_by_timesort", "core_calendar_get_calendar_events",
    "core_calendar_get_calendar_export_token", "core_completion_get_activities_completion_status", "core_course_get_categories", "core_course_get_contents",
    "core_enrol_get_users_courses", "core_message_get_conversation_messages", "core_message_get_conversations",
    "core_user_get_user_preferences", "core_webservice_get_site_info", "gradereport_user_get_grade_items",
    "message_popup_get_popup_notifications", "mod_assign_get_assignments", "mod_assign_get_submission_status",
    "mod_choice_get_choice_options", "mod_choice_get_choices_by_courses", "mod_data_get_databases_by_courses",
    "mod_forum_get_discussion_posts", "mod_forum_get_forum_discussions", "mod_forum_get_forums_by_courses",
    "mod_h5pactivity_get_h5pactivities_by_courses", "mod_lesson_get_lessons_by_courses", "mod_page_get_pages_by_courses",
    "mod_quiz_get_attempt_access_information", "mod_quiz_get_attempt_data", "mod_quiz_get_attempt_review", "mod_quiz_get_attempt_summary", "mod_quiz_get_quiz_access_information", "mod_quiz_get_quizzes_by_courses", "mod_quiz_get_user_attempts", "mod_quiz_get_user_best_grade",
    "mod_scorm_get_scorms_by_courses", "mod_wiki_get_wikis_by_courses", "mod_workshop_get_workshops_by_courses",
  ]);
});

// Each of these changes the student's Moodle account when they click.
test("the list of functions that change something is exactly this", () => {
  assert.deepEqual([...WRITE_FUNCTIONS].sort(), [
    "core_completion_update_activity_completion_status_manually", "core_course_set_favourite_courses",
    "core_message_mark_all_conversation_messages_as_read", "core_message_mark_all_notifications_as_read",
    "core_message_send_messages_to_conversation", "core_user_update_user_preferences",
    "mod_assign_save_submission", "mod_assign_submit_for_grading", "mod_choice_submit_choice_response",
    "mod_forum_add_discussion", "mod_forum_add_discussion_post", "mod_forum_set_subscription_state",
    "mod_quiz_process_attempt", "mod_quiz_save_attempt", "mod_quiz_start_attempt",
  ]);
  assert.ok(![...WRITE_FUNCTIONS].some((name) => READ_FUNCTIONS.has(name)));
});

test("changes are sent once, never shared, and empty the cache", async () => {
  const sent = [];
  let answer = async () => json([]);
  const client = createClient({ base: BASE, token: TOKEN, fetch: async (url, init) => (sent.push(init.body.get("wsfunction")), answer()) });
  await client.call("core_course_get_contents", { courseid: 1 });
  await assert.rejects(client.call("mod_forum_add_discussion_post", { postid: 1 }), { code: "blocked" });
  await assert.rejects(client.write("core_course_get_contents", {}), { code: "blocked" });
  await assert.rejects(client.write("core_user_update_users", {}), { code: "blocked" });
  await assert.rejects(client.write("mod_forum_add_discussion_post", { wstoken: "x" }), { code: "blocked" });
  await Promise.all([1, 2].map(() => client.write("mod_forum_add_discussion_post", { postid: 1 })));
  await client.call("core_course_get_contents", { courseid: 1 });
  assert.deepEqual(sent, ["core_course_get_contents", "mod_forum_add_discussion_post", "mod_forum_add_discussion_post", "core_course_get_contents"]);
  sent.length = 0;
  answer = async () => { throw new TypeError("offline"); };
  await assert.rejects(client.write("mod_forum_add_discussion_post", { postid: 1 }), { code: "unsure" });
  assert.equal(sent.length, 1, "an unanswered change is not tried again");
  client.close();
  await assert.rejects(client.write("mod_forum_add_discussion_post", { postid: 1 }), { code: "invalidtoken" });
  assert.equal(sent.length, 1);
});

test("uploads: token in the body, one folder, and Moodle's errors reported", async () => {
  const sent = [];
  const answers = [json([{ itemid: 55, filename: "a.pdf" }]), json([{ itemid: 55, filename: "b_.pdf" }])];
  const client = createClient({ base: BASE, token: TOKEN, fetch: async (url, init) => (sent.push([url, init]), answers.shift()) });
  assert.deepEqual(await client.upload([{ name: "a.pdf", blob: new Blob(["1"]) }, { name: "b?.pdf", blob: new Blob(["2"]) }]), { id: 55, names: ["a.pdf", "b_.pdf"] });
  assert.deepEqual(sent.map(([url, init]) => [url, init.redirect, init.credentials, init.body.get("itemid"), init.body.get("file").name]), [
    [`${BASE}/webservice/upload.php`, "error", "omit", "0", "a.pdf"], [`${BASE}/webservice/upload.php`, "error", "omit", "55", "b?.pdf"]]);
  assert.ok(sent.every(([url, init]) => !url.includes(TOKEN) && init.body.get("token") === TOKEN));
  for (const [answer, code] of [[{ error: "x", errorcode: "userquotalimit" }, "userquotalimit"], [[{ filename: "a", errortype: "fileoversized", error: "x" }], "fileoversized"], [[], "badresponse"]]) {
    answers.push(json(answer));
    await assert.rejects(client.upload([{ name: "a", blob: new Blob(["1"]) }]), { code });
  }
  client.close();
  await assert.rejects(client.upload([{ name: "a", blob: new Blob(["1"]) }]), { code: "invalidtoken" });
});

function fakeStorage() {
  const store = {};
  for (const [name, value] of Object.entries({
    getItem: (key) => (Object.hasOwn(store, key) ? store[key] : null),
    setItem: (key, item) => { store[key] = String(item); },
    removeItem: (key) => { delete store[key]; },
  })) Object.defineProperty(store, name, { value, enumerable: false });
  return store;
}
const withStorage = () => ["localStorage", "sessionStorage"].forEach((name) =>
  Object.defineProperty(globalThis, name, { value: fakeStorage(), configurable: true, writable: true }));

test("a tampered saved sign-in is ignored", () => {
  withStorage();
  const good = { base: BASE, token: TOKEN, userid: 7, label: "X", fullname: "Sam Rivera" };
  saveSite(good, { keep: true });
  assert.deepEqual(loadSites(), [{ id: BASE + "#7", ...good }]);
  // The shape saved before several Moodles were possible still works.
  localStorage.setItem("lectern:site:v1", JSON.stringify(good));
  assert.equal(activeSite().token, TOKEN);
  for (const bad of [{ base: "http://moodle.example.edu" }, { base: BASE + "/my" }, { token: "short" }, { userid: 0 }, { userid: "7" }]) {
    localStorage.setItem("lectern:site:v1", JSON.stringify({ ...good, ...bad }));
    assert.equal(activeSite(), null, JSON.stringify(bad));
  }
});

const OTHER = "https://learn.example.org";
const person = (base, userid = 7) => ({ base, token: TOKEN, userid, label: base, fullname: "Sam Rivera" });

test("several Moodles: each is signed out on its own, and the last leaves nothing", () => {
  withStorage();
  saveSite(person(BASE), { keep: true });
  savedFor(activeSite()).toggleMark({ type: "course", id: 1, label: "Physics", href: "#/course/1" });
  saveSite(person(OTHER), { keep: false });
  assert.equal(activeSite().base, OTHER);
  assert.ok(!JSON.stringify(localStorage).includes(OTHER), "a session-only sign-in stays out of localStorage");
  savedFor(activeSite()).setOpenSections(1, [2]);
  assert.equal(savedFor(activeSite()).marks().length, 0, "bookmarks belong to one Moodle");
  removeSite(OTHER + "#7");
  assert.equal(activeSite().base, BASE);
  assert.ok(!JSON.stringify([localStorage, sessionStorage]).includes(OTHER));
  assert.equal(savedFor(activeSite()).marks().length, 1);
  removeSite(BASE + "#7");
  assert.equal(JSON.stringify([localStorage, sessionStorage]), "[{},{}]");
});

test("light unless the student picks other colours", () => {
  withStorage();
  saveSite(person(BASE), { keep: true });
  assert.equal(loadTheme(), "light");
  for (const name of ["dark", "device", "light"]) { saveTheme(name); assert.equal(loadTheme(), name); }
  saveTheme("dark");
  saveTheme("neon");
  assert.equal(loadTheme(), "dark");
  removeSite(BASE + "#7");
  assert.equal(JSON.stringify([localStorage, sessionStorage]), "[{},{}]");
});

test("the font choice stays on this device and goes with the last sign-out", () => {
  withStorage();
  saveSite(person(BASE), { keep: true });
  assert.equal(loadFont(), "warm");
  saveFont("modern");
  assert.equal(loadFont(), "modern");
  saveFont("url(https://evil.example)");
  assert.equal(loadFont(), "modern");
  localStorage.setItem("lectern:font:v1", "nonsense");
  assert.equal(loadFont(), "warm");
  saveFont("clear");
  removeSite(BASE + "#7");
  assert.equal(JSON.stringify([localStorage, sessionStorage]), "[{},{}]");
  saveSite(person(BASE), { keep: false });
  saveFont("clear");
  saveTheme("dark");
  assert.equal(JSON.stringify(localStorage), "{}", "a session-only sign-in leaves nothing behind");
});

test("every font file exists, comes with its licence and is our own copy", () => {
  const css = readFileSync(new URL("../../site/css/app.css", import.meta.url), "utf8");
  const files = [...css.matchAll(/url\(([^)]*)\)/g)].map((m) => m[1].replace(/"/g, ""));
  assert.ok(files.length >= 14);
  for (const file of files) {
    assert.match(file, /^\.\.\/fonts\/[a-z]+-[a-z0-9-]+\.woff2$/);
    const at = new URL(file.replace("..", "../../site"), import.meta.url);
    assert.equal(readFileSync(at).subarray(0, 4).toString(), "wOF2");
    assert.match(readFileSync(new URL(at.href.replace(/([a-z]+)-[^/]*$/, "$1-LICENSE.txt")), "utf8"), /SIL OPEN FONT LICENSE/);
  }
});

test("bookmarks survive an expired sign-in but never reach another person", () => {
  withStorage();
  const mark = { type: "course", id: 1, label: "Physics", href: "#/course/1" };
  saveSite(person(BASE), { keep: true });
  assert.equal(savedFor(activeSite()).toggleMark(mark), true);
  removeSite(BASE + "#7", { keepSaved: true });
  assert.ok(!JSON.stringify(localStorage).includes(TOKEN));
  saveSite(person(BASE), { keep: false });
  assert.equal(savedFor(activeSite()).marks().length, 1);
  assert.equal(JSON.stringify(localStorage), "{}", "bookmarks follow a session-only sign-in");
  saveSite(person(BASE, 8), { keep: true });
  assert.equal(savedFor(activeSite()).marks().length, 0);
  assert.ok(!JSON.stringify([localStorage, sessionStorage]).includes("Physics"));
});

test("tampered bookmarks can't become script or outside links", () => {
  withStorage();
  saveSite(person(BASE), { keep: true });
  const mark = (href) => ({ type: "course", id: "1", label: "x", href, addedAt: 1 });
  const good = [mark("#/course/1"), mark(BASE + "/mod/quiz/view.php?id=1")];
  localStorage.setItem(`lectern:marks:v1:${BASE}#7`, JSON.stringify([...good, mark("javascript:alert(1)"), mark("https://evil.example/"),
    mark(BASE + ".evil.example/"), mark(BASE + "@evil.example/"), mark("//evil.example"), null, 5, { type: "<b>", label: "x", href: "#/a" }]));
  assert.deepEqual(savedFor(activeSite()).marks(), good);
  localStorage.setItem(`lectern:marks:v1:${BASE}#7`, "{broken");
  assert.deepEqual(savedFor(activeSite()).marks(), []);
});

test("links inside Lectern name their Moodle; other links are left alone", () => {
  assert.equal(route("#/course/1"), "#/course/1");
  setMoodleName("example.edu/moodle");
  assert.equal(route("#/course/1?item=2"), "#/course/1?item=2&m=example.edu%2Fmoodle");
  assert.equal(route("#/today?m=other.example"), "#/today?m=other.example");
  assert.equal(route("https://example.org/#/x"), "https://example.org/#/x");
  setMoodleName("");
});

test("a browser sign-in works once, for its own site, for 15 minutes", async () => {
  const send = { fetch: async () => json({ userid: 7, siteurl: BASE, sitename: "X", fullname: "Y" }) };
  const begin = () => {
    withStorage();
    const passport = new URL(beginBrowserSignIn(BASE)).searchParams.get("passport");
    return "lectern://token=" + btoa(md5(BASE + passport) + ":::" + TOKEN);
  };
  let link = begin();
  await assert.rejects(finishBrowserSignIn({ base: "https://other.example", link }, send), /timed out/);
  assert.equal((await finishBrowserSignIn({ base: BASE, link }, send)).token, TOKEN);
  await assert.rejects(finishBrowserSignIn({ base: BASE, link }, send), /timed out/);
  link = begin();
  const saved = JSON.parse(sessionStorage.getItem("lectern:pending:v1"));
  sessionStorage.setItem("lectern:pending:v1", JSON.stringify({ ...saved, at: Date.now() - 16 * 60 * 1000 }));
  await assert.rejects(finishBrowserSignIn({ base: BASE, link }, send), /timed out/);
});

test("an automatic sign-in carries on after a reload, with the same choice", () => {
  withStorage();
  const address = beginBrowserSignIn(BASE, "web+lectern");
  assert.deepEqual(unfinishedSignIn("web+lectern"), { base: BASE, address, keep: true });
  rememberKeep(false);
  assert.deepEqual(unfinishedSignIn("web+lectern"), { base: BASE, address, keep: false });
  sessionStorage.setItem("lectern:pending:v1", JSON.stringify({ ...JSON.parse(sessionStorage.getItem("lectern:pending:v1")), at: Date.now() - 16 * 60 * 1000 }));
  assert.equal(unfinishedSignIn("web+lectern"), null);
  beginBrowserSignIn(BASE);
  assert.equal(unfinishedSignIn("web+lectern"), null, "a pasted sign-in starts from the address");
  forgetSignIn();
  rememberKeep(true);
  assert.equal(JSON.stringify([localStorage, sessionStorage]), "[{},{}]");
});

test("hostile text is handled quickly and safely", () => {
  const started = Date.now();
  plain("<".repeat(900000));
  assert.ok(isTangled("<b>".repeat(100000)));
  assert.ok(isTangled(Array.from({ length: 400 }, (_, i) => `<b a${i}>`).join("") + "<p>x".repeat(1000)));
  assert.ok(!isTangled("<p><b><i><u>x</u></i></b> y</p>".repeat(20000)));
  assert.ok(isTangled("<b></i>".repeat(50000)));
  assert.ok(Date.now() - started < 2000);
  assert.ok(!isTangled("<div><p>One<p>Two<br></div>".repeat(5000)));
  assert.equal(epoch(9e15), null);
  assert.equal(safeFileName("a".repeat(300) + ".html.pdf").slice(-4), ".pdf");
  assert.equal(safeFileName("../a\u202E/b:c.txt"), ".._a_b_c.txt");
  assert.equal(safeFileName(""), "file");
});

test("functions off the read-only list never leave the browser", async () => {
  let calls = 0;
  const client = createClient({ base: BASE, token: TOKEN, fetch: async () => (calls++, json({})) });
  for (const name of ["mod_assign_save_submission", "core_user_update_users", "mod_quiz_start_attempt", ""]) {
    await assert.rejects(client.call(name), { code: "blocked" });
  }
  await assert.rejects(client.call("core_webservice_get_site_info", { wsfunction: "x" }), { code: "blocked" });
  assert.equal(calls, 0);
});

test("the token is never sent to a file address off the Moodle", async () => {
  let calls = 0;
  const base = "https://example.edu/moodle";
  const client = createClient({ base, token: TOKEN, fetch: async () => (calls++, json({})) });
  for (const bad of [
    "https://evil.example/pluginfile.php/1/x", "https://example.edu.evil.example/moodle/pluginfile.php/1/x",
    "https://example.edu@evil.example/moodle/pluginfile.php/1/x", "http://example.edu/moodle/pluginfile.php/1/x",
    "https://example.edu:444/moodle/pluginfile.php/1/x", "https://example.edu/other/pluginfile.php/1/x",
    "https://example.edu/moodle/../evil/pluginfile.php/1/x", "https://example.edu/moodle/login/token.php",
    "https://example.edu/moodle/pluginfile.php/%2e%2e%2flogin/x", "https://example.edu/moodle/pluginfile.php/..%2f..%2fx",
    "//evil.example/pluginfile.php/1/x", "javascript:alert(1)", "",
  ]) await assert.rejects(client.file(bad), { code: "badfile" }, bad);
  assert.equal(calls, 0);
  assert.equal(fileAddress(base + "/pluginfile.php/1/a b.png", base), base + "/webservice/pluginfile.php/1/a%20b.png");
});

test("identical calls are shared, failures aren't kept, and a closed client is dead", async () => {
  let calls = 0;
  let fail = true;
  const client = createClient({ base: BASE, token: TOKEN, fetch: async () => (calls++, fail ? json({ exception: "x", errorcode: "invalidtoken" }) : json([])) });
  await assert.rejects(client.call("core_course_get_contents", { courseid: 1 }), { code: "invalidtoken" });
  fail = false;
  await Promise.all([1, 2, 3].map(() => client.call("core_course_get_contents", { courseid: 1 })));
  assert.equal(calls, 2);
  client.close();
  await assert.rejects(client.call("core_course_get_contents", { courseid: 1 }), { code: "invalidtoken" });
  await assert.rejects(client.file(BASE + "/pluginfile.php/1/x"), { code: "invalidtoken" });
  assert.equal(calls, 2);
});

test("the page on screen goes before what an earlier page still wants", async () => {
  const sent = [];
  const answers = [];
  const client = createClient({ base: BASE, token: TOKEN, userid: 1, fetch: (url, { body }) => {
    sent.push(Number(new URLSearchParams(String(body)).get("courseid")));
    return new Promise((done) => answers.push(() => done(json([]))));
  } });
  const ask = (id) => client.call("core_course_get_contents", { courseid: id });
  const all = Array.from({ length: 8 }, (_, i) => ask(i + 1));
  client.startPage();
  all.push(ask(100));
  await new Promise(setImmediate);
  answers.shift()();
  await new Promise((r) => setTimeout(r, 20));
  assert.deepEqual(sent, [1, 2, 3, 4, 5, 6, 100]);
  while (sent.length < 9 || answers.length) { answers.splice(0).forEach((go) => go()); await new Promise((r) => setTimeout(r, 5)); }
  await Promise.all(all);
});

test("at most six requests run at once, and all finish", async () => {
  let now = 0;
  let peak = 0;
  const client = createClient({ base: BASE, token: TOKEN, fetch: async () => {
    peak = Math.max(peak, ++now);
    await new Promise((r) => setTimeout(r, 2));
    now--;
    return json([]);
  } });
  await Promise.all(Array.from({ length: 30 }, (_, i) => client.call("core_course_get_contents", { courseid: i + 1 })));
  assert.equal(peak, 6);
});

test("a network failure never repeats the address or token", async () => {
  const client = createClient({ base: BASE, token: TOKEN, fetch: async () => { throw new TypeError("failed " + TOKEN); } });
  await assert.rejects(client.call("core_webservice_get_site_info"), (e) => !String(e.stack + e.message + explain(e)).includes(TOKEN));
});

test("handoff links only work for their own site and attempt", () => {
  const link = (site, passport, scheme = "lectern") => `${scheme}://token=${btoa([md5(site + passport), TOKEN, "private1"].join(":::"))}`;
  assert.equal(readHandoff(link(BASE, "p1"), BASE, "p1"), TOKEN);
  assert.equal(readHandoff(link(BASE, "p1", "moodlemobile"), BASE, "p1"), TOKEN);
  for (const bad of [link(BASE, "p2"), link("https://evil.example", "p1"), "lectern://token=!!", "lectern://token=" + btoa("a:::b"), "https://x/?a=1", ""]) {
    assert.throws(() => readHandoff(bad, BASE, "p1"), (e) => e.showable && !e.message.includes(TOKEN));
  }
});

test("connecting automatically is offered only where the browser can do it", () => {
  const able = { registerProtocolHandler() {}, serviceWorker: {}, userAgent: "Mozilla/5.0 (Windows NT 10.0) Chrome/150" };
  assert.equal(canConnect(able, true), true);
  assert.equal(canConnect(able, false), false, "needs HTTPS");
  for (const change of [{ registerProtocolHandler: undefined }, { serviceWorker: undefined }, { userAgentData: { mobile: true } },
    { userAgent: "Mozilla/5.0 (Android 16; Mobile; rv:150.0) Firefox/150.0" }]) assert.equal(canConnect({ ...able, ...change }, true), false);
  assert.match(beginBrowserSignIn(BASE, "web+lectern"), /&urlscheme=web%2Blectern&/);
  const link = `web+lectern://token=${btoa([md5(BASE + "p1"), TOKEN].join(":::"))}`;
  assert.equal(readHandoff(link, BASE, "p1"), TOKEN);
});

test("a phone link is useless without its code, and for 10 minutes only", async (t) => {
  const page = "https://lectern.example.com/";
  const { link, code } = await makePhoneCode({ base: BASE, token: TOKEN, fullname: "Sam Rivera" }, page);
  assert.match(code, /^[2-9A-HJKMNP-Z]{4}-[2-9A-HJKMNP-Z]{4}$/);
  assert.ok(link.startsWith(page + "#phone="), "the secret part stays after the #, which no server gets");
  const sealed = link.split("#phone=")[1];
  for (const secret of [TOKEN, code, code.replace("-", ""), "moodle.example"]) assert.ok(!link.includes(secret) && !Buffer.from(sealed, "base64url").includes(secret));
  assert.deepEqual(await openPhoneLink(sealed, ` ${code.toLowerCase().replace("-", " ")} `), { base: BASE, token: TOKEN });
  const wrong = (code[0] === "2" ? "3" : "2") + code.slice(1);
  const refused = (e) => e.showable && !e.message.includes(TOKEN);
  for (const [from, typed] of [[sealed, wrong], [sealed, "ABC"], [sealed, ""], ["!!", code], ["", code], ["A" + sealed.slice(1, -4), code]]) await assert.rejects(openPhoneLink(from, typed), refused);
  const other = await makePhoneCode({ base: BASE, token: TOKEN }, page);
  assert.ok(other.code !== code && other.link !== link);
  const bad = await makePhoneCode({ base: "http://evil.example", token: TOKEN }, page);
  await assert.rejects(openPhoneLink(bad.link.split("#phone=")[1], bad.code));
  t.mock.timers.enable({ apis: ["Date"], now: Date.now() + 11 * 60 * 1000 });
  await assert.rejects(openPhoneLink(sealed, code), /expired/);
});

test("a scanned link leaves the address bar at once", () => {
  const replaced = [];
  Object.defineProperty(globalThis, "history", { value: { replaceState: (...args) => replaced.push(args) }, configurable: true });
  Object.defineProperty(globalThis, "location", { value: { hash: "#phone=abc", pathname: "/" }, configurable: true, writable: true });
  assert.equal(takePhoneLink(), "abc");
  assert.deepEqual(replaced, [[null, "", "/"]]);
  location.hash = "#/today";
  assert.equal(takePhoneLink(), "");
  assert.equal(replaced.length, 1);
});

// These drawings were checked with an independent QR reader. The browser check
// reads one back from the page.
test("QR codes are drawn as they were when a reader checked them", () => {
  const print = (text) => createHash("sha256").update(qrCode(text).map((row) => row.map(Number).join("")).join("\n")).digest("hex");
  assert.equal(print("Lectern"), "0f633fc040208d953c1f43ea667b562fa64e8a201595088e3e17b41c2441b6fe");
  assert.equal(print("x".repeat(240)), "41c4d11c8deba294e37db77312c69adf119d25e0230126ed061b1735d2f40b47");
  assert.throws(() => qrCode("x".repeat(900)), RangeError);
});

test("password sign-in verifies the site and drops the private token", async () => {
  const send = (siteurl) => async (url) => url.endsWith("/login/token.php")
    ? json({ token: TOKEN, privatetoken: "secret" })
    : json({ userid: 7, siteurl, sitename: "Example &amp; Co", fullname: "Sam Rivera" });
  const site = await signInWithPassword({ base: BASE, username: " sam ", password: " pw " }, { fetch: send(BASE) });
  assert.deepEqual(site, { base: BASE, token: TOKEN, userid: 7, label: "Example & Co", fullname: "Sam Rivera" });
  await assert.rejects(signInWithPassword({ base: BASE, username: "s", password: "p" }, { fetch: send("https://other.example") }), /different address/);
  await assert.rejects(signInWithPassword({ base: BASE, username: "s", password: "p" }, { fetch: async () => json({ error: "x", errorcode: "invalidlogin" }) }), { code: "invalidlogin" });
});

test("site lookup: known, unknown and mismatched", async () => {
  const config = (extra) => async (url, init) => {
    assert.equal(init.headers["Content-Type"], "text/plain");
    return json([{ error: false, data: { wwwroot: BASE, enablewebservices: 1, enablemobilewebservice: 1, typeoflogin: 1, sitename: "X", ...extra } }]);
  };
  assert.equal((await lookUpSite(BASE, { fetch: config() })).mode, "password");
  assert.equal((await lookUpSite(BASE, { fetch: config({ typeoflogin: 2 }) })).mode, "browser");
  assert.equal((await lookUpSite(BASE, { fetch: async () => { throw new TypeError(); } })).mode, "unknown");
  await assert.rejects(lookUpSite(BASE, { fetch: config({ wwwroot: "https://www.example.edu" }) }), /www\.example\.edu/);
  await assert.rejects(lookUpSite(BASE, { fetch: config({ enablemobilewebservice: 0 }) }), { code: "servicenotavailable" });
});

test("text helpers", () => {
  for (const text of ["", "one", "One.  Two.", "if x:\n    y = 1\n\n  z", "a <b> & \"c\"\nline two\n\nnext", "1 < 2"]) assert.equal(htmlToText(textToHtml(text)), text);
  assert.equal(htmlToText('<p dir="ltr" style="text-align: left;">Hi&nbsp;there<br></p>'), "Hi there");
  for (const html of ["<p><strong>x</strong></p>", '<p><img src="x"></p>', '<p style="color:red">x</p>', "<ul><li>x</li></ul>", "<pre>x</pre>", "<p>caf&eacute;</p>"]) assert.equal(htmlToText(html), null, html);
  assert.equal(textToHtml("a <b>&\r\nb\n\n\n c "), "<p>a &lt;b&gt;&amp;<br>b</p><p>&nbsp;c</p>");
  assert.equal(plain("Week 11 &amp; <b>Review</b>&#39;s"), "Week 11 & Review 's");
  assert.equal(plain("evil\u202Efdp.html &#x202e;x"), "evilfdp.html x");
  assert.equal(positiveInt("12"), 12);
  for (const bad of ["0", "-1", "1e3", "1 ", "abc", "", null, "9".repeat(20)]) assert.equal(positiveInt(bad), null);
  assert.ok(!explain(new MoodleError("weird", "<b>raw</b>")).includes("raw"));
});

test("visit counts send a daily random id and nothing else", async (t) => {
  const saved = new Map([["lectern:site:v1", JSON.stringify([{ base: BASE, token: TOKEN }])]]);
  const put = (name, value) => {
    const old = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
    t.after(() => (old ? Object.defineProperty(globalThis, name, old) : delete globalThis[name]));
  };
  put("localStorage", { getItem: (k) => saved.get(k) ?? null, setItem: (k, v) => saved.set(k, v) });
  put("location", { protocol: "https:" });
  put("navigator", {});
  put("document", { visibilityState: "visible" });
  let tick;
  put("setInterval", (fn) => { tick = fn; });
  let address = "https://counter.example.com/visits\n";
  let sent = [];
  put("fetch", async (url, options) => {
    if (url === "visits.txt") return new Response(address, { status: address ? 200 : 404 });
    sent.push([url, options]);
    return json({});
  });
  t.mock.timers.enable({ apis: ["Date"], now: Date.UTC(2026, 11, 24, 23, 59) });

  await countVisits();
  tick();
  assert.equal(sent.length, 2);
  const [url, { method, body, credentials, referrerPolicy, redirect, ...rest }] = sent[0];
  assert.deepEqual([url, method, credentials, referrerPolicy, redirect, rest], ["https://counter.example.com/visits", "POST", "omit", "no-referrer", "error", {}]);
  assert.match(body, /^\{"sessionId":"[0-9a-f-]{36}"\}$/);
  assert.equal(sent[1][1].body, body);
  document.visibilityState = "hidden";
  tick();
  assert.equal(sent.length, 2, "nothing while out of sight");
  const before = visitId();
  t.mock.timers.setTime(Date.UTC(2026, 11, 25, 0, 1));
  assert.notEqual(visitId(), before, "a new id every day");

  document.visibilityState = "visible";
  sent = [];
  for (const bad of ["", "http://counter.example.com/", "https://a.example/?x=1", "<!doctype html>"]) { address = bad; await countVisits(); }
  address = "https://counter.example.com/visits";
  for (const asked of [{ doNotTrack: "1" }, { globalPrivacyControl: true }]) {
    assert.ok(!mayCount(asked));
    put("navigator", asked);
    await countVisits();
  }
  put("navigator", {});
  put("location", { protocol: "http:" });
  await countVisits();
  assert.deepEqual(sent, []);
});

const walk = (dir) => readdirSync(dir, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? walk(`${dir}/${e.name}`) : `${dir}/${e.name}`));
const SITE = new URL("../../site", import.meta.url).pathname;

test("source rules: no HTML sinks, eval, third parties, or stray network and storage use", () => {
  for (const file of walk(SITE).filter((f) => f.endsWith(".js"))) {
    const code = readFileSync(file, "utf8").replace(/^\s*\/\/.*$/gm, "");
    const banned = /\.innerHTML|\.outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|setHTMLUnsafe|\beval\(|new Function|console\.|window\.open|import\(\s*["'`]https?:|from\s+["']https?:/;
    assert.ok(!banned.test(file.endsWith("/core/automatic.js") ? code.replace("window.open(address, \"_blank\", `popup,noopener,noreferrer,", "") : code), file);
    // One window is ours to open: the university's sign-in page.
    if (file.endsWith("/core/automatic.js")) assert.equal(code.match(/window\.open\(/g).length, 1);
    const imports = [...code.matchAll(/from\s+"([^"]+)"/g)].map((m) => m[1]).filter((m) => m.includes("core/")).map((m) => m.split("core/")[1]);
    const allowed = file.includes("/js/data/") ? ["errors.js", "text.js"]
      : file.includes("/js/views/") && !file.endsWith("/signin.js") ? ["dom.js", "errors.js", "files.js", "question.js", "sanitize.js", "text.js"] : null;
    if (allowed) assert.deepEqual(imports.filter((m) => !allowed.includes(m)), [], file);
    if (!["core/moodle.js", "data/actions.js", "data/attempt.js", "data/handin.js"].some((name) => file.endsWith("/js/" + name))) assert.ok(!/\.(write|upload)\b/.test(code), file);
    if (file.endsWith("/connect/worker.js")) {
      // It sees sign-ins, so it may pass a link on and nothing else.
      assert.ok(!/\bfetch\(|caches|indexedDB|importScripts|import\b|XMLHttpRequest|WebSocket/.test(code), file);
    } else if (!file.includes("/js/core/")) {
      assert.ok(!/\bfetch\b|XMLHttpRequest|sendBeacon|WebSocket|EventSource|localStorage|sessionStorage|DOMParser|createObjectURL|document\.cookie|indexedDB|\.token\b/.test(code), file);
    }
  }
});

test("every host config sends the same security headers", () => {
  const html = readFileSync(SITE + "/index.html", "utf8");
  const meta = /Content-Security-Policy" content="([^"]+)"/.exec(html)[1];
  const csp = headers["Content-Security-Policy"];
  assert.equal(meta, csp.replace(" frame-ancestors 'self';", ""));
  assert.ok(!/unsafe|\*/.test(csp));
  for (const file of ["Caddyfile", "nginx.conf"]) {
    const config = readFileSync(new URL(`../../deploy/${file}`, import.meta.url), "utf8");
    for (const [name, value] of Object.entries(headers)) assert.ok(config.includes(`${name} "${value}"`), `${file}: ${name}`);
  }
  assert.ok(!/<script(?![^>]*\bsrc=")|\sstyle=|\son[a-z]+=|https?:\/\//.test(html));
  // The privacy page is plain HTML: no scripts, nothing from elsewhere.
  const privacy = readFileSync(SITE + "/privacy.html", "utf8");
  assert.ok(!/<script|<iframe|<form|\sstyle=|\son[a-z]+=|\bsrc="http/.test(privacy));
  assert.ok(/default-src 'none'/.test(privacy) && !/script-src|connect-src/.test(privacy));
});
