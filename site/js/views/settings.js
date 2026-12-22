import { h } from "../core/dom.js";
import { savePreference } from "../data/actions.js";
import { calendarAddress, preferences } from "../data/site.js";
import { actionButton, count, page } from "./parts.js";

export const title = "Settings";

const SHOWN = 60;

function calendarCard(client) {
  const box = h("div", {});
  const show = actionButton("Show my calendar address", "Asking Moodle…", async () => {
    const address = await calendarAddress(client);
    const input = h("input", { type: "text", readonly: true, value: address, onfocus: () => input.select() });
    box.replaceChildren(
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Your calendar address"), input),
      actionButton("Copy", "Copying…", async () => { await navigator.clipboard.writeText(address); }, { done: "Copied" }));
  });
  box.append(show);
  return h("section", { class: "card" }, h("h2", {}, "Your deadlines in another calendar"),
    h("p", {}, "Moodle can give you a private address for your calendar. Add it to Google Calendar, Apple Calendar or Outlook as a calendar subscription."),
    h("p", { class: "muted" }, "Treat it like a password: anyone who has it can read your Moodle calendar."), box);
}

function row(client, preference) {
  const input = h("input", { type: "text", value: preference.value, "aria-label": preference.name });
  return h("li", { class: "row setting" }, h("span", {}, preference.name), input,
    actionButton("Save", "Saving…", async () => {
      await savePreference(client, preference.name, input.value);
      preference.value = input.value;
    }, { done: "Saved", name: preference.name }));
}

export async function render({ client }) {
  const all = await preferences(client);
  const list = h("ul", { class: "rows" });
  const summary = h("p", { class: "muted", role: "status" });
  const draw = (query) => {
    const found = all.filter((p) => p.name.toLowerCase().includes(query.trim().toLowerCase()));
    summary.textContent = found.length > SHOWN ? `Showing ${SHOWN} of ${found.length}. Type to narrow it down.` : count(found.length, "setting");
    list.replaceChildren(...found.slice(0, SHOWN).map((p) => row(client, p)));
  };
  draw("");
  return page("Settings", calendarCard(client),
    h("section", { class: "card" }, h("h2", {}, "Moodle preferences"),
      h("p", {}, "These are Moodle's own names and values, for example which notifications you get by email. Saving changes your Moodle account."),
      h("p", {}, h("a", { href: client.base + "/message/notificationpreferences.php" }, "Moodle's own notification page"), " is easier to read."),
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Find a setting"),
        h("input", { type: "search", oninput: (event) => draw(event.target.value) })),
      summary, list));
}
