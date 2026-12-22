import { h } from "../core/dom.js";
import { chip, empty, page } from "./parts.js";

export const title = "Bookmarks";

const GROUPS = { course: "Courses", item: "Activities", assignment: "Assignments", quiz: "Quizzes", event: "Calendar", discussion: "Discussions", grade: "Grades", news: "Announcements" };

export async function render(ctx) {
  const box = h("div", {});
  const draw = () => {
    const marks = ctx.saved.marks();
    const types = [...new Set([...Object.keys(GROUPS), ...marks.map((m) => m.type)])];
    box.replaceChildren(...(marks.length === 0
      ? [empty(matchMedia("(hover: none)").matches ? "Nothing here yet. Use the Bookmark button on a course, assignment or post." : "Nothing here yet. Right-click a course, assignment, mark or post to bookmark it.")]
      : types.map((type) => [type, marks.filter((m) => m.type === type)]).filter(([, list]) => list.length).map(([type, list]) =>
        h("section", { class: "group" },
          h("h2", {}, GROUPS[type] || "Other", " ", h("span", { class: "muted" }, `(${list.length})`)),
          h("ul", { class: "list" }, list.map((mark) => h("li", { class: "card row" },
            h("a", { class: "tap", href: mark.href }, mark.label),
            mark.href.startsWith("#") ? null : chip("Opens in Moodle"),
            h("button", { type: "button", "aria-label": `Remove bookmark: ${mark.label}`, onclick: () => {
              ctx.saved.toggleMark(mark);
              draw();
            } }, "Remove"))))))));
  };
  draw();
  return page("Bookmarks", h("p", { class: "muted" }, "Bookmarks stay on this device. Signing out removes them."), box);
}
