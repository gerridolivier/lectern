// Forums, their discussions and the posts in them. A discussion's `id` in
// Moodle's list is its first post; `discussion` is the id other calls want.
import { epoch, plain } from "../core/text.js";
import { listCourses } from "./courses.js";

const toForum = (client, f) => ({
  id: f.id,
  cmid: f.cmid,
  courseId: f.course,
  name: plain(f.name),
  isNews: f.type === "news",
  introHtml: f.intro || "",
  count: Number(f.numdiscussions) || 0,
  canStart: f.cancreatediscussions === true,
  url: `${client.base}/mod/forum/view.php?id=${f.cmid}`,
});

export const forums = async (client, courseId) =>
  (await client.call("mod_forum_get_forums_by_courses", { courseids: [courseId] })).map((f) => toForum(client, f));

export async function forum(client, forumId) {
  const courses = await listCourses(client);
  const [all, { discussions = [] }] = await Promise.all([
    client.call("mod_forum_get_forums_by_courses", { courseids: courses.map((c) => c.id) }),
    client.call("mod_forum_get_forum_discussions", { forumid: forumId }),
  ]);
  const found = all.find((f) => f.id === forumId);
  return {
    forum: found ? toForum(client, found) : null,
    discussions: discussions.map((d) => ({
      id: d.discussion,
      title: plain(d.name || d.subject),
      author: plain(d.userfullname),
      time: epoch(d.timemodified) ?? epoch(d.created),
      replies: Number(d.numreplies) || 0,
      pinned: Boolean(d.pinned),
      locked: Boolean(d.locked),
      canReply: d.canreply !== false,
    })),
  };
}

export async function discussion(client, id) {
  const { posts = [], forumid = null } = await client.call("mod_forum_get_discussion_posts", { discussionid: id });
  const authors = new Map(posts.map((p) => [p.id, plain(p.author?.fullname)]));
  return {
    forumId: forumid || null,
    url: `${client.base}/mod/forum/discuss.php?d=${id}`,
    posts: posts
      .filter((p) => !p.isdeleted)
      .map((p) => ({
        id: p.id,
        isFirst: !p.parentid,
        subject: plain(p.subject),
        author: authors.get(p.id) || "",
        replyTo: p.parentid ? authors.get(p.parentid) || "" : "",
        time: epoch(p.timecreated),
        messageHtml: p.message || "",
        canReply: p.capabilities?.reply !== false,
      }))
      .sort((a, b) => b.isFirst - a.isFirst || (a.time ?? 0) - (b.time ?? 0)),
  };
}
