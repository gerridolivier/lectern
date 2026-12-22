import { h } from "../core/dom.js";
import { showable } from "../core/errors.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { listCourses } from "../data/courses.js";
import { forums } from "../data/forums.js";
import { chip, count, courseLink, empty, fold, page } from "./parts.js";

export const title = "Forums";

export async function render({ client, params }) {
  const id = positiveInt(params[0]);
  if (id === null) throw showable("That course link isn't valid.");
  const [list, courses] = await Promise.all([forums(client, id), listCourses(client)]);
  return page("Forums",
    h("p", { class: "actions" }, courseLink(id, courses.find((c) => c.id === id)?.name)),
    list.length === 0 ? empty("This course has no forums.") : h("ul", { class: "list" }, list.map((forum) => h("li", { class: "card item" },
      h("h2", {}, h("a", { href: `#/forum/${forum.id}` }, forum.name)),
      h("p", { class: "meta" }, forum.isNews ? chip("Announcements", "info") : null, h("span", {}, count(forum.count, "discussion"))),
      forum.introHtml ? fold("About this forum", () => renderMoodle(forum.introHtml, client)) : null))));
}
