// Plain-text helpers. Output is always shown as a text node, never parsed.

const NAMED = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " ", ndash: "–", mdash: "—", hellip: "…", lsquo: "‘", rsquo: "’", ldquo: "“", rdquo: "”" };

// Invisible characters that reverse or hide text, so a name can't pretend to
// be something else ("evil[RLO]fdp.html" would be drawn as "evillmth.pdf").
export const withoutTricks = (value) =>
  String(value ?? "").replace(/[\u0000-\u0008\u000b-\u001f\u007f\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff]/g, "");

const decode = (text) => text.replace(/&(#x[0-9a-f]{1,6}|#[0-9]{1,7}|[a-z]{2,8});/gi, (whole, body) => {
  if (body[0] !== "#") return NAMED[body.toLowerCase()] ?? whole;
  const code = /^#x/i.test(body) ? parseInt(body.slice(2), 16) : parseInt(body.slice(1), 10);
  return code > 0 && code <= 0x10ffff && !(code >= 0xd800 && code <= 0xdfff) ? String.fromCodePoint(code) : "";
});

// Moodle sends names with HTML entities and sometimes tags.
export const plain = (value) =>
  withoutTricks(decode(String(value ?? "").slice(0, 1_000_000).replace(/<[^<>]*>/g, " "))).replace(/\s+/g, " ").trim();

// What the student typed, as HTML that shows exactly that. Spaces a browser
// would swallow, such as the indent of a line of code, become fixed spaces.
export const textToHtml = (text) => String(text)
  .replace(/\r\n?/g, "\n")
  .replace(/\t/g, "    ")
  .replace(/[ \u00a0]+$/gm, "")
  .replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c])
  .replace(/\u00a0/g, " ")
  .replace(/^ | (?= )/gm, "&nbsp;")
  .split(/\n{2,}/).map((part) => part.replace(/^\n|\n$/g, "")).filter(Boolean).map((part) => `<p>${part.replaceAll("\n", "<br>")}</p>`).join("");

// The way back, for text that is only paragraphs and line breaks. Anything
// else gives null, because editing it as plain text would lose something.
export function htmlToText(html) {
  const plainTag = /<(?:\/?p|br)(?:\s+(?:dir="ltr"|style="text-align:\s*left;?"))*\s*\/?>/gi;
  const source = String(html ?? "");
  if (/[<>]/.test(source.replace(plainTag, ""))) return null;
  for (const [, name] of source.matchAll(/&([a-z][a-z0-9]*);/gi)) if (!Object.hasOwn(NAMED, name.toLowerCase())) return null;
  return decode(source.replace(/[ \t\r\n]+/g, " ").replace(/ ?<br[^>]*> ?/gi, "\n").replace(/ ?<\/p> ?/gi, "\n\n").replace(/ ?<p[^>]*> ?/gi, ""))
    .replace(/\u00a0/g, " ").replace(/ +$/gm, "").replace(/\n{3,}/g, "\n\n").replace(/^\n+|\n+$/g, "");
}

export function positiveInt(value) {
  const text = String(value ?? "");
  if (!/^[1-9][0-9]{0,14}$/.test(text)) return null;
  return Number(text);
}

// Moodle uses 0 for "no date".
// Dates past the year 2096 are mistakes, and could break date formatting.
export const epoch = (value) => (Number(value) > 0 && Number(value) < 4e9 ? Math.floor(Number(value)) : null);
