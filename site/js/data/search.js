// Search over course pages and assignment instructions. Moodle's own search is
// often switched off, so this looks through what the course pages say. It
// can't see inside files, forums or announcements.
import { isSignedOutError } from "../core/errors.js";
import { plain } from "../core/text.js";
import { courseContents, listCourses, settle } from "./courses.js";

const LIMIT = 50;

// Terms match the start of a word: "phys" finds "PHYS101", "1" doesn't find "2016".
export const termPattern = (terms) =>
  new RegExp(`(?<![\\p{L}\\p{N}_])(${terms.map((t) => t.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&")).join("|")})`, "giu");

export const termsOf = (query) => [...new Set(String(query ?? "").slice(0, 200).toLowerCase().split(/\s+/).filter(Boolean))].slice(0, 10);

function snippet(text, pattern) {
  const at = Math.max(0, text.search(pattern));
  const from = Math.max(0, at - 60);
  return `${from ? "…" : ""}${text.slice(from, from + 220)}${text.length > from + 220 ? "…" : ""}`;
}

export async function search(client, query, { courseId = null } = {}) {
  const terms = termsOf(query);
  if (!terms.length) return { items: [], total: 0, problems: [] };
  const patterns = terms.map((t) => termPattern([t]));
  const courses = (await listCourses(client)).filter((c) => courseId === null || c.id === courseId);
  const hits = [];
  const problems = [];

  const add = (course, type, name, html, href) => {
    const body = plain(html);
    const all = `${name}\n${body}`;
    const counts = patterns.map((p) => (all.match(p) ?? []).length);
    if (counts.includes(0)) return;
    const inName = patterns.filter((p) => name.search(p) >= 0).length;
    hits.push({ courseName: course.name, type, name, snippet: body ? snippet(body, termPattern(terms)) : "", href,
      score: inName * 10 + Math.min(9, counts.reduce((a, b) => a + b, 0)) });
  };

  const [contents, briefs] = await Promise.all([
    settle(courses, (c) => courseContents(client, c.id), { tolerant: true }),
    client.call("mod_assign_get_assignments", { courseids: courses.map((c) => c.id) }).catch((error) => {
      if (isSignedOutError(error)) throw error;
      problems.push("Couldn't search the instructions of your assignments.");
      return {};
    }),
  ]);
  const intros = new Map((briefs.courses ?? []).flatMap((c) => c.assignments ?? []).map((a) => [a.cmid, a.intro || ""]));

  courses.forEach((course, i) => {
    const page = `#/course/${course.id}`;
    add(course, "Course", course.name, course.shortname, page);
    if (contents[i].status === "rejected") {
      problems.push(`Couldn't search ${course.name}.`);
      return;
    }
    for (const section of contents[i].value) {
      add(course, "Section", section.name || "Section", section.summaryHtml, `${page}?section=${section.id}`);
      for (const m of section.modules) {
        add(course, m.typeName, m.name, `${m.descriptionHtml} ${intros.get(m.cmid) ?? ""}`,
          m.type === "assign" && m.available ? `#/assignment/${m.cmid}` : `${page}?item=${m.cmid}`);
        for (const file of m.files) if (file.name !== m.name) add(course, "File", file.name, m.name, `${page}?item=${m.cmid}`);
      }
    }
  });
  hits.sort((a, b) => b.score - a.score);
  return { items: hits.slice(0, LIMIT), total: hits.length, problems };
}
