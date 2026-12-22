import { h } from "../core/dom.js";
import { showable } from "../core/errors.js";
import { positiveInt } from "../core/text.js";
import { startDiscussion } from "../data/actions.js";
import { forum } from "../data/forums.js";
import { chip, count, empty, fold, markable, moodleLink, page, textForm, when } from "./parts.js";

export const title = "Forum";

export async function render({ client, params, saved, go }) {
  const id = positiveInt(params[0]);
  if (id === null) throw showable("That forum link isn't valid.");
  const { forum: info, discussions } = await forum(client, id);
  return page(info?.name || "Forum",
    h("p", { class: "actions" }, info ? h("a", { class: "tap", href: `#/forums/${info.courseId}` }, "All forums in this course") : null, moodleLink(info?.url, info?.name)),
    info?.canStart ? fold("Start a discussion", () => textForm({ label: "Message", button: "Post", busy: "Posting…", subject: true,
      note: "Everyone in this forum will be able to read it.",
      run: async ({ subject, text }) => go(`#/discussion/${await startDiscussion(client, { forumId: id, subject, text })}`) })) : null,
    discussions.length === 0 ? empty("No discussions yet.") : h("ul", { class: "list" }, discussions.map((d) => {
      const href = `#/discussion/${d.id}`;
      return markable(saved, h("li", { class: "card item" },
        h("h2", {}, h("a", { href }, d.title)),
        h("p", { class: "meta" }, d.pinned ? chip("Pinned", "info") : null, d.locked ? chip("Locked") : null,
          h("span", {}, d.author), d.time ? when(d.time) : null, h("span", {}, count(d.replies, "reply", "replies")))),
      { type: "discussion", id: d.id, label: d.title, href });
    })));
}
