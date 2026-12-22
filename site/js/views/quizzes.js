import { h } from "../core/dom.js";
import { bestGrade, listQuizzes, withAttempts } from "../data/quizzes.js";
import { attempt, chip, arrange, courseLink, empty, markable, markText, moodleLink, page, swap, when } from "./parts.js";

export const title = "Quizzes";

const isOpen = (a) => a.state === "inprogress" || a.state === "overdue";

function item(client, saved, quiz, now) {
  const href = `#/quiz/${quiz.cmid}`;
  const finished = (quiz.attempts ?? []).filter((a) => a.state === "finished").length;
  const best = h("p", { class: "quiet-line" });
  if (finished) attempt(bestGrade(client, quiz)).then(({ value }) => {
    const mark = value && markText({ grade: value.grade, outOf: quiz.outOf });
    if (mark) best.append("Best mark: ", h("strong", {}, mark));
  }).catch(() => {});
  return markable(saved, h("li", { class: "card item" },
    h("h3", {}, h("a", { href }, quiz.name)),
    h("p", { class: "meta" },
      quiz.attempts === undefined ? chip("Checking…") : quiz.attempts === null ? chip("Status unknown") : quiz.attempts.some(isOpen) ? chip("In progress", "info")
        : finished ? chip(finished === 1 ? "Done" : `Done ${finished} times`, "good") : chip("Not started"),
      courseLink(quiz.courseId, quiz.courseName),
      quiz.opens > now ? h("span", {}, "Opens ", when(quiz.opens)) : null,
      quiz.closes ? h("span", {}, quiz.closes > now ? "Closes " : "Closed ", when(quiz.closes)) : null),
    best,
    h("p", { class: "actions" }, moodleLink(quiz.url, quiz.name))),
  { type: "quiz", id: quiz.cmid, label: quiz.name, href });
}

export async function render({ client, saved, now, show }) {
  const quizzes = (await listQuizzes(client)).sort((a, b) => (a.closes ?? Infinity) - (b.closes ?? Infinity) || a.name.localeCompare(b.name));
  if (!quizzes.length) return page("Quizzes", empty("No quizzes in your courses."));
  const nodes = new Map(quizzes.map((quiz) => [quiz.id, item(client, saved, quiz, now)]));
  const going = new Set();
  const closed = (q) => q.closes && q.closes <= now;
  const groups = [
    ["In progress", (q) => going.has(q.id)],
    ["Open", (q) => !closed(q) && !(q.opens > now)],
    ["Not open yet", (q) => q.opens > now],
    ["Closed", () => true],
  ].map(([heading, fits]) => {
    const total = h("span", { class: "muted" });
    const list = h("ul", { class: "list" });
    return { heading, fits, total, list, section: h("section", { class: "group" }, h("h2", {}, heading, " ", total), list) };
  });
  const draw = () => {
    let rest = quizzes;
    for (const { heading, fits, total, list, section } of groups) {
      const mine = rest.filter(fits);
      rest = rest.filter((q) => !mine.includes(q));
      if (heading === "Closed") mine.reverse();
      total.textContent = `(${mine.length})`;
      section.hidden = !mine.length;
      arrange(list, mine.map((q) => nodes.get(q.id)));
    }
  };
  draw();
  const content = page("Quizzes", groups.map(({ section }) => section));
  show(content);
  await withAttempts(client, quizzes, (quiz) => {
    nodes.set(quiz.id, swap(nodes.get(quiz.id), item(client, saved, quiz, now)));
    if (!quiz.attempts?.some(isOpen)) return;
    going.add(quiz.id);
    draw();
  });
  return content;
}
