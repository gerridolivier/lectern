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

const HIDE_AFTER = 5 * 60 * 1000;
const QUIET = 4; // the empty border scanners need, in squares

// Always black on white, whatever the colours: some scanners need it.
function drawCode(cells) {
  const scale = 6;
  const size = (cells.length + QUIET * 2) * scale;
  const canvas = h("canvas", { class: "qr-code", width: size, height: size, role: "img", "aria-label": "QR code to scan with your other device" });
  const pen = canvas.getContext("2d");
  pen.fillStyle = "#fff";
  pen.fillRect(0, 0, size, size);
  pen.fillStyle = "#000";
  cells.forEach((row, y) => row.forEach((dark, x) => { if (dark) pen.fillRect((x + QUIET) * scale, (y + QUIET) * scale, scale, scale); }));
  return canvas;
}

function otherDeviceCard(phoneCode) {
  const box = h("div", {});
  let timer = 0;
  // The QR code and the typed code are never on screen together, so one
  // photo of the screen isn't enough to sign in.
  const step = (...content) => {
    clearTimeout(timer);
    box.replaceChildren(...content);
    timer = setTimeout(start, HIDE_AFTER);
    box.querySelector("[tabindex]")?.focus();
  };
  const hide = (label) => h("button", { type: "button", onclick: () => { start(); box.querySelector("button").focus(); } }, label);
  function start() {
    clearTimeout(timer);
    box.replaceChildren(actionButton("Show the QR code", "Making it…", async () => {
      const { code, cells } = await phoneCode();
      if (!box.isConnected) return;
      step(
        h("p", { tabindex: "-1" }, h("strong", {}, "1. "), "Scan this with your other device's camera, then open the link."),
        drawCode(cells),
        h("p", { class: "actions" },
          h("button", { type: "button", class: "primary", onclick: () => step(
            h("p", { tabindex: "-1" }, h("strong", {}, "2. "), "Type this code on your other device."),
            h("p", { class: "phone-code" }, code),
            hide("Done")) }, "I've scanned it"),
          hide("Hide")));
    }));
  }
  start();
  return h("section", { class: "card" }, h("h2", {}, "Use Lectern on another device"),
    h("p", {}, "Sign in on your phone without typing your details. Scan a QR code here, then type a short code."),
    h("p", { class: "muted" }, "Anyone who gets both codes can use your Moodle account. Make sure nobody can see your screen, and don't send anyone a photo or screenshot of them. If someone might have, reset your key: Account explains how."), box);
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

export async function render({ client, font, setFont, theme, setTheme, phoneCode, show }) {
  const box = h("div", {}, loading());
  const content = page("Settings", coloursCard(theme, setTheme), fontCard(font, setFont), otherDeviceCard(phoneCode), calendarCard(client),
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
