import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { readConversation, sendMessage } from "../data/actions.js";
import { conversation, conversations } from "../data/messages.js";
import { actionButton, chip, empty, page, textForm, when } from "./parts.js";

export const title = "Messages";

const off = () => page("Messages", empty("Your university has turned messaging off on this Moodle."));

async function thread({ client, refresh }, id) {
  const [{ name, messages }, list] = await Promise.all([conversation(client, id), conversations(client)]);
  const unread = list?.find((c) => c.id === id)?.unread;
  return page(name,
    h("p", { class: "actions" }, h("a", { class: "tap", href: "#/messages" }, "All conversations"),
      unread ? actionButton("Mark as read", "Marking…", async () => { await readConversation(client, id); refresh(); }) : null),
    messages.length === 0 ? empty("No messages yet.") : h("ul", { class: "list" }, messages.map((m) =>
      h("li", { class: m.mine ? "card item mine" : "card item" },
        h("p", { class: "meta" }, h("strong", {}, m.mine ? "You" : m.author || "Unknown"), m.time ? when(m.time) : null),
        renderMoodle(m.textHtml, client)))),
    textForm({ label: `Message to ${name}`, button: "Send", busy: "Sending…", run: async ({ text }) => {
      await sendMessage(client, { conversationId: id, text });
      refresh();
    } }));
}

export async function render(ctx) {
  const id = positiveInt(ctx.params[0]);
  if (id !== null) return thread(ctx, id);
  const list = await conversations(ctx.client);
  if (list === null) return off();
  return page("Messages", list.length === 0 ? empty("No conversations yet.") : h("ul", { class: "list" }, list.map((c) =>
    h("li", { class: c.unread ? "card item unread" : "card item" },
      h("h2", {}, h("a", { href: `#/messages/${c.id}` }, c.name)),
      h("p", { class: "meta" }, c.unread ? chip(`${c.unread} unread`, "info") : null, c.time ? when(c.time) : null),
      h("p", { class: "muted" }, c.last)))));
}
