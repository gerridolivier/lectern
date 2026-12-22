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
async function recoverMark(client, { item, quizId }, settings) {
  const failed = () => { item.note += " The quiz review couldn't be read."; };
  let list;
  try {
    list = (await client.call("mod_quiz_get_user_attempts", { quizid: quizId, status: "finished" })).attempts ?? [];
  } catch (error) {
    if (isSignedOutError(error)) throw error;
    return failed();
  }
  const reviews = await settle(list, (a) => client.call("mod_quiz_get_attempt_review", { attemptid: a.id }), { tolerant: true });
  const read = reviews.filter((r) => r.status === "fulfilled");
  // Moodle may answer with "" or a word here, which is not a mark.
  const marks = read.map((r) => r.value.grade).filter((g) => g !== null && g !== undefined && String(g).trim() !== "").map(Number).filter(Number.isFinite);
  if (!marks.length) return list.length && !read.length ? failed() : undefined;
  const quiz = (await settings()).get(quizId);
  const [word, pick] = METHODS[quiz?.grademethod] ?? ["best", (all) => Math.max(...all)];
  item.grade = Math.round(pick(marks) * 100) / 100;
  if (Number(quiz?.grade) > 0) item.outOf = Number(quiz.grade);
  item.note = "From your quiz review. The gradebook doesn't show this mark."
    + (list.length > 1 ? ` This is your ${word} of ${list.length} attempts.` : "")
    + (marks.length < list.length ? ` ${list.length - marks.length} couldn't be read, so your official mark may differ.` : "");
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

// `started(courses)` gets every course before its marks are known, and
// `update(course, item)` says that a course, or one item in it, has changed.
// A course has `items: null` while loading, and `failed` if it couldn't be read.
export async function grades(client, { first = null, started, update } = {}) {
  const courses = (await listCourses(client)).map((c) => ({ courseId: c.id, courseName: c.name, items: null, failed: false }))
    .sort((a, b) => (b.courseId === first) - (a.courseId === first));
  started?.(courses);
  let asked = null;
  const settings = () => (asked ??= client.call("mod_quiz_get_quizzes_by_courses", { courseids: courses.map((c) => c.courseId) })
    .then(({ quizzes = [] }) => new Map(quizzes.map((q) => [q.id, q])), (error) => {
      if (isSignedOutError(error)) throw error;
      return new Map();
    }));
  const recovering = [];
  await settle(courses, (c) => client.call("gradereport_user_get_grade_items", { courseid: c.courseId, userid: client.userid }), { each: (result, i) => {
    const course = courses[i];
    if (result.status === "rejected") {
      course.failed = true;
      return update?.(course);
    }
    const missing = [];
    course.items = (result.value.usergrades ?? [])
      .flatMap((u) => u.gradeitems ?? [])
      // Unnamed category rows are only structure.
      .filter((g) => g.itemname || !["category", "", null, undefined].includes(g.itemtype))
      .map((raw) => {
        const item = toItem(raw);
        if (item.note && raw.itemmodule === "quiz" && raw.iteminstance) missing.push({ item, quizId: raw.iteminstance });
        return item;
      });
    for (const { item } of missing) item.checking = true;
    update?.(course);
    recovering.push(settle(missing, async (m) => {
      await recoverMark(client, m, settings);
      m.item.checking = false;
      update?.(course, m.item);
    }, { tolerant: true }));
  } });
  await Promise.all(recovering);
  return {
    courses: courses.filter((c) => !c.failed).map(({ courseId, courseName, items }) => ({ courseId, courseName, items })),
    problems: courses.filter((c) => c.failed).map((c) => `Couldn't load marks for ${c.courseName}.`),
  };
}
