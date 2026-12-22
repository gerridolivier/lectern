import { h } from "../core/dom.js";
import { positiveInt } from "../core/text.js";
import { listCourses } from "../data/courses.js";
import { search, termPattern, termsOf } from "../data/search.js";
import { chip, count, empty, loading, page, problems } from "./parts.js";

export const title = "Search";

// Marks the matches by building nodes, so nothing is read as HTML.
function highlight(text, terms) {
  return text.split(termPattern(terms)).map((part, i) => (i % 2 ? h("mark", {}, part) : part));
}

export async function render({ client, query, go, show }) {
  const q = (query.get("q") || "").trim().slice(0, 200);
  const courseId = positiveInt(query.get("course"));
  const courses = await listCourses(client);
  const input = h("input", { type: "search", name: "q", value: q, maxlength: 200, autocomplete: "off" });
  const select = h("select", { name: "course" }, h("option", { value: "" }, "All courses"),
    courses.map((c) => h("option", { value: c.id, selected: c.id === courseId }, c.name)));
  const form = h("form", { class: "card search-form", role: "search", onsubmit: (event) => {
    event.preventDefault();
    const params = new URLSearchParams({ q: input.value.trim() });
    if (select.value) params.set("course", select.value);
    go(`#/search?${params}`);
  } },
  h("label", { class: "field" }, h("span", { class: "field-label" }, "Search for"), input),
  h("label", { class: "field" }, h("span", { class: "field-label" }, "In"), select),
  h("button", { type: "submit", class: "primary" }, "Search"));

  const scope = h("p", { class: "muted" }, "Looks at course pages, file names and assignment instructions. It can't see inside files, forums or announcements.");
  if (!q) return page("Search", form, scope);

  const results = h("div", {}, loading("Searching…"));
  const content = page("Search", form, results);
  show(content);
  const { items, total, problems: notes } = await search(client, q, { courseId });
  const terms = termsOf(q);
  results.replaceChildren(...[problems(notes),
    items.length === 0 ? [empty(`No matches for “${q}”.`), scope] : [
      h("p", { class: "muted", role: "status" }, count(total, "match", "matches"), total > items.length ? `, showing the best ${items.length}` : ""),
      h("ul", { class: "list" }, items.map((hit) => h("li", { class: "card item" },
        h("h2", {}, h("a", { href: hit.href }, highlight(hit.name, terms))),
        h("p", { class: "meta" }, chip(hit.type), h("span", {}, hit.courseName)),
        hit.snippet ? h("p", { class: "muted" }, highlight(hit.snippet, terms)) : null))),
      scope,
    ]].flat().filter(Boolean));
  return content;
}
