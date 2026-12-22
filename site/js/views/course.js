import { h } from "../core/dom.js";
import { explain, showable } from "../core/errors.js";
import { downloadFile } from "../core/files.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { courseContents, listCourses } from "../data/courses.js";
import { attempt, chip, count, empty, fold, moodleLink, page } from "./parts.js";

export const title = "Course";

function fileSize(bytes) {
  if (!(bytes > 0)) return "";
  const [unit, size] = bytes >= 1e6 ? ["megabyte", bytes / 1e6] : bytes >= 1e3 ? ["kilobyte", bytes / 1e3] : ["byte", bytes];
  return new Intl.NumberFormat(undefined, { style: "unit", unit, maximumFractionDigits: 1 }).format(size);
}

function fileRow(client, file) {
  const status = h("p", { class: "form-status", role: "alert" });
  const button = h("button", { type: "button", class: "button", "aria-label": `Download: ${file.name}`, onclick: async () => {
    button.disabled = true;
    button.textContent = "Downloading…";
    status.textContent = "";
    try {
      await downloadFile(client, file);
    } catch (error) {
      status.textContent = explain(error);
    } finally {
      button.disabled = false;
      button.textContent = "Download";
    }
  } }, "Download");
  return h("li", { class: "file" },
    h("span", { class: "file-name" }, file.name, " ", h("span", { class: "muted" }, fileSize(file.size))),
    button, status);
}

function moduleItem(client, module) {
  const off = module.available === false;
  return h("li", { class: off ? "module unavailable" : "module" },
    h("p", { class: "meta" }, chip(module.typeName || module.type || "Item"), off ? chip("Not available to you") : null),
    h("h3", {}, module.name),
    module.descriptionHtml ? renderMoodle(module.descriptionHtml, client) : null,
    off ? null : [
      module.files?.length > 0 ? h("ul", { class: "files" }, module.files.map((file) => fileRow(client, file))) : null,
      module.url ? h("p", { class: "actions" }, moodleLink(module.url, module.name)) : null,
    ]);
}

function sectionFold(client, section, open) {
  const modules = section.modules || [];
  return fold([h("h2", {}, section.name || "Section"), " ", h("span", { class: "muted" }, count(modules.length, "item"))], () => [
    section.summaryHtml ? renderMoodle(section.summaryHtml, client) : null,
    modules.length > 0
      ? h("ul", { class: "modules" }, modules.map((module) => moduleItem(client, module)))
      : h("p", { class: "muted" }, "Nothing in this section yet."),
  ], { open, className: "card section" });
}

export async function render({ client, params }) {
  const id = positiveInt(params[0]);
  if (id === null) throw showable("That course link isn't valid.");
  const [sections, courses] = await Promise.all([courseContents(client, id), attempt(listCourses(client))]);
  const course = courses.value?.find((c) => c.id === id);
  const folds = sections.map((section, index) => sectionFold(client, section, index === 0));
  const setAll = (open) => folds.forEach((node) => { node.open = open; });
  return page(course?.name || "Course",
    h("p", { class: "actions" },
      h("a", { class: "tap", href: "#/courses" }, "All courses"),
      moodleLink(course?.url, course?.name)),
    folds.length === 0
      ? empty("This course has nothing to show yet.")
      : [
        h("p", { class: "actions" },
          h("button", { type: "button", class: "button", onclick: () => setAll(true) }, "Expand all"),
          h("button", { type: "button", class: "button", onclick: () => setAll(false) }, "Collapse all")),
        folds,
      ]);
}
