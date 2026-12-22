// End-to-end check in real browsers against a made-up Moodle. No network: any
// request to an address the test doesn't fake is aborted and reported.
//   cd tests_js && npm install && npx playwright install && npm run browser
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdirSync } from "node:fs";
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
  mod_quiz_get_quizzes_by_courses: () => ({ quizzes: [{ id: 601, coursemodule: 31, course: 101, name: "Quiz 1: Basics", timeopen: 0, timeclose: now + 5 * DAY, attempts: 1 }], warnings: [] }),
  mod_quiz_get_user_attempts: () => ({ attempts: [], warnings: [] }),
  gradereport_user_get_grade_items: () => ({ usergrades: [{ courseid: 101, gradeitems: [
    { id: 1, itemname: "Tutorial test 1", itemtype: "manual", graderaw: 8, grademax: 10, gradeformatted: "8.00", percentageformatted: "80.00 %", feedback: HOSTILE },
    { id: 2, itemname: "Test 2", itemtype: "manual", graderaw: null, grademax: 10, gradeformatted: "-", gradeishidden: true },
    { id: 3, itemname: null, itemtype: "course", graderaw: 80, grademax: 100, gradeformatted: "80.00" }] }], warnings: [] }),
  core_calendar_get_calendar_events: () => ({ events: [{ id: 1, name: "Lab report is due", description: HOSTILE, timestart: now + DAY, timeduration: 0, courseid: 101, modulename: "assign", eventtype: "due" }], warnings: [] }),
  mod_forum_get_forums_by_courses: () => [{ id: 701, cmid: 15, course: 101, intro: HOSTILE, type: "news", name: "Announcements", cancreatediscussions: true }],
  mod_forum_get_forum_discussions: () => ({ discussions: [{ id: 9001, discussion: 801, name: "Welcome", message: HOSTILE, userfullname: "Dr Lee", timemodified: now - DAY, created: now - DAY }], warnings: [] }),
  message_popup_get_popup_notifications: () => ({ notifications: [{ id: 1, subject: "New mark", fullmessage: "plain", fullmessagehtml: HOSTILE, timecreated: now, read: false, contexturl: "javascript:window.pwned=1" }], unreadcount: 1 }),
};

async function run(name) {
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
    await context.route((url) => url.origin !== site && url.protocol !== "blob:" && url.protocol !== "data:", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const body = new URLSearchParams(request.postData() || "");
      requests.push({ url: request.url(), method: request.method(), headers: request.headers(), body });
      const reply = async (data) => route.fulfill({ status: 200, headers: { "Access-Control-Allow-Origin": "*" }, contentType: "application/json", body: JSON.stringify(await data) });
      if (![BASE, OTHER].includes(url.origin)) {
        problems.push("request to " + url.origin);
        return route.abort();
      }
      if (url.pathname.endsWith("/launch.php")) {
        state.launch = url;
        return route.fulfill({ status: 200, contentType: "text/html", body: "University sign-in" });
      }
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
  const settled = (page) => until(page, () => !document.querySelector("#main[aria-busy], #main .loading"), "the page to load");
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
    await page.getByRole("button", { name: "Show my calendar address" }).click();
    assert.match(await page.getByLabel("Your calendar address").inputValue(), /calendarsecret/);
    await go(page, "#/account");
    await page.getByRole("button", { name: "Check the connection" }).click();
    await page.getByText("Not offered by this Moodle").first().waitFor();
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
  const saved = await stored(page);
  assert.ok(saved.includes(TOKEN) && !saved.includes("neverstored") && !saved.includes("right"));

  const routes = ["today", "courses", "course/101", "course/102", "assignments", "grades", "calendar", "news", "news?course=101", "notifications", "account", "assignment/21", "forums/101", "forum/701", "discussion/801", "search?q=lab", "bookmarks", "calendar?show=assignments", "messages", "messages/44", "settings"];
  const sweep = async (page, sizes) => { for (const [width, colorScheme] of sizes) {
    await page.setViewportSize({ width, height: 850 });
    await page.emulateMedia({ colorScheme });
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
      }));
      assert.ok(report.wide <= 0, `${route} overflows by ${report.wide}px at ${width}px`);
      assert.deepEqual([report.h1, report.error, report.bad, report.token, report.blankLinks, report.pwned], [1, undefined, 0, false, 0, undefined], `${route} ${JSON.stringify(report)}`);
      if (shots) await page.screenshot({ path: `${shots}/${name}-${route.replace(/[/?=]/g, "-")}-${width}-${colorScheme}.png`, fullPage: true });
    }
  } };
  await Promise.all([[1200, "light"], [360, "light"], [1200, "dark"], [360, "dark"]].map(async (size, i) => {
    if (i === 0) return sweep(page, [size]);
    const beside = await context.newPage();
    beside.on("pageerror", (error) => problems.push("page error: " + error.message));
    await beside.goto(site);
    await sweep(beside, [size]);
    await beside.close();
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
  await acting(page);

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
  const link = (pass) => "lectern://token=" + Buffer.from([createHash("md5").update(BASE + pass).digest("hex"), TOKEN].join(":::")).toString("base64");
  const box = second.page.getByLabel("Link from Moodle");
  await box.fill(link("someone-elses"));
  await second.page.getByRole("button", { name: "Connect" }).click();
  await second.page.getByText("different sign-in").waitFor();
  await second.page.getByRole("checkbox").uncheck();
  await box.fill(link(passport));
  await second.page.getByRole("button", { name: "Connect" }).click();
  await second.page.locator(".nav").waitFor();
  await settled(second.page);
  assert.equal(await second.page.evaluate(() => localStorage.length), 0, "unticked: nothing kept after the tab closes");

  // An expired token returns to sign-in and is removed.
  state.expired = true;
  await second.page.reload();
  await second.page.getByText("sign-in has expired").waitFor();
  assert.ok(!(await stored(second.page)).includes(TOKEN));

  for (const request of requests) {
    assert.ok(!request.headers.referer && !request.headers.cookie, "no referrer or cookies to " + request.url);
    if (request.body.has("password")) assert.ok([BASE, OTHER].some((base) => request.url === base + "/login/token.php"));
  }
  assert.deepEqual([...new Set(problems)], []);
  await browser.close();
  server.close();
  console.log(`${name}: ok (${requests.length} faked requests)`);
}

await Promise.all((process.env.BROWSERS || "chromium,firefox,webkit").split(",").map(run));
