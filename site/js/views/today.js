import { h } from "../core/dom.js";
import { todo } from "../data/work.js";
import { upcoming } from "../data/calendar.js";
import { announcements } from "../data/news.js";
import { arrange, attempt, chip, count, courseLink, empty, loading, markable, moodleLink, page, problems, stateChip, when } from "./parts.js";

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

function outstanding(saved, now) {
  const midnight = Math.floor(new Date(now * 1000).setHours(24, 0, 0, 0) / 1000);
  const week = now + 7 * 86400;
  const groups = [
    ["Overdue", (i) => i.overdue],
    ["Today", (i) => i.due && i.due < midnight],
    ["Next 7 days", (i) => i.due && i.due <= week],
    ["Later", (i) => i.due],
    ["No due date", () => true],
  ].map(([label, fits]) => {
    const total = h("span", { class: "muted" });
    const list = h("ul", { class: "list" });
    return { fits, total, list, section: h("section", { class: label === "Overdue" ? "group overdue" : "group", hidden: true }, h("h2", {}, label, " ", total), list) };
  });
  const nodes = new Map();
  const top = h("div", {});
  const glance = h("p", { class: "glance" }, "Checking your work…");

  const draw = (items) => {
    let rest = items;
    return groups.map(({ fits, total, list, section }) => {
      const mine = rest.filter(fits);
      rest = rest.filter((i) => !mine.includes(i));
      for (const item of mine) if (!nodes.has(item.url)) nodes.set(item.url, workItem(saved, item));
      total.textContent = `(${mine.length})`;
      section.hidden = !mine.length;
      arrange(list, mine.map((item) => nodes.get(item.url)));
      return mine.length;
    });
  };
  const finish = ({ items: work, problems: notes, finished }, events) => {
    // Moodle's timeline adds what isn't an open quiz or assignment, for
    // example a quiz that opens later.
    const known = new Set([...finished, ...work.map((i) => i.url)]);
    const items = [...work, ...events.filter((e) => !known.has(e.url))].sort((a, b) => (a.due ?? Infinity) - (b.due ?? Infinity));
    const [overdue, today, soon] = draw(items);
    if (notes?.length) top.replaceChildren(problems(notes));
    if (items.length) glance.textContent = `${count(overdue, "item")} overdue. ${count(today + soon, "item")} due in the next 7 days.`;
    else glance.replaceWith(empty(notes?.length ? "No outstanding work found." : "Nothing outstanding. Enjoy your day."));
  };
  return { node: h("div", {}, top, glance, groups.map(({ section }) => section)), draw, finish };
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
    h("p", {}, h("a", { class: "button", href: "#/announcements" }, "All announcements")),
  ];
}

// Work appears as soon as Moodle confirms it is outstanding, and the
// announcements don't wait for it.
export async function render({ client, site, now, saved, show }) {
  const work = outstanding(saved, now);
  const news = h("div", {}, loading());
  const content = page(greeting(now, site.fullname), work.node,
    h("section", { class: "group" }, h("h2", {}, "Latest announcements"), news));
  show(content);
  await Promise.all([
    Promise.all([attempt(todo(client, { now, update: work.draw })), attempt(upcoming(client, { now }))]).then(([list, events]) => {
      if (list.error) work.node.replaceChildren(list.error);
      else work.finish(list.value, events.value ?? []);
    }),
    attempt(announcements(client, { perCourse: 3 })).then(({ value, error }) =>
      news.replaceChildren(...[error || latest(value)].flat().filter(Boolean))),
  ]);
  return content;
}
