import { h } from "../core/dom.js";
import { showable } from "../core/errors.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { assignment } from "../data/work.js";
import { fileList } from "./files.js";
import { handinCard } from "./handin.js";
import { courseLink, fact, facts, markText, moodleLink, page, stateChip, when } from "./parts.js";

export const title = "Assignment";

export async function render(ctx) {
  const { client, params } = ctx;
  const cmid = positiveInt(params[0]);
  const a = cmid && await assignment(client, cmid);
  if (!a) throw showable("That assignment isn't in any of your courses.");
  const mark = markText(a);
  return page(a.name,
    h("p", { class: "actions" }, h("a", { class: "tap", href: "#/assignments" }, "All assignments"), courseLink(a.courseId, a.courseName), moodleLink(a.url, a.name)),
    h("section", { class: "card" },
      h("p", { class: "meta" }, stateChip(a.state)),
      facts(
        fact("Opens", a.opens && when(a.opens)),
        fact("Due", a.due ? when(a.due) : "No due date"),
        fact("Your extension", a.extension && when(a.extension)),
        fact("Cut-off", a.cutoff && when(a.cutoff)),
        fact("Handed in", a.submittedAt && when(a.submittedAt)),
        fact("Mark", mark))),
    h("section", { class: "card" }, h("h2", {}, "Instructions"),
      a.introHtml ? renderMoodle(a.introHtml, client) : null,
      a.activityHtml ? renderMoodle(a.activityHtml, client) : null,
      a.introHtml || a.activityHtml || a.files.length ? null : h("p", { class: "muted" }, "The lecturer hasn't added any instructions here."),
      fileList(client, a.files)),
    handinCard(ctx, a),
    a.feedbackHtml ? h("section", { class: "card" }, h("h2", {}, "Feedback"), renderMoodle(a.feedbackHtml, client)) : null);
}
