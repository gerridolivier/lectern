import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { announcements } from "../data/news.js";
import { courseLink, arrange, empty, fold, loading, markable, moodleLink, page, problems, when } from "./parts.js";

export const title = "Announcements";

function item(client, saved, post) {
  return markable(saved, h("li", {}, fold([
    h("h2", {}, post.title),
    h("span", { class: "meta" },
      h("span", {}, post.courseName),
      post.author ? h("span", {}, post.author) : null,
      post.time ? when(post.time) : null),
  ], () => [
    renderMoodle(post.messageHtml, client),
    h("p", { class: "actions" }, h("a", { class: "tap", href: `#/discussion/${post.id}` }, "Replies"), moodleLink(post.url, post.title)),
  ], { className: "card" })), { type: "news", id: post.id, label: post.title, href: `#/discussion/${post.id}` });
}

export async function render({ client, query, saved, show }) {
  const courseId = positiveInt(query.get("course"));
  const top = h("div", {});
  const status = h("div", {}, loading("Loading announcements…"));
  const list = h("ul", { class: "list" });
  const content = page(title, top, list, status);
  const nodes = new Map();
  const draw = (items) => {
    for (const post of items) if (!nodes.has(post.id)) nodes.set(post.id, item(client, saved, post));
    arrange(list, items.map((post) => nodes.get(post.id)));
  };
  if (!courseId) show(content);
  const { items, problems: notes } = await announcements(client, courseId ? { courseId, perCourse: 100 } : { update: draw });
  draw(items);
  top.replaceChildren(...[
    courseId ? h("p", { class: "actions" }, courseLink(courseId, items[0]?.courseName || "Back to the course"), h("a", { class: "tap", href: "#/announcements" }, "Announcements from all courses")) : null,
    problems(notes)].filter(Boolean));
  status.replaceChildren(...(items.length ? [] : [empty("No announcements yet.")]));
  return content;
}
