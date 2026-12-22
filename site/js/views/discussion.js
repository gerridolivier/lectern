import { h } from "../core/dom.js";
import { showable } from "../core/errors.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { discussion } from "../data/forums.js";
import { empty, moodleLink, page, when } from "./parts.js";

export const title = "Discussion";

export async function render({ client, params }) {
  const id = positiveInt(params[0]);
  if (id === null) throw showable("That discussion link isn't valid.");
  const { forumId, url, posts } = await discussion(client, id);
  const subject = posts[0]?.subject || "Discussion";
  return page(subject,
    h("p", { class: "actions" }, forumId ? h("a", { class: "tap", href: `#/forum/${forumId}` }, "Back to the forum") : null, moodleLink(url, subject)),
    posts.length === 0 ? empty("There's nothing to read here.") : h("ul", { class: "list" }, posts.map((post) => h("li", { class: "card item" },
      h("p", { class: "meta" }, h("strong", {}, post.author || "Unknown"), post.time ? when(post.time) : null,
        post.replyTo ? h("span", {}, `replying to ${post.replyTo}`) : null),
      renderMoodle(post.messageHtml, client)))));
}
