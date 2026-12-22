// Moodle's HTML is written by lecturers and other students, so it is treated
// as hostile. It is parsed into a separate, inert document, and a new tree is
// built from an allow-list. Nothing is ever turned back into an HTML string,
// so there is no second parse for an attacker to exploit.
import { safeHref } from "./dom.js";
import { downloadFile, showImage } from "./files.js";
import { fileAddress } from "./moodle.js";
import { plain } from "./text.js";

const KEEP = new Set(("a abbr b blockquote br caption cite code dd del dfn div dl dt em figcaption figure "
  + "h1 h2 h3 h4 h5 h6 hr i img ins kbd li mark ol p pre q s samp small span strong sub sup "
  + "table tbody td tfoot th thead tr u ul var").split(" "));
// Dropped with everything inside them. Any other unknown tag keeps its text.
const DROP = new Set(("applet audio base button embed form frame frameset head iframe input link math meta noembed "
  + "noframes noscript object option param plaintext script select source style svg template textarea "
  + "title track video xmp").split(" "));
const MAX_DEPTH = 80;
const MAX_NODES = 20000;
const MAX_CHARS = 1_000_000;
// Browsers slow to a crawl on thousands of never-closed tags, and on tables
// whose cells claim to span thousands of others. One forum post could freeze
// the page, so both are limited.
const MAX_UNCLOSED = 1500;
const MAX_SPANNED_CELLS = 20000;
// These close themselves or each other.
const NOT_NESTING = new Set(("area base br col embed hr img input link meta source track wbr "
  + "p li dt dd td th tr thead tbody tfoot option optgroup colgroup").split(" "));
const HTML_NS = "http://www.w3.org/1999/xhtml";

// With Trusted Types on, this policy is the only code allowed to parse HTML.
const policy = globalThis.trustedTypes?.createPolicy("lectern-moodle-html", { createHTML: (html) => html });

export function isTangled(text) {
  const open = new Map();
  let total = 0;
  for (const [, close, name] of text.matchAll(/<(\/?)([a-z][a-z0-9]*)/gi)) {
    const tag = name.toLowerCase();
    if (NOT_NESTING.has(tag)) continue;
    const count = open.get(tag) || 0;
    if (close && !count) continue;
    open.set(tag, close ? count - 1 : count + 1);
    total += close ? -1 : 1;
    if (total > MAX_UNCLOSED) return true;
  }
  return false;
}

function parse(text) {
  return new DOMParser().parseFromString(policy ? policy.createHTML(text) : text, "text/html");
}

const isMoodleFile = (url, client) => {
  try {
    return Boolean(fileAddress(url, client.base));
  } catch {
    return false;
  }
};

function external(node, href) {
  node.href = href;
  node.target = "_blank";
  node.rel = "noopener noreferrer";
}

function buildLink(source, client) {
  const node = document.createElement("a");
  const href = safeHref(source.getAttribute("href"), client.base + "/");
  if (!href || href.startsWith("#")) return document.createElement("span");
  external(node, href);
  if (isMoodleFile(href, client)) {
    node.addEventListener("click", (event) => {
      event.preventDefault();
      const name = decodeURIComponentSafe(new URL(href).pathname.split("/").pop());
      downloadFile(client, { url: href, name }).catch(() => node.append(" (couldn't download)"));
    });
  }
  return node;
}

function decodeURIComponentSafe(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

// Images on the student's Moodle are fetched with the token. Images anywhere
// else become links, because loading them would tell that site who is reading.
function buildImage(source, client) {
  const alt = source.getAttribute("alt") || "";
  const src = (source.getAttribute("src") || "").trim();
  const img = document.createElement("img");
  img.alt = alt;
  if (/^data:image\/(png|jpeg|gif|webp);base64,[a-z0-9+/=\s]+$/i.test(src)) {
    img.src = src;
    return img;
  }
  const url = safeHref(src, client.base + "/");
  if (url && isMoodleFile(url, client)) {
    showImage(client, url, img).catch(() => img.replaceWith(document.createTextNode(alt ? `[Image: ${alt}]` : "[Image unavailable]")));
    return img;
  }
  if (!url || !/^https?:/.test(url)) return document.createTextNode(alt);
  const link = document.createElement("a");
  external(link, url);
  link.textContent = alt ? `Image: ${alt}` : "Image on another site";
  return link;
}

// Returns how many cells this one covers, or 0 if its spans were ignored.
function copySpans(source, node, allowed) {
  const [cols, rows] = ["colspan", "rowspan"].map((name) => {
    const value = Number(source.getAttribute(name));
    return Number.isInteger(value) && value > 1 && value <= 50 ? value : 1;
  });
  if (cols * rows === 1 || cols * rows > allowed) return 0;
  if (cols > 1) node.setAttribute("colspan", cols);
  if (rows > 1) node.setAttribute("rowspan", rows);
  return cols * rows;
}

export function renderMoodle(html, client) {
  const root = document.createElement("div");
  root.className = "moodle-html";
  if (!html) return root;
  const source = String(html);
  const text = source.slice(0, MAX_CHARS);
  if (isTangled(text)) {
    root.textContent = plain(text).slice(0, 5000);
    root.append(document.createElement("br"), "This is shown without formatting because its formatting is broken. Open it in Moodle to see it properly.");
    return root;
  }
  let count = 0;
  let spans = MAX_SPANNED_CELLS;

  (function walk(from, into, depth) {
    for (const child of from.childNodes) {
      if (++count > MAX_NODES) return;
      if (child.nodeType === 3) {
        into.append(child.data);
        continue;
      }
      if (child.nodeType !== 1 || child.namespaceURI !== HTML_NS) continue;
      const tag = child.localName;
      if (DROP.has(tag)) continue;
      if (!KEEP.has(tag) || depth > MAX_DEPTH) {
        walk(child, into, depth + 1);
        continue;
      }
      if (tag === "img") {
        into.append(buildImage(child, client));
        continue;
      }
      // Page headings belong to Lectern, so Moodle's start at h3.
      const name = tag === "h1" || tag === "h2" ? "h3" : tag;
      const node = tag === "a" ? buildLink(child, client) : document.createElement(name);
      if (tag === "td" || tag === "th") spans -= copySpans(child, node, spans);
      into.append(node);
      walk(child, node, depth + 1);
    }
  })(parse(text).body, root, 0);
  if (source.length > MAX_CHARS || count > MAX_NODES) {
    const note = document.createElement("p");
    note.textContent = "This is too long to show in full. Open it in Moodle to see the rest.";
    root.append(note);
  }
  return root;
}
