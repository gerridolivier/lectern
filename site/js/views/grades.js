import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { grades } from "../data/grades.js";
import { courseLink, empty, fold, markText, page, problems } from "./parts.js";

export const title = "Grades";

const COLUMNS = ["Item", "Mark", "Percentage", "Note or feedback"];

// Roles are spelled out because the phone layout changes how the table is drawn.
function row(client, item) {
  const cell = (index, ...content) => h("td", { role: "cell", "data-label": COLUMNS[index] }, h("div", {}, content));
  return h("tr", { role: "row", class: item.isTotal ? "total" : null },
    h("th", { role: "rowheader", scope: "row" }, item.name || (item.isTotal ? "Total" : "Item")),
    cell(1, markText(item) || h("span", { class: "muted" }, "No mark")),
    cell(2, item.percentText || ""),
    cell(3,
      item.note ? h("p", {}, item.note) : null,
      item.feedbackHtml ? fold("Feedback", () => renderMoodle(item.feedbackHtml, client)) : null));
}

function courseCard(client, course) {
  const heading = `grades-${course.courseId}`;
  return h("section", { class: "card" },
    h("h2", { id: heading }, courseLink(course.courseId, course.courseName)),
    course.items.length === 0
      ? h("p", { class: "muted" }, "No grade items yet.")
      : h("table", { class: "grade-table", role: "table", "aria-labelledby": heading },
        h("thead", { role: "rowgroup" }, h("tr", { role: "row" },
          COLUMNS.map((label) => h("th", { role: "columnheader", scope: "col" }, label)))),
        h("tbody", { role: "rowgroup" }, course.items.map((item) => row(client, item)))));
}

export async function render({ client }) {
  const { courses, problems: notes } = await grades(client);
  return page("Grades",
    problems(notes),
    courses.length === 0 ? empty("No grades to show yet.") : courses.map((course) => courseCard(client, course)));
}
