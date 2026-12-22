import { h } from "../core/dom.js";
import { renderMoodle } from "../core/sanitize.js";
import { events } from "../data/calendar.js";
import { empty, fold, format, markable, moodleLink, page, time } from "./parts.js";

export const title = "Calendar";

const PER_DAY = 3;
const SHOW = [["", "All", () => true], ["assignments", "Assignments", (e) => e.kind === "assign"], ["quizzes", "Quizzes", (e) => e.kind === "quiz"], ["mine", "My events", (e) => e.kind === "user"]];
const clock = { hour: "2-digit", minute: "2-digit" };
const seconds = (date) => Math.floor(date.getTime() / 1000);
const key = (date) => `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;

// The month from the address bar, or the current one if it isn't valid.
function chosenMonth(value, today) {
  const match = /^(20[0-9]{2})-(0[1-9]|1[0-2])$/.exec(value || "");
  return match ? new Date(Number(match[1]), Number(match[2]) - 1, 1) : new Date(today.getFullYear(), today.getMonth(), 1);
}

const monthHref = (date, show) => `#/calendar?month=${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}${show ? `&show=${show}` : ""}`;

function grid(days, month, byDay, todayKey, label) {
  const weeks = [];
  for (let i = 0; i < days.length; i += 7) weeks.push(days.slice(i, i + 7));
  return h("table", { class: "month", "aria-label": label },
    h("thead", {}, h("tr", {}, weeks[0].map((day) => h("th", { scope: "col", abbr: format(seconds(day), { weekday: "long" }) },
      format(seconds(day), { weekday: "short" }))))),
    h("tbody", {}, weeks.map((week) => h("tr", {}, week.map((day) => {
      const list = byDay.get(key(day)) || [];
      const isToday = key(day) === todayKey;
      return h("td", { class: day.getMonth() === month.getMonth() ? null : "outside", "aria-current": isToday && "date" },
        time(seconds(day), String(day.getDate())),
        isToday ? h("span", { class: "today-label" }, "Today") : null,
        list.slice(0, PER_DAY).map((event) => h("span", { class: "event-chip" }, event.name)),
        list.length > PER_DAY ? h("span", { class: "muted" }, `+${list.length - PER_DAY} more`) : null);
    })))));
}

function entry(client, saved, event) {
  const end = event.duration > 0 ? event.start + event.duration : null;
  const sameDay = end && key(new Date(end * 1000)) === key(new Date(event.start * 1000));
  return markable(saved, h("li", { class: "item" },
    h("h4", {}, event.name),
    h("p", { class: "meta" },
      h("span", {}, time(event.start, format(event.start, clock)),
        end ? [" to ", time(end, format(end, sameDay ? clock : { day: "numeric", month: "short", ...clock }))] : null),
      event.courseName ? h("span", {}, event.courseName) : null),
    event.descriptionHtml ? fold("Details", () => renderMoodle(event.descriptionHtml, client)) : null,
    h("p", { class: "actions" }, moodleLink(event.url, event.name))),
  { type: "event", id: event.id, label: event.name, href: event.url || monthHref(new Date(event.start * 1000)) });
}

export async function render({ client, query, now, saved }) {
  const today = new Date(now * 1000);
  const month = chosenMonth(query.get("month"), today);
  const year = month.getFullYear();
  const index = month.getMonth();
  const next = new Date(year, index + 1, 1);
  const label = format(seconds(month), { month: "long", year: "numeric" });

  // Whole weeks, Monday first. Dates are stepped by day so clock changes don't shift them.
  const lead = (month.getDay() + 6) % 7;
  const length = new Date(year, index + 1, 0).getDate();
  const cells = Math.ceil((lead + length) / 7) * 7;
  const days = Array.from({ length: cells }, (_, i) => new Date(year, index, 1 - lead + i));

  const [show, , wanted] = SHOW.find(([name]) => name === query.get("show")) ?? SHOW[0];
  const found = (await events(client, { start: seconds(days[0]), end: seconds(new Date(year, index, 1 - lead + cells)) - 1 })).filter(wanted);
  const byDay = new Map();
  const agenda = new Map();
  for (const event of [...found].sort((a, b) => a.start - b.start)) {
    const day = new Date(event.start * 1000);
    if (!byDay.has(key(day))) byDay.set(key(day), []);
    byDay.get(key(day)).push(event);
    if (day.getMonth() === index && day.getFullYear() === year) agenda.set(key(day), byDay.get(key(day)));
  }

  return page("Calendar",
    h("nav", { class: "actions month-nav", "aria-label": "Months" },
      h("a", { class: "button", href: monthHref(new Date(year, index - 1, 1), show) }, "Previous"),
      h("a", { class: "button", href: show ? `#/calendar?show=${show}` : "#/calendar" }, "Today"),
      h("a", { class: "button", href: monthHref(next, show) }, "Next")),
    h("nav", { class: "actions filters", "aria-label": "Show" }, SHOW.map(([name, text]) =>
      h("a", { class: "button", href: monthHref(month, name), "aria-current": name === show && "true" }, text))),
    h("h2", {}, label),
    grid(days, month, byDay, key(today), label),
    agenda.size === 0
      ? empty("Nothing on the calendar this month.")
      : h("section", { class: "card" }, [...agenda.values()].map((list) => [
        h("h3", {}, time(list[0].start, format(list[0].start, { weekday: "long", day: "numeric", month: "long" }))),
        h("ul", { class: "rows" }, list.map((event) => entry(client, saved, event))),
      ])));
}
