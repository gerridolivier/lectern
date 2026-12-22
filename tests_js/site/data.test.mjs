import { test } from "node:test";
import assert from "node:assert/strict";
import { muteDiscussion, reply, savePreference, sendMessage, startDiscussion, vote } from "../../site/js/data/actions.js";
import { fileProblem, handIn, saveSubmission, submissionForm } from "../../site/js/data/handin.js";
import { changedElsewhere, sameAnswer, saveAnswers, startAttempt, submitAttempt } from "../../site/js/data/attempt.js";
import { access, attemptsOf, loadAttempt, review } from "../../site/js/data/quizzes.js";
import { activity, courseProgress } from "../../site/js/data/activity.js";
import { events, upcoming } from "../../site/js/data/calendar.js";
import { courseContents, listCourses } from "../../site/js/data/courses.js";
import { grades } from "../../site/js/data/grades.js";
import { discussion, forum } from "../../site/js/data/forums.js";
import { search } from "../../site/js/data/search.js";
import { conversation, conversations } from "../../site/js/data/messages.js";
import { announcements, notifications } from "../../site/js/data/news.js";
import { assignment as oneAssignment, assignmentDetails, todo } from "../../site/js/data/work.js";
import { MoodleError } from "../../site/js/core/errors.js";

const BASE = "https://moodle.example.edu";
const NOW = 2_000_000_000;
const DAY = 86400;
const COURSES = [
  { id: 1, shortname: "PHY101", fullname: "Physics 101", lastaccess: 50 },
  { id: 2, shortname: "ART", fullname: "Art &amp; Craft", isfavourite: 1, lastaccess: 0, visible: 0 },
  { id: 3, shortname: "BIO", fullname: "Biology", lastaccess: 90 },
];
const boom = (code = "nopermissions") => new MoodleError(code);

// A canned answer may be a value, an Error, or a function of the parameters.
function fake(answers) {
  const calls = [];
  const all = { core_enrol_get_users_courses: COURSES, ...answers };
  return {
    base: BASE,
    userid: 7,
    calls,
    clear() {},
    write(name, params) {
      return this.call(name, params);
    },
    async call(name, params = {}) {
      calls.push([name, params]);
      let answer = all[name];
      if (typeof answer === "function") answer = answer(params);
      if (answer instanceof Error) throw answer;
      assert.notEqual(answer, undefined, name);
      return answer;
    },
  };
}

test("courses: starred, then recent, then name", async () => {
  const client = fake({});
  const list = await listCourses(client);
  assert.deepEqual(client.calls[0][1], { userid: 7 });
  assert.deepEqual(list.map((c) => c.id), [2, 3, 1]);
  assert.deepEqual(list[0], { id: 2, shortname: "ART", name: "Art & Craft", visible: false, starred: true, lastAccess: null, categoryId: null, url: BASE + "/course/view.php?id=2" });
});

test("contents: availability, type names, real files and web links only", async () => {
  const client = fake({ core_course_get_contents: [
    { id: 10, name: "Week 1", summary: "<p>Hi</p>", modules: [
      { id: 5, name: "Notes", modname: "resource", url: "javascript:alert(1)", contents: [
        { type: "file", filename: "a.pdf", fileurl: BASE + "/pluginfile.php/a.pdf", filesize: 3, mimetype: "application/pdf" },
        { type: "url", filename: "x", fileurl: BASE + "/x" },
      ] },
      { id: 6, name: "Locked", modname: "thing", modplural: "Things", uservisible: false },
      { id: 7, name: "Gone", modname: "quiz", deletioninprogress: true },
    ] },
    { id: 11, name: "Hidden", uservisible: false, modules: [] },
  ] });
  const [section, ...rest] = await courseContents(client, 1);
  assert.equal(rest.length, 0);
  const [notes, locked] = section.modules;
  assert.equal(section.modules.length, 2);
  assert.deepEqual([notes.cmid, notes.typeName, notes.url, notes.available, notes.files.length], [5, "File", "", true, 1]);
  assert.deepEqual([locked.typeName, locked.available], ["Things", false]);
});

const assignment = (id, extra) => ({ id, cmid: id + 100, name: "A" + id, duedate: NOW + DAY, cutoffdate: 0, grade: 20, ...extra });
const quiz = (id, extra) => ({ id, coursemodule: id + 200, course: 1, name: "Q" + id, timeopen: 0, timeclose: NOW + 2 * DAY, ...extra });
const status = (s, extra = {}) => ({ lastattempt: { submission: { status: s, timemodified: 123 }, ...extra } });

test("todo keeps only work that can still be done", async () => {
  const states = { 1: status("new"), 2: status("submitted"), 3: status("new"), 4: status("new"), 6: status("draft"),
    7: status("new", { extensionduedate: NOW + DAY }), 8: boom(), 9: status("new") };
  const attempts = { 1: [], 2: [{ state: "finished" }], 3: [{ state: "finished" }, { state: "inprogress" }] };
  const client = fake({
    mod_assign_get_assignments: { courses: [{ id: 1, assignments: [
      assignment(1), assignment(2), assignment(3, { duedate: NOW - DAY, cutoffdate: NOW - 60 }),
      assignment(4, { duedate: NOW - 31 * DAY, cutoffdate: NOW + DAY }), assignment(5, { duedate: NOW + 61 * DAY }),
      assignment(6, { duedate: NOW - DAY }), assignment(7, { duedate: NOW - DAY, cutoffdate: NOW - 60 }),
      assignment(8), assignment(9, { duedate: 0 }),
    ] }] },
    mod_quiz_get_quizzes_by_courses: { quizzes: [
      quiz(1), quiz(2), quiz(3), quiz(4, { timeclose: NOW - 1 }), quiz(5, { timeopen: NOW + 1 }),
    ] },
    mod_assign_get_submission_status: ({ assignid }) => states[assignid],
    mod_quiz_get_user_attempts: ({ quizid }) => ({ attempts: attempts[quizid] }),
  });
  const { items, problems } = await todo(client, { now: NOW });
  assert.deepEqual(items.map((i) => [i.name, i.state]), [
    ["A6", "draft"], ["A1", "not_submitted"], ["A7", "not_submitted"], ["A8", "not_submitted"],
    ["Q1", "not_started"], ["Q3", "in_progress"], ["A9", "not_submitted"],
  ]);
  assert.equal(items[0].overdue, true);
  assert.equal(items.at(-1).due, null);
  assert.equal(items[1].url, BASE + "/mod/assign/view.php?id=101");
  assert.equal(items[4].url, BASE + "/mod/quiz/view.php?id=201");
  assert.equal(problems.length, 1);
  assert.match(problems[0], /A8 in Physics 101/);
});

test("todo: one list failing is a note; both, or signed out, throws", async () => {
  const half = fake({ mod_assign_get_assignments: boom(), mod_quiz_get_quizzes_by_courses: { quizzes: [] } });
  assert.deepEqual((await todo(half, { now: NOW })).problems, ["Couldn't load your assignments."]);
  await assert.rejects(todo(fake({ mod_assign_get_assignments: boom(), mod_quiz_get_quizzes_by_courses: boom() }), { now: NOW }), { code: "nopermissions" });
  const out = fake({
    mod_assign_get_assignments: { courses: [{ id: 1, assignments: [assignment(1)] }] },
    mod_quiz_get_quizzes_by_courses: { quizzes: [] },
    mod_assign_get_submission_status: boom("invalidtoken"),
  });
  await assert.rejects(todo(out, { now: NOW }), { code: "invalidtoken" });
});

test("assignment details: marks, feedback and unknowns", async () => {
  const client = fake({
    mod_assign_get_assignments: { courses: [{ id: 1, assignments: [assignment(1), assignment(2, { grade: -3 })] }] },
    mod_assign_get_submission_status: ({ assignid }) => assignid === 2 ? boom() : {
      ...status("submitted", { graded: true }),
      feedback: { grade: { grade: "15.00000" }, gradefordisplay: "15.00&nbsp;/&nbsp;20.00", plugins: [{ type: "comments", editorfields: [{ text: "<p>Good</p>" }] }] },
    },
  });
  const { items: [a, b], problems } = await assignmentDetails(client);
  assert.deepEqual([a.state, a.submittedAt, a.grade, a.outOf, a.gradeText, a.feedbackHtml], ["graded", 123, 15, 20, "15.00 / 20.00", "<p>Good</p>"]);
  assert.deepEqual([b.state, b.grade, b.outOf], ["unknown", null, null]);
  assert.equal(problems.length, 1);
});

test("grades: honest notes, totals, and a failed course", async () => {
  const gradeitems = [
    { itemname: "Test 1", itemtype: "manual", graderaw: 8, grademax: 10, gradeformatted: "8.00", percentageformatted: "80 %" },
    { itemname: "Hidden", itemtype: "mod", itemmodule: "quiz", graderaw: null, gradeishidden: true, gradeformatted: "-" },
    { itemname: "Essay", itemtype: "mod", graderaw: null, gradedatesubmitted: 9 },
    { itemname: null, itemtype: "category", graderaw: 1 },
    { itemname: null, itemtype: "course", graderaw: null, status: "dropped", percentageformatted: "-" },
  ];
  const client = fake({ gradereport_user_get_grade_items: ({ courseid }) => courseid === 3 ? boom() : { usergrades: [{ gradeitems: courseid === 1 ? gradeitems : [] }] } });
  const { courses, problems } = await grades(client);
  assert.deepEqual(problems, ["Couldn't load marks for Biology."]);
  const items = courses.find((c) => c.courseId === 1).items;
  assert.deepEqual(items.map((i) => [i.name, i.note]), [
    ["Test 1", ""], ["Hidden", "Hidden by the lecturer."], ["Essay", "Submitted, but not marked yet."], ["Course total", "Dropped from the course total."],
  ]);
  assert.deepEqual([items[1].grade, items[1].gradeText, items[1].type, items[3].isTotal, items[3].percentText], [null, "", "quiz", true, ""]);
  await assert.rejects(grades(fake({ gradereport_user_get_grade_items: boom() })), { code: "nopermissions" });
});

test("events are unique, ordered and keep only web links", async () => {
  const client = fake({ core_calendar_get_calendar_events: { events: [
    { id: 2, name: "Later", timestart: 20, courseid: 0, eventtype: "user", url: "data:x" },
    { id: 1, name: "Due", timestart: 10, courseid: 1, modulename: "assign", url: BASE + "/x" },
    { id: 1, name: "Due", timestart: 10, courseid: 1 },
  ] } });
  const list = await events(client, { start: 1, end: 30 });
  assert.deepEqual(list.map((e) => [e.id, e.courseName, e.courseId, e.kind, e.url]), [[1, "Physics 101", 1, "assign", BASE + "/x"], [2, "", null, "user", ""]]);
  assert.deepEqual(client.calls.at(-1)[1].events.courseids, [2, 3, 1]);
});

test("announcements come from news forums, newest first", async () => {
  const client = fake({
    mod_forum_get_forums_by_courses: [{ id: 1, course: 1, type: "news" }, { id: 2, course: 3, type: "news" }, { id: 3, course: 1, type: "general" }],
    mod_forum_get_forum_discussions: ({ forumid }) => forumid === 2 ? boom() : { discussions: [
      { id: 90, discussion: 4, name: "Old", created: 1, message: "a", userfullname: "Sam Rivera" },
      { id: 91, discussion: 5, name: "New", created: 2, message: "b" },
    ] },
  });
  const { items, problems } = await announcements(client, { perCourse: 1 });
  assert.deepEqual(items.map((i) => [i.id, i.title, i.messageHtml, i.url]), [[5, "New", "b", BASE + "/mod/forum/discuss.php?d=5"]]);
  assert.deepEqual(problems, ["Couldn't load announcements for Biology."]);
  assert.equal(client.calls.filter(([n]) => n === "mod_forum_get_forums_by_courses").length, 1);
});

test("notifications", async () => {
  const client = fake({ message_popup_get_popup_notifications: { notifications: [
    { id: 1, subject: "A &amp; B", fullmessagehtml: "<p>x</p>", timecreated: 4, read: false, contexturl: "javascript:x" },
  ] } });
  assert.deepEqual(await notifications(client), [{ id: 1, title: "A & B", bodyHtml: "<p>x</p>", time: 4, read: false, url: "" }]);
  assert.deepEqual(client.calls[0][1], { useridto: 7, limit: 50 });
});

test("a mark missing from the gradebook comes from the quiz review, by the quiz's own rule", async () => {
  const quizItem = (n) => ({ itemname: "Quiz " + n, itemtype: "mod", itemmodule: "quiz", iteminstance: n, graderaw: null, grademax: 100, gradeformatted: "-" });
  const attempts = { 1: [11, 12], 2: [11, 12], 3: [11, 12], 4: [11, 12], 5: [13], 6: [11, 13], 7: [], 8: [14] };
  const reviews = { 11: { grade: "4.00" }, 12: { grade: "3.00" }, 13: boom("noreview"), 14: { grade: "" } };
  const client = fake({
    core_enrol_get_users_courses: [COURSES[0]],
    gradereport_user_get_grade_items: { usergrades: [{ gradeitems: Object.keys(attempts).map((n) => quizItem(Number(n))) }] },
    mod_quiz_get_quizzes_by_courses: { quizzes: [1, 2, 3, 4, 5, 6, 7, 8].map((id) => ({ id, grade: 5, grademethod: id <= 4 ? id : 1 })) },
    mod_quiz_get_user_attempts: ({ quizid }) => ({ attempts: attempts[quizid].map((id) => ({ id, state: "finished" })) }),
    mod_quiz_get_attempt_review: ({ attemptid }) => reviews[attemptid],
  });
  const items = (await grades(client)).courses[0].items;
  assert.deepEqual(items.map((i) => i.grade), [4, 3.5, 4, 3, null, 4, null, null]);
  assert.equal(items[0].outOf, 5);
  assert.match(items[0].note, /quiz review.*best of 2/);
  assert.match(items[4].note, /couldn't be read/);
  assert.match(items[5].note, /1 couldn't be read.*may differ/);
  assert.doesNotMatch(items[6].note, /review/);
  assert.doesNotMatch(items[7].note, /review/);
});

test("search: every word must start a word, names come first, failures are named", async () => {
  const client = fake({
    core_course_get_contents: ({ courseid }) => courseid === 3 ? boom() : [{ id: 10, name: "Week 1", summary: "<p>Forces in 2016</p>", modules: courseid === 1 ? [
      { id: 5, name: "Slides", modname: "resource", description: "<b>Newton</b> laws", contents: [{ type: "file", filename: "newton.pdf", fileurl: BASE + "/pluginfile.php/a" }] },
      { id: 6, name: "Report", modname: "assign", instance: 1 },
    ] : [] }],
    mod_assign_get_assignments: { courses: [{ id: 1, assignments: [{ id: 1, cmid: 6, intro: "<p>Discuss Newton (1687)</p>" }] }] },
  });
  const found = await search(client, "NEWT");
  assert.deepEqual(found.items.map((i) => [i.type, i.name, i.href]), [
    ["File", "newton.pdf", "#/course/1?item=5"], ["File", "Slides", "#/course/1?item=5"], ["Assignment", "Report", "#/assignment/6"]]);
  assert.deepEqual(found.problems, ["Couldn't search Biology."]);
  assert.equal((await search(client, "newton (1687)")).items.length, 1);
  assert.equal((await search(client, "newton biology")).items.length, 0);
  assert.equal((await search(client, "16")).items.length, 1, "2016 doesn't match, 1687 does");
  assert.equal((await search(client, "newt", { courseId: 2 })).items.length, 0);
  assert.deepEqual((await search(client, "  ")).items, []);
});

test("course status comes from completion, assignments and quizzes, and may be partly missing", async () => {
  const answers = {
    core_completion_get_activities_completion_status: { statuses: [{ cmid: 5, state: 1, tracking: 1 }, { cmid: 6, state: 3, tracking: 2 }, { cmid: 7, state: 0, isoverallcomplete: true, tracking: 2 }] },
    mod_assign_get_assignments: { courses: [{ id: 1, assignments: [assignment(1)] }] },
    mod_assign_get_submission_status: status("submitted"),
    mod_quiz_get_quizzes_by_courses: { quizzes: [quiz(1), quiz(2)] },
    mod_quiz_get_user_attempts: ({ quizid }) => quizid === 2 ? boom() : { attempts: [{ state: "finished" }, { state: "inprogress" }] },
  };
  const { states, progress } = await courseProgress(fake(answers), 1);
  assert.deepEqual([...states], [[5, "completed"], [7, "completed"], [101, "submitted"], [201, "in_progress"]]);
  assert.deepEqual([progress.done, progress.total, [...progress.manual]], [2, 3, [5]]);
  const bare = await courseProgress(fake({ ...answers, core_completion_get_activities_completion_status: boom() }), 1);
  assert.equal(bare.progress, null);
  await assert.rejects(courseProgress(fake({ ...answers, mod_quiz_get_quizzes_by_courses: boom("invalidtoken") }), 1), { code: "invalidtoken" });
});

test("activities are found by their own id, not their place in the course", async () => {
  const client = fake({
    mod_choice_get_choices_by_courses: { choices: [{ id: 9, intro: "wrong" }, { id: 4, intro: "<p>Pick</p>", timeclose: 99, showresults: 2 }] },
    mod_choice_get_choice_options: { options: [{ id: 1, text: "A &amp; B", countanswers: 2, checked: true }] },
  });
  const found = await activity(client, 1, { type: "choice", instance: 4 });
  assert.deepEqual([found.html, found.opens, found.closes], ["<p>Pick</p>", null, 99]);
  assert.deepEqual(found.options, [{ id: 1, text: "A & B", votes: 2, chosen: true, full: false }]);
  assert.equal((await activity(client, 1, { type: "constructor", instance: 4 })).html, "");
});

test("a discussion link uses the discussion's id, and posts read from the first", async () => {
  const client = fake({
    mod_forum_get_forums_by_courses: [{ id: 3, cmid: 30, course: 1, name: "Help", type: "general" }],
    mod_forum_get_forum_discussions: { discussions: [{ id: 90, discussion: 4, name: "Q" }] },
    mod_forum_get_discussion_posts: { forumid: 3, posts: [
      { id: 92, parentid: 90, subject: "Re", timecreated: 5, author: { fullname: "Sam" }, message: "b" },
      { id: 90, parentid: null, subject: "Q", timecreated: 5, author: { fullname: "Lee" }, message: "a" },
      { id: 93, parentid: 90, isdeleted: true }] },
  });
  assert.equal((await forum(client, 3)).discussions[0].id, 4);
  const { posts } = await discussion(client, 4);
  assert.deepEqual(posts.map((p) => [p.id, p.replyTo]), [[90, ""], [92, "Lee"]]);
});

test("one assignment: found by cmid, with instructions and files", async () => {
  const client = fake({
    mod_assign_get_assignments: { courses: [{ id: 1, assignments: [assignment(1, { course: 1, intro: "<p>Do it</p>", cutoffdate: 77,
      introattachments: [{ filename: "brief.pdf", fileurl: BASE + "/pluginfile.php/b" }, { filename: "x", fileurl: "javascript:1" }] })] }] },
    mod_assign_get_submission_status: boom(),
  });
  const a = await oneAssignment(client, 101);
  assert.deepEqual([a.id, a.introHtml, a.cutoff, a.files.length, a.state], [1, "<p>Do it</p>", 77, 1, "unknown"]);
  assert.equal(await oneAssignment(client, 1), null);
});

test("other deadlines ask for two weeks and keep only web links", async () => {
  const client = fake({ core_calendar_get_action_events_by_timesort: { events: [{ name: "Quiz opens", modulename: "quiz", timesort: NOW + 5, url: "javascript:1", course: { id: 1, fullname: "Physics 101" } }] } });
  const [event] = await upcoming(client, { now: NOW });
  assert.deepEqual([event.kind, event.due, event.url, event.courseId], ["quiz", NOW + 5, "", 1]);
  const [, params] = client.calls.at(-1);
  assert.equal(params.timesortto - params.timesortfrom, 14 * DAY);
});

test("poll results are shown only when the lecturer allows it", async () => {
  const look = async (choice, checked) => {
    const found = await activity(fake({
      mod_choice_get_choices_by_courses: { choices: [{ id: 4, ...choice }] },
      mod_choice_get_choice_options: { options: [{ id: 1, text: "A", countanswers: 2, checked }] },
    }), 1, { type: "choice", instance: 4 });
    return [found.options[0].votes, found.canVote];
  };
  assert.deepEqual(await look({ showresults: 0 }, 1), [null, false]);
  assert.deepEqual(await look({ showresults: 1 }, 0), [null, true]);
  assert.deepEqual(await look({ showresults: 1, allowupdate: true }, 1), [2, true]);
  assert.deepEqual(await look({ showresults: 2, timeclose: 9e8 * 4 }, 1), [null, false]);
  assert.deepEqual(await look({ showresults: 3, timeclose: 5 }, 0), [2, false]);
});

test("a vote can only go to an open option of that poll", async () => {
  const client = fake({ mod_choice_get_choice_options: { options: [{ id: 1 }, { id: 2, disabled: 1 }] }, mod_choice_submit_choice_response: { answers: [] } });
  for (const optionIds of [[], [2], [3], [1, 3]]) await assert.rejects(vote(client, { instance: 4, optionIds }), { showable: true });
  assert.ok(!client.calls.some(([name]) => name === "mod_choice_submit_choice_response"));
  await vote(client, { instance: 4, optionIds: [1] });
  assert.deepEqual(client.calls.at(-1), ["mod_choice_submit_choice_response", { choiceid: 4, responses: [1] }]);
});

test("posts and messages carry exactly what was typed, and empty ones aren't sent", async () => {
  const client = fake({ mod_forum_add_discussion_post: { postid: 5 }, mod_forum_add_discussion: { discussionid: 6 }, core_message_send_messages_to_conversation: [{ id: 1 }] });
  for (const text of ["", " \n "]) {
    await assert.rejects(reply(client, { postId: 1, subject: "x", text }), { showable: true });
    await assert.rejects(startDiscussion(client, { forumId: 1, subject: "x", text }), { showable: true });
    await assert.rejects(sendMessage(client, { conversationId: 1, text }), { showable: true });
  }
  assert.equal(client.calls.length, 0);
  await reply(client, { postId: 1, subject: "Help", text: "if a < b & c" });
  assert.deepEqual(client.calls[0][1], { postid: 1, subject: "Re: Help", message: "<p>if a &lt; b &amp; c</p>", messageformat: 1 });
  await reply(client, { postId: 1, subject: "Re: Help", text: "x" });
  assert.equal(client.calls[1][1].subject, "Re: Help");
  assert.equal(await startDiscussion(client, { forumId: 3, subject: " Hi ", text: "x" }), 6);
  assert.deepEqual(client.calls[2][1], { forumid: 3, subject: "Hi", message: "<p>x</p>" });
  await sendMessage(client, { conversationId: 2, text: "a <b>" });
  assert.deepEqual(client.calls[3][1].messages, [{ text: "a <b>", textformat: 2 }]);
});

test("a change Moodle ignored is not reported as done", async () => {
  const ignored = fake({ core_user_update_user_preferences: null, core_user_get_user_preferences: { preferences: [{ name: "a", value: "old" }] } });
  await assert.rejects(savePreference(ignored, "a", "new"), { showable: true });
  await savePreference(ignored, "a", "old");
  assert.equal(await muteDiscussion(fake({ mod_forum_set_subscription_state: {} }), { forumId: 1, discussionId: 2, muted: true }), null);
  assert.equal(await muteDiscussion(fake({ mod_forum_set_subscription_state: { userstate: { subscribed: false } } }), { forumId: 1, discussionId: 2, muted: true }), true);
  await assert.rejects(sendMessage(fake({ core_message_send_messages_to_conversation: [] }), { conversationId: 1, text: "x" }), { showable: true });
});

test("messages: turned off is a state, and threads read oldest first", async () => {
  assert.equal(await conversations(fake({ core_message_get_conversations: boom("disabled") })), null);
  await assert.rejects(conversations(fake({ core_message_get_conversations: boom() })), { code: "nopermissions" });
  const { name, messages } = await conversation(fake({ core_message_get_conversation_messages: { members: [{ id: 7, fullname: "Me" }, { id: 8, fullname: "Lee" }],
    messages: [{ id: 2, useridfrom: 7, text: "b", timecreated: 5 }, { id: 1, useridfrom: 8, text: "a", timecreated: 5 }] } }), 1);
  assert.equal(name, "Lee");
  assert.deepEqual(messages.map((m) => [m.id, m.mine]), [[1, false], [2, true]]);
});

const config = (plugin, name, value) => ({ subtype: "assignsubmission", plugin, name, value });
const ASSIGNMENT = { id: 5, submissiondrafts: 1, configs: [config("file", "enabled", "1"), config("onlinetext", "enabled", "1"), config("comments", "enabled", "1"),
  config("file", "maxfilesubmissions", "2"), config("file", "maxsubmissionsizebytes", "100"), config("file", "filetypeslist", ".pdf,.txt")] };
const STORED = { filename: "old.pdf", filepath: "/", fileurl: `${BASE}/webservice/pluginfile.php/1/old.pdf`, filesize: 3 };
const submitted = ({ status = "draft", text = "<p>Hello</p>", files = [STORED], timemodified = 10, ...last } = {}) => ({ lastattempt: { canedit: true, cansubmit: true, locked: false, ...last,
  submission: { status, timemodified, plugins: [{ type: "file", fileareas: [{ area: "submission_files", files }] }, { type: "onlinetext", editorfields: [{ name: "onlinetext", text, format: 1 }] }] } } });

test("handing in: what Lectern refuses to touch", () => {
  const form = (a, d) => submissionForm(null, { ...ASSIGNMENT, ...a }, submitted(d));
  assert.equal(form().text, "Hello");
  assert.equal(form().elsewhere, null);
  assert.equal(form({}, { locked: true }).canEdit, false);
  assert.equal(form({}, { canedit: false }).canEdit, false);
  assert.match(form({ timelimit: 60 }).elsewhere, /time limit/);
  assert.match(form({}, { text: "<p><b>x</b></p>" }).elsewhere, /formatting/);
  assert.match(form({}, { files: [{ ...STORED, filepath: "/a/" }] }).elsewhere, /folders/);
  assert.match(form({ configs: [...ASSIGNMENT.configs, config("onlineaudio", "enabled", "1")] }).elsewhere, /asks for something/);
  assert.equal(submissionForm(null, { ...ASSIGNMENT, nosubmissions: 1 }, submitted()), null);
  assert.equal(submissionForm(null, ASSIGNMENT, null), null);
});

test("handing in: files Moodle would silently drop are caught first", () => {
  const form = submissionForm(null, ASSIGNMENT, submitted());
  const f = (name, size = 5) => ({ name, size });
  assert.equal(fileProblem(form, [f("a.PDF"), f("b.txt")]), null);
  for (const files of [[f("a.pdf"), f("b.pdf"), f("c.pdf")], [f("a.pdf"), f("a.pdf")], [f("a.pdf", 0)], [f("a.pdf", 101)], [f("a.exe")]]) assert.ok(fileProblem(form, files), JSON.stringify(files));
  assert.equal(fileProblem({ ...form, fileTypes: "document" }, [f("a.xyz")]), null);
});

test("handing in: everything is sent again, and the result is checked", async () => {
  const states = (...list) => { let i = 0; return () => list[Math.min(i++, list.length - 1)]; };
  const make = (after, extra = {}, dropText = false) => {
    const before = submitted();
    let saved = false;
    const client = fake({ mod_assign_get_submission_status: () => (saved ? after : before), mod_assign_save_submission: ({ plugindata }) => {
      saved = true;
      if (!dropText) after.lastattempt.submission.plugins[1].editorfields[0].text = plugindata.onlinetext_editor.text;
      return [];
    }, ...extra });
    client.uploads = [];
    client.file = async () => new Blob(["old"]);
    client.upload = async (parts) => (client.uploads.push(parts.map((p) => p.name)), { id: 77, names: parts.map((p) => p.name) });
    return client;
  };
  const form = submissionForm(null, ASSIGNMENT, submitted());
  const add = [{ name: "new.pdf", size: 4 }];
  const both = submitted({ files: [STORED, { ...STORED, filename: "new.pdf" }], timemodified: 20 });

  const good = make(both);
  await saveSubmission(good, form, { text: "Hi <x>", keep: form.files, add });
  assert.deepEqual(good.uploads, [["old.pdf", "new.pdf"]]);
  assert.deepEqual(good.calls.find(([n]) => n === "mod_assign_save_submission")[1],
    { assignmentid: 5, plugindata: { onlinetext_editor: { text: "<p>Hi &lt;x&gt;</p>", format: 1, itemid: 0 }, files_filemanager: 77 } });

  const textOnly = make(submitted({ timemodified: 20 }));
  await saveSubmission(textOnly, form, { text: "Hi", keep: form.files });
  assert.deepEqual(textOnly.uploads, [], "unchanged files are left alone");
  assert.ok(!("files_filemanager" in textOnly.calls.find(([n]) => n === "mod_assign_save_submission")[1].plugindata));

  await assert.rejects(saveSubmission(make(submitted({ timemodified: 20 })), form, { text: "Hi", keep: form.files, add }), /left out new\.pdf/);
  await assert.rejects(saveSubmission(make(both, { mod_assign_save_submission: [{ message: "The due date has passed" }] }), form, { text: "Hi", keep: form.files }), /due date has passed/);

  await assert.rejects(saveSubmission(make(both, {}, true), form, { text: "Something else", keep: form.files, add }), /copy of your answer/);

  const nothing = async (promise, client) => {
    await assert.rejects(promise, { showable: true });
    assert.ok(!client.calls.some(([n]) => n === "mod_assign_save_submission"));
  };
  const moved = make(both, { mod_assign_get_submission_status: submitted({ timemodified: 11 }) });
  await nothing(saveSubmission(moved, form, { text: "Hi", keep: form.files }), moved);
  const during = make(both, { mod_assign_get_submission_status: states(submitted(), submitted({ timemodified: 11 })) });
  await nothing(saveSubmission(during, form, { text: "Hi", keep: form.files, add }), during);
  const partial = make(both);
  partial.file = async () => new Blob(["o"]);
  await nothing(saveSubmission(partial, form, { text: "Hi", keep: form.files, add }), partial);
  for (const [f, work] of [[form, { text: "" }], [form, { text: "Hi", keep: [] }], [{ ...form, wordLimit: 1 }, { text: "one two", keep: form.files }], [{ ...form, drafts: false, statement: "Mine" }, { text: "Hi", keep: form.files }]]) {
    const client = make(both);
    await nothing(saveSubmission(client, f, work), client);
  }
});

test("handing in for marking needs the statement and Moodle's confirmation", async () => {
  const form = { ...submissionForm(null, ASSIGNMENT, submitted()), statement: "Mine" };
  const client = (status, before = submitted()) => {
    let sent = false;
    return fake({ mod_assign_submit_for_grading: () => { sent = true; return []; }, mod_assign_get_submission_status: () => (sent ? submitted({ status }) : before) });
  };
  const no = client("submitted");
  await assert.rejects(handIn(no, form), { showable: true });
  assert.equal(no.calls.length, 0);
  await handIn(client("submitted"), form, { agreed: true });
  await assert.rejects(handIn(client("draft"), form, { agreed: true }), /didn't confirm/);
  const newer = client("submitted", submitted({ timemodified: 99 }));
  await assert.rejects(handIn(newer, form, { agreed: true }), /changed somewhere else/);
  assert.ok(!newer.calls.some(([name]) => name === "mod_assign_submit_for_grading"));
});

const QUIZ = { id: 6, inOrder: false, sumMarks: 5, outOf: 10 };
const field = (name, value) => ({ name, value });

test("quiz: attempts, marks and access", async () => {
  const list = await attemptsOf(fake({ mod_quiz_get_user_attempts: { attempts: [{ id: 1, attempt: 1, state: "finished", sumgrades: 4, timefinish: 5 }, { id: 2, attempt: 2, state: "inprogress", sumgrades: null }, { id: 3, preview: 1 }] } }), QUIZ);
  assert.deepEqual(list.map((a) => [a.id, a.grade]), [[1, 8], [2, null]]);
  const rules = await access(fake({ mod_quiz_get_quiz_access_information: { canattempt: true, accessrules: ["x"], activerulenames: ["quizaccess_password"], preventaccessreasons: ["Closed"] },
    mod_quiz_get_attempt_access_information: { isfinished: false, preventnewattemptreasons: ["No more attempts"], endtime: 0 } }), QUIZ);
  assert.deepEqual(rules, { rules: ["x"], blocked: ["Closed"], noNew: ["No more attempts"], password: true, ends: null });
});

test("quiz: every page is loaded, and another quiz's attempt is refused", async () => {
  const pages = (quiz) => fake({ mod_quiz_get_attempt_data: ({ page }) => ({ attempt: { quiz, uniqueid: 90, attempt: 1 }, nextpage: page ? -1 : 1, questions: [{ slot: page + 1, page, type: "essay", html: "<p>", questionnumber: String(page + 1) }] }) });
  const { questions } = await loadAttempt(pages(6), QUIZ, 1);
  assert.deepEqual(questions.map((q) => q.prefix), ["q90:1_", "q90:2_"]);
  await assert.rejects(loadAttempt(pages(7), QUIZ, 1), { showable: true });
  await assert.rejects(loadAttempt(pages(6), { ...QUIZ, inOrder: true }, 1), { showable: true });
  await assert.rejects(review(fake({ mod_quiz_get_attempt_review: { attempt: { quiz: 7 } } }), QUIZ, 1), { showable: true });
});

test("quiz: starting", async () => {
  const good = fake({ mod_quiz_start_attempt: { attempt: { id: 44 }, warnings: [] } });
  assert.equal(await startAttempt(good, QUIZ), 44);
  assert.deepEqual(good.calls, [["mod_quiz_start_attempt", { quizid: 6, preflightdata: [] }]], "never forces a new attempt");
  await assert.rejects(startAttempt(fake({ mod_quiz_start_attempt: { attempt: [], warnings: [{ message: "Too soon" }] } }), QUIZ), /Too soon/);
  await assert.rejects(startAttempt(fake({ mod_quiz_start_attempt: boom("the password was incorrect") }), QUIZ, "x"), /password/);
});

test("quiz: an answer Moodle dropped is reported, whatever it claims", async () => {
  const sent = [{ slot: 1, number: "1", fields: [field("q9:1_:sequencecheck", "1"), field("q9:1_answer", "2")] }, { slot: 2, number: "2", fields: [field("q9:2_:sequencecheck", "1"), field("q9:2_answer", " 5 ")] }];
  const run = (questions, extra) => {
    const client = fake({ mod_quiz_save_attempt: { status: true }, mod_quiz_get_attempt_summary: { questions }, ...extra });
    return saveAnswers(client, 1, sent, undefined, (q) => q.fields).then((r) => [r, client]);
  };
  const [ok, client] = await run([{ slot: 1, html: "x", fields: sent[0].fields, lastactiontime: 7 }, { slot: 2, html: "x", fields: [field("q9:2_:sequencecheck", "2"), field("q9:2_answer", "5")], lastactiontime: 9 }]);
  assert.deepEqual(ok, { lost: [], serverTime: 9 });
  assert.equal(client.calls[0][1].data.length, 4);
  assert.deepEqual((await run([{ slot: 1, html: "x", fields: [] }, { slot: 2, html: "", fields: sent[1].fields }]))[0].lost, [1, 2]);
  await assert.rejects(run([], { mod_quiz_save_attempt: { status: false } }), { showable: true });
  assert.ok(!sameAnswer([field("a", "1")], [field("a", "1"), field("b", "2")]));
  assert.ok(sameAnswer([field("a", "x\r\ny")], [field("a", "x\ny"), field("a:itemid", "5")]));
});

test("quiz: nothing is sent for a question that couldn't be read, and handing in is confirmed", async () => {
  const client = fake({ mod_quiz_process_attempt: { state: "finished" } });
  const broken = [{ slot: 1, number: "1", fields: [field("q9:1_answer", "2")] }];
  await assert.rejects(submitAttempt(client, 1, broken), { showable: true });
  await assert.rejects(saveAnswers(client, 1, broken, undefined, () => []), { showable: true });
  assert.equal(client.calls.length, 0);
  const whole = [{ slot: 1, number: "1", fields: [field("q9:1_:sequencecheck", "1")] }];
  await submitAttempt(client, 1, whole, "pw");
  assert.deepEqual(client.calls[0][1], { attemptid: 1, data: whole[0].fields, finishattempt: true, timeup: false, preflightdata: [{ name: "quizpassword", value: "pw" }] });
  await assert.rejects(submitAttempt(fake({ mod_quiz_process_attempt: { state: "inprogress" } }), 1, whole), { showable: true });
});

test("quiz: an answer given in another tab is noticed before handing in", async () => {
  const mine = [field("q9:1_answer", "1")];
  const newer = [field("q9:1_answer", "2")];
  const run = (questions, versions) => changedElsewhere(fake({ mod_quiz_get_attempt_summary: { questions } }), 1, new Map([[1, versions]]), undefined, (q) => q.fields);
  assert.deepEqual(await run([{ slot: 1, html: "x", fields: mine }], [mine]), []);
  assert.deepEqual(await run([{ slot: 1, html: "x", fields: newer }], [mine]), [1]);
  assert.deepEqual(await run([{ slot: 1, html: "x", fields: newer }], [mine, newer]), [], "a save that may have arrived is known");
  assert.deepEqual(await run([], [mine]), [1], "unreadable counts as changed");
});

test("grades: every course is announced first, then filled in one by one", async () => {
  const log = [];
  const waiting = {};
  const client = fake({
    core_enrol_get_users_courses: [{ id: 1, fullname: "A" }, { id: 2, fullname: "B" }, { id: 3, fullname: "C" }],
    gradereport_user_get_grade_items: ({ courseid }) => new Promise((done, fail) => { waiting[courseid] = { done, fail }; }),
  });
  const all = grades(client, { first: 3, started: (list) => log.push(list.map((c) => c.courseName).join("")), update: (c) => log.push(c.courseName + (c.failed ? "!" : c.items.length)) });
  await new Promise(setImmediate);
  waiting[2].done({ usergrades: [{ gradeitems: [{ itemtype: "manual", itemname: "Test", graderaw: 5 }] }] });
  await new Promise(setImmediate);
  assert.deepEqual(log, ["CAB", "B1"], "one answer is shown while the others are still coming");
  waiting[1].fail(new MoodleError("nopermissions"));
  waiting[3].done({ usergrades: [] });
  assert.deepEqual((await all).problems, ["Couldn't load marks for A."]);
  assert.deepEqual(log, ["CAB", "B1", "A!", "C0"]);
});
