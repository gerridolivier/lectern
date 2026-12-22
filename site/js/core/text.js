// Plain-text helpers. Output is always shown as a text node, never parsed.

const NAMED = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " ", ndash: "–", mdash: "—", hellip: "…", lsquo: "‘", rsquo: "’", ldquo: "“", rdquo: "”" };

// Invisible characters that reverse or hide text, so a name can't pretend to
// be something else ("evil[RLO]fdp.html" would be drawn as "evillmth.pdf").
export const withoutTricks = (value) =>
  String(value ?? "").replace(/[\u0000-\u0008\u000b-\u001f\u007f\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff]/g, "");

// Moodle sends names with HTML entities and sometimes tags.
export function plain(value) {
  return withoutTricks(String(value ?? "")
    .slice(0, 1_000_000)
    .replace(/<[^<>]*>/g, " ")
    .replace(/&(#x[0-9a-f]{1,6}|#[0-9]{1,7}|[a-z]{2,8});/gi, (whole, body) => {
      if (body[0] !== "#") return NAMED[body.toLowerCase()] ?? whole;
      const code = /^#x/i.test(body) ? parseInt(body.slice(2), 16) : parseInt(body.slice(1), 10);
      return code > 0 && code <= 0x10ffff && !(code >= 0xd800 && code <= 0xdfff) ? String.fromCodePoint(code) : "";
    }))
    .replace(/\s+/g, " ")
    .trim();
}

// What the student typed, as HTML that shows exactly that.
export const textToHtml = (text) => String(text)
  .replace(/\r\n?/g, "\n")
  .replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c])
  .split(/\n{2,}/).filter((part) => part.trim()).map((part) => `<p>${part.trim().replaceAll("\n", "<br>")}</p>`).join("");

export function positiveInt(value) {
  const text = String(value ?? "");
  if (!/^[1-9][0-9]{0,14}$/.test(text)) return null;
  return Number(text);
}

// Moodle uses 0 for "no date".
// Dates past the year 2096 are mistakes, and could break date formatting.
export const epoch = (value) => (Number(value) > 0 && Number(value) < 4e9 ? Math.floor(Number(value)) : null);
