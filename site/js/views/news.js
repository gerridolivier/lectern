import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { announcements } from "../data/news.js";
import { empty, fold, moodleLink, page, problems, when } from "./parts.js";

export const title = "News";

export async function render({ client }) {
  const { items, problems: notes } = await announcements(client);
  return page("News",
    problems(notes),
    items.length === 0
      ? empty("No announcements yet.")
      : h("ul", { class: "list" }, items.map((post) => h("li", {}, fold([
        h("h2", {}, post.title),
        h("span", { class: "meta" },
          h("span", {}, post.courseName),
          post.author ? h("span", {}, post.author) : null,
          post.time ? when(post.time) : null),
      ], () => [
        renderMoodle(post.messageHtml, client),
        h("p", { class: "actions" }, moodleLink(post.url, post.title)),
      ], { className: "card" })))));
}
