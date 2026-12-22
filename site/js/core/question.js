// A quiz question as Lectern draws it. Moodle sends each question as HTML
// with its own form fields. The HTML goes through the same allow-list as any
// other page, plus the few form controls below, so no script, style or frame
// from Moodle ever runs. What the student fills in goes back under the field
// names Moodle gave.
import { renderMoodle } from "./sanitize.js";
import { htmlToText, plain, textToHtml, withoutTricks } from "./text.js";

const HTML_NS = "http://www.w3.org/1999/xhtml";
// Kinds that work with ordinary form fields. Others need Moodle's own
// scripts, for example dragging or drawing.
const KINDS = new Set(("calculated calculatedmulti calculatedsimple description essay formulas gapselect kprime match mtf "
  + "multianswer multichoice multichoiceset numerical oumultiresponse randomsamatch regexp shortanswer truefalse "
  + "varnumeric varnumericset").split(" "));
// Fields that press a button, flag the question or give a mark.
const NOT_ANSWERS = /^(?::flagged|-(?:submit|finish|tryagain|comment|commentformat|mark|maxmark|minfraction|maxfraction))$/;
const TEXT_LIKE = new Set(["text", "number"]);

const count = (map, name) => map.set(name, (map.get(name) || 0) + 1);
const ownId = (value) => (/^[\w:.-]{1,200}$/.test(value || "") ? `m-${value}` : null);

function control(tag, source, attributes = {}) {
  const node = document.createElement(tag);
  node.name = source.getAttribute("name");
  const id = ownId(source.getAttribute("id"));
  if (id) node.id = id;
  const labels = (source.getAttribute("aria-labelledby") || "").split(/\s+/).map(ownId).filter(Boolean);
  if (labels.length) node.setAttribute("aria-labelledby", labels.join(" "));
  const label = source.getAttribute("aria-label");
  if (label) node.setAttribute("aria-label", withoutTricks(label).slice(0, 300));
  if (source.hasAttribute("disabled") || source.hasAttribute("readonly")) node.disabled = true;
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

// `prefix` is how every field of this question starts: q<usage>:<slot>_
// `silent` only reads the fields and loads no images.
export function renderQuestion({ html, type }, client, { prefix, silent = false }) {
  let sequence = false;
  let files = false;
  // How many fields of each name Moodle sent, to be sure none went missing.
  const expected = new Map();
  let shortened = false;
  const known = (node) => (node.getAttribute("name") || "").startsWith(prefix)
    && !NOT_ANSWERS.test(node.getAttribute("name").slice(prefix.length));

  function special(source, into, walk) {
    const tag = source.localName;
    const kinds = source.classList;
    if (kinds.contains("history") || kinds.contains("questionflag") || kinds.contains("qtype_multichoice_clearchoice")) return true;
    if (/^h[1-6]$/.test(tag) && (kinds.contains("accesshide") || kinds.contains("sr-only") || kinds.contains("visually-hidden"))) return true;
    if (silent && tag === "img") return true;
    // "Question 1" for screen readers, which the heading already says.
    if (source.parentNode?.localName === "legend" && ["sr-only", "visually-hidden", "accesshide"].some((c) => kinds.contains(c))) return true;
    const add = (node, children = false) => {
      into.append(node);
      if (children) walk(source, node);
      return true;
    };
    if (tag === "input") {
      if (!known(source)) return true;
      const kind = (source.getAttribute("type") || "text").toLowerCase();
      const value = source.getAttribute("value") ?? (kind === "radio" || kind === "checkbox" ? "on" : "");
      if (kind === "hidden") {
        const suffix = source.getAttribute("name").slice(prefix.length);
        if (suffix === ":sequencecheck") sequence = true;
        if (/attachments$/.test(suffix)) files = true;
        const node = control("input", source, { type: "hidden" });
        node.value = value;
        return add(node);
      }
      if (kind === "radio" || kind === "checkbox") {
        // -1 is Moodle's hidden "no answer" choice. Sent back, it can count
        // as an answer; leaving the field out says the same thing safely.
        if (value === "-1") return true;
        const node = control("input", source, { type: kind });
        node.value = value;
        node.checked = source.hasAttribute("checked");
        return add(node);
      }
      if (!TEXT_LIKE.has(kind)) return true;
      const size = Number(source.getAttribute("size"));
      const node = control("input", source, { type: "text", autocomplete: "off", spellcheck: "false", ...(size > 0 && { size: Math.min(size, 60) }) });
      node.value = value;
      return add(node);
    }
    if (tag === "textarea") {
      if (!known(source)) return true;
      const node = control("textarea", source, { rows: Math.min(Math.max(Number(source.getAttribute("rows")) || 8, 4), 30) });
      node.value = source.textContent;
      return add(node);
    }
    if (tag === "select") {
      if (!known(source)) return true;
      const node = control("select", source);
      const options = [...source.querySelectorAll("option")];
      if (options.length > 500) shortened = true;
      for (const from of options.slice(0, 500)) {
        const option = document.createElement("option");
        option.value = from.getAttribute("value") ?? from.textContent;
        option.textContent = plain(from.textContent);
        option.selected = from.hasAttribute("selected");
        node.append(option);
      }
      return add(node);
    }
    if (tag === "label" || source.getAttribute("data-region") === "answer-label") {
      const node = document.createElement("label");
      const id = source.getAttribute("id") || "";
      const target = ownId(tag === "label" ? source.getAttribute("for") : id.replace(/_label$/, ""));
      if (target) node.htmlFor = target;
      if (ownId(id)) node.id = ownId(id);
      if (tag !== "label") node.className = "choice";
      return add(node, true);
    }
    if (tag === "fieldset" || tag === "legend") return add(document.createElement(tag), true);
    if (tag === "button") return true;
    // Ticks and crosses are pictures from the theme; their words are enough.
    if (source.getAttribute("role") === "img" || (tag === "img" && /\/theme\/image\.php/.test(source.getAttribute("src") || ""))) {
      const words = plain(source.getAttribute("aria-label") || source.getAttribute("title") || source.getAttribute("alt"));
      if (words) {
        const node = document.createElement("span");
        node.className = "chip";
        node.textContent = words;
        into.append(" ", node, " ");
      }
      return true;
    }
    return false;
  }

  const node = renderMoodle(html, client, {
    special: (source, into, walk) => source.namespaceURI === HTML_NS && special(source, into, walk),
    pick: (body) => {
      const part = body.querySelector(".que .content") ?? body;
      for (const field of part.querySelectorAll("input, select, textarea")) {
        const isButton = /^(submit|button|reset|image)$/i.test(field.getAttribute("type") || "");
        const noAnswer = field.getAttribute("type") === "radio" && field.getAttribute("value") === "-1";
        if (known(field) && !isButton && !noAnswer && !field.closest(".history")) count(expected, field.getAttribute("name"));
      }
      return part;
    },
  });
  node.classList.add("question-body");

  // Moodle blanks a field that isn't sent back, so a question with a field
  // that couldn't be drawn must not be answered here.
  function missing() {
    const drawn = new Map();
    for (const field of node.querySelectorAll("input, select, textarea")) count(drawn, field.name);
    return [...expected].some(([name, times]) => drawn.get(name) !== times);
  }
  let reason = null;
  if (!KINDS.has(type)) reason = "This kind of question only works in Moodle.";
  else if (files) reason = "This question can take files, which only works in Moodle.";
  else if (missing()) reason = "Lectern can't show every part of this question.";
  else if (node.dataset.partial || shortened) reason = "This question is too long to show in full.";

  // An essay arrives as HTML. It is edited as plain text when nothing would
  // be lost, and otherwise left to Moodle.
  const all = () => [...node.querySelectorAll("input, select, textarea")];
  const asHtml = new Set();
  for (const area of node.querySelectorAll("textarea")) {
    const format = all().find((c) => c.name === `${area.name}format`);
    if (!format) continue;
    if (format.localName === "select") format.hidden = true;
    if (format.value !== "1") continue;
    const text = htmlToText(area.value);
    if (text === null) reason ??= "Your answer has formatting that Lectern would lose.";
    else {
      area.value = text;
      asHtml.add(area);
    }
  }
  const answerable = reason === null && sequence;
  if (!answerable) for (const c of all()) c.disabled = true;

  const shown = () => all().filter((c) => c.type !== "hidden" && !c.hidden);
  return {
    node,
    answerable,
    reason,
    // Everything this question would send, in Moodle's order. A later field
    // with the same name wins, as it does in a browser's form.
    fields() {
      const out = new Map();
      for (const c of all()) {
        if ((c.type === "radio" || c.type === "checkbox") && !c.checked) continue;
        out.set(c.name, asHtml.has(c) ? textToHtml(c.value) : c.value);
      }
      return [...out].map(([name, value]) => ({ name, value }));
    },
    answered() {
      const controls = shown();
      const boxes = controls.filter((c) => c.type === "radio" || c.type === "checkbox");
      const rest = controls.filter((c) => !boxes.includes(c));
      const groups = new Set(boxes.map((c) => (c.type === "radio" ? c.name : "boxes")));
      return controls.length > 0
        && rest.every((c) => c.value.trim() !== "" && !(c.localName === "select" && c.value === "0"))
        && [...groups].every((group) => boxes.some((c) => c.checked && (c.type === "radio" ? c.name : "boxes") === group));
    },
    asks: () => shown().length > 0,
    canClear: () => shown().some((c) => c.type === "radio" && c.checked),
    clear() {
      for (const c of shown()) if (c.type === "radio") c.checked = false;
    },
  };
}
