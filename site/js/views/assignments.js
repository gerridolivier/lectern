import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { assignmentDetails } from "../data/work.js";
import { courseLink, empty, fold, markable, markText, moodleLink, page, problems, stateChip, when } from "./parts.js";

export const title = "Assignments";

function item(client, saved, assignment) {
  const mark = markText(assignment);
  const href = `#/assignment/${assignment.cmid}`;
  return markable(saved, h("li", { class: "item" },
    h("h3", {}, h("a", { href }, assignment.name)),
    h("p", { class: "meta" }, stateChip(assignment.state),
      h("span", {}, assignment.due ? ["Due ", when(assignment.due)] : "No due date"),
      assignment.submittedAt ? h("span", {}, "Handed in ", when(assignment.submittedAt)) : null),
    mark ? h("p", {}, "Mark: ", h("strong", {}, mark)) : null,
    assignment.feedbackHtml ? fold("Feedback", () => renderMoodle(assignment.feedbackHtml, client)) : null,
    h("p", { class: "actions" }, moodleLink(assignment.url, assignment.name))),
  { type: "assignment", id: assignment.cmid, label: assignment.name, href });
}

export async function render({ client, saved }) {
  const { items, problems: notes } = await assignmentDetails(client);
  const groups = new Map();
  for (const assignment of [...items].sort((a, b) => (a.due || Infinity) - (b.due || Infinity))) {
    if (!groups.has(assignment.courseId)) groups.set(assignment.courseId, []);
    groups.get(assignment.courseId).push(assignment);
  }
  return page("Assignments",
    problems(notes),
    items.length === 0
      ? empty("No assignments to show.")
      : [...groups].sort(([, a], [, b]) => String(a[0].courseName).localeCompare(String(b[0].courseName)))
        .map(([courseId, list]) => h("section", { class: "card" },
          h("h2", {}, courseLink(courseId, list[0].courseName)),
          h("ul", { class: "rows" }, list.map((assignment) => item(client, saved, assignment))))));
}
