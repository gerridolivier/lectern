// The Moodle site itself: settings, the calendar address and what works here.
import { plain } from "../core/text.js";

export async function preferences(client) {
  const { preferences: list = [] } = await client.call("core_user_get_user_preferences");
  return list.map((p) => ({ name: String(p.name), value: String(p.value ?? "") }))
    .sort((a, b) => b.name.startsWith("message_") - a.name.startsWith("message_") || a.name.localeCompare(b.name));
}

// Anyone who has this address can read the calendar.
export async function calendarAddress(client) {
  const { token } = await client.call("core_calendar_get_calendar_export_token");
  const query = new URLSearchParams({ userid: client.userid, authtoken: token, preset_what: "all", preset_time: "recentupcoming" });
  return `${client.base}/calendar/export_execute.php?${query}`;
}

const NEEDS = [
  ["Courses", "core_course_get_contents"], ["Assignments", "mod_assign_get_assignments"],
  ["Handing in assignments", "mod_assign_save_submission"], ["Quizzes", "mod_quiz_start_attempt"],
  ["Marks", "gradereport_user_get_grade_items"], ["Forums", "mod_forum_get_discussion_posts"],
  ["Calendar", "core_calendar_get_calendar_events"], ["Notifications", "message_popup_get_popup_notifications"],
  ["Messages", "core_message_get_conversations"], ["Marking things as done", "core_completion_update_activity_completion_status_manually"],
];

export async function checkConnection(client) {
  client.clear();
  const started = Date.now();
  const info = await client.call("core_webservice_get_site_info");
  const offered = new Set((info.functions ?? []).map((f) => f.name));
  return {
    milliseconds: Date.now() - started,
    release: plain(info.release).slice(0, 60),
    features: NEEDS.map(([name, fn]) => ({ name, works: offered.has(fn) && !(name === "Messages" && Number(info.messaging) === 0) })),
  };
}
