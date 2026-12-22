import { h } from "../core/dom.js";
import { starCourse } from "../data/actions.js";
import { categories, listCourses } from "../data/courses.js";
import { explain } from "../core/errors.js";
import { chip, empty, markable, page } from "./parts.js";

export const title = "Courses";

const byName = (a, b) => a.name.localeCompare(b.name);

export async function render({ client, saved }) {
  const courses = await listCourses(client);
  if (!courses.length) return page("Courses", empty("You aren't enrolled in any courses yet."));
  const groups = await categories(client, courses);

  const card = (course) => {
    const href = `#/course/${course.id}`;
    const name = course.name || course.shortname;
    const star = h("button", { type: "button", class: "star", "data-star": course.id, "aria-pressed": String(course.starred), "aria-label": `Star ${name}`, title: "Starred courses come first, here and in Moodle", onclick: async () => {
      star.disabled = true;
      status.textContent = "";
      try {
        await starCourse(client, course.id, !course.starred);
        course.starred = !course.starred;
        draw();
        box.querySelector(`[data-star="${course.id}"]`).focus();
      } catch (error) {
        status.textContent = `Couldn't change the star on ${name}. ${explain(error)}`;
        star.disabled = false;
      }
    } }, course.starred ? "★" : "☆");
    return markable(saved, h("li", { class: "card course-card" },
      star,
      h("h3", {}, h("a", { class: "cover", href }, course.name || course.shortname)),
      h("p", { class: "meta" },
        course.shortname && course.shortname !== course.name ? h("span", {}, course.shortname) : null,
        course.visible === false ? chip("Hidden in Moodle") : null)),
    { type: "course", id: course.id, label: course.name || course.shortname, href });
  };
  const grid = (list) => h("ul", { class: "list cards" }, [...list].sort(byName).map(card));
  const section = (heading, list, body) => (list.length === 0 ? null : h("section", { class: "group" },
    h("h2", {}, heading, " ", h("span", { class: "muted" }, `(${list.length})`)), body));

  const status = h("p", { class: "form-status", role: "alert" });
  const box = h("div", {});
  const draw = () => {
    const starred = courses.filter((c) => c.starred);
    const others = courses.filter((c) => !c.starred);
    const recent = courses.filter((c) => c.lastAccess).sort((a, b) => b.lastAccess - a.lastAccess).slice(0, 6);
    const named = [...new Set(others.map((c) => c.categoryId))]
      .map((id) => ({ id, ...(groups.get(id) ?? { name: "Other", order: Infinity }) }))
      .sort((a, b) => a.order - b.order || a.name.localeCompare(b.name));

    box.replaceChildren(...[
      section("★ Starred", starred, grid(starred)),
      section("Recently opened", recent, h("ul", { class: "list strip" }, recent.map((c) =>
        h("li", {}, h("a", { class: "button", href: `#/course/${c.id}` }, c.shortname || c.name))))),
      section("All courses", others, groups.size === 0 ? grid(others) : named.map((group) => [
        h("h3", { class: "group-name" }, group.name),
        grid(others.filter((c) => (groups.has(c.categoryId) ? c.categoryId === group.id : !groups.has(group.id) && c.categoryId === group.id))),
      ])),
    ].filter(Boolean));
  };
  draw();
  return page("Courses", status, box);
}
