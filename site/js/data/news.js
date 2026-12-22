// Course announcements and the student's notifications.
import { epoch, plain } from "../core/text.js";
import { moodleUrl, listCourses, settle } from "./courses.js";

const newestFirst = (a, b) => (b.time ?? 0) - (a.time ?? 0);

// `update(items)` gets the announcements so far, after each course.
export async function announcements(client, { courseId = null, perCourse = 10, update } = {}) {
  const courses = await listCourses(client);
  const courseNames = new Map(courses.map((c) => [c.id, c.name]));
  const courseids = courseId === null ? courses.map((c) => c.id) : [courseId];
  if (!courseids.length) return { items: [], problems: [] };

  const forums = (await client.call("mod_forum_get_forums_by_courses", { courseids })).filter((f) => f.type === "news");
  const problems = [];
  const items = [];
  const add = (forum, result) => {
    const courseName = courseNames.get(forum.course) || "";
    if (result.status === "rejected") {
      problems.push(`Couldn't load announcements for ${courseName || "one of your courses"}.`);
      return;
    }
    const posts = (result.value.discussions ?? []).map((d) => ({
      id: d.discussion,
      courseId: forum.course,
      courseName,
      title: plain(d.name || d.subject),
      author: plain(d.userfullname),
      time: epoch(d.created) ?? epoch(d.timemodified),
      messageHtml: d.message || "",
      url: `${client.base}/mod/forum/discuss.php?d=${d.discussion}`,
    }));
    items.push(...posts.sort(newestFirst).slice(0, perCourse));
    update?.([...items].sort(newestFirst));
  };
  await settle(forums, (f) => client.call("mod_forum_get_forum_discussions", { forumid: f.id }), { each: (result, i) => add(forums[i], result) });
  return { items: items.sort(newestFirst), problems };
}

export async function notifications(client, { limit = 50 } = {}) {
  const data = await client.call("message_popup_get_popup_notifications", { useridto: client.userid, limit });
  return (data.notifications ?? [])
    .map((n) => ({
      id: n.id,
      title: plain(n.subject),
      bodyHtml: n.fullmessagehtml || n.fullmessage || "",
      time: epoch(n.timecreated),
      read: Boolean(n.read),
      url: moodleUrl(client, n.contexturl),
    }))
    .sort(newestFirst);
}
