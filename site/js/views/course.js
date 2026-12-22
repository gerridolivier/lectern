import { h } from "../core/dom.js";
import { explain, showable } from "../core/errors.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { markDone, vote } from "../data/actions.js";
import { activity, canOpen, chapterHtml, courseProgress } from "../data/activity.js";
import { courseContents, listCourses } from "../data/courses.js";
import { forums } from "../data/forums.js";
import { fileList } from "./files.js";
import { actionButton, attempt, chip, count, empty, fact, facts, fold, later, markable, moodleLink, page, stateChip, when } from "./parts.js";

export const title = "Course";

const minutes = (seconds) => count(Math.round(seconds / 60), "minute");

function results({ options }) {
  return h("ul", { class: "rows" }, options.map((o) => h("li", {},
    o.text, " ", o.chosen ? chip("Your vote", "good") : null, o.full ? chip("Full") : null,
    o.votes === null ? null : h("span", { class: "muted" }, ` ${count(o.votes, "vote")}`))));
}

function poll(client, module, found, reload) {
  if (!found.options.length) return module.type === "choice" && h("p", { class: "muted" }, "This poll isn't open.");
  if (!found.canVote) return results(found);
  const inputs = found.options.map((o) => h("input", { type: found.severalAnswers ? "checkbox" : "radio", name: `poll-${module.cmid}`, value: o.id, checked: o.chosen, disabled: o.full && !o.chosen }));
  return h("fieldset", { class: "poll" }, h("legend", {}, found.severalAnswers ? "Choose one or more" : "Choose one"),
    found.options.map((o, i) => h("label", { class: "check" }, inputs[i], h("span", {}, o.text, " ",
      o.chosen ? chip("Your vote", "good") : null, o.full && !o.chosen ? chip("Full") : null,
      o.votes === null ? null : h("span", { class: "muted" }, ` ${count(o.votes, "vote")}`)))),
    found.namesShown ? h("p", { class: "muted" }, "Your name may be shown next to your answer in this poll.") : null,
    actionButton(found.options.some((o) => o.chosen) ? "Change my vote" : "Vote", "Voting…", async () => {
      await vote(client, { instance: module.instance, optionIds: inputs.filter((i) => i.checked).map((i) => Number(i.value)) });
      reload();
    }, { primary: true }));
}

async function openActivity(client, courseId, module, reload) {
  const found = await activity(client, courseId, module);
  const body = [
    found.html ? renderMoodle(found.html, client) : null,
    facts(fact("Opens", found.opens && when(found.opens)), fact("Closes", found.closes && when(found.closes)),
      fact("Time limit", found.timeLimit && minutes(found.timeLimit))),
    poll(client, module, found, reload),
    module.chapters.map((chapter) => fold(chapter.name, () => later(async () => renderMoodle(await chapterHtml(client, chapter.url), client)))),
  ].flat().filter(Boolean);
  return h("div", {}, body.length ? body : h("p", { class: "muted" }, "There's no text to show here. Open it in Moodle to use it."));
}

function activityPanel(client, courseId, module) {
  const panel = h("div", { class: "activity", hidden: true });
  const load = () => panel.replaceChildren(later(() => openActivity(client, courseId, module, load)));
  const button = h("button", { type: "button", "aria-expanded": "false", "aria-label": `Open activity: ${module.name}`, onclick: () => {
    if (!panel.firstChild) load();
    panel.hidden = !panel.hidden;
    button.textContent = panel.hidden ? "Open activity" : "Hide activity";
    button.setAttribute("aria-label", `${button.textContent}: ${module.name}`);
    button.setAttribute("aria-expanded", String(!panel.hidden));
  } }, "Open activity");
  return { button, panel };
}

export async function render({ client, params, query, saved }) {
  const id = positiveInt(params[0]);
  if (id === null) throw showable("That course link isn't valid.");
  const [sections, courses, forumList] = await Promise.all([
    courseContents(client, id), attempt(listCourses(client)), attempt(forums(client, id))]);
  const course = courses.value?.find((c) => c.id === id);
  const forumIds = new Map((forumList.value ?? []).map((f) => [f.cmid, f.id]));

  // The status labels take a call per quiz and assignment, so the course is
  // shown first and each is filled in when it arrives.
  const progressLine = h("p", { class: "muted", role: "status" });
  const showProgress = (progress) => {
    if (progress?.total) progressLine.textContent = `${progress.done} of ${count(progress.total, "activity", "activities")} complete`;
  };
  const marks = new Map(); // cmid -> draws what is known about that activity

  const wantedItem = positiveInt(query.get("item"));
  const wantedSection = positiveInt(query.get("section"));

  function moduleItem(module) {
    const off = !module.available;
    const state = h("span", {});
    const doneBox = h("span", {});
    if (!off) {
      const draw = (current, progress, again = false) => {
        state.replaceChildren(...(current ? [stateChip(current)] : []));
        if (!progress?.manual.has(module.cmid) || (doneBox.firstChild && !again)) return;
        const done = current === "completed";
        doneBox.replaceChildren(actionButton(done ? "Mark as not done" : "Mark as done", "Saving…", async () => {
          await markDone(client, module.cmid, !done);
          progress.done += done ? -1 : 1;
          showProgress(progress);
          draw(done ? null : "completed", progress, true);
          doneBox.querySelector("button").focus();
        }, { name: module.name }));
      };
      marks.set(module.cmid, draw);
    }
    const panel = canOpen(module) ? activityPanel(client, id, module) : null;
    const wanted = module.cmid === wantedItem;
    const item = h("li", { class: off ? "module unavailable" : "module", "data-focus": wanted, tabindex: wanted ? -1 : null },
      h("p", { class: "meta" }, chip(module.typeName || module.type || "Item"), state, off ? chip("Not available to you") : null),
      h("h3", {}, module.name),
      module.descriptionHtml ? renderMoodle(module.descriptionHtml, client) : null,
      off ? null : [
        fileList(client, module.files),
        h("p", { class: "actions" },
          doneBox,
          panel?.button,
          module.type === "assign" ? h("a", { class: "button", href: `#/assignment/${module.cmid}` }, "Open assignment") : null,
          module.type === "quiz" && module.available ? h("a", { class: "button", href: `#/quiz/${module.cmid}` }, "Open quiz") : null,
          forumIds.has(module.cmid) ? h("a", { class: "button", href: `#/forum/${forumIds.get(module.cmid)}` }, "Open forum") : null,
          module.link ? h("a", { class: "button", href: module.link }, "Open the link") : null,
          moodleLink(module.url, module.name)),
        panel?.panel,
      ]);
    if (off) return item;
    return markable(saved, item, module.type === "assign"
      ? { type: "assignment", id: module.cmid, label: module.name, href: `#/assignment/${module.cmid}` }
      : module.type === "quiz" ? { type: "quiz", id: module.cmid, label: module.name, href: `#/quiz/${module.cmid}` }
      : { type: "item", id: module.cmid, label: module.name, href: `#/course/${id}?item=${module.cmid}` });
  }

  const remembered = saved.openSections(id);
  const folds = sections.map((section) => {
    const modules = section.modules || [];
    const wanted = section.id === wantedSection || modules.some((m) => m.cmid === wantedItem);
    const node = fold([h("h2", {}, section.name || "Section"), " ", h("span", { class: "muted" }, count(modules.length, "activity", "activities"))], () => [
      section.summaryHtml ? renderMoodle(section.summaryHtml, client) : null,
      modules.length > 0
        ? h("ul", { class: "modules" }, modules.map(moduleItem))
        : h("p", { class: "muted" }, "Nothing in this section yet."),
    ], { open: wanted || remembered.has(section.id), className: "card section" });
    if (section.id === wantedSection) node.dataset.focus = "";
    node.addEventListener("toggle", () => {
      if (node.isConnected) saved.setOpenSections(id, sections.filter((_, i) => folds[i].open).map((s) => s.id));
    });
    return node;
  });
  const setAll = (open) => folds.forEach((node) => { node.open = open; });
  const news = forumList.value?.some((f) => f.isNews);

  courseProgress(client, id, (states, progress, cmid) => {
    showProgress(progress);
    for (const [key, draw] of cmid ? [[cmid, marks.get(cmid)]] : marks) draw?.(states.get(key), progress);
  }).catch(() => {});

  return page(course?.name || "Course",
    h("p", { class: "actions" },
      h("a", { class: "tap", href: "#/courses" }, "All courses"),
      news ? h("a", { class: "tap", href: `#/announcements?course=${id}` }, "Announcements") : null,
      forumIds.size ? h("a", { class: "tap", href: `#/forums/${id}` }, `Forums (${forumIds.size})`) : null,
      moodleLink(course?.url, course?.name)),
    progressLine,
    folds.length === 0
      ? empty("This course has nothing to show yet.")
      : [
        h("p", { class: "actions" },
          h("button", { type: "button", onclick: () => setAll(true) }, "Expand all"),
          h("button", { type: "button", onclick: () => setAll(false) }, "Collapse all"),
          h("span", { class: "muted" }, count(folds.length, "section"))),
        folds,
      ]);
}
