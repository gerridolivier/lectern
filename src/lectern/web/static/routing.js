// Pure instance-routing logic for lectern-web, split out of app.js so it can be
// unit-tested in Node (`tests_js/routing.test.mjs`) without a DOM.
//
// WHY this is a module and not three inline helpers: the bug it encodes was
// `currentInstance()` falling straight through to a hardcoded default when a
// hash carried no `?i=`. Because `api()` stamps the instance on every
// request, that single fallback silently served the WRONG university — at
// HTTP 200, with real course/grade/notification data and no error anywhere.
// A silent-fallback rule is exactly the kind of thing that rots inside an
// IIFE nobody can test. Here it is pure, exported, and asserted.
//
// Host-agnostic: attaches to globalThis for the browser, supports Node
// `import` for tests. Same convention as bookmarks.js.
(function (global) {
  "use strict";

  const DEFAULT_INSTANCE = "default"; // the server resolves it to the first connected site
  const INSTANCE_STORE_KEY = "lectern-web:instance:v1";

  // Split "#/quizzes?i=college" into { parts: ["quizzes"], params, rawQuery }.
  function parseHash(raw) {
    const body = String(raw || "").replace(/^#\/?/, "");
    const qi = body.indexOf("?");
    const path = qi === -1 ? body : body.slice(0, qi);
    const query = qi === -1 ? "" : body.slice(qi + 1);
    return {
      parts: path.split("/").filter(Boolean),
      params: new URLSearchParams(query),
      query,
    };
  }

  // Precedence, and the second clause is the whole point:
  //   1. explicit `?i=` in the hash — a deliberate, shareable choice
  //   2. the persisted instance — survives deep links, reloads, and any
  //      hash written before the instance was ever in the URL
  //   3. DEFAULT_INSTANCE — first run only
  function resolveInstance(raw, stored) {
    const { params } = parseHash(raw);
    return params.get("i") || stored || DEFAULT_INSTANCE;
  }

  // Build a link to a route, carrying the instance when it is not the
  // default (so the default stays canonical and shareable).
  function link(route, instance) {
    const base = "#/" + String(route || "").replace(/^\/+/, "");
    const qs = instance && instance !== DEFAULT_INSTANCE
      ? "?i=" + encodeURIComponent(instance)
      : "";
    return base + qs;
  }

  // Link into a quiz attempt page. `extra` carries resume/review and must
  // be MERGED with the instance — a bare "#/quiz-attempt/8401" is how the
  // instance got lost in the first place.
  function quizHref(quizId, extra, instance) {
    const params = new URLSearchParams(String(extra || "").replace(/^\?/, ""));
    if (instance && instance !== DEFAULT_INSTANCE) params.set("i", instance);
    const qs = params.toString();
    return "#/quiz-attempt/" + quizId + (qs ? "?" + qs : "");
  }

  // Routes whose <id> only means something on ONE instance. Carrying
  // it across a switch asks the other Moodle about an id it has never
  // heard of: `/quiz-attempt/8401` (an college quiz) on school
  // rendered a page offering to START that nonexistent quiz. So a
  // switch drops the detail id and lands on the list for that route.
  const INSTANCE_SCOPED_FALLBACK = {
    "quiz-attempt": "quizzes",
    "course": "courses",
    "forum": "courses",
    "discussion": "courses",
    "message": "messages",
  };

  // The instance dropdown. Preserves the whole route EXCEPT for
  // instance-scoped detail ids (see above). Keeping only parts[0] was
  // the original bug: /quiz-attempt/8401?review=830518 became
  // /quiz-attempt?i=… and the view rendered "Not found".
  function switchHref(parts, instance) {
    let route = parts && parts.length ? parts.slice() : ["today"];
    const fallback = INSTANCE_SCOPED_FALLBACK[route[0]];
    if (fallback) route = [fallback];
    const encoded = route.map(encodeURIComponent).join("/");
    const qs = instance && instance !== DEFAULT_INSTANCE
      ? "?i=" + encodeURIComponent(instance)
      : "";
    return "#/" + encoded + qs;
  }

  // instance to stamp on an API call. `undefined` means "let the server
  // resolve it" — used by the quiz start POST, which must not guess.
  function apiInstance(opts) {
    if (opts && opts.resolveInstance) return null;
    return opts && opts.instance ? opts.instance : undefined;
  }

  const api = {
    DEFAULT_INSTANCE,
    INSTANCE_STORE_KEY,
    parseHash,
    resolveInstance,
    link,
    quizHref,
    switchHref,
    INSTANCE_SCOPED_FALLBACK,
    apiInstance,
  };

  if (typeof module !== "undefined" && module.exports) module.exports = api;
  global.LecternRouting = api;
})(typeof globalThis !== "undefined" ? globalThis : this);