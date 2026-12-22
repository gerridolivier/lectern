import { test } from "node:test";
import assert from "node:assert/strict";
import { events } from "../../site/js/data/calendar.js";
import { courseContents, listCourses } from "../../site/js/data/courses.js";
import { grades } from "../../site/js/data/grades.js";
import { announcements, notifications } from "../../site/js/data/news.js";
import { assignmentDetails, todo } from "../../site/js/data/work.js";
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
  assert.deepEqual(list[0], { id: 2, shortname: "ART", name: "Art & Craft", visible: false, starred: true, lastAccess: null, url: BASE + "/course/view.php?id=2" });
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
  assert.deepEqual(client.calls[0][1], { useridto: 7, limit: 30 });
});
