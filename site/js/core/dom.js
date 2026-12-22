// The only way Lectern builds pages. Strings become text nodes, never HTML.

const BLOCKED = /^(on|style$|srcdoc$|innerhtml$|outerhtml$|formaction$|action$)/i;
const URL_ATTRIBUTES = new Set(["href", "src"]);

// Ids only mean something on their own Moodle, so every link inside Lectern
// says which one it is for. Otherwise a link opened in a new tab could show
// another Moodle's course with the same number.
let moodleName = "";
export const setMoodleName = (name) => { moodleName = name; };
export function route(href) {
  if (!moodleName || !href.startsWith("#/")) return href;
  const [path, query = ""] = href.split("?", 2);
  const params = new URLSearchParams(query);
  if (!params.has("m")) params.set("m", moodleName);
  return `${path}?${params}`;
}

// Returns a safe absolute URL, or null. Fragments are allowed for our routes.
export function safeHref(value, base) {
  const raw = String(value ?? "").trim();
  if (raw.startsWith("#")) return raw;
  try {
    const url = new URL(raw, base);
    if (["https:", "http:", "mailto:"].includes(url.protocol)) return url.href;
  } catch { /* fall through */ }
  return null;
}

// h("a", {href: "#/courses", class: "link", onclick: fn}, "text", node, [more])
export function h(tag, props, ...children) {
  if (/^(script|iframe|object|embed|base|meta|link|style)$/i.test(tag)) throw new Error("blocked element");
  const node = document.createElement(tag);
  for (const [given, value] of Object.entries(props || {})) {
    const name = given.toLowerCase();
    if (value === null || value === undefined || value === false) continue;
    if (typeof value === "function" && name.startsWith("on")) {
      node.addEventListener(name.slice(2), value);
    } else if (BLOCKED.test(name)) {
      throw new Error("blocked attribute");
    } else if (URL_ATTRIBUTES.has(name)) {
      const own = name === "src" && /^img\/[a-z0-9-]+\.svg$/.test(value);
      const url = own ? value : name === "href" ? safeHref(value) : null;
      if (url === null) continue;
      node.setAttribute(name, name === "href" ? route(url) : url);
      if (name === "href" && !url.startsWith("#")) {
        node.target = "_blank";
        node.rel = "noopener noreferrer";
      }
    } else {
      node.setAttribute(name, value === true ? "" : String(value));
    }
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}
