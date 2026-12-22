import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { assignmentDetails } from "../data/work.js";
import { chip, courseLink, empty, fold, markable, markText, moodleLink, page, problems, stateChip, swap, when } from "./parts.js";

export const title = "Assignments";

function item(client, saved, assignment) {
  const mark = markText(assignment);
  const href = `#/assignment/${assignment.cmid}`;
  return markable(saved, h("li", { class: "item" },
    h("h3", {}, h("a", { href }, assignment.name)),
    h("p", { class: "meta" }, assignment.state === "checking" ? chip("Checking…") : stateChip(assignment.state),
      h("span", {}, assignment.due ? ["Due ", when(assignment.due)] : "No due date"),
      assignment.submittedAt ? h("span", {}, "Handed in ", when(assignment.submittedAt)) : null),
    mark ? h("p", {}, "Mark: ", h("strong", {}, mark)) : null,
    assignment.feedbackHtml ? fold("Feedback", () => renderMoodle(assignment.feedbackHtml, client)) : null,
    h("p", { class: "actions" }, moodleLink(assignment.url, assignment.name))),
  { type: "assignment", id: assignment.cmid, label: assignment.name, href });
}

export async function render({ client, saved, show }) {
  const notes = h("div", {});
  const body = h("div", {});
  const content = page("Assignments", notes, body);
  const nodes = new Map(); // cmid -> list item

  const { items, problems: missing } = await assignmentDetails(client, {
    started(all) {
      const groups = new Map();
      for (const assignment of all) {
        nodes.set(assignment.cmid, item(client, saved, assignment));
        if (!groups.has(assignment.courseId)) groups.set(assignment.courseId, []);
        groups.get(assignment.courseId).push(assignment);
      }
      body.replaceChildren(...[...groups].sort(([, a], [, b]) => String(a[0].courseName).localeCompare(String(b[0].courseName)))
        .map(([courseId, list]) => h("section", { class: "card" },
          h("h2", {}, courseLink(courseId, list[0].courseName)),
          h("ul", { class: "rows" }, list.map((a) => nodes.get(a.cmid))))));
      if (all.length) show(content);
    },
    update: (assignment) => nodes.set(assignment.cmid, swap(nodes.get(assignment.cmid), item(client, saved, assignment))),
  });
  if (missing.length) notes.replaceChildren(problems(missing));
  if (!items.length) body.replaceChildren(empty("No assignments to show."));
  return content;
}
