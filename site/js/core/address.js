// Turns whatever a student types or pastes into their Moodle's HTTPS root.
// Credentials are only ever sent to the address this returns.

// First path segments that belong to Moodle itself, not to its install folder.
const MOODLE_PATHS = new Set([
  "admin", "badges", "blog", "calendar", "course", "enrol", "grade", "index.php", "lib",
  "local", "login", "message", "mod", "my", "pluginfile.php", "report", "theme", "user", "webservice",
]);

export class AddressError extends Error {
  showable = true;
}

export function normaliseAddress(input) {
  const raw = String(input ?? "").trim();
  if (!raw) throw new AddressError("Enter your Moodle address, for example moodle.example.edu.");
  if (raw.length > 1024 || /[\s\u0000-\u001f\u007f\\]/.test(raw)) {
    throw new AddressError("That doesn't look like a web address.");
  }
  if (/^http:\/\//i.test(raw)) {
    throw new AddressError("Lectern only connects over HTTPS. Try the address starting with https://.");
  }
  let url;
  try {
    url = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(raw) ? raw : "https://" + raw);
  } catch {
    throw new AddressError("That doesn't look like a web address.");
  }
  if (url.protocol !== "https:") throw new AddressError("Lectern only connects over HTTPS.");
  if (url.username || url.password) {
    throw new AddressError("Remove the username or password from the address.");
  }
  if (!url.hostname.includes(".")) throw new AddressError("That doesn't look like a web address.");
  if (/%2f|%5c|%00/i.test(url.pathname)) throw new AddressError("That doesn't look like a web address.");
  const kept = [];
  for (const part of url.pathname.split("/").filter(Boolean)) {
    if (MOODLE_PATHS.has(part.toLowerCase()) || /\.php$/i.test(part)) break;
    kept.push(part);
  }
  return url.origin + (kept.length ? "/" + kept.join("/") : "");
}

// True when `candidate` is the same Moodle root as `base`, exactly.
export function isSameSite(candidate, base) {
  if (typeof candidate !== "string" || !/^https:\/\//i.test(candidate)) return false;
  try {
    const url = new URL(candidate);
    return !url.username && !url.password && (url.origin + url.pathname).replace(/\/+$/, "") === base;
  } catch {
    return false;
  }
}
