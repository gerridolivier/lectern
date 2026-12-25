// Sign-in. The password goes to the confirmed Moodle and nowhere else, and is
// never stored. Moodle's second "private token" is ignored: Lectern has no
// use for it, so it isn't kept.
import { isSameSite, normaliseAddress } from "./address.js";
import { MoodleError, showable } from "./errors.js";
import { md5 } from "./md5.js";
import { createClient, postForm, readJson, SAFE_REQUEST } from "./moodle.js";
import { openPhoneLink } from "./phone.js";
import { plain } from "./text.js";
import { TOKEN } from "./storage.js";

const SERVICE = "moodle_mobile_app";
const PENDING = "lectern:pending:v1";
const PENDING_MS = 15 * 60 * 1000;

// What the site says about itself. Older Moodles don't let web pages ask, so
// "unknown" is a normal answer and the student chooses.
export async function lookUpSite(base, { fetch: send = globalThis.fetch } = {}) {
  const method = "tool_mobile_get_public_config";
  let config;
  try {
    const response = await send(`${base}/lib/ajax/service-nologin.php?info=${method}`, {
      ...SAFE_REQUEST,
      // text/plain keeps this a "simple" request with no CORS preflight.
      headers: { "Content-Type": "text/plain" },
      body: JSON.stringify([{ index: 0, methodname: method, args: {} }]),
      signal: AbortSignal.timeout(12000),
    });
    const result = await response.json();
    if (!Array.isArray(result) || result[0]?.error !== false) throw new Error();
    config = result[0].data;
  } catch {
    return { mode: "unknown", name: "" };
  }
  if (!isSameSite(config.wwwroot, base)) {
    let suggestion = "";
    try {
      suggestion = normaliseAddress(config.wwwroot);
    } catch { /* no usable suggestion */ }
    throw showable(suggestion
      ? `This Moodle says its address is ${suggestion}. If you recognise that, enter it instead.`
      : "This Moodle doesn't use a secure (HTTPS) address, so Lectern can't connect to it.");
  }
  if (Number(config.enablewebservices) !== 1 || Number(config.enablemobilewebservice) !== 1) {
    throw new MoodleError("servicenotavailable");
  }
  return { mode: Number(config.typeoflogin) === 1 ? "password" : "browser", name: plain(config.sitename).slice(0, 128) };
}

// Checks a token against Moodle before anything is saved.
async function verify(base, token, options) {
  const client = createClient({ base, token, ...options });
  const info = await client.call("core_webservice_get_site_info");
  client.close();
  if (!Number.isInteger(info?.userid) || info.userid <= 0) throw new MoodleError("invalidtoken");
  if (!isSameSite(info.siteurl, base)) {
    throw showable("Moodle answered for a different address. Use the exact address shown in your browser when Moodle is open.");
  }
  return {
    base,
    token,
    userid: info.userid,
    label: plain(info.sitename).slice(0, 128) || new URL(base).host,
    fullname: plain(info.fullname).slice(0, 128),
  };
}

export async function signInWithPassword({ base, username, password }, options = {}) {
  const name = String(username ?? "").trim();
  if (!name || !password) throw showable("Enter your Moodle username and password.");
  const response = await postForm(`${base}/login/token.php`, { username: name, password, service: SERVICE }, options);
  const result = await readJson(response);
  if (!TOKEN.test(result?.token)) throw new MoodleError(result?.errorcode || "invalidlogin");
  return verify(base, result.token, options);
}

// `sealed` is from a scanned QR code, `code` from the student's other screen.
export async function signInFromPhoneLink({ sealed, code }, options = {}) {
  const { base, token } = await openPhoneLink(sealed, code);
  return verify(base, token, options);
}

// Returns the address of the university's own sign-in page. The passport ties
// the link the student copies back to this site, this tab and this attempt.
export function beginBrowserSignIn(base, urlscheme = "lectern") {
  const passport = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
  sessionStorage.setItem(PENDING, JSON.stringify({ base, passport, urlscheme, at: Date.now(), keep: true }));
  return launchAddress({ base, passport, urlscheme });
}

function launchAddress({ base, passport, urlscheme }) {
  const query = new URLSearchParams({ service: SERVICE, passport, urlscheme, confirmed: "1" });
  return `${base}/admin/tool/mobile/launch.php?${query}`;
}

function readPending() {
  try {
    const pending = JSON.parse(sessionStorage.getItem(PENDING));
    const age = Date.now() - pending.at;
    return age >= 0 && age < PENDING_MS ? pending : null;
  } catch {
    return null;
  }
}

// A sign-in that was under way when this tab reloaded: the link Moodle is
// about to give belongs to it, so it must not be started afresh.
export function unfinishedSignIn(urlscheme) {
  const pending = readPending();
  return pending?.urlscheme === urlscheme ? { base: pending.base, address: launchAddress(pending), keep: pending.keep !== false } : null;
}

export function rememberKeep(keep) {
  const pending = readPending();
  if (pending) sessionStorage.setItem(PENDING, JSON.stringify({ ...pending, keep }));
}

export const forgetSignIn = () => sessionStorage.removeItem(PENDING);

export function readHandoff(link, base, passport) {
  // Some sites force their own app's scheme, so any scheme is accepted. The
  // passport check below is what proves the link belongs to this attempt.
  const match = /^[a-z][a-z0-9+.-]*:\/\/\/?token=([A-Za-z0-9+/=]+)$/i.exec(String(link ?? "").trim());
  if (!match) throw showable("That isn't the link Moodle gives at the end. It has “token=” in it.");
  let fields;
  try {
    fields = atob(match[1]).split(":::");
  } catch {
    fields = [];
  }
  if (fields.length < 2 || fields.length > 3 || !TOKEN.test(fields[1])) {
    throw showable("That link looks incomplete. Copy the whole link from Moodle.");
  }
  if (fields[0].toLowerCase() !== md5(base + passport)) {
    throw showable("That link belongs to a different sign-in. Start again and use the new link.");
  }
  return fields[1];
}

export async function finishBrowserSignIn({ base, link }, options = {}) {
  const pending = readPending();
  if (pending?.base !== base) {
    throw showable("That sign-in has timed out. Start again.");
  }
  const token = readHandoff(link, base, pending.passport);
  forgetSignIn(); // one use only
  return verify(base, token, options);
}
