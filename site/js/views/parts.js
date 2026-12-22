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
