import { h } from "../core/dom.js";
import { bestGrade, listQuizzes, withAttempts } from "../data/quizzes.js";
import { attempt, chip, courseLink, empty, later, markable, markText, moodleLink, page, when } from "./parts.js";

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
      quiz.attempts === null ? chip("Status unknown") : quiz.attempts.some(isOpen) ? chip("In progress", "info")
        : finished ? chip(finished === 1 ? "Done" : `Done ${finished} times`, "good") : chip("Not started"),
      courseLink(quiz.courseId, quiz.courseName),
      quiz.opens > now ? h("span", {}, "Opens ", when(quiz.opens)) : null,
      quiz.closes ? h("span", {}, quiz.closes > now ? "Closes " : "Closed ", when(quiz.closes)) : null),
    best,
    h("p", { class: "actions" }, moodleLink(quiz.url, quiz.name))),
  { type: "quiz", id: quiz.cmid, label: quiz.name, href });
}

export async function render({ client, saved, now }) {
  const quizzes = await listQuizzes(client);
  if (!quizzes.length) return page("Quizzes", empty("No quizzes in your courses."));
  return page("Quizzes", later(async () => {
    const list = (await withAttempts(client, quizzes)).sort((a, b) => (a.closes ?? Infinity) - (b.closes ?? Infinity) || a.name.localeCompare(b.name));
    const going = list.filter((q) => q.attempts?.some(isOpen));
    const rest = list.filter((q) => !going.includes(q));
    const closed = (q) => q.closes && q.closes <= now;
    const group = (heading, quizzesHere) => quizzesHere.length > 0 && h("section", { class: "group" }, h("h2", {}, heading, " ", h("span", { class: "muted" }, `(${quizzesHere.length})`)),
      h("ul", { class: "list" }, quizzesHere.map((q) => item(client, saved, q, now))));
    return h("div", {},
      group("In progress", going),
      group("Open", rest.filter((q) => !closed(q) && !(q.opens > now))),
      group("Not open yet", rest.filter((q) => q.opens > now)),
      group("Closed", rest.filter(closed).reverse()));
  }));
}
