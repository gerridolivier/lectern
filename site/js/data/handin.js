// Handing in an assignment. Saving a submission in Moodle replaces the whole
// thing: text that isn't sent is blanked, and files that aren't in the new
// set are deleted. So Lectern always sends everything, and refuses whatever
// it can't send back unchanged.
import { showable } from "../core/errors.js";
import { epoch, htmlToText, plain, textToHtml, withoutTricks } from "../core/text.js";
import { httpUrl } from "./courses.js";

const setting = (a, plugin, name) =>
  a.configs?.find((c) => c.subtype === "assignsubmission" && c.plugin === plugin && c.name === name)?.value;

// What the student can hand in here, or `elsewhere`: why it must be Moodle.
export function submissionForm(client, a, data) {
  const last = data?.lastattempt;
  if (!last || Number(a.nosubmissions) === 1) return null;
  const submission = (Number(a.teamsubmission) ? last.teamsubmission : last.submission) ?? {};
  const kinds = [...new Set((a.configs ?? [])
    .filter((c) => c.subtype === "assignsubmission" && c.name === "enabled" && String(c.value) === "1").map((c) => c.plugin))];
  const plugin = (type) => submission.plugins?.find((p) => p.type === type);
  const written = plugin("onlinetext")?.editorfields?.find((f) => f.name === "onlinetext");
  const stored = (plugin("file")?.fileareas ?? []).flatMap((area) => area.files ?? []).filter((f) => httpUrl(f.fileurl));
  const text = kinds.includes("onlinetext") ? (written?.text && Number(written.format ?? 1) !== 1 ? null : htmlToText(written?.text)) : null;

  let elsewhere = null;
  if (kinds.some((kind) => !["file", "onlinetext", "comments"].includes(kind))) elsewhere = "This assignment asks for something Lectern can't hand in.";
  else if (Number(a.timelimit) > 0) elsewhere = "This assignment has a time limit, which only starts properly in Moodle.";
  else if (kinds.includes("onlinetext") && text === null) elsewhere = "Your answer has formatting that Lectern would lose.";
  else if (stored.some((f) => (f.filepath || "/") !== "/")) elsewhere = "Your files are in folders, which Lectern would lose.";

  return {
    assignmentId: a.id,
    canEdit: last.canedit === true && last.locked !== true,
    // Moodle keeps a draft until the student hands it in, or takes each save
    // as handed in.
    drafts: Number(a.submissiondrafts) === 1,
    canSubmit: last.cansubmit === true,
    status: submission.status || "new",
    version: epoch(submission.timemodified),
    team: Number(a.teamsubmission) === 1,
    statement: Number(a.requiresubmissionstatement) === 1 ? plain(a.submissionstatement) || "This is my own work, except where I have credited others." : null,
    elsewhere,
    text,
    wordLimit: String(setting(a, "onlinetext", "wordlimitenabled")) === "1" ? Number(setting(a, "onlinetext", "wordlimit")) || null : null,
    takesFiles: kinds.includes("file"),
    maxFiles: Number(setting(a, "file", "maxfilesubmissions")) || 1,
    maxBytes: Number(setting(a, "file", "maxsubmissionsizebytes")) || null,
    fileTypes: String(setting(a, "file", "filetypeslist") || "").trim(),
    files: stored.map((f) => ({ name: withoutTricks(f.filename), stored: f.filename, url: f.fileurl, size: Number(f.filesize) || 0, mimetype: f.mimetype || "" })),
  };
}

const extension = (name) => (/\.[^.]+$/.exec(name)?.[0] ?? "").toLowerCase();

// Moodle silently leaves out files it doesn't like, so check them first.
// `files` are {name, size}. Returns a sentence, or null when all is well.
export function fileProblem(form, files) {
  if (files.length > form.maxFiles) return form.maxFiles === 1 ? "Only one file is allowed here." : `Only ${form.maxFiles} files are allowed here.`;
  const seen = new Set();
  const types = form.fileTypes.toLowerCase().split(/[\s,;]+/).filter(Boolean);
  // Groups such as "document" are Moodle's own; only it knows what's in them.
  const endings = types.length && types.every((t) => t.startsWith(".")) ? types : null;
  for (const { name, size, url } of files) {
    if (seen.has(name)) return `Two files are called ${name}. Rename one first.`;
    seen.add(name);
    if (size === 0 && !url) return `${name} is empty.`;
    if (form.maxBytes && size > form.maxBytes) return `${name} is too large for this assignment.`;
    if (endings && !endings.includes(extension(name))) return `${name} isn't a type this assignment takes (${endings.join(", ")}).`;
  }
  return null;
}

const typed = (submission) => submission.plugins?.find((p) => p.type === "onlinetext")?.editorfields?.find((f) => f.name === "onlinetext")?.text;

async function current(client, assignmentId) {
  client.clear();
  const data = await client.call("mod_assign_get_submission_status", { assignid: assignmentId });
  const last = data.lastattempt ?? {};
  return last.teamsubmission ?? last.submission ?? {};
}

function refused(warnings) {
  if (!Array.isArray(warnings) || !warnings.length) return;
  const reason = plain(warnings[0].message || "").slice(0, 200);
  throw showable(reason && !/user id:/i.test(reason) ? `Moodle didn't accept it: ${reason}` : "Moodle didn't accept it. Check the assignment in Moodle.");
}

async function unchanged(client, form) {
  const now = await current(client, form.assignmentId);
  if (epoch(now.timemodified) !== form.version || (now.status || "new") !== form.status) {
    throw showable("Your submission changed somewhere else since you opened this page. Reload the page first.");
  }
}

// `keep` are files already handed in, `add` are new File objects.
export async function saveSubmission(client, form, { text, keep = [], add = [], agreed = false }) {
  const chosen = [...keep, ...add];
  const problem = fileProblem(form, chosen);
  if (problem) throw showable(problem);
  const words = String(text ?? "").trim();
  if (!words && !chosen.length) throw showable("There is nothing to save yet.");
  if (form.files.length && !chosen.length) throw showable("Lectern can't remove your last file. Do that in Moodle.");
  if (form.wordLimit && words.split(/\s+/).length > form.wordLimit) throw showable(`Your answer is over the limit of ${form.wordLimit} words.`);
  if (form.statement && !form.drafts && !agreed) throw showable("Agree to the statement first.");

  await unchanged(client, form);

  const plugindata = {};
  if (form.text !== null) plugindata.onlinetext_editor = { text: textToHtml(words), format: 1, itemid: 0 };
  const filesChanged = add.length > 0 || keep.length !== form.files.length;
  let sent = null;
  if (form.takesFiles && filesChanged) {
    const parts = [];
    // Files that stay are fetched and sent again, because the new set
    // replaces the old one.
    for (const file of keep) {
      const blob = await client.file(file.url);
      if (file.size && blob.size !== file.size) throw showable(`Couldn't load ${file.name} in full, so nothing was changed. Try again.`);
      parts.push({ name: file.stored, blob });
    }
    for (const file of add) parts.push({ name: file.name, blob: file });
    const draft = await client.upload(parts);
    plugindata.files_filemanager = draft.id;
    sent = draft.names;
    await unchanged(client, form); // uploading can take minutes
  }
  refused(await client.write("mod_assign_save_submission", { assignmentid: form.assignmentId, plugindata }));

  const now = await current(client, form.assignmentId);
  if (sent) {
    const kept = new Set((now.plugins?.find((p) => p.type === "file")?.fileareas ?? []).flatMap((area) => (area.files ?? []).map((f) => f.filename)));
    const missing = sent.filter((name) => !kept.has(name));
    if (missing.length || kept.size !== sent.length) {
      throw showable(missing.length ? `Moodle left out ${missing.map(withoutTricks).join(", ")}. Check your submission in Moodle.` : "Moodle's list of files isn't what Lectern sent. Check your submission in Moodle.");
    }
  }
  if (form.text !== null && htmlToText(typed(now)) !== htmlToText(textToHtml(words))) {
    throw showable("Moodle's copy of your answer isn't what Lectern sent. Check your submission in Moodle.");
  }
  const expected = form.drafts ? "draft" : "submitted";
  if (now.status !== expected) throw showable("Moodle didn't confirm the save. Check your submission in Moodle.");
}

// After this the student usually can't change anything.
export async function handIn(client, form, { agreed = false } = {}) {
  if (form.statement && !agreed) throw showable("Agree to the statement first.");
  await unchanged(client, form);
  refused(await client.write("mod_assign_submit_for_grading", { assignmentid: form.assignmentId, acceptsubmissionstatement: agreed }));
  if ((await current(client, form.assignmentId)).status !== "submitted") throw showable("Moodle didn't confirm that it was handed in. Check in Moodle.");
}
