# AGENTS.md

Project-instructions file for AI coding agents working in this repo. This
file is the cross-agent convention (consumed by OpenCode / Codex / Cursor /
Aider / Devin / Gemini CLI / …). It is intentionally kept narrow — code
patterns and constraints specific to Lectern.

## What this project is

Lectern is a student client for Moodle: a local MCP server and a small web
dashboard (`lectern-web`) that work with any Moodle site which enables mobile
web services. Everything uses the student's own web-service token; there is
no Moodle login bypass.

The Python dashboard (`src/lectern/web/`) is **deprecated** in favour of
`site/`: fix bugs there, but don't add features. The MCP server is not
deprecated, and still relies on that dashboard's `/setup` page for sign-in.

`site/` is a separate, browser-only version of the dashboard. It shares no code
with the Python side, and its rules are in [`site/README.md`](site/README.md).
Read that before changing anything there. The rest of this file is about
`src/lectern/`, though the Moodle facts apply to both.

Notes below say "the tested sites" for facts verified live against two
university Moodle 4.5 sites (called `school` and `college` in tests and
examples). Other sites may be configured differently; re-verify before
relying on a site-specific fact.

## Sign-in and tokens

`/setup` serves `src/lectern/web/static/login.html`. Enter a blank HTTPS
Moodle address; the dashboard reads the site's public mobile configuration to
choose direct username/password sign-in or browser sign-in. Browser sign-in
stays copy-and-paste: Moodle's app launch link uses the `lectern://` scheme and
is pasted as text. See [the sign-in options](docs/sign-in-options.md).

- Direct sign-in sends the password only to the confirmed Moodle site and
  never saves it. Browser setup binds the handoff to the site and the pending
  launch (passport).
- Both modes validate the token with `core_webservice_get_site_info` before
  saving to the site store with mode 0600. Verified connections take
  precedence over `.env` for the same instance and take effect immediately.
  The `.env` path (developers) still requires restarting clients.
- Only `.env` may use bare `<NAME>_BASE_URL` / `<NAME>_TOKEN` pairs. In the
  process environment they need a `MOODLE_` prefix, because an unrelated pair
  (`GITLAB_…`) would otherwise have its secret sent as a Moodle token. Don't
  widen `instances._discover`.
- The handoff URL contains a credential even though it is Base64; never put a
  real handoff in logs, docs, tests, or issues.
- A future expiry date on Moodle's Security keys page does not prove the
  configured token works. Treat `invalidtoken` as rejection without assuming
  expiry is the cause.
- `scripts/get_token.py` uses direct Moodle password login and does not
  implement SSO.

The `#/site-settings` page manages local Moodle connections. Sign-out
replaces the instance's site record with a credential-free marker and
suppresses its `.env` fallback. A successful setup import replaces the
marker. If no instances remain, the dashboard opens `/setup`.

## How to run the tests

```
.venv/bin/python -m pytest -q
```

The full suite is hermetic: Moodle is exercised through mocks,
httpx.MockTransport and starlette TestClient, never a real site.
`tests/conftest.py` gives every test an empty saved-sites folder. Don't
introduce tests that hit the network or read the developer's own config.

## Project layout

- `src/lectern/` — server + service modules.
  - `web/` — Starlette dashboard + static SPA.
    - `app.py` — route table. Sync handlers use `@api`, async I/O handlers
      use `await run_in_threadpool(...)` and return their own JSONResponse.
    - `login_link.py` — `/setup` sign-in (mode detection, handoff check,
      validation, saving).
    - `static/app.js` — vanilla-JS SPA. No build step, no framework, no
      innerHTML for user-supplied strings. Credentials are NEVER exposed to JS.
- `src/lectern/toolsets.py` — the toolset groups. **Every new MCP tool
  must be added to exactly one set**; `tests/test_toolsets.py` enforces it.
- `tests/` — pytest, mirrors `src/`.
- `site/` — the browser-only website; its tests are in `tests_js/site/`.
- `docs/` — design notes.
- `scripts/` — one-off CLI helpers (token bootstrap, etc.).

## Credential handling — general rules

Anywhere in this codebase that touches a user credential (Moodle token,
private token, password, login handoff) follows these rules:

- Never log the credential value.
- Never return the credential value in any HTTP response body. Only counts
  / timestamps / paths come back.
- Always write the credential to disk with `os.chmod(path, 0o600)` after
  writing (and after any atomic rename).
- When the user is in the request flow (login form, pasted link), the
  credential is in scope only for the request handler — never propagate it
  into another module's globals or a class instance variable.

## Frontend conventions

- `app.js` is a vanilla-JS SPA. No build step. No framework.
- The `h()` helper is the only DOM-builder. User-supplied strings go through
  it as text nodes — never `innerHTML`, never `dangerouslySetInnerHTML`.
- The `api()` helper sets the `instance` query param automatically. Use it.
- Errors thrown by `api()` have `.message` from the server's `{"error": ...}`
  body — display them in `setPage` output, don't `alert()`.

## When you change routes

- Sync handler → use `@api`, returns a dict or Response.
- Async I/O handler → write `async def handler(request)`, call
  `await run_in_threadpool(svc.fn, ...)` for blocking work, return
  `JSONResponse(...)` directly so you can attach custom status codes.
- Error mapping: `HTTPException` goes through `_error_response`. New error
  types should be mapped there too.
- Config paths go through helpers such as `sites._sites_dir()` — don't
  hardcode `~/.config/lectern/...` elsewhere, and make the path overridable
  via an env var for tests.

## Write actions

The web dashboard exposes a small write surface on top of the read-only
view layer. All write routes go through `src/lectern/moodle_service.py`
service functions, and most service functions are also exposed as MCP
tools via `src/lectern/extended_server.py` (so an MCP user gets the
same surface as the web UI). The write surface is intentionally
bounded — see "Non-goals" below.

### Forum, favourite and notification routes

| Method | Path | Service function | Status codes |
|---|---|---|---|
| POST | `/api/forums/{id}/discussions` | `add_forum_discussion` | 201 created / 403 permission / 400 validation |
| POST | `/api/discussions/{id}/posts` | `add_forum_post` | 201 created / 403 permission / 400 validation |
| POST | `/api/courses/{id}/favourite` | `set_course_favourite` | 200 / 400 (bad id) |
| POST | `/api/notifications/mark-all-read` | `mark_all_notifications_read` | 200 |

`GET /api/courses` now also surfaces `isfavourite: bool` per course
(sourced from `core_enrol_get_users_courses.isfavourite`, defaulted to
`False` when the field is missing). The `/courses` view splits the
list into a "Starred" section (above) and an "All courses" section
(below), so starring visibly moves a course between sections rather
than just flipping a glyph — see `viewCourses` in `app.js`.

### Bookmarks (added 2026-10-04, replaces pin-cards)

The pre-bookmarks pin-cards feature ("pin courses to Today")
is replaced by a typed-bookmarks system:

- **Data model**: `lectern-web:bookmarks:v1:<instance>` is a JSON array
  of `{type, id, href, label, addedAt}`. `type` is one of `course`,
  `assignment`, `quiz`, `calendar`, `discussion`, `grade`. Per-instance
  storage matches the rest of the dashboard's localStorage usage.
- **UX**: right-click on any card / row to bookmark / unbookmark it.
  The single-item context menu replaces the visible star buttons
  the pin-cards feature used. The nav link "Bookmarks"
  shows `(N)` next to it; `#/bookmarks` lists every entry grouped by
  type, newest-first within each group.
- **Migration**: on first read per instance, a legacy
  `lectern-web:pinned_courses:v1:<i>` key (if present) is normalised to
  the new typed shape with `type:"course"` and the legacy key is
  deleted. Migration runs exactly once per instance.
- **Where the code lives**:
  - `src/lectern/web/static/bookmarks.js` — pure data layer; no DOM
    or fetch. Host-agnostic; attaches to `globalThis.LecternBookmarks` and
    supports Node import for tests.
  - `src/lectern/web/static/app.js` — `getBookmarks` /
    `addBookmark` / `removeBookmark` / `toggleBookmark` /
    `isBookmarked` wrappers pin the localStorage + current-instance
    args. `viewBookmarks()` is the dashboard. `attachBookmarkContext()`
    wires the right-click handler. `refreshBookmarksBadge()` keeps
    the nav count live.
  - `src/lectern/web/static/style.css` — `.ctx-menu` / `.ctx-item`
    popover; `.dim` for the badge.
- **Tests**: `tests_js/bookmarks.test.mjs` (Node `--test`, 20 cases
  covering add / remove / toggle / idempotency / per-instance
  isolation / migration / corruption / storage errors) wrapped by
  `tests/test_bookmarks.py` so `pytest -q` picks it up.
- **Course star vs bookmark**: the visible ★/☆ button on each course
  row in `#/courses` is the Moodle `isfavourite` field (POST
  `/api/courses/{id}/favourite`), which is a separate feature from
  the bookmarks list. Both can coexist on the same row.

### Quiz attempts (added 2026-09-24)

| Method | Path | Service fn | Status codes |
|---|---|---|---|
| POST | `/api/quizzes/{id}/attempts` | `start_quiz_attempt` | 201 created / 403 (no attempts left) / 400 (closed/validation) |
| PATCH | `/api/quizzes/attempts/{attemptid}` | `save_quiz_answers` | 200 / 400 (bad shape) |
| GET | `/api/quizzes/attempts/{attemptid}` | `get_quiz_attempt` | 200 |
| POST | `/api/quizzes/attempts/{attemptid}/submit` | `submit_quiz_attempt` | 200 / 403 / 400 |

### `mod_quiz_start_attempt` — the return shape (fixed 2026-10-13)

    start_attempt_returns() -> {attempt: {...}, warnings: [...]}

There is **no top-level `attemptid`** (the id lives at `attempt.id`) and
**no `questions` at all**. The old code unwrapped to `result["attempt"]`
and then looked for `attemptid`, which never exists there — so *every*
start returned "Moodle did not return an attempt" even when Moodle had
succeeded, leaving the user an error message plus an orphaned attempt
row they never saw. `start_quiz_attempt` now reads `attempt.id` and
follows up with `_fetch_attempt_data` so the UI gets the same
`{attemptid, state, questions}` shape a resume returns.

Any Moodle WS wrapper must be read from `*_returns()` in
`mod/quiz/classes/external.php`, not inferred from the method name. Note
`mod_quiz_view_attempt` returns only `{status, warnings}` and
`mod_quiz_get_attempt_summary` returns `{questions, totalunanswered,
warnings}` — three different shapes across the four functions added
below, and all three were wrong when first written.

UI: `#/quiz-attempt/<quizid>` renders each question's **Moodle-provided
HTML** inside a sandboxed `<iframe srcdoc>` (there are no hand-rolled
inputs — Moodle's markup is the only thing that knows the right field
names, units and widgets). Submit shows a `window.confirm` dialog first;
there is no `beforeunload` listener — the on-every-change save limits
loss to one in-flight keystroke.

### `mod_quiz_save_attempt` — the signature (fixed 2026-10-13)

    mod_quiz_save_attempt(attemptid, data=[{name, value}], preflightdata=[])

The previous implementation sent `data` as a **JSON string** and added a
`finish` parameter. Both are wrong and Moodle rejects either at
*parameter validation*, which returns the same
`[invalidparameter] Invalid parameter value detected` for "missing
required param" and "unexpected param". That is what the old UI comment
("the WS is intermittently broken on this Moodle instance") blamed on
Moodle, and why the "Save in Moodle" fallback button existed. There is
nothing wrong with Moodle.

- `data` is a real `external_multiple_structure` → it goes over the wire
  as an indexed array. Moodle's own body is
  `foreach ($data as $e) { $_POST[$e['name']] = $e['value']; }`.
- **There is no `finish` param on either call.** Finalising is
  `mod_quiz_process_attempt(attemptid, data=..., finishattempt=...)`, and
  the name is `finishattempt`, not `finish`.

- **Python bools must reach Moodle as `"1"`/`"0"`.** httpx form-encodes
  `True` as the literal `"True"`, and Moodle's `PARAM_BOOL` rejects
  anything that isn't `"1"`/`"0"` — the call comes back
  `[invalidparameter]`, which reads exactly like a missing/unexpected
  param and sends you hunting for the wrong bug. This bit three calls in
  a row (`finishattempt`, `forcenew`, …) before it was fixed once, at the
  source: **`moodle_client._flatten` now coerces every bool to `"1"`/`"0"`,
  including inside lists.** Call sites pass real `True`/`False` and never
  think about it. If you add a client, copy that coercion — live-verified
  2026-10-13 that `finishattempt=True` used to fail and the attempt
  finished the moment it encoded as `"1"`.

- **The hidden `sequencecheck` field is not optional.** Moodle's question
  engine validates page sequencing against a hidden
  `q<uid>:<slot>_:sequencecheck` input. Omit it and the submission is
  DISCARDED while `mod_quiz_save_attempt` still answers
  `{status: true}` — the answer silently never saves. Live-verified:
  answer-only → "Not yet answered"; answer + sequencecheck → "Answer
  saved". The iframe harvests these on render and the parent sends them
  with every write (`contextFields`).

- **EVERY save must carry EVERY answered field.** `mod_quiz_save_attempt`
  rebuilds `$_POST` from the payload and re-runs the engine across
  *every page*. The dashboard renders all pages of a multi-page quiz at
  once (one `_fetch_attempt_data` call returns every question), so a
  payload carrying only the field just edited **blanks every other
  answered question on the attempt** — silently, while the API still
  answers `{"status":"saved"}`. Verified live: answering 6 questions
  through the UI left 1 of 6 on Moodle. `collectAllAnswers()` asks every
  iframe for its full state and autosave uses it; a **partial gather is
  refused rather than sent**, because the questions that failed to
  report would be wiped exactly as if we had sent one field.
- **Moodle's `value="-1"` is a "no answer" sentinel, not an answer.**
  It ships pre-checked on every multichoice. Sending it back writes a
  literal -1 as the student's answer, after which the save verifier
  correctly reports the slot lost. Excluded in the iframe collect
  handler, the input listener, and the label logic.
- **The verifier must diff ALL slots, not just the ones we sent.** It
  compared before/after answered-slot sets and reports `cleared_slots`.
  Checking only the payload's own slots is blind by construction to the
  damage, because every page Moodle wiped is a page we did not send —
  which is why it reported "saved" while data was being destroyed.
- **A save must READ BACK before reporting success.**
  `mod_quiz_save_attempt` answers `{status: true}` even when the question
  engine discarded the submission. So "the call succeeded" proves nothing.
  `save_quiz_answers` re-reads `mod_quiz_get_attempt_summary` and returns
  `{"status":"error","lost_slots":[…]}` if any slot we sent a non-empty
  value for is still unanswered. A deliberately cleared input (empty
  value) is NOT treated as lost, and a failed read-back never invents a
  false "lost" report.
- **A submit must never clear the current page.** `save_quiz_answers(finish=True)`
  and `submit_quiz_attempt` both refuse when Moodle already holds answers
  for that page and the caller sent none. That is the guard for the
  corruption below, and it is why the old `POST /submit` door is safe to
  keep.
- **Do not trust `stateclass` for "answered".** Moodle reports
  `notyetanswered` for EVERY question on an unsubmitted attempt — it only
  grades once the attempt is finished — so the side panel showed "Not yet
  answered" on questions the student had answered. The question's own
  HTML is the truth (checked radios carry `checked`; text inputs carry
  their value), so `buildQuestionCard` derives the label from that.
- **A data-less submit DESTROYS the answers on the current page.**
  `process_attempt` rebuilds `$_POST` from `data` and re-runs the engine
  for the attempt's current page. Submit with no `data` and Moodle sees a
  blank page: every answer on it flips to "not answered" and the attempt
  is finalised. Live-verified — a correctly saved answer came back
  `notanswered` after a data-less submit. So `confirmAndSubmit` gathers
  the full field state from every question iframe (`lectern-quiz-collect`)
  and submits that, never just the pending edits. `submit_quiz_attempt`
  is documented as unsafe for the same reason; prefer
  `save_quiz_answers(..., finish=True)`, which carries `data` through.
- **Key answers by field NAME, never by slot.** One slot can own several
  inputs (multianswer → `_sub1_answer`, `_sub2_answer`, `_sub3_answer`),
  so a slot-keyed map silently drops all but the last.

Both the parameter shape and the array-vs-string question were verified
live against college on 2026-10-13: the old shape fails validation,
the new one returns `{status: true}`.

### Retaking a finished quiz

A finished quiz shows **View review + Retake**, not just View review.
Moodle permits unlimited re-attempts on most of these (the college
topic quizzes report `attempts = 0`), and hiding the retake forced the
user into Moodle's own UI to redo one. Retake routes to the attempt page
rather than POSTing directly, so the write still needs an explicit click.

`POST /api/quizzes/<id>/attempts` on a quiz with only *finished*
attempts starts a new one — verified live on college Topic 6 (HTTP 201,
new attempt after a finished one). The only refusal is
`[attemptstillinprogress]`, which means there is an unfinished attempt
to resume first; `forcenew` would abandon it, so the dashboard never
sends it unasked.

### Review can be switched off per quiz — not a bug

`mod_quiz_get_attempt_review` answers `[noreview]` when the lecturer
disabled review for that specific quiz, and `[nopermissions]` when the
token's role lacks `mod/quiz:reviewmyattempts`. Neither is fixable from
here. In one sample of finished attempts, about one in seven was refused.

The gradebook is NOT a fallback for those — the matching columns come
back `graderaw: null` with `grade_status` saying "hidden by the
lecturer" or "not marked yet". So for roughly one finished attempt in
seven, no mark is retrievable by any means. Don't treat that as a bug
and don't keep hunting; surface it plainly and point at the Grades page.

`showReview` in `app.js` maps both codes to that explanation.

### One layer turns Moodle codes into sentences

`web/errors.py` is the ONLY place that turns a failure into copy.
`_error_response` used to emit `str(exc)` verbatim, i.e. literally
`[attempterror] … because: {$a}` into the DOM. Two bugs came out of that
one gap: `#/messages` showed `[disabled] Messaging is disabled on this
site`, and a dead discussion URL showed a raw PHP fatal.

Rules the table encodes:
- a **disabled feature is a state, not a failure** — `/api/messages/conversations`
  returns 200 `{"enabled": false, "message": …}` rather than a 400 that
  renders as an error banner on a nav item that can never work
- a **missing record** is "pick another", not a stack trace
- **never claim a permission problem without checking.** A refused
  review has two causes — the attempt may live on the other Moodle, or
  the role may genuinely lack `mod/quiz:reviewmyattempts` — and they
  look identical in the error. `quiz_attempt_review` cross-checks the
  other instances and answers **409 with routing copy** when it finds
  the attempt elsewhere. Telling a student their account can't review,
  when the real problem is that we asked the wrong server, costs them a
  mark.

### What Moodle supports that the clone did NOT (added 2026-10-20)

A diff of school's 449 enabled web services against the 61 lectern
actually called found a long list of "available" functions that are
**dead ends for a student** — do not implement them:

- `core_search_get_results` — **global search is disabled on this
  Moodle** (`[globalsearchdisabled]`). The dashboard's own search is the
  right answer, not a wrapper.
- `gradereport_user_get_grades_table` — teacher-only
  (`[nopermissions]`).
- `core_completion_get_course_completion_status` / `..._update_...` —
  `[cannotviewreport]` / `[nocriteriaset]`; the courses have no
  completion criteria.
- `core_course_get_updates_since` — needs a timestamp.

What was added, and the Moodle facts that shaped it:

- **`list_assignments_detailed`** — submission state, mark, feedback and
  due date per assignment. `mod_assign_get_submissions` and
  `mod_assign_get_grades` **reject every parameter shape**
  (`assignmentid`, `assignid`, ±`userid`/`groupid`) with
  `[invalidparameter]`; `mod_assign_view_assignment_status` is not
  registered. The working call is
  `mod_assign_get_submission_status(assignid=…)`, and the MARK comes
  from `feedback.grade.grade` — the gradebook's `assign` columns are
  empty on this instance even for graded assignments.
- **`get_activity_content(cmid)`** — opens a course activity (Page, URL,
  Book, Label, Resource, Forum, Wiki, Database, Lesson, Assignment,
  Choice, SCORM, Workshop, H5P, Journal) so the clone can do what
  Moodle's own tabs do. **`mod_*_view_*` are event triggers, not content
  getters** — `mod_page_view_page`, `mod_url_view_url`,
  `mod_book_view_book`, `mod_resource_view_resource`,
  `mod_forum_view_forum`, `mod_scorm_view_scorm`,
  `mod_workshop_view_workshop` and `mod_assign_view_assign` all answer
  `{status: true, warnings: []}`. The content comes from the
  `mod_*_get_*_by_courses` getters.
- **`get_course_navigation`** — categories, recently-accessed courses,
  the enrolled timeline. `core_course_get_categories` returns a bare
  LIST, names the parent field **`parent`** (not `parentid`) and exposes
  neither `coursenumber` nor `visible`. Also:
  `core_course_get_enrolled_courses_by_timeline_classification` omits
  hidden courses, so `timeline.all` is **not** the enrolled list.

Two traps worth keeping in mind:

- **The course-contents payload has no activity instance id.** A module
  is `{id: <cmid>, name, modname, url, description, files}` — `id` is
  the COURSE MODULE id. Raw `core_course_get_contents` does carry
  `instance`; the repo's own projection drops it. Resolve through
  `core_course_get_course_module(cmid)` when an instance is needed.
- **`instance` in these payloads means the ACTIVITY's instance id (an
  int), not the site name.** It collides with the `instance: str`
  parameter, which is why it is worth stating outright.

### Per-activity state — the `modules/` package (added 2026-10-20)

`moodle_service.py` was ~4000 lines and growing, so the newer, narrower
surfaces live in `src/lectern/modules/` instead — one module per Moodle
module family, each with its own hermetic test file:

| module | owns | wsfunctions |
|---|---|---|
| `quiz_extras` | best grades, access rules, attempt review | `mod_quiz_get_user_best_grade`, `mod_quiz_get_quiz_access_information`, `mod_quiz_get_attempt_access_information`, `mod_quiz_get_attempt_review`, `mod_quiz_get_attempt_summary`, `mod_quiz_get_quiz_feedback_for_grade` |
| `progress` | lessons, H5P, SCORM, xAPI, action events | `mod_lesson_*`, `mod_h5pactivity_*`, `mod_scorm_get_scorm_*`, `core_xapi_get_state*` |
| `submissions` | workshops, databases, journals, glossaries, wikis | `mod_workshop_*`, `mod_data_*`, `mod_glossary_*`, `mod_wiki_get_*` |
| `feedback` | feedback (survey) activities | `mod_feedback_get_*` |
| `social` | comments, ratings, notes, chat, people | `core_comment_get_comments`, `core_rating_get_item_ratings`, `core_notes_get_course_notes`, `mod_chat_get_*`, `core_enrol_search_users` |
| `overview` | **parent-owned**: joins the five by cmid | — |

Rules for a module in that package:

- It imports from `..moodle_service` and `..instances`. It does **not**
  import `..web` or `..server` (a test asserts it).
- It never imports the package's `__init__` (no import cycles).
- Every Moodle-facing function takes `instance: str = DEFAULT_INSTANCE`.
- **It never raises for a Moodle refusal.** It returns
  `{"status": "error", "reason": "..."}`, and a single inaccessible
  activity never empties a list — it goes into `notes`.

`overview.course_activity_state(course_id)` is the join the dashboard uses:
it calls each family's per-COURSE aggregate (about five Moodle calls each)
and merges by cmid, so a course with a hundred activities costs the same
handful of calls as one with ten. The state vocabulary is exactly six
words — `graded`, `submitted`, `completed`, `in_progress`, `not_started`,
`unknown` — and `overview._normalise_state` maps each family's own word
onto one of them. **"unknown" is a real answer, not a failure:** there is
no per-activity API for every activity type, and Moodle's generic
completion tracking is off for most of these courses.

New routes: `GET /api/courses/{id}/state`, `GET /api/quizzes/state`,
`GET /api/quizzes/access?quiz_id=N`, `GET /api/quizzes/attempts/{id}/view`,
`GET /api/progress/activity?cmid=N`, `GET /api/feedback/course?course_id=N`,
`GET /api/submissions/course?course_id=N`, `GET /api/social/course?course_id=N`.

### Fan out INSIDE a family, never ACROSS families (measured 2026-10-20)

Reading the six module families **concurrently** made the rollup SLOWER:
**61s on one large course against 45s sequential**. Six families fanning out at
once saturate Moodle's own PHP workers on a shared academic server, and
the per-request latency rises faster than the parallelism saves. The
client's pool is `max_connections=16`, so the requests queue — and the
queue is on a server that is already loaded.

The fan-out belongs **inside** a family, where it is over one kind of
activity: one worker per quiz, one worker per SCORM package. That is
where the wins are (34s → 5s on a thirty-quiz course).

Two other Moodle-cost facts the same measurement turned up:

- **`mod_scorm_get_scorm_sco_tracks` is a SECOND source of the cmi data
  that `mod_scorm_get_scorm_user_data` already returns** — one call per
  SCO, forty-odd calls on a course with a dozen packages. The status and
  the score come from the user data; `scorm_progress(include_tracks=False)`
  skips the rest.
- **The quiz's `timeopen` / `timeclose` come free with the quiz list**
  (`mod_quiz_get_quizzes_by_courses`), so "is it open?" needs no
  `mod_quiz_get_quiz_access_information` call. That call costs two more
  per quiz and is only worth it for the richer reasons (password, IP,
  attempt limit) — `GET /api/quizzes/access` still provides it.

### Moodle traps in the wave-2 surfaces (verified live 2026-10-20)

- **Every `mod_quiz_*` wsfunction takes the ACTIVITY INSTANCE id, never
  the cmid.** The cmid answers `[invalidrecord] Can't find data record in
  database table quiz.` — which reads like "bad id", not "wrong id
  space". `mod_quiz_get_quizzes_by_courses` carries both (`id` =
  instance, `coursemodule` = cmid). Note
  `mod_quiz_get_activities_by_courses` is **not enabled** on either
  instance; `mod_quiz_get_quizzes_by_courses` is.
- **`mod_quiz_get_quiz_feedback_for_grade` needs `quizid` AND `grade`
  (a float).** Both are required; every other shape — including the
  plausible `gradeid` — answers `[invalidparameter] Invalid parameter
  value detected`.
- **`[noreview]` and `[nopermissions]` come from the attempt-review
  calls, not from the access call.**
  `mod_quiz_get_quiz_access_information` only reports the
  `canreviewmyattempts` *capability*. Telling a student "your account
  can't review" when the real cause is "the lecturer switched review off
  for this quiz" costs them a mark.
- **The open/close message is identical in both directions.**
  "This quiz is currently not available." means *not yet open* AND
  *already closed*. You cannot tell them apart from the message — read
  the quiz's own `timeopen` / `timeclose`.
- **Two different reason lists, two different meanings.**
  `preventaccessreasons` = the quiz is unreachable (window, password,
  IP). `preventnewattemptreasons` = you cannot start *another* attempt
  (the attempt limit). The attempt limit does **not** appear in the
  first list.
- **The attempt-review payload has a per-question `mark`** (PARAM_RAW
  string, `''` when unanswered). The *summary* payload has no mark at
  all.
- `mod_quiz_get_attempt_summary` is gated twice: `[attempterror]` for a
  closed window, `[attemptalreadyclosed]` for a finished attempt. Both
  are Moodle gating the live attempt screen, not broken calls.
- `mod_quiz_view_*` remain event triggers: `{status: true, warnings: []}`,
  no content, and they write a log event.
- **`mod_feedback_get_feedbacks_by_courses` answers under `"feedbacks"`,
  not `"feedback"`, and takes `courseids` (a list of course ids).** A
  scalar `courseid` is refused with `[invalidparameter]`.
- **The cmid in a feedback record is `coursemodule`, not `cmid`.**
- **`timeopen` / `timeclose` / `timemodified` are optional properties
  Moodle strips for students** (anything without `mod/feedback:edititems`).
  "Is it open?" and "have I submitted?" must come from
  `mod_feedback_get_feedback_access_information` (`isopen` /
  `isalreadysubmitted`).
- **`mod_feedback_get_last_completed` carries no answers** — only
  `timemodified`. The answers are in `mod_feedback_get_finished_responses`,
  one row per item (`item` → `value`).
- `mod_feedback_get_items` names the type `typ`, not `type`, and
  `options` is a string, not a list.
- **A course the caller cannot see is a WARNING, not an error:** Moodle
  returns 200 with `{"item": "course", "warningcode": "1", "message":
  "No access rights in course context"}`.
- The teacher-only analysis calls refuse with `nopermission`
  (**singular**), not `nopermissions`.
- **`mod_questionnaire` is a different plugin from `mod_feedback`** —
  same idea, different tables, different wsfunctions, different URL.
  Easy to confuse when scanning `core_course_get_contents`. On the tested
  sites the survey activities were all `questionnaire`, and no
  `mod_feedback` activity existed. `mod_questionnaire`'s only enabled function is the SUBMIT
  one — its read API is not enabled for our token.
- `core_course_get_courses_by_field` with `field=""` times out (it
  returns every course). Enumerate via `core_course_get_categories` →
  `field="category"` instead.
- **`core_course_get_contents` carries `visible` and `uservisible` per
  module, and `uservisible: false` is exactly what makes Moodle answer
  `[requireloginerror] Course or activity not accessible.`** A course
  can mix hidden quizzes, pages, forums and other activities among visible
  ones. Filter on
  `uservisible` before asking for an activity's content, or you will
  collect refusals that look like broken calls. **The repo's own
  `get_course_contents` projection DROPS both flags** — it keeps only
  id/name/modname/url/description/files.
- **Some `mod_*_get_*_by_courses` functions return a BARE LIST, others
  return a dict with a key.** `mod_forum_get_forums_by_courses` returns
  a bare list; `mod_chat_get_chats_by_courses` returns
  `{"chats": [...]}`. Read the `*_returns()` in `classes/external.php`
  rather than assuming.
- **A course module has THREE ids, and mixing them up is silent.** The
  **cmid** (the module's `id`), the **activity instance** (the module's
  own `instance`), and the **context id** (`contextid`). The first two
  are already in this AGENTS.md; `contextid` is the third, and it is
  what xAPI wants. `core_course_get_contents` carries it as
  `contextid` — but the repo's own `get_course_contents` projection
  DROPS it.
- **Several `mod_scorm_*` functions need a parameter that LOOKS
  optional but is REQUIRED.** `mod_scorm_get_scorm_attempt_count` needs
  `userid`; `mod_scorm_get_scorm_user_data` needs `attempt`;
  `mod_scorm_get_scorm_sco_tracks` needs `scoid` **and** `userid`.
  Omitting any of them answers `[invalidparameter] Invalid parameter
  value detected` — the SAME error as a wrong parameter name, which is
  what makes this so hard to debug.
- **An unknown parameter and a missing required parameter produce the
  same error** — `[invalidparameter] Invalid parameter value detected`
  never names the offending parameter. `PARAM_ALPHA` also rejects the
  empty string, so `letter=""` and `sortby=""` are `invalidparameter`
  too. **And `[invalidparameter]` also does NOT prove the shape is
  wrong** — a context id that matches no record produces no context, and
  `validate_context()` throws the same generic message. Always re-probe
  with a REAL id before concluding the parameters are wrong.
- **`core_course_get_enrolled_courses_with_action_events_by_timeline_classification`
  returns only the COURSES, not the events.** There is no
  `actionevents` key in the payload. The events come from
  `core_calendar_get_action_events_by_courses(courseids=[…])`, whose
  shape is `{"groupedbycourse":[{"courseid","events",…}]}`. The
  parameter is `classification` (values `future|inprogress|past`), not
  `timeline` — passing `timeline=` is `invalidparameter`.
- **xAPI's parameter names are camelCase and its value types are
  unusual**: `component`, `activityId` (a full URL IRI), `agent` (a
  JSON string that must resolve to a Moodle user via `account` or
  `mbox` — a bare `name` is refused), `stateId` (letters, digits, `_`
  and `-` only — **a dot is rejected**, so `cmi.core.lesson_status`
  fails and `cmi_core_lesson_status` passes).
- **Moodle 4.5 core ships an xAPI handler for `mod_h5pactivity`
  only.** `mod_scorm` answers `[Unknown handler] error/Unknown handler`,
  so xAPI state is never where a SCORM package records progress.
- **A SCORM package that was never opened reports EMPTY STRINGS, not
  nulls** — `cmi.core.lesson_status` comes back as `""`. Treat an empty
  status as "not attempted"; do not render it as a state.
- **`mod_workshop_get_submission` and
  `mod_workshop_get_submission_assessments` take a `submissionid`, not
  a `workshopid`** (the plural `mod_workshop_get_submissions` takes
  `workshopid`). Passing `workshopid` to the singular ones is
  `invalidparameter`.
- **The journal plugin's `journalid` parameter is the COURSE MODULE
  id, not the journal's instance id.** `mod/journal` is NOT in Moodle
  core (it is `elearningsoftware/moodle-mod_journal`), so its parameter
  names cannot be read off Moodle's source — this was established live
  on 2026-10-20. The repo's `_journal_entry` helper passed the instance
  id, so `get_activity_content` could never return a journal entry;
  fixed 2026-10-20.
- **`mod_wiki_get_subwiki_pages`'s `sortby` / `sortdirection` /
  `includecontent` live under an `options` structure** — passing them
  top-level is `invalidparameter`. Use the defaults.
- `mod_glossary_get_entries_by_author` requires `letter`, and
  `letter="ALL"` means every author.
- **A workshop that hides reviewer names makes Moodle answer
  `reviewerid: 0`** — an assessor with no name is a setting, not a
  failure.
- The data web service does not expose `data_records.entry_status`.
- **`mod_workshop_get_user_plan` nests one level deeper than its
  siblings**: `{"userplan": {"phases": [...]}}`. But
  `mod_workshop_get_workshop_access_information` and
  `mod_workshop_get_grades` answer FLAT (no wrapper key).
- The `mod_*_get_*_by_courses` summaries carry the cmid as
  **`coursemodule`** (workshop, data, glossary, wiki all do) — one call
  gives both the cmid and the activity instance.
- **`mod_wiki_get_page_for_editing` is write-ish**: it renews a page
  lock and needs `mod/wiki:edit`. Prefer `mod_wiki_get_subwiki_pages`
  for listing.

### Most activity types may never appear

The per-family surfaces above are implemented, but on the tested sites
most of the activity types they cover never appeared in the student's
courses. The paths exercised live were quizzes, assignments, SCORM and
workshops, plus the read-only calendar and timeline surfaces. Lessons,
H5P, databases, glossaries, wikis and `mod_feedback` were absent, and
the survey activities that did exist were `mod_questionnaire`, whose read
API was not enabled. The absent types answer "nothing there" rather than
failing.

### The social layer — mostly refusals, and each one means something

- **The comment API takes `contextlevel` + `instanceid`, NOT
  `contextid`.** Passing a `contextid` answers `[invalidparameter]
  Invalid parameter value detected` — the same error as a missing
  required parameter, and Moodle never echoes the offending name.
  `core_course_get_course_context` and
  `core_course_get_contexts_by_course_id` are **not enabled**, so a
  context id cannot be resolved — and does not need to be.
- **`comment::validate()` calls the module's comment-validate callback
  with a default of `false`**, so a module without that callback answers
  `[invalidcommentparam]` regardless of the area and itemid you pass.
  In Moodle 4.5 core only `mod_assign` and `mod_data` declare
  `FEATURE_COMMENT`; `mod_page` and `mod_forum` have no comment support
  at all — which is why every comment call on these courses refuses.
- **`core_rating_get_item_ratings` needs SEVEN required parameters**:
  `contextlevel`, `instanceid`, `component`, `ratingarea`, `itemid`,
  `scaleid`, `sort`. The rating area is per-module (`"post"` for a
  forum, never `"rating"`). **`scaleid=0` is fatal** — Moodle's
  `make_grades_menu()` returns an empty menu and `max()` raises,
  surfaced as `[unknown] max(): Argument #1 ($value) must contain at
  least one element`.
- **Moodle returns a rating as the scale LABEL, not a number** — "3" on
  the default scale, "Good" on a named one. An average is only
  computable when the label parses as a number.
- **`mod_forum_get_discussions` does not exist** — it is
  `mod_forum_get_forum_discussions`. Calling an unregistered wsfunction
  answers `[invalidrecord] Can't find data record in database table
  external_functions.`, not "unknown function".
- **`core_enrol_get_users_courses` needs an explicit `userid`**; with no
  parameters it answers `[invalidparameter]`.
- **`user.address` is NOT an e-mail address on these instances** — it
  holds a student/office number (`"ROOM 101"`, `"LAB 2002"`,
  `"OFFICE UNKNOWN"`). Never surface it as one.
- **`mod_chat_login_user` is a write in disguise.** It is the only
  source of a `chatsid`, and it inserts a `chat_users` row and can post
  a "user joined" message into a shared log that other students read.
  Never call it from a read surface — `mod_chat_get_sessions` carries
  the users instead.
- **Moodle's refusal vocabulary is code-only**: `nopermissions`,
  `nopermission` (singular), `accessexception` and
  `requireloginerror` are four distinct codes that all mean roughly
  "not allowed". `core_user_view_user_profile` for YOUR OWN id answers
  `{"status": true, "warnings": []}` — no profile payload at all.
- **The one social surface that works is `core_enrol_search_users`** —
  a bare list of `{id, fullname, profileimageurlsmall, profileimageurl}`,
  and `core_user_get_users_by_field(field="id"|"username", values=[…])`.
  No e-mail, no roles.
- `core_notes_get_course_notes` answers `[nopermissions] … (View
  notes)`; `core_rating_get_item_ratings` answers `[noviewrate]`
  because every forum here has `assessed=0`;
  `core_user_view_user_profile` for another user answers
  `[cannotviewprofile]`.

### The write surface — the `modules/` write family (added 2026-10-20)

Four more modules under `src/lectern/modules/`, all WRITES:

| module | owns |
|---|---|
| `polls` | reading a poll's options, casting a vote |
| `annotations` | mark complete, comment, rate, personal note, forum favourite |
| `contributions` | workshop submission, journal entry, database entry, glossary entry, wiki page, withdraw an assignment, questionnaire |
| `messaging` | reply in a conversation, direct message, contact request, favourite, find a recipient |

The MCP half of the write surface lives in **`extended_server.py`**, not
`server.py` — a write changes something on the institution's servers, so
it should only be in a client's context when the user asked for it.

**The one thing to know before writing any of it:**

> **`[invalidparameter] Invalid parameter value detected` does NOT prove
> the parameter shape is wrong.**

`external_api::get_context_from_params()` resolves the context with
`IGNORE_MISSING`, so a context id that matches no record produces NO
context, and the next line — `validate_context()` — throws
`invalid_parameter_exception('Context does not exist')`. That reaches the
client as the *same* generic message a missing or misspelled parameter
produces. **A probe with a made-up id therefore proves nothing on its
own** — probe again with a REAL id and compare the codes. The comment and
rating probes both looked like shape errors and were not.

An unknown key and a missing required key also share the code
("Unexpected keys (…) detected in parameter array" vs "Missing required
key…"), and Moodle's `debuginfo` — which says which — is stripped from the
response unless `debugdeveloper` is on.

### What each write actually does on THESE instances (verified live 2026-10-20)

- **COMPLETION IS THE ONE WRITE THAT WORKS.**
  `core_completion_update_activity_completion_status_manually(cmid,
  completed)` answers `{"status": true, "warnings": []}`. It needs the
  COURSE to have completion enabled (`completionnotenabled` otherwise) and
  the ACTIVITY to be manually tracked (`cannotmanualctrack` for an
  auto-tracked one, e.g. a quiz with `completion = 2`). Live-verified on
  a label: marked complete, read back as
  `state: 1`, then set back to `state: 0`. It is the student's own
  progress record and fully reversible.
  **Completion tracking is on in some courses and off in others**, even on
  one site; where it is off, the write is refused with
  `completionnotenabled`.
- **COMMENTS ARE REFUSED, and the read and the write agree.** The API is
  `core_comment_add_comments(comments = [{contextlevel, instanceid,
  component, content, itemid, area}])` — it does **not** take a
  `contextid`, it takes `contextlevel` ("module") plus `instanceid` (the
  cmid) and resolves the context itself. A comment area only exists for a
  module type with an `*_comment_validate` callback, and in Moodle 4.5
  core only `mod_data` and `mod_glossary` have one. **`mod_assign`
  DECLARES `FEATURE_COMMENT` but ships no `assign_comment_validate`**, so
  it is refused too. Every module on these courses answers
  `[invalidcommentparam] Invalid comment parameters`.
- **RATINGS ARE REFUSED, because every forum is unassessed.**
  `core_rating_add_rating(contextlevel, instanceid, component, ratingarea,
  itemid, scaleid, rating, rateduserid)` — `instanceid` is the **cmid**,
  `ratingarea` for a forum is `"post"` (never `"rating"`), `itemid` is a
  post id and `rateduserid` is that post's author. **`scaleid` must be a
  REAL scale id: `scaleid = 0` makes `make_grades_menu()` return an empty
  menu and `max()` then dies with `[unknown] max(): Argument #1 ($value)
  must contain at least one element`.** A forum with `assessed = 0` is
  refused with `[ratepermissiondenied]`.
- **NOTES ARE REFUSED FOR A STUDENT.** `core_notes_create_notes(notes =
  [{userid, publishstate, courseid, text, format, clientnoteid}])` takes
  **`publishstate`** — "personal", "course" or "site" — NOT `ispublished`;
  the `ispublished` name belongs to no Moodle 4.5 API. The write answers
  `[nopermissions] … (Manage notes)`.
- **MESSAGING IS DISABLED SITE-WIDE on both instances**
  (`core_webservice_get_site_info` → `"messaging": 0`). Every
  `core_message_*` function — reads AND writes — answers `[disabled]
  Messaging is disabled on this site`. The code path is correct and will
  work if the site enables it. `core_message_send_instant_messages` has
  **no subject parameter**, and starring/unstarring are two functions
  (`…set_favourite_conversations` / `…unset…`), not one with a flag.
- **A POLL VOTE WORKS.** `mod_choice_submit_choice_response(choiceid =
  <the activity INSTANCE id>, responses = <an indexed array of option
  ids>)`. Two traps: passing the cmid answers `[invalidcoursemodule]
  Invalid course module ID` (the same error a non-existent poll gives),
  and **an option id is in the `choice_options` global sequence** shared
  by every poll on the site — a stale id from another poll is a real vote
  on the wrong question, so validate membership before writing.
  `mod_choice_get_choice_options_response` does not exist; the student's
  own answer is the `checked` flag on each option. `mod_choicegroup` is a
  DIFFERENT plugin whose cmids sit in the same id range — check
  `modname`, never the id range.
- **WORKSHOP / JOURNAL / DATA / GLOSSARY / WIKI / QUESTIONNAIRE** — see
  `src/lectern/modules/contributions.py`'s docstring for the exact
  parameter shapes. The headline traps: `mod_workshop_add_submission`
  takes `workshopid` + `title` + `content` (NOT a JSON-string
  `submission` parameter); `mod_data_add_entry`'s `value` must be JSON
  **encoded**; `mod_glossary_add_entry` requires `definitionformat`;
  `mod_assign_remove_submission` takes `userid` + `assignid` (the
  assignment's own id, not the cmid) and **destroys the submission**;
  `mod_questionnaire`'s answer names must be
  `response_<questionnaireid>_<questionid>`.

### Forum ids: a discussion is not a post, and a post is not a discussion

- **`mod_forum_add_post` is GONE in Moodle 4.5** — it is in no
  `db/services.php`, and calling it answers `[invalidrecord] Can't find
  data record in database table external_functions.` **The repo's
  `add_forum_post` called it, so the clone's forum reply had never
  worked.** Fixed 2026-10-20.
- **`mod_forum_add_discussion_post` takes a parent POST id**, not a
  discussion id — "the post id we are going to reply to (can be the
  initial discussion post)". A top-level reply needs the discussion's
  FIRST post, which is the one with no `parentid`. Sending an extra
  `discussionid` key answers `[invalidparameter]`.
- **`mod_forum_get_forum_discussions(forumid)` answers each discussion
  with an `id` that is the id of its FIRST POST and a `discussion` that
  is the id every forum call wants.**
  `mod_forum_get_discussion_posts(discussionid = <the id>)` dies with
  `[unknown] Call to a member function get_forum_id() on null`; the same
  call with the `discussion` value works.
- **A forum favourite is a DISCUSSION favourite.** Moodle has no per-post
  favourite: `mod_forum_toggle_favourite_state(discussionid, targetstate)`
  stores the flag against ("mod_forum", "discussions", discussion id).
- `mod_forum_get_discussion_posts` uses `parentid`, not `parent`.

### Moodle 4.5's external files are not where you expect

`message/externallib.php`, `mod/forum/externallib.php`,
`notes/externallib.php`, `mod/questionnaire/externallib.php` — the
`classes/external.php` paths **404** on `MOODLE_405_STABLE`. Fetch the
file, then read `*_parameters()` and `*_returns()` from it.
`db/services.php` has **no `arguments` key**.

### Course sections are collapsible

`#/course/<id>` renders every section of a course. A long course can have 16, so
showing them all expanded meant a very long page for no reason. Each
section is now a `<details>`/`<summary>` pair, folded by default, with
the activity count on the header so the folded list is still scannable.
"Expand all" / "Collapse all" sit above the list.

The open set is remembered **per course AND per instance**
(`lectern-web:course-sections:v1:<instance>:<courseid>`) — a data-science course
and a CS course are different worlds and one toggle cannot serve both.
First visit folds everything; corrupt storage degrades to "no
preference" rather than throwing. The rules live in
`web/static/course-sections.js` (pure, Node-tested) so they can be
asserted without a browser.

### The attempt id must live in the URL

`start()` and `resume()` both call `pinAttemptToUrl()`, which writes
`#/<route>/<id>?resume=<attemptid>&i=…` via `history.replaceState`.
Without it, starting an attempt and then reloading (or bookmarking, or
pressing back) landed on a bare `#/quiz-attempt/<quizid>` with no resume
id — so the page had no idea which attempt was open and asked the user to
click Start again, on top of the one they already had.
`replaceState`, not `location.hash`, so it does not fire hashchange and
re-enter the view from the top.

### Moodle's theme CSS needs a revision segment

`/theme/styles.php/<theme>/<rev>/<type>` — the two-segment form
`/theme/styles.php/<theme>/all` **404s on Moodle 4.x**, so every question
rendered with no theme CSS at all. `-1` means "current revision" and
serves the real bundle (2.4 MB, browser-cached). Verified 200 on both
instances.

### The iframe auto-height was a feedback loop, and it ate icons

Two rendering bugs, both visible only in a browser.

**Auto-height could only ever grow.** The resize script measured
`Math.max(documentElement.scrollHeight, body.scrollHeight)`. Inside an
iframe, `documentElement.scrollHeight` is at least the VIEWPORT height —
so once the parent grew the frame to fit, that growth became the next
measurement, and the frame could never shrink back. One question was
stranded at **2431px around ~575px of content**. It now measures the
union of `document.body.children`' boxes, which is viewport-independent,
so shrinking works again. Some themes also stretch `html/body` to fill the
viewport, so `compatCss` forces `height:auto`.

**The icon webfont's failure was NOT cosmetic.** I had documented the
CORS-blocked font as a harmless fallback. It was not: some themes draw their
icons (and Moodle's custom radio) as `::before`/`::after` glyphs, and
with the font unavailable those private-use codepoints rendered as
**stray letters** — a blue "K" beside "Remove flag", an "L" beside
"Flag question". Pseudo-element content is invisible to `textContent`,
so this has to be read back via `getComputedStyle(el, '::after')`.
`dropBrokenIcons()` tags them per-pseudo (`lectern-broken-before` /
`lectern-broken-after`) — per-pseudo because collapsing both took the radio
circle with them — and `compatCss` then restores the **native**
`appearance:radio` / `appearance:checkbox`, because once the glyphs are
gone nothing else draws the control and it becomes invisible.

The theme typeface still falls back to a system font. That part IS
cosmetic, and restoring `allow-same-origin` would fix it but re-opens
the iframe-escape risk, so the typeface is the right thing to lose.

### Rendering question images (`/api/moodle-file`)

Question `<img>` tags point at `/pluginfile.php/...`, which
authenticates off the browser's MoodleSession cookie. The iframe has no
session, so **every question diagram 401s** — for a data question the
diagram is the question, so this made quizzes unreadable.

`_rewrite_question_images` repoints those srcs at `/api/moodle-file`,
which the **server** fetches with the token it already holds (the token
never reaches the browser — see the credential rules above). Three traps
this encodes:

- Moodle emits pluginfile srcs **absolute**, not relative.
- The rewritten URL must be **absolute too**. The iframe carries
  `<base href="https://<moodle>">`, and a src beginning with `/`
  resolves against the BASE's origin — so `/api/moodle-file` would be
  fetched from Moodle and 404. Visual testing caught this one; curl
  could not, because curl never applies a `<base>` tag.
- A token does **not** authenticate plain `/pluginfile.php` (it 303s to
  the login form). The web-service variant `/webservice/pluginfile.php`
  is the one that accepts it.

The proxy is deliberately narrow — `path` must start with
`pluginfile.php/`, and `..` or `://` is rejected — so it cannot be turned
into SSRF against another host.

The `_coerce_attempt_answers` helper accepts both `{slot, value}` (UI
shape) and `{name, value}` (Moodle's native shape) so callers don't
have to know the internal `q<slot>` convention.

### Per-attempt quiz tools (added 2026-10-12)

Four Moodle wsfunctions are now wrapped as MCP tools in `server.py`, all
verified enabled on school + college (Moodle 4.5.8):

| Tool | wsfunction |
|---|---|
| `get_quiz_attempt_data` | `mod_quiz_get_attempt_data` |
| `view_quiz_attempt` | `mod_quiz_view_attempt` |
| `get_quiz_attempt_review` | `mod_quiz_get_attempt_review` |
| `get_quiz_attempt_summary` | `mod_quiz_get_attempt_summary` |

Two facts the live instance established that a future agent must not
undo:

- **`get_attempt_data` and `get_attempt_summary` need an OPEN quiz
  window.** Once it closes they answer `[attempterror] You are not
  allowed to attempt this quiz at this time because: {$a}`. That is
  Moodle gating the attempt screen, NOT a disabled function and NOT a
  bad id — don't go re-checking the wsfunction registration. Only
  `get_attempt_review` keeps working afterwards, which makes it the
  right call for "what did I score".
- **`stateclass` is NOT a correctness signal.** Measured across 83
  questions on 15 finished attempts: Moodle returned `complete` for 38
  graded questions and `correct` for only 29, so counting `stateclass
  == "correct"` reports "0 correct of 18" on a quiz the user scored on.
  The per-question mark only appears in the question's HTML (35% of
  questions) and the rest signal through `status`. `_tally_review_questions`
  prefers the mark, falls back to status, and returns **unclassified**
  rather than guess — `get_quiz_attempt_review` and `get_quiz_results`
  both surface `unanswered` + `unclassified`, and `app.js`'s
  `quizTallyNote` prints them.

Other conventions on this surface:

- **HTML is stripped by default.** Moodle ships 5–31 KB of rendered form
  markup per question; `include_html=True` opts back in.
- **Instance routing is its own module: `web/static/routing.js`.** The
  failure mode here is SILENT, not loud — a hash without `?i=` used to
  fall through to a hardcoded default, and because `api()` stamps the
  instance on every request, the dashboard then served the OTHER
  university's courses/grades/notifications at HTTP 200 with no error
  anywhere (the grades page showed the other site's items). That is why the precedence rule
  lives in a pure, exported, Node-tested module rather than inline in
  the IIFE:
  1. explicit `?i=` in the hash
  2. the persisted instance (`lectern-web:instance:v1` in localStorage) — this
     is what makes deep links, reloads and stale hashes safe
  3. `DEFAULT_INSTANCE` — first run only
- **Do not re-derive routing in `app.js`.** `link()`, `quizHref()` and
  `switchHref()` all carry the instance; `href: "#/..."` literals are
  banned (7 existed and every one dropped it).
- **`api()` is opt-IN to stamping.** `api(path, {resolveInstance: true})`
  sends no `instance` at all so the server resolves it. The quiz start
  POST uses this. Previously `api()` always stamped, which silently
  disabled the server-side resolver on every route — a fix that looked
  green under curl and did nothing in the browser.
- **Clear `window.__lectern*` on instance switch.** A leftover
  `__lecternQuizInstance` pinned the page to the old Moodle's base URL, which
  injected the wrong theme's CSS into the question iframes. An explicit
  `?i=` in the hash now outranks the stash.
- **The instance dropdown has two rules, and they pull opposite ways.**
  1. Keep the whole route. Keeping only `parts[0]` turned
     `/quiz-attempt/8401?review=830518` into `/quiz-attempt?i=…` and the
     view rendered "Not found".
  2. **Persist the choice in the handler, not by reading it back off the
     hash.** Switching TO the default emits `#/grades` with no `i=`, so
     `rememberHashInstance()` has nothing to record and the persisted
     instance kept its previous value — every call after the switch went
     to the OLD Moodle while the page said the new one. `sel.onchange`
     must call `setStoredInstance()` itself.
- **Drop instance-scoped detail ids when switching.** A `course/<id>` or
  `quiz-attempt/<id>` only means something on its own Moodle, so carrying
  it across asks the other site about an id it has never heard of —
  `/quiz-attempt/8401` (an college quiz) on school offered to START
  that nonexistent quiz. `routing.js` maps these to their list route.
- **A start POST must NOT carry `?instance=`.** The client cannot be
  trusted to know which Moodle a quiz id belongs to: `currentInstance()`
  reads `i` from the hash and falls back to school, and a stale hash
  (a deep link, a reload, or any hash written before the instance was
  ever in the URL) therefore posts an college quiz to school forever.
  Instead the start route calls `resolve_quiz_instance()` when no
  `instance` param is present and routes to the owner. Read routes still
  take the client-supplied instance (they are already instance-correct in
  practice) but the one that WRITES is resolved server-side.
- **`[requireloginerror] Course or activity not accessible.` means the
  wrong Moodle, essentially always.** Quiz ids only mean something on the
  instance that owns them and the ranges overlap between sites, so an
  college id sent to school fails exactly like a genuine permission
  problem. `quiz_start_attempt` now cross-checks the other instances on
  that error path and answers 409 with
  `"That quiz belongs to <x>, not <y>."` The lookup costs a full quiz
  listing on the other instance, which is why it is error-path only.
- **`/api/quizzes` is the slowest endpoint in the app** — it fans out one
  `mod_quiz_get_user_attempts` call per quiz, often dozens. Never
  `await` it on a page that has something else to load: the attempt view
  used to block on it and sit on "Loading…" with an empty card for
  seconds. It fires and forgets and patches the breadcrumb in later.
- `get_quiz_attempt` (the web-facing shape) now delegates to
  `_fetch_attempt_data`, the shared pagination loop — there is exactly
  one copy of the `nextpage` termination logic.
- `attempt_id` OR `quiz` (+ optional 1-based `attempt` number) is
  accepted; a bare numeric string is an **id**, never a name fragment.
- **`view_quiz_attempt` is a write, and not the one it looks like.**
  Moodle declares it `type => write`, "Trigger the attempt viewed event".
  Two corrections a future agent must not undo:
  - It requires `page` with **no default** — omitting it returns
    `[invalidparameter]`, the same trap as `page` on
    `get_attempt_data`. `get_attempt_review` is different: its `page`
    defaults to `-1` (all pages), so it is fine to omit.
  - It does NOT return the attempt. It returns only
    `{status, warnings}` — it is an event trigger, not a state read. Use
    `get_quiz_attempt_data` (its `attempt` block) or `list_quizzes` for
    state. What it *does* mutate is the attempt's `currentpage`
    (`set_currentpage`, raises "Out of sequence access" if you skip ahead
    on a sequential quiz) and the viewed event. Live-verified 2026-10-12:
    `timemodified` does **not** move. No answers or marks change.

### Idempotency

- **`POST /api/courses/{id}/favourite` is idempotent** — calling it
  with `favourite: true` when the course is already starred leaves it
  starred; calling with `favourite: false` when it's already unstarred
  leaves it unstarred. The UI flips optimistically and reverts on
  failure (see `viewCourses` in `app.js`).
- **`POST /api/notifications/mark-all-read` is idempotent** — re-running
  on an already-clean inbox is a no-op success.
- **Forum reply/new-topic are NOT idempotent.** A network failure
  between a successful Moodle write and the response reaching the
  client can produce a duplicate post on retry. The UI does NOT
  auto-retry on failure (deliberate — would risk dupes); the user
  should re-open the discussion to verify before sending again.

### CSRF / Origin check — N/A here

The dashboard binds `127.0.0.1` only and has no auth (see the
module docstring at the top of `src/lectern/web/app.py`). Browser
same-origin policy already blocks cross-site POSTs to a 127.0.0.1
endpoint that the user isn't already on, so an Origin/Referer check
would add nothing. **If you ever expose lectern-web to a non-loopback
interface, add an Origin check to all write routes before shipping.**

### Rate-limit posture

lectern-web's write routes are not rate-limited. Abuse protection at the
application layer is currently trust-the-user (since the dashboard is
single-tenant, local-only). If multi-user or hosted deployment
becomes a thing, the write routes are the ones that need the abuse
shield first.

### Non-goals (write actions)

- **No realtime / websocket** — the UI refetches on demand, not on
  push.
- **No notifications triggered by writes** — the existing per-user
  Moodle notification pipeline handles outbound notifications. We do
  not double-fire or fabricate them.
- **No billing** — there's no concept of payment or paid features in
  lectern.
- **No auto-submit on tab close for any write.** Quizzes save on
  every change (debounced 500ms) so a tab close loses at most one
  keystroke. Submit requires an explicit confirmation dialog.

### Tests

`tests/test_write_actions_web.py` covers every new route with mock-no-
network (service functions monkeypatched).
The mock-no-network convention is the same as `tests/test_submit.py`
and `tests/test_web_submit.py` — no real Moodle calls in CI.
