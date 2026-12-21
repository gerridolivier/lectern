// Per-course, per-instance section open/closed state for the course view.
//
// Split out (like routing.js and bookmarks.js) so the storage rules are
// unit-testable in Node: the key MUST include the instance, because a
// data-science course and a CS course are different worlds and one toggle
// cannot serve both. Corrupt storage must degrade to "fold everything"
// rather than throwing.
//
// Host-agnostic: attaches to globalThis for the browser, supports Node
// `import` for tests.
(function (global) {
  "use strict";

  const KEY = (inst, cid) => `lectern-web:course-sections:v1:${inst}:${cid}`;

  // Returns a Set of open section ids, or null when this course has
  // never been opened (null = "no stored preference", which the caller
  // reads as "fold everything").
  function load(storage, inst, cid) {
    try {
      const raw = storage.getItem(KEY(inst, cid));
      if (!raw) return null;
      const arr = JSON.parse(raw);
      if (!Array.isArray(arr)) return null;
      return new Set(arr.map(String));
    } catch (e) {
      // Corrupt JSON, or storage disabled. Treat as "no preference".
      return null;
    }
  }

  function save(storage, inst, cid, set) {
    try {
      storage.setItem(KEY(inst, cid), JSON.stringify([...set].map(String)));
      return true;
    } catch (e) {
      return false;   // private mode / quota — the UI still works
    }
  }

  // The open set for a course, given the sections we rendered.
  function resolveOpen(storage, inst, cid) {
    const stored = load(storage, inst, cid);
    return stored || new Set();
  }

  // Toggle helpers, kept here so the view and the tests agree.
  function withOpen(set, id, isOpen) {
    const next = new Set(set);
    if (isOpen) next.add(String(id)); else next.delete(String(id));
    return next;
  }

  function allOpenState(sections) {
    return new Set(sections.map((s) => String(s.id)));
  }

  const api = { KEY, load, save, resolveOpen, withOpen, allOpenState };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  global.LecternCourseSections = api;
})(typeof globalThis !== "undefined" ? globalThis : this);