import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { announcements } from "../data/news.js";
import { courseLink, empty, fold, markable, moodleLink, page, problems, when } from "./parts.js";

export const title = "News";

export async function render({ client, query, saved }) {
  const courseId = positiveInt(query.get("course"));
  const { items, problems: notes } = await announcements(client, courseId ? { courseId, perCourse: 100 } : {});
  return page("News",
    courseId ? h("p", { class: "actions" }, courseLink(courseId, items[0]?.courseName || "Back to the course"), h("a", { class: "tap", href: "#/news" }, "News from all courses")) : null,
    problems(notes),
    items.length === 0
      ? empty("No announcements yet.")
      : h("ul", { class: "list" }, items.map((post) => markable(saved, h("li", {}, fold([
        h("h2", {}, post.title),
        h("span", { class: "meta" },
          h("span", {}, post.courseName),
          post.author ? h("span", {}, post.author) : null,
          post.time ? when(post.time) : null),
      ], () => [
        renderMoodle(post.messageHtml, client),
        h("p", { class: "actions" }, h("a", { class: "tap", href: `#/discussion/${post.id}` }, "Replies"), moodleLink(post.url, post.title)),
      ], { className: "card" })), { type: "news", id: post.id, label: post.title, href: `#/discussion/${post.id}` }))));
}
