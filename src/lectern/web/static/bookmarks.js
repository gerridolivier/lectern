// Lectern bookmarks data layer — Node + browser compatible.
//
// Pure functions only: no DOM, no fetch, no browser globals. The host
// supplies `localStorage` (a small object with getItem/setItem/removeItem
// — matches window.localStorage in the browser and the fakeStorage
// helper in tests_js/). `instance` is the per-instance namespace
// identifier (e.g. "school", "college").
//
// The data model is a flat list of typed entries:
//   { type: "course"|"assignment"|"quiz"|"calendar"|"discussion"|"grade",
//     id: string,
//     href: string|null,    // preserved so the dashboard "Open" link
//                            // can jump to the original surface
//     label: string,        // display label (course fullname, event
//                            // name, etc.)
//     addedAt: number }     // epoch ms; used for sort within groups
//
// Per-instance key naming: lectern-web:bookmarks:v1:<instance>
//
// On first read per instance, if a legacy lectern-web:pinned_courses:v1:<i>
// key is present (from the pre-bookmarks pin-cards feature), its
// string[] of course ids is migrated into the new typed shape, the new
// key is written, and the legacy key is deleted. Migration runs exactly
// once per instance.
//
// This module is imported by app.js (which calls into the helpers
// with window.localStorage as the storage argument) and by
// tests_js/bookmarks.test.mjs (which passes a fakeStorage harness).
//
// Host detection mirrors tiles.js: prefer `window.localStorage` in a
// browser, fall back to whatever was passed in.

(function (root) {
  "use strict";

  const BOOKMARKS_KEY = (i) => `lectern-web:bookmarks:v1:${i}`;
  const LEGACY_PIN_KEY = (i) => `lectern-web:pinned_courses:v1:${i}`;

  function _storage(root) {
    return (root && root.localStorage) || (typeof window !== "undefined" && window.localStorage) || null;
  }

  function _readLegacyPinned(storage, instance) {
    try {
      const raw = storage.getItem(LEGACY_PIN_KEY(instance));
      if (raw == null) return null;
      const arr = JSON.parse(raw);
      if (!Array.isArray(arr)) {
        try { storage.removeItem(LEGACY_PIN_KEY(instance)); } catch {}
        return null;
      }
      return arr.filter((s) => typeof s === "string");
    } catch {
      return null;
    }
  }

  function getBookmarks(storage, instance) {
    if (!storage) return [];
    try {
      const legacy = _readLegacyPinned(storage, instance);
      if (legacy && legacy.length) {
        const now = Date.now();
        const migrated = legacy.map((id) => ({
          type: "course",
          id: String(id),
          href: null, // legacy entries didn't carry href; the dashboard
                       // "Open" link falls back to type/id-based routing
                       // in the renderer.
          label: "Course " + id,
          addedAt: now,
        }));
        try {
          storage.setItem(BOOKMARKS_KEY(instance), JSON.stringify(migrated));
          storage.removeItem(LEGACY_PIN_KEY(instance));
        } catch {}
      } else if (legacy && !legacy.length) {
        // Empty array — still delete the legacy key so the migration runs once.
        try { storage.removeItem(LEGACY_PIN_KEY(instance)); } catch {}
      }
      const raw = storage.getItem(BOOKMARKS_KEY(instance));
      const arr = JSON.parse(raw || "[]");
      if (!Array.isArray(arr)) return [];
      return arr.filter(
        (b) => b && typeof b === "object" && typeof b.type === "string" && b.id != null
      );
    } catch {
      return [];
    }
  }

  function isBookmarked(storage, instance, type, id) {
    return getBookmarks(storage, instance).some(
      (b) => b.type === type && String(b.id) === String(id)
    );
  }

  function addBookmark(storage, instance, type, id, label, href) {
    const list = getBookmarks(storage, instance);
    const sid = String(id);
    if (list.some((b) => b.type === type && String(b.id) === sid)) return false;
    list.push({
      type,
      id: sid,
      href: href || null,
      label: label || sid,
      addedAt: Date.now(),
    });
    try { storage.setItem(BOOKMARKS_KEY(instance), JSON.stringify(list)); } catch {}
    return true;
  }

  function removeBookmark(storage, instance, type, id) {
    const list = getBookmarks(storage, instance);
    const sid = String(id);
    const next = list.filter((b) => !(b.type === type && String(b.id) === sid));
    if (next.length === list.length) return false;
    try { storage.setItem(BOOKMARKS_KEY(instance), JSON.stringify(next)); } catch {}
    return true;
  }

  function toggleBookmark(storage, instance, type, id, label, href) {
    const sid = String(id);
    if (isBookmarked(storage, instance, type, sid)) {
      removeBookmark(storage, instance, type, sid);
      return false;
    }
    addBookmark(storage, instance, type, sid, label, href);
    return true;
  }

  // The host (browser or test) is whichever object this IIFE runs
  // against. In a browser, that's `window`. In a test, we attach to
  // `globalThis` after importing the file (matching the tiles.js
  // pattern).
  const api = {
    BOOKMARKS_KEY,
    LEGACY_PIN_KEY,
    getBookmarks,
    isBookmarked,
    addBookmark,
    removeBookmark,
    toggleBookmark,
  };
  root.LecternBookmarks = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);