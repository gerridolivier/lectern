import { h } from "../core/dom.js";
import { todo } from "../data/work.js";
import { upcoming } from "../data/calendar.js";
import { announcements } from "../data/news.js";
import { attempt, chip, count, courseLink, empty, markable, moodleLink, page, problems, stateChip, when } from "./parts.js";

export const title = "Today";

function greeting(now, fullname) {
  const hour = new Date(now * 1000).getHours();
  const words = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const first = String(fullname || "").trim().split(/\s+/)[0];
  return first ? `${words}, ${first}` : words;
}

const KINDS = { quiz: "Quiz", assignment: "Assignment", assign: "Assignment" };

function workItem(saved, item) {
  const page = item.kind === "assignment" ? `#/assignment/${item.cmid}` : item.kind === "quiz" && item.cmid ? `#/quiz/${item.cmid}` : null;
  return markable(saved, h("li", { class: "card item" },
    h("h3", {}, page ? h("a", { href: page }, item.name) : item.name),
    h("p", { class: "meta" },
      chip(KINDS[item.kind] || "Event"), item.state ? stateChip(item.state) : null,
      h("span", {}, item.due ? [item.state ? "Due " : "", when(item.due)] : "No due date")),
    h("p", { class: "actions" }, item.courseId ? courseLink(item.courseId, item.courseName) : null, moodleLink(item.url, item.name))),
  { type: item.kind === "assignment" ? "assignment" : item.kind === "quiz" ? "quiz" : "event", id: item.cmid ?? item.url, label: item.name, href: page || item.url });
}

function outstanding(saved, { items: work, problems: notes, finished }, events, now) {
  // Moodle's timeline adds what isn't an open quiz or assignment, for example
  // a quiz that opens later.
  const known = new Set([...finished, ...work.map((i) => i.url)]);
  const items = [...work, ...events.filter((e) => !known.has(e.url))]
    .sort((a, b) => (a.due ?? Infinity) - (b.due ?? Infinity));
  const midnight = Math.floor(new Date(now * 1000).setHours(24, 0, 0, 0) / 1000);
  const week = now + 7 * 86400;
  const groups = [
    ["Overdue", items.filter((i) => i.overdue)],
    ["Today", items.filter((i) => !i.overdue && i.due && i.due < midnight)],
    ["Next 7 days", items.filter((i) => !i.overdue && i.due >= midnight && i.due <= week)],
    ["Later", items.filter((i) => !i.overdue && i.due && i.due > week)],
    ["No due date", items.filter((i) => !i.overdue && !i.due)],
  ];
  return [
    problems(notes),
    items.length === 0
      ? empty(notes?.length ? "No outstanding work found." : "Nothing outstanding. Enjoy your day.")
      : [
        h("p", { class: "glance" }, `${count(groups[0][1].length, "item")} overdue. ${count(groups[1][1].length + groups[2][1].length, "item")} due in the next 7 days.`),
        groups.filter(([, list]) => list.length > 0).map(([label, list]) => h("section", { class: label === "Overdue" ? "group overdue" : "group" },
          h("h2", {}, label, " ", h("span", { class: "muted" }, `(${list.length})`)), h("ul", { class: "list" }, list.map((item) => workItem(saved, item))))),
      ],
  ];
}

function latest({ items, problems: notes }) {
  return [
    problems(notes),
    items.length === 0
      ? h("p", { class: "muted" }, "No announcements yet.")
      : h("ul", { class: "list" }, items.slice(0, 3).map((post) => h("li", { class: "card item" },
        h("h3", {}, post.title),
        h("p", { class: "meta" }, h("span", {}, post.courseName), post.time ? when(post.time) : null),
        h("p", { class: "actions" }, h("a", { class: "tap", href: `#/discussion/${post.id}`, "aria-label": `Read: ${post.title}` }, "Read"), moodleLink(post.url, post.title))))),
    h("p", {}, h("a", { class: "button", href: "#/news" }, "All news")),
  ];
}

export async function render({ client, site, now, saved }) {
  const [work, events, news] = await Promise.all([
    attempt(todo(client, { now })),
    attempt(upcoming(client, { now })),
    attempt(announcements(client, { perCourse: 3 })),
  ]);
  return page(greeting(now, site.fullname),
    work.error || outstanding(saved, work.value, events.value ?? [], now),
    h("section", { class: "group" }, h("h2", {}, "Latest announcements"), news.error || latest(news.value)));
}
