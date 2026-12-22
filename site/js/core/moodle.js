// The only door to Moodle. Every request with a token goes through here.
import { MoodleError } from "./errors.js";

// A function that isn't on one of these two lists cannot be called, whatever
// the rest of the code asks for. These only read.
export const READ_FUNCTIONS = new Set([
  "core_webservice_get_site_info",
  "core_enrol_get_users_courses",
  "core_course_get_categories",
  "core_course_get_contents",
  "core_completion_get_activities_completion_status",
  "core_calendar_get_action_events_by_timesort",
  "core_calendar_get_calendar_events",
  "core_calendar_get_calendar_export_token",
  "core_message_get_conversation_messages",
  "core_message_get_conversations",
  "core_user_get_user_preferences",
  "gradereport_user_get_grade_items",
  "message_popup_get_popup_notifications",
  "mod_assign_get_assignments",
  "mod_assign_get_submission_status",
  "mod_choice_get_choice_options",
  "mod_choice_get_choices_by_courses",
  "mod_data_get_databases_by_courses",
  "mod_forum_get_discussion_posts",
  "mod_forum_get_forum_discussions",
  "mod_forum_get_forums_by_courses",
  "mod_h5pactivity_get_h5pactivities_by_courses",
  "mod_lesson_get_lessons_by_courses",
  "mod_page_get_pages_by_courses",
  "mod_quiz_get_attempt_access_information",
  "mod_quiz_get_attempt_data",
  "mod_quiz_get_attempt_review",
  "mod_quiz_get_attempt_summary",
  "mod_quiz_get_quiz_access_information",
  "mod_quiz_get_quizzes_by_courses",
  "mod_quiz_get_user_attempts",
  "mod_quiz_get_user_best_grade",
  "mod_scorm_get_scorms_by_courses",
  "mod_wiki_get_wikis_by_courses",
  "mod_workshop_get_workshops_by_courses",
]);

// These change something in the student's Moodle account. They are reached
// only through write(), which data/actions.js calls when the student clicks.
export const WRITE_FUNCTIONS = new Set([
  "core_completion_update_activity_completion_status_manually",
  "core_course_set_favourite_courses",
  "core_message_mark_all_conversation_messages_as_read",
  "core_message_mark_all_notifications_as_read",
  "core_message_send_messages_to_conversation",
  "core_user_update_user_preferences",
  "mod_assign_save_submission",
  "mod_assign_submit_for_grading",
  "mod_choice_submit_choice_response",
  "mod_forum_add_discussion",
  "mod_forum_add_discussion_post",
  "mod_forum_set_subscription_state",
  "mod_quiz_process_attempt",
  "mod_quiz_save_attempt",
  "mod_quiz_start_attempt",
]);

const MAX_PARALLEL = 6;
const CACHE_MS = 5 * 60 * 1000;
const MAX_FILE_BYTES = 200 * 1024 * 1024;

// No cookies, no referrer, no disk cache. Redirects are refused because a
// redirected POST could carry the token or password to another host.
export const SAFE_REQUEST = Object.freeze({
  method: "POST",
  mode: "cors",
  credentials: "omit",
  redirect: "error",
  referrerPolicy: "no-referrer",
  cache: "no-store",
});

// {courseids: [1, 2], a: {b: true}} -> courseids[0]=1, courseids[1]=2, a[b]=1
// Moodle rejects "true"/"false", so booleans become 1/0 at every depth.
export function flatten(params, prefix = "", out = []) {
  for (const [key, value] of Object.entries(params)) {
    const name = prefix ? `${prefix}[${key}]` : key;
    if (value === null || value === undefined) continue;
    if (typeof value === "object") flatten(value, name, out);
    else out.push([name, value === true ? "1" : value === false ? "0" : String(value)]);
  }
  return out;
}

// URLSearchParams makes fetch send application/x-www-form-urlencoded, which
// needs no CORS preflight. Moodle doesn't answer preflights for its API.
export const postForm = (url, fields, options) => post(url, new URLSearchParams(fields), options);

async function post(url, body, { fetch: send = globalThis.fetch, timeout = 30000 } = {}) {
  let response;
  try {
    response = await send(url, {
      ...SAFE_REQUEST,
      body,
      signal: AbortSignal.timeout(timeout),
    });
  } catch (error) {
    // The original error can contain the URL, so it is dropped here.
    throw new MoodleError(error?.name === "TimeoutError" ? "timeout" : "network");
  }
  return response;
}

export async function readJson(response) {
  try {
    return await response.json();
  } catch {
    throw new MoodleError(response.ok ? "badresponse" : "network");
  }
}

// Turns a pluginfile address from Moodle's data into the web-service version,
// or throws. The token must never be sent to an address that fails this.
export function fileAddress(fileUrl, base) {
  let url, root;
  try {
    root = new URL(base);
    url = new URL(fileUrl, base + "/");
  } catch {
    throw new MoodleError("badfile");
  }
  const folder = root.pathname.replace(/\/+$/, "");
  if (url.origin !== root.origin || url.protocol !== "https:" || url.username || url.password) throw new MoodleError("badfile");
  if (!url.pathname.startsWith(folder + "/")) throw new MoodleError("badfile");
  const match = /^\/(?:webservice\/)?pluginfile\.php(\/.+)$/.exec(url.pathname.slice(folder.length));
  if (!match || /%2f|%5c|%00|%2e%2e/i.test(match[1])) throw new MoodleError("badfile");
  return `${root.origin}${folder}/webservice/pluginfile.php${match[1]}`;
}

export function createClient({ base, token, userid = null, fetch: send = (...args) => globalThis.fetch(...args) }) {
  const cache = new Map();
  const waiting = [];
  let active = 0;
  let closed = false;
  let turn = 0;

  async function slot(work) {
    if (active >= MAX_PARALLEL) await new Promise((go) => waiting.push({ go, turn }));
    else active++;
    try {
      return await work();
    } finally {
      // The page on screen goes before whatever an earlier page still wants.
      const first = waiting.findIndex((w) => w.turn === turn);
      const [next] = waiting.splice(Math.max(0, first), 1);
      if (next) next.go();
      else active--;
    }
  }

  async function request(name, params) {
    const fields = [...flatten(params), ["wstoken", token], ["wsfunction", name], ["moodlewsrestformat", "json"]];
    const response = await postForm(`${base}/webservice/rest/server.php`, fields, { fetch: send });
    const result = await readJson(response);
    if (result && typeof result === "object" && !Array.isArray(result) && "exception" in result) {
      throw new MoodleError(result.errorcode, result.message);
    }
    if (!response.ok) throw new MoodleError("network");
    return result;
  }

  function refuse(list, name, params) {
    if (closed) return new MoodleError("invalidtoken");
    if (!list.has(name) || ["wstoken", "wsfunction", "moodlewsrestformat"].some((key) => key in params)) return new MoodleError("blocked");
    return null;
  }

  return {
    base,
    userid,

    // Identical calls within five minutes share one answer, in memory only.
    call(name, params = {}) {
      const refusal = refuse(READ_FUNCTIONS, name, params);
      if (refusal) return Promise.reject(refusal);
      const key = JSON.stringify([name, params]);
      const hit = cache.get(key);
      if (hit && Date.now() - hit.at < CACHE_MS) return hit.promise;
      const promise = slot(() => request(name, params));
      cache.set(key, { at: Date.now(), promise });
      promise.catch(() => cache.get(key)?.promise === promise && cache.delete(key));
      return promise;
    },

    // Changes something in Moodle. Never shared, never repeated.
    async write(name, params = {}) {
      const refusal = refuse(WRITE_FUNCTIONS, name, params);
      if (refusal) throw refusal;
      try {
        return await slot(() => request(name, params));
      } catch (error) {
        // No answer doesn't mean it didn't happen.
        throw ["network", "timeout", "badresponse"].includes(error.code) ? new MoodleError("unsure") : error;
      } finally {
        cache.clear(); // pages must show what Moodle says now
      }
    },

    // Fetches a course file. Returns a Blob; see files.js for safe use.
    async file(fileUrl) {
      if (closed) throw new MoodleError("invalidtoken");
      const address = fileAddress(fileUrl, base);
      return slot(async () => {
        const response = await postForm(address, [["token", token]], { fetch: send, timeout: 120000 });
        if (!response.ok) throw new MoodleError("invalidrecord");
        if (Number(response.headers.get("content-length")) > MAX_FILE_BYTES) {
          await response.body?.cancel();
          throw new MoodleError("toolarge");
        }
        let blob;
        try {
          blob = await response.blob();
        } catch {
          throw new MoodleError("network");
        }
        // Moodle reports file errors as JSON with status 200.
        if (blob.size < 4096 && /json/i.test(response.headers.get("content-type") || "")) {
          let problem = null;
          try {
            problem = JSON.parse(await blob.text());
          } catch { /* a real file */ }
          if (problem?.errorcode && "error" in problem) throw new MoodleError(problem.errorcode);
        }
        return blob;
      });
    },

    // Puts files in a private drafts folder in Moodle, one request each.
    // Nothing is handed in until a later write() names the folder. Moodle
    // may clean up a name, so the stored names are returned.
    async upload(files) {
      if (closed) throw new MoodleError("invalidtoken");
      let id = 0;
      const names = [];
      for (const { name, blob } of files) {
        const body = new FormData();
        body.append("token", token);
        body.append("itemid", String(id));
        body.append("filepath", "/");
        body.append("file", blob, name);
        const [stored] = await slot(async () => {
          const response = await post(`${base}/webservice/upload.php`, body, { fetch: send, timeout: 600000 });
          const result = await readJson(response);
          if (!Array.isArray(result)) throw new MoodleError(result?.errorcode || "badresponse");
          return result;
        });
        if (stored?.errortype) throw new MoodleError(stored.errortype);
        if (!(Number(stored?.itemid) > 0) || !stored.filename) throw new MoodleError("badresponse");
        id = Number(stored.itemid);
        names.push(stored.filename);
      }
      if (!id) throw new MoodleError("badfile");
      return { id, names };
    },

    clear: () => cache.clear(),

    // After sign-out nothing may use this token again from this page.
    startPage() {
      turn++;
    },
    close() {
      closed = true;
      cache.clear();
      token = "";
    },
  };
}
