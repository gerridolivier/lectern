// Calendar events between two times.
import { epoch, plain } from "../core/text.js";
import { moodleUrl, listCourses } from "./courses.js";

export async function events(client, { start, end }) {
  const courses = await listCourses(client);
  const courseNames = new Map(courses.map((c) => [c.id, c.name]));
  const data = await client.call("core_calendar_get_calendar_events", {
    events: { courseids: courses.map((c) => c.id) },
    options: { timestart: Math.floor(start), timeend: Math.floor(end), userevents: true, siteevents: true },
  });
  // Reversed so that the first copy of a repeated event wins.
  const unique = new Map([...(data.events ?? [])].reverse().map((e) => [e.id, e]));
  return [...unique.values()]
    .map((e) => ({
      id: e.id,
      name: plain(e.name),
      start: epoch(e.timestart),
      duration: Math.min(Math.max(Number(e.timeduration) || 0, 0), 366 * 86400),
      courseId: e.courseid || null,
      courseName: courseNames.get(e.courseid) || "",
      kind: e.modulename || e.eventtype || "",
      descriptionHtml: e.description || "",
      url: moodleUrl(client, e.url),
    }))
    .sort((a, b) => (a.start ?? 0) - (b.start ?? 0));
}
