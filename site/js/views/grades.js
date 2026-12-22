import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { grades } from "../data/grades.js";
import { courseLink, empty, fold, loading, markable, markText, page, swap } from "./parts.js";

export const title = "Grades";

const COLUMNS = ["Item", "Mark", "Percentage", "Note or feedback"];

// Roles are spelled out because the phone layout changes how the table is drawn.
function row(client, saved, courseId, item) {
  const cell = (index, ...content) => h("td", { role: "cell", "data-label": COLUMNS[index] }, h("div", {}, content));
  return markable(saved, h("tr", { role: "row", class: item.isTotal ? "total" : null },
    h("th", { role: "rowheader", scope: "row" }, item.name || (item.isTotal ? "Total" : "Item")),
    cell(1, markText(item) || h("span", { class: "muted" }, item.checking ? "Checking…" : "No mark")),
    cell(2, item.percentText || ""),
    cell(3,
      item.checking ? h("p", { class: "muted" }, "Looking in your quiz reviews…") : item.note ? h("p", {}, item.note) : null,
      item.feedbackHtml ? fold("Feedback", () => renderMoodle(item.feedbackHtml, client)) : null)),
  { type: "grade", id: `${courseId}/${item.name}`, label: item.name, href: `#/grades?course=${courseId}` });
}

function table(client, saved, course, items, rows) {
  return h("table", { class: "grade-table", role: "table", "aria-labelledby": `grades-${course.courseId}` },
    h("thead", { role: "rowgroup" }, h("tr", { role: "row" },
      COLUMNS.map((label) => h("th", { role: "columnheader", scope: "col" }, label)))),
    h("tbody", { role: "rowgroup" }, items.map((item) => {
      rows.set(item, row(client, saved, course.courseId, item));
      return rows.get(item);
    })));
}

// Every course is on the page at once, and each fills in when Moodle answers.
export async function render({ client, query, saved, show }) {
  const wanted = positiveInt(query.get("course"));
  const cards = new Map(); // course -> {section, body}
  const rows = new Map(); // item -> its table row
  const list = h("div", {});
  const nothing = h("div", { hidden: true }, empty("No grades to show yet."));
  let markedOnly = false;
  let done = false;

  const draw = (course) => {
    const { section, body } = cards.get(course);
    const items = course.items?.filter((i) => !markedOnly || markText(i));
    section.hidden = Boolean(markedOnly && items && !items.length);
    body.replaceChildren(course.failed ? h("p", {}, "Couldn't load marks for this course.")
      : !items ? loading()
        : items.length ? table(client, saved, course, items, rows) : h("p", { class: "muted" }, "No grade items yet."));
  };
  const check = () => { nothing.hidden = !done || [...cards.values()].some(({ section }) => !section.hidden); };

  const content = page("Grades",
    h("label", { class: "check" }, h("input", { type: "checkbox", onchange: (event) => {
      markedOnly = event.target.checked;
      for (const course of cards.keys()) draw(course);
      check();
    } }), "Only show items with a mark"),
    list, nothing);

  await grades(client, {
    first: wanted,
    started(courses) {
      for (const course of courses) {
        const body = h("div", {});
        const section = h("section", { class: "card", "data-focus": course.courseId === wanted },
          h("h2", { id: `grades-${course.courseId}` }, courseLink(course.courseId, course.courseName)), body);
        cards.set(course, { section, body });
        draw(course);
        list.append(section);
      }
      show(content);
    },
    update(course, item) {
      if (!item || markedOnly) return draw(course);
      const old = rows.get(item);
      rows.set(item, swap(old, row(client, saved, course.courseId, item)));
    },
  });
  done = true;
  check();
  return content;
}
