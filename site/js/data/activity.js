// What's inside one course activity, and how far the student is with each.
// `instance` is the activity's own id; `cmid` is its place in the course.
import { isSignedOutError } from "../core/errors.js";
import { epoch, plain } from "../core/text.js";
import { settle } from "./courses.js";
import { readStatus } from "./work.js";

// type -> [Moodle function, key of the list, fields that can hold its text]
const SOURCES = {
  page: ["mod_page_get_pages_by_courses", "pages", ["content", "intro"]],
  choice: ["mod_choice_get_choices_by_courses", "choices", ["intro"]],
  quiz: ["mod_quiz_get_quizzes_by_courses", "quizzes", ["intro"]],
  lesson: ["mod_lesson_get_lessons_by_courses", "lessons", ["intro"]],
  wiki: ["mod_wiki_get_wikis_by_courses", "wikis", ["intro"]],
  data: ["mod_data_get_databases_by_courses", "databases", ["intro"]],
  scorm: ["mod_scorm_get_scorms_by_courses", "scorms", ["intro"]],
  workshop: ["mod_workshop_get_workshops_by_courses", "workshops", ["intro"]],
  h5pactivity: ["mod_h5pactivity_get_h5pactivities_by_courses", "h5pactivities", ["intro"]],
};
export const canOpen = (module) => module.available && (Object.hasOwn(SOURCES, module.type) || module.chapters.length > 0);

const DATES = {
  choice: ["timeopen", "timeclose"], quiz: ["timeopen", "timeclose"], scorm: ["timeopen", "timeclose"],
  lesson: ["available", "deadline"], data: ["timeavailablefrom", "timeavailableto"], workshop: ["submissionstart", "submissionend"],
};

export async function activity(client, courseId, { type, instance }) {
  if (!Object.hasOwn(SOURCES, type)) return { html: "", opens: null, closes: null, options: [] };
  const [name, key, fields] = SOURCES[type];
  const [list, options] = await Promise.all([
    client.call(name, { courseids: [courseId] }),
    type === "choice" ? client.call("mod_choice_get_choice_options", { choiceid: instance }) : null,
  ]);
  const record = (list[key] ?? []).find((r) => r.id === instance) ?? {};
  const answered = (options?.options ?? []).some((o) => o.checked);
  const closed = Number(record.timeclose) > 0 && record.timeclose * 1000 < Date.now();
  // The lecturer decides who sees the results: 0 nobody, 1 after answering,
  // 2 after it closes, 3 everybody.
  const showVotes = record.showresults === 3 || (record.showresults === 1 && answered) || (record.showresults === 2 && closed);
  const [opens, closes] = (DATES[type] ?? []).map((field) => epoch(record[field]));
  return {
    html: fields.map((f) => record[f]).find(Boolean) || "",
    opens: opens ?? null,
    closes: closes ?? null,
    timeLimit: type === "quiz" ? epoch(record.timelimit) : null,
    options: (options?.options ?? []).map((o) => ({
      id: o.id,
      text: plain(o.text),
      votes: showVotes && Number.isInteger(o.countanswers) ? o.countanswers : null,
      chosen: Boolean(o.checked),
      full: Boolean(o.disabled),
    })),
    canVote: type === "choice" && !closed && (!answered || Boolean(record.allowupdate)),
    severalAnswers: Boolean(record.allowmultiple),
    namesShown: Boolean(record.publish),
  };
}

export const chapterHtml = async (client, url) => (await client.file(url)).text();

// Never fails, except when the sign-in is gone: the course is useful without it.
// `update(states, progress, cmid)` follows every answer; without a cmid, any
// activity may have changed.
export async function courseProgress(client, courseId, update = () => {}) {
  const states = new Map();
  let progress = null;
  const quietly = async (work) => {
    try {
      await work();
    } catch (error) {
      if (isSignedOutError(error)) throw error;
    }
  };
  await quietly(async () => {
    const { statuses = [] } = await client.call("core_completion_get_activities_completion_status", { courseid: courseId, userid: client.userid });
    // State 3 means finished but failed, so it isn't "done".
    const isDone = (s) => ("isoverallcomplete" in s ? Boolean(s.isoverallcomplete) : s.state === 1 || s.state === 2);
    progress = { done: statuses.filter(isDone).length, total: statuses.length, manual: new Set(statuses.filter((s) => s.tracking === 1).map((s) => s.cmid)) };
    for (const s of statuses) if (isDone(s)) states.set(s.cmid, "completed");
    update(states, progress);
  });
  await Promise.all([
    quietly(async () => {
      const { courses = [] } = await client.call("mod_assign_get_assignments", { courseids: [courseId] });
      const list = courses.flatMap((c) => c.assignments ?? []);
      await settle(list, (a) => client.call("mod_assign_get_submission_status", { assignid: a.id }), { tolerant: true, each: (result, i) => {
        if (result.status !== "fulfilled") return;
        states.set(list[i].cmid, readStatus(result.value).state);
        update(states, progress, list[i].cmid);
      } });
    }),
    quietly(async () => {
      const { quizzes = [] } = await client.call("mod_quiz_get_quizzes_by_courses", { courseids: [courseId] });
      await settle(quizzes, (q) => client.call("mod_quiz_get_user_attempts", { quizid: q.id, status: "all" }), { tolerant: true, each: (result, i) => {
        if (result.status !== "fulfilled") return;
        const attempts = result.value.attempts ?? [];
        const cmid = quizzes[i].coursemodule;
        states.set(cmid, attempts.some((a) => ["inprogress", "overdue"].includes(a.state)) ? "in_progress"
          : attempts.some((a) => a.state === "finished") ? "submitted" : "not_started");
        update(states, progress, cmid);
      } });
    }),
  ]);
  return { states, progress };
}
