import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { readAllNotifications } from "../data/actions.js";
import { notifications } from "../data/news.js";
import { actionButton, chip, empty, fold, moodleLink, page, when } from "./parts.js";

export const title = "Notifications";

export async function render({ client, refresh }) {
  const items = await notifications(client);
  return page("Notifications",
    items.some((note) => !note.read) ? h("p", { class: "actions" }, actionButton("Mark all as read", "Marking…", async () => { await readAllNotifications(client); refresh(); })) : null,
    items.length === 0
      ? empty("No notifications. You're all caught up.")
      : h("ul", { class: "list" }, items.map((note) => h("li", { class: note.read ? "card item" : "card item unread" },
        h("h2", {}, note.title),
        h("p", { class: "meta" }, note.read ? null : chip("Unread", "info"), note.time ? when(note.time) : null),
        note.bodyHtml ? fold("Read more", () => renderMoodle(note.bodyHtml, client)) : null,
        h("p", { class: "actions" }, moodleLink(note.url, note.title))))));
}
