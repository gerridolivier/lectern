import { h } from "../core/dom.js";
import { todo } from "../data/work.js";
import { announcements } from "../data/news.js";
import { attempt, chip, count, courseLink, empty, moodleLink, page, problems, stateChip, when } from "./parts.js";

export const title = "Today";

function greeting(now, fullname) {
  const hour = new Date(now * 1000).getHours();
  const words = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const first = String(fullname || "").trim().split(/\s+/)[0];
  return first ? `${words}, ${first}` : words;
}

const workItem = (item) => h("li", { class: "card item" },
  h("h3", {}, item.name),
  h("p", { class: "meta" },
    chip(item.kind === "quiz" ? "Quiz" : "Assignment"), stateChip(item.state),
    h("span", {}, item.due ? ["Due ", when(item.due)] : "No due date")),
  h("p", { class: "actions" }, courseLink(item.courseId, item.courseName), moodleLink(item.url, item.name)));

function outstanding({ items, problems: notes }, now) {
  const week = now + 7 * 86400;
  const groups = [
    ["Overdue", items.filter((i) => i.overdue)],
    ["Next 7 days", items.filter((i) => !i.overdue && i.due && i.due <= week)],
    ["Later", items.filter((i) => !i.overdue && i.due && i.due > week)],
    ["No due date", items.filter((i) => !i.overdue && !i.due)],
  ];
  return [
    problems(notes),
    items.length === 0
      ? empty(notes?.length ? "No outstanding work found." : "Nothing outstanding. Enjoy your day.")
      : [
        h("p", { class: "glance" }, `${count(groups[0][1].length, "item")} overdue. ${count(groups[1][1].length, "item")} due in the next 7 days.`),
        groups.filter(([, list]) => list.length > 0).map(([label, list]) => h("section", { class: label === "Overdue" ? "group overdue" : "group" },
          h("h2", {}, label), h("ul", { class: "list" }, list.map(workItem)))),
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
        h("p", { class: "actions" }, moodleLink(post.url, post.title))))),
    h("p", {}, h("a", { class: "button", href: "#/news" }, "All news")),
  ];
}

export async function render({ client, site, now }) {
  const [work, news] = await Promise.all([
    attempt(todo(client, { now })),
    attempt(announcements(client, { perCourse: 3 })),
  ]);
  return page(greeting(now, site.fullname),
    work.error || outstanding(work.value, now),
    h("section", { class: "group" }, h("h2", {}, "Latest announcements"), news.error || latest(news.value)));
}
