// Courses and their contents, plus the small helpers the other data files share.
import { isSignedOutError } from "../core/errors.js";
import { epoch, plain, withoutTricks } from "../core/text.js";

// Only web addresses survive; anything else from Moodle becomes "".
export const httpUrl = (value) => (/^https?:\/\//i.test(String(value ?? "")) ? String(value) : "");

// For "Open in Moodle" links: a notification can carry any address, so only
// the student's own Moodle counts.
export const moodleUrl = (client, value) => (String(value ?? "").startsWith(client.base + "/") ? String(value) : "");

// Moodle shows "-" where there is nothing to show.
export function gradeString(value) {
  const text = plain(value);
  return text === "-" ? "" : text;
}

// Soonest first, items without a date last.
export const byDue = (a, b) => (a.due ?? Infinity) - (b.due ?? Infinity) || a.name.localeCompare(b.name);

// Runs one call per item. An expired sign-in always throws; so does a total
// failure, unless the caller can still show something useful (tolerant).
// `each(result, index)` hears about every answer as soon as it arrives.
export async function settle(items, call, { tolerant = false, each = null } = {}) {
  const results = await Promise.all(items.map(async (item, i) => {
    const [result] = await Promise.allSettled([call(item)]);
    if (!isSignedOutError(result.reason)) each?.(result, i);
    return result;
  }));
  const failed = results.filter((r) => r.status === "rejected");
  const fatal = failed.find((r) => isSignedOutError(r.reason))
    ?? (!tolerant && items.length && failed.length === items.length ? failed[0] : null);
  if (fatal) throw fatal.reason;
  return results;
}

export async function listCourses(client) {
  const courses = await client.call("core_enrol_get_users_courses", { userid: client.userid });
  return courses
    .map((c) => ({
      id: c.id,
      shortname: plain(c.shortname),
      name: plain(c.fullname),
      visible: c.visible !== 0 && c.visible !== false,
      starred: Boolean(Number(c.isfavourite ?? 0)),
      lastAccess: epoch(c.lastaccess),
      categoryId: Number(c.category) || null,
      url: `${client.base}/course/view.php?id=${c.id}`,
    }))
    .sort((a, b) => b.starred - a.starred || (b.lastAccess ?? 0) - (a.lastAccess ?? 0) || a.name.localeCompare(b.name));
}

// Category id -> {name, order}. Optional: some sites don't share them.
export async function categories(client, courses) {
  const ids = [...new Set(courses.map((c) => c.categoryId).filter(Boolean))];
  if (!ids.length) return new Map();
  try {
    const list = await client.call("core_course_get_categories", { criteria: [{ key: "ids", value: ids.join(",") }], addsubcategories: false });
    return new Map(list.map((c) => [c.id, { name: plain(c.name), order: Number(c.sortorder) || 0 }]));
  } catch (error) {
    if (isSignedOutError(error)) throw error;
    return new Map();
  }
}

const TYPE_NAMES = {
  assign: "Assignment", book: "Book", chat: "Chat", choice: "Poll", data: "Database",
  feedback: "Feedback", folder: "Folder", forum: "Forum", glossary: "Glossary",
  h5pactivity: "Interactive activity", label: "Text", lesson: "Lesson", lti: "External tool",
  page: "Page", quiz: "Quiz", resource: "File", scorm: "Learning package", survey: "Survey",
  url: "Link", wiki: "Wiki", workshop: "Workshop",
};

function toModule(client, m) {
  const contents = (m.contents ?? []).filter((f) => httpUrl(f.fileurl));
  // A page or book arrives as web files that only make sense when opened.
  const isText = m.modname === "page" || m.modname === "book";
  return {
    cmid: m.id,
    instance: m.instance ?? null,
    name: plain(m.name),
    type: String(m.modname ?? ""),
    typeName: Object.hasOwn(TYPE_NAMES, m.modname) ? TYPE_NAMES[m.modname] : plain(m.modplural) || String(m.modname ?? ""),
    url: moodleUrl(client, m.url),
    available: m.uservisible !== false,
    descriptionHtml: m.description || "",
    link: m.modname === "url" ? contents.find((f) => f.type === "url")?.fileurl ?? "" : "",
    chapters: m.modname !== "book" ? [] : contents
      .filter((f) => f.type === "file" && f.filename === "index.html")
      .map((f) => ({ name: plain(f.content) || "Chapter", url: f.fileurl })),
    files: contents
      .filter((f) => f.type === "file" && !isText)
      .map((f) => ({ name: withoutTricks(f.filename), url: f.fileurl, size: Number(f.filesize) || 0, mimetype: f.mimetype || "" })),
  };
}

export async function courseContents(client, courseId) {
  const sections = await client.call("core_course_get_contents", { courseid: courseId });
  return sections
    .map((s) => ({
      hidden: s.uservisible === false,
      id: s.id,
      name: plain(s.name),
      summaryHtml: s.summary || "",
      modules: (s.modules ?? []).filter((m) => !m.deletioninprogress).map((m) => toModule(client, m)),
    }))
    .filter((s) => !(s.hidden && !s.modules.length && !s.summaryHtml))
    .map(({ hidden, ...section }) => section);
}
