// Everything that changes something in Moodle. Views call these from a click
// or a form, never while a page loads. Nothing here is retried: a second
// attempt could post twice.
import { showable } from "../core/errors.js";
import { textToHtml } from "../core/text.js";

const needText = (value, message) => {
  const text = String(value ?? "").trim();
  if (!text) throw showable(message);
  return text;
};

export const starCourse = (client, courseId, starred) =>
  client.write("core_course_set_favourite_courses", { courses: [{ id: courseId, favourite: starred }] });

export async function markDone(client, cmid, done) {
  const result = await client.write("core_completion_update_activity_completion_status_manually", { cmid, completed: done });
  if (result?.status !== true) throw showable("Moodle didn't change that. Try again in Moodle.");
}

export async function vote(client, { instance, optionIds }) {
  if (!optionIds.length) throw showable("Choose an answer first.");
  // Option ids are shared by every poll on the site, so an old page could
  // name an option from another poll. Check them against this one first.
  client.clear();
  const { options = [] } = await client.call("mod_choice_get_choice_options", { choiceid: instance });
  const open = new Set(options.filter((o) => !o.disabled).map((o) => o.id));
  if (!optionIds.every((id) => open.has(id))) throw showable("That answer isn't open any more. Reload the page.");
  await client.write("mod_choice_submit_choice_response", { choiceid: instance, responses: optionIds });
}

export async function reply(client, { postId, subject, text }) {
  const message = textToHtml(needText(text, "Write something first."));
  const title = /^re:/i.test(subject) ? subject : `Re: ${subject}`;
  await client.write("mod_forum_add_discussion_post", { postid: postId, subject: title.slice(0, 255), message, messageformat: 1 });
}

// Returns the new discussion's id.
export async function startDiscussion(client, { forumId, subject, text }) {
  const title = needText(subject, "Give it a subject first.").slice(0, 255);
  const message = textToHtml(needText(text, "Write something first."));
  const result = await client.write("mod_forum_add_discussion", { forumid: forumId, subject: title, message });
  if (!result?.discussionid) throw showable("Moodle didn't create that discussion. Check the forum before trying again.");
  return result.discussionid;
}

// Returns whether the discussion is muted now, or null if Moodle didn't say.
export async function muteDiscussion(client, { forumId, discussionId, muted }) {
  const result = await client.write("mod_forum_set_subscription_state", { forumid: forumId, discussionid: discussionId, targetstate: !muted });
  const subscribed = result?.userstate?.subscribed;
  return typeof subscribed === "boolean" ? !subscribed : null;
}

export const readAllNotifications = (client) =>
  client.write("core_message_mark_all_notifications_as_read", { useridto: client.userid });

export const readConversation = (client, id) =>
  client.write("core_message_mark_all_conversation_messages_as_read", { userid: client.userid, conversationid: id });

export async function sendMessage(client, { conversationId, text }) {
  const message = needText(text, "Write something first.");
  // Format 2 is plain text: what the student typed is what arrives.
  const sent = await client.write("core_message_send_messages_to_conversation",
    { conversationid: conversationId, messages: [{ text: message, textformat: 2 }] });
  if (!Array.isArray(sent) || !sent[0]?.id) throw showable("Moodle didn't confirm that message. Check the conversation before trying again.");
}

// Moodle silently ignores settings it doesn't let you change, so read it back.
export async function savePreference(client, name, value) {
  await client.write("core_user_update_user_preferences", { userid: client.userid, preferences: [{ type: name, value }] });
  const { preferences = [] } = await client.call("core_user_get_user_preferences", { name });
  if (String(preferences.find((p) => p.name === name)?.value ?? "") !== value) throw showable("Moodle didn't keep that change.");
}
