// Small pieces shared by the pages.
import { h } from "../core/dom.js";
import { explain, isSignedOutError } from "../core/errors.js";

const DATE = { day: "numeric", month: "short" };
const TIME = { hour: "2-digit", minute: "2-digit" };

export function format(seconds, options) {
  return new Intl.DateTimeFormat(undefined, options).format(new Date(seconds * 1000));
}

export function time(seconds, text) {
  return h("time", { datetime: new Date(seconds * 1000).toISOString() }, text);
}

// "Mon, 3 Mar, 14:00". The year is added only when it isn't this year.
export function when(seconds) {
  const other = new Date(seconds * 1000).getFullYear() !== new Date().getFullYear();
  return time(seconds, format(seconds, { weekday: "short", ...DATE, ...TIME, ...(other && { year: "numeric" }) }));
}

export const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export function page(heading, ...children) {
  return h("div", { class: "page" }, h("h1", {}, heading), ...children);
}

export function empty(message) {
  return h("div", { class: "card empty" },
    h("img", { class: "empty-art", src: "img/bloom-branch.svg", alt: "" }),
    h("p", {}, message));
}

export function problems(list) {
  return list?.length > 0 && h("div", { class: "notice", role: "status" },
    h("p", {}, "Some things may be missing."),
    h("ul", {}, list.map((text) => h("li", {}, text))));
}

// Loads one part of a page, so its failure doesn't blank the rest.
export async function attempt(promise) {
  try {
    return { value: await promise };
  } catch (error) {
    if (isSignedOutError(error)) throw error;
    return { error: h("div", { class: "error", role: "alert" }, h("p", {}, explain(error))) };
  }
}

export const loading = (text = "Loading…") => h("p", { class: "muted" }, text);

// Puts a newer version of a list item in place, keeping the keyboard there.
export function swap(old, fresh) {
  const focused = old.contains(document.activeElement);
  old.replaceWith(fresh);
  if (focused) fresh.querySelector("a, button, summary")?.focus({ preventScroll: true });
  return fresh;
}

// Puts `nodes` in this order without touching the ones already in place, so
// nothing the student opened or focused is disturbed.
export function arrange(list, nodes) {
  const wanted = new Set(nodes);
  for (const child of [...list.children]) if (!wanted.has(child)) child.remove();
  nodes.forEach((node, i) => { if (list.children[i] !== node) list.insertBefore(node, list.children[i] ?? null); });
}

// Shows "Loading…", then the finished node, or the reason it failed.
export function later(work) {
  const box = h("div", { "aria-busy": "true" }, loading());
  work().catch((error) => h("div", { class: "error", role: "alert" }, h("p", {}, explain(error))))
    .then((node) => { box.replaceChildren(node); box.removeAttribute("aria-busy"); });
  return box;
}

// A button that runs `work`, says when it's busy, and shows what went wrong.
// It can't be pressed twice at once.
export function actionButton(label, busy, work, { done = "", primary = false, name = "" } = {}) {
  const status = h("span", { class: "form-status", role: "alert" });
  const text = h("span", {}, label);
  const button = h("button", { type: "button", class: primary ? "primary" : null, "aria-label": name ? `${label}: ${name}` : null, onclick: async () => {
    button.disabled = true;
    text.textContent = busy;
    status.textContent = "";
    let next = label;
    try {
      next = (await work()) || done || label;
    } catch (error) {
      status.textContent = explain(error);
    }
    text.textContent = next;
    button.disabled = false;
  } }, text);
  return h("span", { class: "action" }, button, status);
}

// A box to write in. What was typed stays there if sending fails.
export function textForm({ label, button, busy, run, subject = false, note = "" }) {
  const title = subject ? h("input", { type: "text", maxlength: 255, required: true }) : null;
  const box = h("textarea", { rows: 5, required: true });
  const status = h("p", { class: "form-status", role: "alert" });
  const send = h("button", { type: "submit", class: "primary" }, button);
  const form = h("form", { class: "card", onsubmit: async (event) => {
    event.preventDefault();
    if (send.disabled) return;
    send.disabled = true;
    send.textContent = busy;
    status.textContent = "";
    try {
      await run({ subject: title?.value, text: box.value });
      box.value = "";
      if (title) title.value = "";
    } catch (error) {
      status.textContent = explain(error);
    }
    send.disabled = false;
    send.textContent = button;
  } },
  title ? h("label", { class: "field" }, h("span", { class: "field-label" }, "Subject"), title) : null,
  h("label", { class: "field" }, h("span", { class: "field-label" }, label), box),
  note ? h("p", { class: "muted" }, note) : null, status, send);
  return form;
}

// facts(fact("Due", node), ...) drops the ones with nothing to say.
export const fact = (label, value) => (value ? h("div", {}, h("dt", {}, label), h("dd", {}, value)) : null);
export const facts = (...rows) => (rows.some(Boolean) ? h("dl", { class: "facts" }, rows) : null);

let closeMenu = () => {};

function bookmarkMenu(saved, mark, x, y) {
  closeMenu();
  const back = document.activeElement;
  const item = h("button", { type: "button", role: "menuitem", onclick: () => { saved.toggleMark(mark); closeMenu(); } },
    saved.isMarked(mark) ? "Remove bookmark" : "Bookmark");
  const menu = h("div", { class: "menu", role: "menu" }, item);
  document.body.append(menu);
  menu.style.left = `${Math.max(6, Math.min(x, innerWidth - menu.offsetWidth - 6))}px`;
  menu.style.top = `${Math.max(6, Math.min(y, innerHeight - menu.offsetHeight - 6))}px`;
  const outside = (event) => { if (!menu.contains(event.target)) closeMenu(); };
  const key = (event) => { if (event.key === "Escape" || event.key === "Tab") closeMenu(); };
  const events = [["pointerdown", outside], ["keydown", key], ["scroll", closeMenuSoon], ["hashchange", closeMenuSoon]];
  function closeMenuSoon() { closeMenu(); }
  closeMenu = () => {
    closeMenu = () => {};
    for (const [name, run] of events) removeEventListener(name, run, true);
    menu.remove();
    if (back?.isConnected) back.focus({ preventScroll: true });
  };
  for (const [name, run] of events) addEventListener(name, run, true);
  item.focus({ preventScroll: true });
}

// Right-click (or the context-menu key) bookmarks an item. Touch screens have
// no right-click, so the style sheet shows them a button instead.
export function markable(saved, node, mark) {
  if (!mark.href) return node;
  node.addEventListener("contextmenu", (event) => {
    // Moodle's own text, selected text and form fields keep the usual menu.
    if (event.defaultPrevented || event.target.closest(".moodle-html, input, textarea, iframe") || String(getSelection()).trim()) return;
    event.preventDefault();
    const box = event.target.getBoundingClientRect();
    bookmarkMenu(saved, mark, event.clientX || box.left, event.clientY || box.bottom);
  });
  const label = () => (saved.isMarked(mark) ? "Remove bookmark" : "Bookmark");
  const button = h("button", { type: "button", class: "touch-mark link-button", "aria-label": `${label()}: ${mark.label}`, onclick: () => {
    saved.toggleMark(mark);
    button.textContent = label();
    button.setAttribute("aria-label", `${label()}: ${mark.label}`);
  } }, label());
  (node.localName === "tr" ? node.querySelector("th") : node).append(button);
  return node;
}

// <details> whose body is built the first time it opens, so that closed ones
// don't load their images.
export function fold(summary, build, { open = false, className = "fold" } = {}) {
  const body = h("div", { class: "fold-body" });
  let built = false;
  const fill = () => {
    if (built) return;
    built = true;
    body.append(...[build()].flat(Infinity).filter(Boolean));
  };
  const node = h("details", { class: className, open, ontoggle: () => node.open && fill() },
    h("summary", {}, summary), body);
  if (open) fill();
  return node;
}

export function moodleLink(url, name) {
  return url ? h("a", { class: "tap", href: url, "aria-label": name ? `Open in Moodle: ${name}` : null }, "Open in Moodle") : null;
}

export const courseLink = (id, name) => h("a", { class: "tap", href: `#/course/${id}` }, name || "Course");

const STATES = {
  not_submitted: ["Not handed in", "warn"],
  draft: ["Draft, not handed in", "warn"],
  not_started: ["Not started", "plain"],
  in_progress: ["In progress", "info"],
  submitted: ["Handed in", "info"],
  completed: ["Done", "good"],
  graded: ["Graded", "good"],
  unknown: ["Status unknown", "plain"],
};

export function chip(text, tone = "plain") {
  return h("span", { class: `chip chip-${tone}` }, text);
}

export function stateChip(state) {
  return chip(...(STATES[state] || STATES.unknown));
}

export function markText({ gradeText, grade, outOf }) {
  // A bare number says nothing without what it's out of.
  if (gradeText && !(outOf && grade !== null && /^[\d.,\s]+$/.test(gradeText))) return gradeText;
  if (grade === null || grade === undefined || grade === "") return "";
  const mark = Math.round(grade * 100) / 100;
  return outOf ? `${mark} / ${outOf}` : String(mark);
}
