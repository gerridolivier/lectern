import { h } from "../core/dom.js";
import { explain, isSignedOutError } from "../core/errors.js";
import { savePreference } from "../data/actions.js";
import { calendarAddress, preferences } from "../data/site.js";
import { actionButton, count, loading, page } from "./parts.js";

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

const FONTS = [
  ["warm", "Warm", "Fraunces and Figtree. Bookish headings with soft, clear text."],
  ["clear", "Easiest to read", "Atkinson Hyperlegible. Made for people with low vision, with letters that are hard to mix up."],
  ["modern", "Modern", "Poppins. Round and simple, but a little wider."],
];

const THEMES = [
  ["light", "Light", "Dark text on a pale background."],
  ["dark", "Dark", "Pale text on a dark background."],
  ["device", "Match my device", "Changes when your phone or computer does."],
];

function coloursCard(current, setTheme) {
  return h("section", { class: "card" }, h("fieldset", { class: "fonts" },
    h("legend", {}, h("h2", {}, "Colours")),
    THEMES.map(([value, name, about]) => h("label", { class: "font-choice" },
      h("input", { type: "radio", name: "theme", value, checked: value === current, onchange: () => setTheme(value) }),
      h("span", {}, h("span", { class: "font-name" }, name), h("span", { class: "muted" }, about)))),
    h("p", { class: "muted" }, "Saved in this browser only.")));
}

function fontCard(current, setFont) {
  return h("section", { class: "card" }, h("fieldset", { class: "fonts" },
    h("legend", {}, h("h2", {}, "Font")),
    FONTS.map(([value, name, about]) => h("label", { class: "font-choice", "data-font": value },
      h("input", { type: "radio", name: "font", value, checked: value === current, onchange: () => setFont(value) }),
      h("span", {}, h("span", { class: "font-name" }, name), h("span", { class: "muted" }, about)))),
    h("p", { class: "muted" }, "Saved in this browser only.")));
}

function row(client, preference) {
  const input = h("input", { type: "text", value: preference.value, "aria-label": preference.name });
  return h("li", { class: "row setting" }, h("span", {}, preference.name), input,
    actionButton("Save", "Saving…", async () => {
      await savePreference(client, preference.name, input.value);
      preference.value = input.value;
    }, { done: "Saved", name: preference.name }));
}

function moodlePreferences(client, all) {
  const list = h("ul", { class: "rows" });
  const summary = h("p", { class: "muted", role: "status" });
  const draw = (query) => {
    const found = all.filter((p) => p.name.toLowerCase().includes(query.trim().toLowerCase()));
    summary.textContent = found.length > SHOWN ? `Showing ${SHOWN} of ${found.length}. Type to narrow it down.` : count(found.length, "setting");
    list.replaceChildren(...found.slice(0, SHOWN).map((p) => row(client, p)));
  };
  draw("");
  return [
      h("p", {}, "These are Moodle's own names and values, for example which notifications you get by email. Saving changes your Moodle account."),
      h("p", {}, h("a", { href: client.base + "/message/notificationpreferences.php" }, "Moodle's own notification page"), " is easier to read."),
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Find a setting"),
        h("input", { type: "search", oninput: (event) => draw(event.target.value) })),
      summary, list];
}

export async function render({ client, font, setFont, theme, setTheme, show }) {
  const box = h("div", {}, loading());
  const content = page("Settings", coloursCard(theme, setTheme), fontCard(font, setFont), calendarCard(client),
    h("section", { class: "card" }, h("h2", {}, "Moodle preferences"), box));
  show(content);
  try {
    box.replaceChildren(...moodlePreferences(client, await preferences(client)));
  } catch (error) {
    if (isSignedOutError(error)) throw error;
    box.replaceChildren(h("p", { class: "error", role: "alert" }, explain(error)));
  }
  return content;
}
