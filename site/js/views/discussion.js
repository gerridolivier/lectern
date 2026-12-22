import { h } from "../core/dom.js";
import { showable } from "../core/errors.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { muteDiscussion, reply } from "../data/actions.js";
import { discussion } from "../data/forums.js";
import { actionButton, empty, moodleLink, page, textForm, when } from "./parts.js";

export const title = "Discussion";

export async function render({ client, params, refresh }) {
  const id = positiveInt(params[0]);
  if (id === null) throw showable("That discussion link isn't valid.");
  const { forumId, url, posts } = await discussion(client, id);
  const subject = posts[0]?.subject || "Discussion";
  const mute = (muted) => actionButton(muted ? "Mute" : "Unmute", "Asking Moodle…", async () => {
    const now = await muteDiscussion(client, { forumId, discussionId: id, muted });
    muteNote.textContent = now === null ? "Moodle didn't say whether that worked." : now ? "Muted: no more notifications about this discussion." : "Not muted: you'll get notifications about this discussion.";
  });
  const muteNote = h("span", { class: "muted", role: "status" });

  // The reply form answers the first post unless another one is chosen.
  let target = posts.find((p) => p.canReply);
  const about = h("p", { class: "muted", role: "status" });
  const form = target && textForm({ label: "Your reply", button: "Post reply", busy: "Posting…",
    note: "Everyone in this forum will be able to read it.",
    run: async ({ text }) => { await reply(client, { postId: target.id, subject: target.subject || subject, text }); refresh(); } });
  const answer = (post) => {
    target = post;
    about.textContent = `Replying to ${post.author || "this post"}.`;
    form.querySelector("textarea").focus();
  };

  return page(subject,
    h("p", { class: "actions" }, forumId ? h("a", { class: "tap", href: `#/forum/${forumId}` }, "Back to the forum") : null, moodleLink(url, subject)),
    forumId ? h("p", { class: "actions" }, mute(true), mute(false), muteNote) : null,
    posts.length === 0 ? empty("There's nothing to read here.") : h("ul", { class: "list" }, posts.map((post) => h("li", { class: "card item" },
      h("p", { class: "meta" }, h("strong", {}, post.author || "Unknown"), post.time ? when(post.time) : null,
        post.replyTo ? h("span", {}, `replying to ${post.replyTo}`) : null),
      renderMoodle(post.messageHtml, client),
      form && post.canReply ? h("button", { type: "button", class: "link-button", "aria-label": `Reply to ${post.author || "this post"}`, onclick: () => answer(post) }, "Reply") : null))),
    form ? [about, form] : null);
}
