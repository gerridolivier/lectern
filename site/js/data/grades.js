// The gradebook, course by course.
import { isSignedOutError } from "../core/errors.js";
import { epoch, plain } from "../core/text.js";
import { gradeString, listCourses, settle } from "./courses.js";

// Only what Moodle's own fields say. A missing mark is not proof that nothing
// was marked, so no more than this is claimed.
function whyNoMark(item) {
  const notes = [];
  if (item.gradeishidden) notes.push("Hidden by the lecturer.");
  if (item.status === "dropped") notes.push("Dropped from the course total.");
  if (item.gradeneedsupdate) notes.push("Moodle says it needs recalculating.");
  if (!notes.length) {
    if (epoch(item.gradedategraded)) notes.push("Moodle records it as marked, but shows no mark.");
    else if (epoch(item.gradedatesubmitted)) notes.push("Submitted, but not marked yet.");
    else notes.push("No mark recorded.");
  }
  return notes.join(" ");
}

// Which attempt counts is the quiz's own setting. Moodle's default is highest.
const METHODS = {
  2: ["average", (marks) => marks.reduce((a, b) => a + b, 0) / marks.length],
  3: ["first", (marks) => marks[0]],
  4: ["last", (marks) => marks.at(-1)],
};

// A quiz mark can be missing from the gradebook but shown in the quiz review.
async function recoverMarks(client, missing) {
  if (!missing.length) return;
  const quizzes = new Map();
  try {
    const { quizzes: list = [] } = await client.call("mod_quiz_get_quizzes_by_courses", { courseids: [...new Set(missing.map((m) => m.courseId))] });
    for (const q of list) quizzes.set(q.id, q);
  } catch (error) {
    if (isSignedOutError(error)) throw error;
  }
  const failed = (m) => { m.item.note += " The quiz review couldn't be read."; };
  const attempts = await settle(missing, (m) => client.call("mod_quiz_get_user_attempts", { quizid: m.quizId, status: "finished" }), { tolerant: true });
  await Promise.all(missing.map(async (m, i) => {
    if (attempts[i].status === "rejected") return failed(m);
    const list = attempts[i].value.attempts ?? [];
    const reviews = await settle(list, (a) => client.call("mod_quiz_get_attempt_review", { attemptid: a.id }), { tolerant: true });
    const read = reviews.filter((r) => r.status === "fulfilled");
    // Moodle may answer with "" or a word here, which is not a mark.
    const marks = read.map((r) => r.value.grade).filter((g) => g !== null && g !== undefined && String(g).trim() !== "").map(Number).filter(Number.isFinite);
    if (!marks.length) return list.length && !read.length ? failed(m) : undefined;
    const quiz = quizzes.get(m.quizId);
    const [word, pick] = METHODS[quiz?.grademethod] ?? ["best", (all) => Math.max(...all)];
    m.item.grade = Math.round(pick(marks) * 100) / 100;
    if (Number(quiz?.grade) > 0) m.item.outOf = Number(quiz.grade);
    m.item.note = "From your quiz review. The gradebook doesn't show this mark."
      + (list.length > 1 ? ` This is your ${word} of ${list.length} attempts.` : "")
      + (marks.length < list.length ? ` ${list.length - marks.length} couldn't be read, so your official mark may differ.` : "");
  }));
}

function toItem(item) {
  const isTotal = item.itemtype === "course";
  const grade = item.graderaw === null || item.graderaw === undefined ? null : Number(item.graderaw);
  const gradeText = gradeString(item.gradeformatted);
  return {
    name: isTotal ? "Course total" : plain(item.itemname) || "Unnamed item",
    type: item.itemmodule || item.itemtype || "",
    isTotal,
    grade,
    outOf: item.grademax === null || item.grademax === undefined ? null : Number(item.grademax),
    gradeText,
    percentText: gradeString(item.percentageformatted),
    feedbackHtml: item.feedback || "",
    note: grade === null && !gradeText ? whyNoMark(item) : "",
  };
}

export async function grades(client) {
  const courses = await listCourses(client);
  const results = await settle(courses, (c) =>
    client.call("gradereport_user_get_grade_items", { courseid: c.id, userid: client.userid }));
  const out = { courses: [], problems: [] };
  const missing = [];
  courses.forEach((course, i) => {
    if (results[i].status === "rejected") {
      out.problems.push(`Couldn't load marks for ${course.name}.`);
      return;
    }
    const items = (results[i].value.usergrades ?? [])
      .flatMap((u) => u.gradeitems ?? [])
      // Unnamed category rows are only structure.
      .filter((g) => g.itemname || !["category", "", null, undefined].includes(g.itemtype))
      .map((raw) => {
        const item = toItem(raw);
        if (item.note && raw.itemmodule === "quiz" && raw.iteminstance) missing.push({ item, courseId: course.id, quizId: raw.iteminstance });
        return item;
      });
    out.courses.push({ courseId: course.id, courseName: course.name, items });
  });
  await recoverMarks(client, missing);
  return out;
}
