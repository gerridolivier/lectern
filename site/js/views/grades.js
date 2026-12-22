import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { grades } from "../data/grades.js";
import { courseLink, empty, fold, markable, markText, page, problems } from "./parts.js";

export const title = "Grades";

const COLUMNS = ["Item", "Mark", "Percentage", "Note or feedback"];

// Roles are spelled out because the phone layout changes how the table is drawn.
function row(client, saved, courseId, item) {
  const cell = (index, ...content) => h("td", { role: "cell", "data-label": COLUMNS[index] }, h("div", {}, content));
  return markable(saved, h("tr", { role: "row", class: item.isTotal ? "total" : null },
    h("th", { role: "rowheader", scope: "row" }, item.name || (item.isTotal ? "Total" : "Item")),
    cell(1, markText(item) || h("span", { class: "muted" }, "No mark")),
    cell(2, item.percentText || ""),
    cell(3,
      item.note ? h("p", {}, item.note) : null,
      item.feedbackHtml ? fold("Feedback", () => renderMoodle(item.feedbackHtml, client)) : null)),
  { type: "grade", id: `${courseId}/${item.name}`, label: item.name, href: `#/grades?course=${courseId}` });
}

function courseCard(client, saved, course, wanted) {
  const heading = `grades-${course.courseId}`;
  return h("section", { class: "card", "data-focus": wanted },
    h("h2", { id: heading }, courseLink(course.courseId, course.courseName)),
    course.items.length === 0
      ? h("p", { class: "muted" }, "No grade items yet.")
      : h("table", { class: "grade-table", role: "table", "aria-labelledby": heading },
        h("thead", { role: "rowgroup" }, h("tr", { role: "row" },
          COLUMNS.map((label) => h("th", { role: "columnheader", scope: "col" }, label)))),
        h("tbody", { role: "rowgroup" }, course.items.map((item) => row(client, saved, course.courseId, item)))));
}

export async function render({ client, query, saved }) {
  const { courses, problems: notes } = await grades(client);
  const wanted = positiveInt(query.get("course"));
  const list = h("div", {});
  const draw = (markedOnly) => {
    const shown = markedOnly
      ? courses.map((c) => ({ ...c, items: c.items.filter((i) => markText(i)) })).filter((c) => c.items.length)
      : courses;
    list.replaceChildren(...(shown.length
      ? shown.map((course) => courseCard(client, saved, course, course.courseId === wanted))
      : [empty("No grades to show yet.")]));
  };
  draw(false);
  return page("Grades",
    problems(notes),
    h("label", { class: "check" }, h("input", { type: "checkbox", onchange: (event) => draw(event.target.checked) }), "Only show items with a mark"),
    list);
}
