// The part of an assignment page where the student hands in their work.
import { h } from "../core/dom.js";
import { fileProblem, handIn, saveSubmission } from "../data/handin.js";
import { fileList, fileSize } from "./files.js";
import { actionButton, count, moodleLink } from "./parts.js";

function agreement(statement) {
  const box = h("input", { type: "checkbox" });
  return { box, node: statement && h("label", { class: "check" }, box, h("span", {}, statement)) };
}

function editor(client, form, refresh) {
  let keep = [...form.files];
  let add = [];
  const text = form.text === null ? null : h("textarea", { rows: 10 });
  if (text) text.value = form.text;
  const list = h("ul", { class: "rows" });
  const problem = h("p", { class: "form-status", role: "alert" });
  const draw = () => {
    const row = (file, note, remove) => h("li", { class: "row" }, h("span", {}, file.name, " ", h("span", { class: "muted" }, `${fileSize(file.size)}, ${note}`)),
      h("button", { type: "button", "aria-label": `Remove ${file.name}`, onclick: () => { remove(); draw(); } }, "Remove"));
    list.replaceChildren(
      ...keep.map((f) => row(f, "in Moodle", () => { keep = keep.filter((x) => x !== f); })),
      ...add.map((f) => row(f, "new", () => { add = add.filter((x) => x !== f); })));
    problem.textContent = fileProblem(form, [...keep, ...add]) || "";
  };
  const picker = h("input", { type: "file", multiple: form.maxFiles > 1, onchange: () => {
    add = [...add, ...picker.files];
    picker.value = "";
    draw();
  } });
  draw();
  // Without drafts, saving is handing in, so the statement belongs here.
  const { box, node } = agreement(form.drafts ? null : form.statement);
  const label = form.drafts ? "Save draft" : form.status === "submitted" ? "Save changes" : "Hand in";
  return h("div", { class: "handin" },
    text ? h("label", { class: "field" }, h("span", { class: "field-label" }, "Your answer"), text) : null,
    form.wordLimit ? h("p", { class: "muted" }, `At most ${form.wordLimit} words.`) : null,
    form.takesFiles ? [
      list,
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Add files"), picker),
      h("p", { class: "muted" }, `Up to ${count(form.maxFiles, "file")}`, form.maxBytes ? `, ${fileSize(form.maxBytes)} each` : "", form.fileTypes ? `. Accepted: ${form.fileTypes}` : "", "."),
      problem] : null,
    node,
    form.drafts ? h("p", { class: "muted" }, "A draft isn't handed in yet.") : h("p", { class: "muted" }, "This hands in your work straight away."),
    actionButton(label, "Sending to Moodle…", async () => {
      await saveSubmission(client, form, { text: text?.value, keep, add, agreed: box.checked });
      refresh();
    }, { primary: true }));
}

function finalStep(client, form, refresh) {
  const { box, node } = agreement(form.statement);
  const area = h("div", { class: "confirm" });
  const ask = () => area.replaceChildren(h("button", { type: "button", class: "primary", onclick: () => {
    area.replaceChildren(
      h("p", {}, h("strong", {}, "Hand in for marking?"), " You probably can't change it after this."),
      node ?? "",
      h("p", { class: "actions" },
        actionButton("Yes, hand it in", "Handing in…", async () => { await handIn(client, form, { agreed: box.checked }); refresh(); }, { primary: true }),
        h("button", { type: "button", onclick: ask }, "Not yet")));
    area.querySelector("button").focus();
  } }, "Hand in for marking"));
  ask();
  return h("div", {}, h("h3", {}, "Ready?"), h("p", { class: "muted" }, "This sends the draft saved in Moodle, not changes you haven't saved."), area);
}

export function handinCard({ client, refresh }, a) {
  const form = a.form;
  if (!form || (!form.canEdit && !form.files.length && !form.text && !form.canSubmit)) return null;
  const parts = [];
  if (form.team) parts.push(h("p", {}, "This is a group assignment. What you save here replaces your group's work."));
  if (form.elsewhere) parts.push(h("p", {}, form.elsewhere, " ", h("a", { href: a.url }, "Hand it in on Moodle"), "."));
  else if (form.canEdit) parts.push(editor(client, form, refresh));
  else {
    if (form.text) parts.push(h("p", { class: "typed" }, form.text));
    parts.push(fileList(client, form.files));
  }
  if (!form.elsewhere && form.canSubmit && form.drafts && form.status === "draft") parts.push(finalStep(client, form, refresh));
  return h("section", { class: "card" }, h("h2", {}, "Your work"), parts);
}
