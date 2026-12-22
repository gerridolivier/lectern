// Quizzes: what there is, what the student has done, and past attempts.
// `id` is the quiz's own number; `cmid` is the number in its web address.
import { showable } from "../core/errors.js";
import { epoch, plain } from "../core/text.js";
import { listCourses, settle } from "./courses.js";

const toQuiz = (client, courseNames) => (q) => ({
  id: q.id,
  cmid: q.coursemodule,
  courseId: q.course,
  courseName: courseNames.get(q.course) || "",
  name: plain(q.name),
  introHtml: q.intro || "",
  opens: epoch(q.timeopen),
  closes: epoch(q.timeclose),
  timeLimit: Number(q.timelimit) > 0 ? Number(q.timelimit) : null,
  whenLate: q.overduehandling || "autosubmit",
  maxAttempts: Number(q.attempts) || null, // null: as many as you like
  outOf: Number(q.grade) > 0 ? Number(q.grade) : null,
  sumMarks: Number(q.sumgrades) || null,
  inOrder: q.navmethod === "seq",
  url: `${client.base}/mod/quiz/view.php?id=${q.coursemodule}`,
});

export async function listQuizzes(client) {
  const courses = await listCourses(client);
  if (!courses.length) return [];
  const { quizzes = [] } = await client.call("mod_quiz_get_quizzes_by_courses", { courseids: courses.map((c) => c.id) });
  return quizzes.map(toQuiz(client, new Map(courses.map((c) => [c.id, c.name]))));
}

export const findQuiz = async (client, cmid) => (await listQuizzes(client)).find((q) => q.cmid === cmid) ?? null;

export async function attemptsOf(client, quiz) {
  const { attempts = [] } = await client.call("mod_quiz_get_user_attempts", { quizid: quiz.id, status: "all" });
  return attempts.filter((a) => !Number(a.preview)).map((a) => {
    const marks = a.sumgrades === null || a.sumgrades === undefined || a.state !== "finished" ? null : Number(a.sumgrades);
    return {
      id: a.id,
      number: a.attempt,
      state: a.state,
      started: epoch(a.timestart),
      finished: epoch(a.timefinish),
      // Marks are per question; the quiz may count them differently.
      grade: marks === null || !quiz.sumMarks || !quiz.outOf ? null : Math.round(marks / quiz.sumMarks * quiz.outOf * 100) / 100,
    };
  });
}

// One call per quiz. A quiz that couldn't be read has `attempts: null`.
export async function withAttempts(client, quizzes) {
  const results = await settle(quizzes, (q) => attemptsOf(client, q), { tolerant: true });
  return quizzes.map((quiz, i) => ({ ...quiz, attempts: results[i].status === "fulfilled" ? results[i].value : null }));
}

export async function bestGrade(client, quiz) {
  const best = await client.call("mod_quiz_get_user_best_grade", { quizid: quiz.id });
  return {
    grade: best.hasgrade ? Math.round(Number(best.grade) * 100) / 100 : null,
    toPass: Number(best.gradetopass) > 0 ? Number(best.gradetopass) : null,
  };
}

// Why the student can't open the quiz, or can't start another attempt.
export async function access(client, quiz) {
  const [rules, attempt] = await Promise.all([
    client.call("mod_quiz_get_quiz_access_information", { quizid: quiz.id }),
    client.call("mod_quiz_get_attempt_access_information", { quizid: quiz.id }),
  ]);
  return {
    rules: (rules.accessrules ?? []).map(plain).filter(Boolean),
    blocked: [...(rules.canattempt === false ? ["Your account can't take this quiz."] : []), ...(rules.preventaccessreasons ?? []).map(plain)].filter(Boolean),
    noNew: (attempt.preventnewattemptreasons ?? []).map(plain).filter(Boolean),
    password: (rules.activerulenames ?? []).includes("quizaccess_password"),
    ends: epoch(attempt.endtime),
  };
}

export const preflight = (password) => (password ? [{ name: "quizpassword", value: password }] : []);

const toQuestion = (usage) => (q) => ({
  slot: q.slot,
  page: q.page,
  number: plain(q.questionnumber ?? q.number ?? "") || "i",
  type: q.type,
  html: q.html || "",
  prefix: `q${usage}:${q.slot}_`,
  flagged: Boolean(q.flagged),
  status: plain(q.status),
  mark: q.mark === undefined || q.mark === null ? "" : plain(q.mark),
  outOf: Number(q.maxmark) > 0 ? Number(q.maxmark) : null,
  savedAt: epoch(q.lastactiontime),
});

// The open attempt with every page of questions.
export async function loadAttempt(client, quiz, id, password) {
  if (quiz.inOrder) throw showable("This quiz makes you answer in order, one page at a time. Take it in Moodle.");
  client.clear(); // answers may have been changed somewhere else
  const questions = [];
  let attempt = null;
  for (let page = 0; page >= 0 && page < 500;) {
    const data = await client.call("mod_quiz_get_attempt_data", { attemptid: id, page, preflightdata: preflight(password) });
    attempt ??= data.attempt;
    if (attempt?.quiz !== quiz.id || !(Number(attempt.uniqueid) > 0)) throw showable("That attempt isn't from this quiz.");
    questions.push(...(data.questions ?? []).map(toQuestion(attempt.uniqueid)));
    page = data.nextpage > page ? data.nextpage : -1;
  }
  return { id, number: attempt.attempt, questions };
}

export async function review(client, quiz, id) {
  const data = await client.call("mod_quiz_get_attempt_review", { attemptid: id });
  if (data.attempt?.quiz !== quiz.id) throw showable("That attempt isn't from this quiz.");
  const grade = String(data.grade ?? "").trim();
  return {
    id,
    number: data.attempt.attempt,
    finished: epoch(data.attempt.timefinish),
    // Moodle may send a word here, such as "notyetgraded".
    grade: grade !== "" && Number.isFinite(Number(grade)) ? Math.round(Number(grade) * 100) / 100 : null,
    notes: (data.additionaldata ?? []).filter((d) => d.id === "feedback" && d.content).map((d) => ({ title: plain(d.title), html: d.content })),
    questions: (data.questions ?? []).map(toQuestion(data.attempt.uniqueid)),
  };
}
