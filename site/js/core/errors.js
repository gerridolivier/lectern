// The only place that turns a failure into words. Nothing here may include a
// request body, a URL with a query, or a token.

export class MoodleError extends Error {
  constructor(code, message = "") {
    super(message || code);
    this.name = "MoodleError";
    this.code = String(code || "unknown").toLowerCase();
  }
}

const EXPIRED = new Set(["invalidtoken", "invalidtokenexception", "usernotloggedin"]);
export const isSignedOutError = (error) => error instanceof MoodleError && EXPIRED.has(error.code);

const SENTENCES = {
  network: "Couldn't reach your Moodle. Check your connection. If it keeps happening, your Moodle may block access from websites.",
  timeout: "Your Moodle took too long to answer. Try again in a moment.",
  badresponse: "Your Moodle sent something Lectern couldn't read. Try again in a moment.",
  blocked: "Lectern refused a request that isn't on its list.",
  unsure: "Lectern couldn't tell whether that reached Moodle. Check in Moodle before trying again.",
  badfile: "That file isn't stored on your Moodle, so Lectern won't open it.",
  toolarge: "That file is too large to open here. Open it in Moodle instead.",
  invalidtoken: "Your Moodle sign-in has expired. Sign in again.",
  invalidtokenexception: "Your Moodle sign-in has expired. Sign in again.",
  usernotloggedin: "Your Moodle sign-in has expired. Sign in again.",
  invalidlogin: "Moodle didn't accept that username and password.",
  servicenotavailable: "Your Moodle has its mobile app service turned off, and Lectern needs it.",
  enablewsdescription: "Your Moodle has its mobile app service turned off, and Lectern needs it.",
  sitemaintenance: "Your Moodle is down for maintenance.",
  passwordisexpired: "Your Moodle password has expired. Change it in Moodle first.",
  restoredaccountresetpassword: "Moodle needs you to reset your password first.",
  usernotconfirmed: "Your Moodle account hasn't been confirmed yet. Check your email.",
  forcepasswordchangenotice: "Moodle needs you to change your password first.",
  sitepolicynotagreed: "Moodle needs you to accept its site policy first. Open Moodle, accept it, then come back.",
  requireloginerror: "You don't have access to that on this Moodle.",
  nopermissions: "Moodle says you're not allowed to see that.",
  nopermission: "Moodle says you're not allowed to see that.",
  accessexception: "Moodle says you're not allowed to see that.",
  invalidrecord: "That item no longer exists on this Moodle.",
  invalidcourseid: "That course no longer exists on this Moodle.",
  invalidparameter: "Moodle rejected the request.",
  disabled: "Your university has turned that off on this Moodle.",
  cannotsubscribe: "This forum doesn't let you choose. Everyone gets its notifications, or nobody does.",
  nopostforum: "You can't post in this forum.",
  cannotcreatediscussion: "You can't start a discussion in this forum.",
  notopenyet: "That isn't open yet.",
  expired: "That is closed.",
  cannotmanualctrack: "Moodle marks this one as done by itself.",
  completionnotenabled: "This course doesn't track what you've done.",
};

export function explain(error) {
  if (error instanceof MoodleError) {
    return SENTENCES[error.code] || "Moodle couldn't do that right now. Try again in a moment.";
  }
  // Errors we wrote for the student mark themselves as showable.
  if (error && error.showable) return error.message;
  return "Something went wrong in Lectern. Try reloading the page.";
}

export function showable(message) {
  const error = new Error(message);
  error.showable = true;
  return error;
}
