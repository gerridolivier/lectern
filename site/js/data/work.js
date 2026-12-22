// Assignments and quizzes: what is still to do, and how each assignment went.
// Assignments are looked up by instance id (assignid) and quizzes by their
// instance id; web addresses use the course module id (cmid).
import { isSignedOutError } from "../core/errors.js";
import { epoch, plain, withoutTricks } from "../core/text.js";
import { submissionForm } from "./handin.js";
import { byDue, gradeString, httpUrl, listCourses, settle } from "./courses.js";

const DAY = 86400;
const OVERDUE_LIMIT = 30 * DAY;

const names = (courses) => new Map(courses.map((c) => [c.id, c.name]));

// Moodle reports a course it couldn't read as a warning, not an error.
function noteWarnings(problems, result, what, courseNames) {
  for (const w of result.warnings ?? []) {
    if (w.item === "course") problems.push(`Couldn't load ${what} for ${courseNames.get(w.itemid) || "one of your courses"}.`);
  }
}

const flatAssignments = (result) =>
  (result.courses ?? []).flatMap((c) => (c.assignments ?? []).map((a) => ({ ...a, course: c.id })));

const submissionStatus = (client, assignment) =>
  client.call("mod_assign_get_submission_status", { assignid: assignment.id });

export function readStatus(data) {
  const last = data.lastattempt ?? {};
  const submission = last.teamsubmission ?? last.submission ?? {};
  const status = submission.status || "new";
  const raw = data.feedback?.grade?.grade;
  const grade = raw !== null && raw !== undefined && raw !== "" && Number(raw) >= 0 ? Number(raw) : null;
  // A reopened attempt is waiting for new work, whatever the last mark was.
  const graded = status !== "reopened" && (last.graded === true || last.gradingstatus === "graded" || grade !== null);
  const submitted = status === "submitted";
  return {
    state: graded ? "graded" : submitted ? "submitted" : status === "draft" ? "draft" : "not_submitted",
    submittedAt: submitted ? epoch(submission.timemodified) ?? epoch(submission.timecreated) : null,
    extension: epoch(last.extensionduedate),
    grade,
  };
}

// `update(items)` gets what is known to be outstanding so far.
export async function todo(client, { now, days = 60, update }) {
  const courses = await listCourses(client);
  if (!courses.length) return { items: [], problems: [] };
  const courseNames = names(courses);
  const courseids = courses.map((c) => c.id);
  const horizon = now + days * DAY;
  const problems = [];
  const items = [];
  const finished = []; // addresses of work that needs nothing more

  const [assignList, quizList] = await settle(
    ["mod_assign_get_assignments", "mod_quiz_get_quizzes_by_courses"],
    (name) => client.call(name, { courseids }),
  );

  const assignments = [];
  if (assignList.status === "fulfilled") {
    noteWarnings(problems, assignList.value, "assignments", courseNames);
    for (const a of flatAssignments(assignList.value)) {
      const due = epoch(a.duedate);
      const cutoff = epoch(a.cutoffdate);
      // Long-dead work is skipped without asking. Recently closed work is
      // still checked, because the student may have an extension.
      const latest = Math.max(due ?? 0, cutoff ?? 0);
      if (latest && latest < now - OVERDUE_LIMIT) continue;
      if (due && due > horizon) continue;
      assignments.push(a);
    }
  } else problems.push("Couldn't load your assignments.");

  const quizzes = [];
  if (quizList.status === "fulfilled") {
    noteWarnings(problems, quizList.value, "quizzes", courseNames);
    for (const q of quizList.value.quizzes ?? []) {
      const open = epoch(q.timeopen);
      const close = epoch(q.timeclose);
      if ((open && open > now) || (close && (close <= now || close > horizon))) continue;
      quizzes.push(q);
    }
  } else problems.push("Couldn't load your quizzes.");

  const item = (kind, source, cmid, due, state) => ({
    kind,
    cmid,
    courseId: source.course,
    courseName: courseNames.get(source.course) || "",
    name: plain(source.name),
    due,
    overdue: due !== null && due < now,
    state,
    url: `${client.base}/mod/${kind === "quiz" ? "quiz" : "assign"}/view.php?id=${cmid}`,
  });
  const unread = (source) =>
    problems.push(`Couldn't check ${plain(source.name)} in ${courseNames.get(source.course) || "a course"}, so it is still listed.`);

  const checkAssignment = (a, result) => {
    let due = epoch(a.duedate);
    if (result.status === "rejected") {
      unread(a);
      items.push(item("assignment", a, a.cmid, due, "not_submitted"));
      return;
    }
    const { state, extension } = readStatus(result.value);
    if (state === "submitted" || state === "graded") {
      finished.push(item("assignment", a, a.cmid, due, state).url);
      return;
    }
    if (extension) {
      if (extension < now) return;
      due = extension;
    } else {
      const cutoff = epoch(a.cutoffdate);
      if ((cutoff && cutoff < now) || (due && due < now - OVERDUE_LIMIT)) return;
    }
    if (due && due > horizon) return;
    items.push(item("assignment", a, a.cmid, due, state));
  };

  const checkQuiz = (q, result) => {
    let state = "not_started";
    if (result.status === "rejected") unread(q);
    else {
      const taken = result.value.attempts ?? [];
      if (taken.some((a) => a.state === "inprogress" || a.state === "overdue")) state = "in_progress";
      else if (taken.some((a) => a.state === "finished")) {
        finished.push(item("quiz", q, q.coursemodule, null, state).url);
        return;
      }
    }
    items.push(item("quiz", q, q.coursemodule, epoch(q.timeclose), state));
  };

  const report = () => update?.([...items].sort(byDue));
  await Promise.all([
    settle(assignments, (a) => submissionStatus(client, a), { tolerant: true, each: (result, i) => { checkAssignment(assignments[i], result); report(); } }),
    settle(quizzes, (q) => client.call("mod_quiz_get_user_attempts", { quizid: q.id, status: "all" }),
      { tolerant: true, each: (result, i) => { checkQuiz(quizzes[i], result); report(); } }),
  ]);

  return { items: items.sort(byDue), problems, finished };
}

// One assignment with its instructions. `cmid` is the number in its address.
export async function assignment(client, cmid) {
  const courses = await listCourses(client);
  const list = flatAssignments(await client.call("mod_assign_get_assignments", { courseids: courses.map((c) => c.id) }));
  const a = list.find((x) => x.cmid === cmid);
  if (!a) return null;
  const files = [...(a.introattachments ?? []), ...(a.activityattachments ?? [])]
    .filter((f) => httpUrl(f.fileurl))
    .map((f) => ({ name: withoutTricks(f.filename), url: f.fileurl, size: Number(f.filesize) || 0, mimetype: f.mimetype || "" }));
  let data = null;
  try {
    data = await submissionStatus(client, a);
  } catch (error) {
    if (isSignedOutError(error)) throw error;
  }
  return {
    ...describe(client, a, names(courses).get(a.course) || "", data),
    id: a.id,
    introHtml: a.intro || "",
    activityHtml: a.activity || "",
    opens: epoch(a.allowsubmissionsfromdate),
    cutoff: epoch(a.cutoffdate),
    extension: data ? readStatus(data).extension : null,
    form: submissionForm(client, a, data),
    files,
  };
}

function describe(client, a, courseName, data) {
  const status = data ? readStatus(data) : { state: "unknown", submittedAt: null, grade: null };
  const comments = (data?.feedback?.plugins ?? [])
    .filter((p) => p.type === "comments")
    .flatMap((p) => p.editorfields ?? [])
    .map((f) => f.text)
    .filter(Boolean);
  return {
    cmid: a.cmid,
    courseId: a.course,
    courseName,
    name: plain(a.name),
    due: epoch(a.duedate),
    state: status.state,
    submittedAt: status.submittedAt,
    grade: status.grade,
    // Zero or a negative number means no points (or a word scale).
    outOf: Number(a.grade) > 0 ? Number(a.grade) : null,
    gradeText: gradeString(data?.feedback?.gradefordisplay),
    feedbackHtml: comments.join("\n"),
    url: `${client.base}/mod/assign/view.php?id=${a.cmid}`,
  };
}

// `started(items)` gets every assignment with the state "checking", and
// `update(item)` each one again when its state is known.
export async function assignmentDetails(client, { started, update } = {}) {
  const courses = await listCourses(client);
  if (!courses.length) return { items: [], problems: [] };
  const courseNames = names(courses);
  const problems = [];
  const list = await client.call("mod_assign_get_assignments", { courseids: courses.map((c) => c.id) });
  noteWarnings(problems, list, "assignments", courseNames);
  const assignments = flatAssignments(list);
  const describeOne = (a, data) => describe(client, a, courseNames.get(a.course) || "", data);
  started?.(assignments.map((a) => ({ ...describeOne(a, null), state: "checking" })).sort(byDue));
  const items = [];
  await settle(assignments, (a) => submissionStatus(client, a), { tolerant: true, each: (result, i) => {
    const a = assignments[i];
    if (result.status === "rejected") problems.push(`Couldn't check ${plain(a.name)} in ${courseNames.get(a.course) || "a course"}.`);
    const item = describeOne(a, result.status === "fulfilled" ? result.value : null);
    items.push(item);
    update?.(item);
  } });
  return { items: items.sort(byDue), problems };
}
