// Signed-in Moodles, and what the student saved on this device (bookmarks,
// which course sections were open, the font and the colours). Each sign-in lives in localStorage ("keep
// me signed in") or sessionStorage (this tab only; browsers may still restore
// a closed tab, so signing out is what really removes it). Moodle's own data
// is never stored.
import { normaliseAddress } from "./address.js";
import { withoutTricks } from "./text.js";

const KEY = "lectern:site:v1";
const ACTIVE = "lectern:active:v1";
const SIGNAL = "lectern:signed-out";
const MARKS = "lectern:marks:v1:";
const OPEN = "lectern:open:v1:";
const FONT = "lectern:font:v1";
const COLOURS = "lectern:colours:v1";
const MAX_MARKS = 500;
const MAX_COURSES = 100;
export const TOKEN = /^[a-zA-Z0-9]{32,128}$/;

const stores = () => [sessionStorage, localStorage];

function readJson(store, key) {
  try {
    return JSON.parse(store.getItem(key));
  } catch {
    return null;
  }
}

function valid(saved) {
  try {
    if (!saved || !TOKEN.test(saved.token) || !Number.isInteger(saved.userid) || saved.userid <= 0) return null;
    if (normaliseAddress(saved.base) !== saved.base) return null;
    return {
      id: `${saved.base}#${saved.userid}`,
      base: saved.base,
      token: saved.token,
      userid: saved.userid,
      label: String(saved.label || "").slice(0, 128),
      fullname: String(saved.fullname || "").slice(0, 128),
    };
  } catch {
    return null;
  }
}

const readSites = (store) => [readJson(store, KEY)].flat().map(valid).filter(Boolean);

function writeSites(store, sites) {
  if (sites.length) store.setItem(KEY, JSON.stringify(sites.map(({ id, ...site }) => site)));
  else store.removeItem(KEY);
}

// The first is the default. Signing out of the last Moodle forgets the choice.
export const FONTS = ["warm", "clear", "modern"];

export const THEMES = ["light", "dark", "device"];

function loadChoice(key, choices) {
  const saved = sessionStorage.getItem(key) ?? localStorage.getItem(key);
  return choices.includes(saved) ? saved : choices[0];
}

function saveChoice(key, choices, name) {
  if (!choices.includes(name)) return;
  for (const store of stores()) store.removeItem(key);
  // A session-only sign-in leaves no trace outside its tab.
  const store = readSites(localStorage).length ? localStorage : sessionStorage;
  try {
    store.setItem(key, name);
  } catch { /* storage is full or off: the page still works */ }
}

export const loadFont = () => loadChoice(FONT, FONTS);
export const saveFont = (name) => saveChoice(FONT, FONTS, name);
export const loadTheme = () => loadChoice(COLOURS, THEMES);
export const saveTheme = (name) => saveChoice(COLOURS, THEMES, name);

// This tab's copy wins when a Moodle is in both stores.
export function loadSites() {
  const found = new Map();
  for (const store of stores()) {
    for (const site of readSites(store)) if (!found.has(site.base)) found.set(site.base, site);
  }
  return [...found.values()];
}

// The Moodle this tab was showing, else the last one used in any tab.
export function activeSite() {
  const sites = loadSites();
  for (const store of stores()) {
    const site = sites.find((s) => s.id === store.getItem(ACTIVE));
    if (site) return site;
  }
  return sites[0] || null;
}

export function setActive(id) {
  sessionStorage.setItem(ACTIVE, id);
  // A session-only sign-in leaves no trace outside its tab.
  if (readSites(localStorage).some((s) => s.id === id)) localStorage.setItem(ACTIVE, id);
}

function removeKeys(match) {
  for (const store of stores()) {
    for (const key of Object.keys(store)) if (match(key)) store.removeItem(key);
  }
}

// One account per Moodle: signing in again replaces the earlier sign-in, and
// somebody else's bookmarks for that Moodle go with it.
export function saveSite({ base, token, userid, label, fullname }, { keep }) {
  const id = `${base}#${userid}`;
  for (const old of [...readSites(sessionStorage), ...readSites(localStorage)]) {
    if (old.base === base) removeSite(old.id, { keepSaved: old.id === id });
  }
  removeKeys((key) => [MARKS, OPEN].some((p) => key.startsWith(`${p}${base}#`) && key !== p + id));
  const store = keep ? localStorage : sessionStorage;
  writeSites(store, [...readSites(store), { base, token, userid, label, fullname }]);
  // Bookmarks follow the sign-in, so "don't keep me signed in" covers them.
  for (const prefix of [MARKS, OPEN]) {
    const other = keep ? sessionStorage : localStorage;
    const value = other.getItem(prefix + id);
    if (value !== null) store.setItem(prefix + id, value);
    other.removeItem(prefix + id);
  }
  setActive(id);
}

// `keepSaved` is for an expired sign-in: the student will be back.
export function removeSite(id, { keepSaved = false } = {}) {
  for (const store of stores()) {
    writeSites(store, readSites(store).filter((s) => s.id !== id));
    if (store.getItem(ACTIVE) === id) store.removeItem(ACTIVE);
  }
  if (!keepSaved) removeKeys((key) => key === MARKS + id || key === OPEN + id);
  if (!keepSaved && !loadSites().length) removeKeys((key) => key.startsWith("lectern:"));
  // Other tabs can hold their own session copy, for example a duplicated tab.
  localStorage.setItem(SIGNAL, JSON.stringify({ id, keepSaved, nonce: crypto.randomUUID() }));
  localStorage.removeItem(SIGNAL);
}

// Another tab signed out or in: this tab must not carry on with a sign-in
// that is gone. `current()` gives the site this tab is using.
export function onSiteChange(current, callback) {
  addEventListener("storage", (event) => {
    if (event.storageArea !== localStorage || ![KEY, SIGNAL, null].includes(event.key)) return;
    if (event.key === null) sessionStorage.clear();
    if (event.key === SIGNAL) {
      let gone;
      try {
        gone = JSON.parse(event.newValue);
      } catch { /* not ours */ }
      if (!gone?.id) return;
      writeSites(sessionStorage, readSites(sessionStorage).filter((s) => s.id !== gone.id));
      if (!gone.keepSaved) for (const prefix of [MARKS, OPEN]) sessionStorage.removeItem(prefix + gone.id);
    }
    if (!loadSites().some((s) => s.id === sessionStorage.getItem(ACTIVE))) sessionStorage.removeItem(ACTIVE);
    const mine = current();
    if (!mine || !loadSites().some((s) => s.id === mine.id && s.token === mine.token)) callback();
  });
}

const goodMark = (mark, base) => mark && /^[a-z]{1,20}$/.test(mark.type) && typeof mark.label === "string"
  && typeof mark.href === "string" && (/^#\/[a-z]/.test(mark.href) || mark.href.startsWith(base + "/"));

// Bookmarks and open course sections for one signed-in Moodle.
export function savedFor({ id, base }) {
  const store = () => (readSites(sessionStorage).some((s) => s.id === id) ? sessionStorage : localStorage);
  const write = (key, value) => {
    // After sign-out in another tab there is nobody to save this for.
    if (!loadSites().some((s) => s.id === id)) return;
    try {
      store().setItem(key, JSON.stringify(value));
    } catch { /* storage is full or off: the page still works */ }
  };
  const marks = () => {
    const list = readJson(store(), MARKS + id);
    return Array.isArray(list) ? list.filter((m) => goodMark(m, base)).slice(0, MAX_MARKS) : [];
  };
  const same = (a, b) => a.type === b.type && String(a.id) === String(b.id);
  const opened = () => {
    const all = readJson(store(), OPEN + id);
    return Array.isArray(all) ? all.filter((e) => Array.isArray(e) && Array.isArray(e[1])) : [];
  };
  return {
    marks,
    isMarked: (mark) => marks().some((m) => same(m, mark)),
    // Returns whether the item is bookmarked afterwards.
    toggleMark({ type, id: item, label, href }) {
      const mark = { type, id: String(item), label: withoutTricks(label).slice(0, 300), href, addedAt: Date.now() };
      const list = marks();
      const rest = list.filter((m) => !same(m, mark));
      const add = rest.length === list.length;
      write(MARKS + id, add ? [mark, ...rest].slice(0, MAX_MARKS) : rest);
      return add;
    },
    openSections: (course) => new Set((opened().find(([c]) => c === course) || [, []])[1]),
    setOpenSections: (course, sections) =>
      write(OPEN + id, [[course, [...sections]], ...opened().filter(([c]) => c !== course)].slice(0, MAX_COURSES)),
  };
}
