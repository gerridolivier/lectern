# Roadmap

## Done
- MCP server for any Moodle site with mobile web services, for Claude Code,
  Claude Desktop and other MCP clients.
- v2 / v2.1 below: outstanding work, client-side search, humanized times,
  quiz-review mark recovery, intent routing in the server instructions.
- Local dashboard (`lectern-web`): today view, courses, grades, calendar,
  bookmarks, quiz attempts with autosave and read-back verification,
  per-activity state.
- Write tools in `extended_server.py`: forum posts, quiz attempts, poll
  votes, manual completion, submissions (see AGENTS.md for what each
  Moodle instance actually allows).
- Setup at `/setup`: enter any Moodle HTTPS address; direct
  username/password sign-in or a pasted browser launch link, validated
  before saving, applied without a restart. Site settings handles renewal
  and sign-out.

## Next
- A hosted, browser-only version of the dashboard: each student's token stays
  in their own browser and Moodle calls go straight from their device. The
  rewrite plan comes first: [`docs/hosted-site-plan.md`](docs/hosted-site-plan.md).
- Automatic browser connection and QR sign-in (shown as "Coming soon").
- **Version history for course materials.** Track what lecturers post and
  change, so a student can see what's new and what changed since they last
  looked:
  - **Snapshots:** keep a copy of each file, page, book chapter,
    announcement and assignment brief the first time it's seen. When it
    changes, keep the new version beside the old one. Text gets a
    side-by-side diff. A file gets a list of its versions, each of which
    can be opened.
  - **Change detection:** Moodle can't push changes to a web-service
    client, so this is polling. `core_course_get_updates_since` (per course,
    since a timestamp) and each file's `timemodified` and `filesize` say
    what changed without downloading everything again. Poll every few
    minutes for near-real-time snapshots, plus a manual "check now".
  - **Real time, as far as it goes:** the local install can poll in the
    background and notify on change. The hosted site can only poll while a
    tab is open, and catches up on its next visit. Anything removed or
    replaced between two polls is missed, so "instant" means "within one
    polling interval".
  - **Storage stays with the student:** on disk for the local install,
    IndexedDB for the hosted site, with a size cap and a per-course on/off
    switch. Course materials belong to their authors and are never
    uploaded anywhere.
  - Unverified: how reliably `core_course_get_updates_since` reports edits
    to each activity type. Measure it before relying on it, and fall back to
    comparing `timemodified` from `core_course_get_contents`.

## Later: remote MCP server (paused)
Expose lectern over Streamable HTTP so it works from Claude mobile and
claude.ai. Blocked on a design for authentication: the server proxies a real
Moodle account, so it must not be reachable by anyone who finds the URL, and
per-student hosting needs its own credential-storage design.

## Removed: get_autologin_key
Was implemented and wired up (a browser hand-off link into an already-logged-in
session, bound to the private token issued next to the wstoken at login), but
pulled from `server.py` — an LLM instance called it unprompted, which is the
exact failure mode a tool that mints a live logged-in session link shouldn't
have. Not reintroducing without a guard against an agent invoking it on its
own (e.g. requiring explicit human confirmation before the call fires).

## Blocked server-side on the tested sites (nothing to build until the site changes config)
Verified live via `scripts/check_wsfunctions.py` + real calls:
- **Messaging** (`core_message_*`) — disabled site-wide, so Moodle's
  conversation-mute has no use here. Forum thread muting
  (`mute_forum_discussion`) covers the actual "mute this thread" need instead.
- **CodeRunner sandbox** (`qtype_coderunner_run_in_sandbox`) — listed but
  returns "Sandbox web service disabled. Talk to a sysadmin". Needs an admin to
  enable `wsenabled` and grant `qtype/coderunner:sandboxwsaccess`.
- **AI subsystem** (`aiplacement_editor_generate_text` / `_generate_image` /
  `aiplacement_courseassist_summarise_text`) — all return "not available for
  this context" everywhere, and `core_ai_get_policy_status` is false.

## v2: answer questions, don't just expose the data model
**Status: Tier 1, 2 and 3 all implemented and verified live. Only item 10
(deep file-content search) remains — see below.**

The server currently mirrors Moodle's data model. The gap: it can't say what
you still have to *do*, everything comes back raw (epoch timestamps, HTML
bodies, course codes), and finding anything means walking courses by hand.

Availability verified live before planning (`scripts/check_wsfunctions.py` +
real calls) — see "already checked" notes, they change the design.

### Tier 1 — the things that change what the server can answer

**1. `get_todo(days_ahead=14)` — what's actually outstanding.**
The current `list_assignments` gives due dates but not whether you submitted,
so "what's left?" is unanswerable today. Merge into one ranked, de-duplicated
list, filtered to not-yet-done and sorted by urgency:
- `mod_assign_get_assignments(courseids=[all])` — already checked: returns
  every assignment across all enrolled courses in **one** call (~0.7s).
- `mod_assign_get_submission_status(assignid=...)` per assignment — already
  checked: `lastattempt.submission.status == 'new'` means not submitted.
  One call per assignment, so fan out (see Tier 2 item 5).
- `mod_quiz_get_quizzes_by_courses` + `mod_quiz_get_user_attempts` for quizzes
  (assignments were sparse on the tested account, so quizzes likely
  carry more of the real workload).
- Existing `get_upcoming_deadlines` for anything calendar-only.
Return each item with course name, what it is, due date (humanized, item 3),
done/not-done, and a direct URL.

**2. `search_courses(query)` — client-side, NOT Moodle's search.**
Already checked: `core_search_get_results` exists but returns
`globalsearchdisabled` — the site has no search backend configured, so it is dead
exactly like the CodeRunner sandbox. Build our own instead:
- index module names + descriptions from `core_course_get_contents`, plus
  assignment names and announcement subjects/bodies
- case-insensitive token match, ranked, returning course + module + URL
- scope v1 to titles/descriptions/announcements. Searching *inside* file
  content is a later `deep=True` flag — see item 10.
- depends on the cache (item 7) to stay fast.

**3. Humanized timestamps everywhere.**
Raw epochs (`duedate: 1774282535`) force the model to do date arithmetic,
which is where a deadline eventually gets reported wrong. One helper returning
`{epoch, iso, relative}`; apply to duedate, cutoffdate, timesort, timecreated,
timemodified.

### Tier 2 — quality

4. **HTML → markdown** on announcements, forum posts, and `intro` fields.
   A course's announcements are mostly markup. Use a small stdlib
   `html.parser` helper rather than adding a dependency.
5. **Threaded fan-out helper.** Already measured: 12 sequential calls 2.2s vs
   0.4s threaded at 8 workers (**5.3x**), and `httpx.Client` handled concurrent
   use fine. `get_grades()` across about ten courses took 10.4s — this is
   the fix, and Tier 1 item 1 depends on it.
6. **Resolve courses by name/code**, not just numeric id — accept `"PHYS101"` or
   a fullname substring so the model stops needing a `list_courses` round trip
   before every call.
7. **TTL cache** (~10 min) for `core_enrol_get_users_courses` and
   `core_course_get_contents`; nearly every aggregate tool refetches them.

### Tier 3 — coverage
8. Quiz tools (`mod_quiz_*`) — currently a blind spot.
9. Course/activity completion (`core_completion_*`).

10. **`search_courses(query, deep=True)` — search inside file contents.**
    The one that makes "where did the lecturer actually explain X?" answerable,
    instead of only matching document *titles*. Worth doing properly rather
    than early, because naively downloading every PDF on each search would be
    unusable.

    Design notes for when we pick it up:
    - Reuse what already exists: `MoodleClient.download_file` and the pypdf
      extraction path in `read_course_file`. No new dependencies — pypdf and
      pymupdf are already in `pyproject.toml`.
    - **Needs a persistent text index**, not a per-call fetch. Cache extracted
      text on disk keyed by `fileurl` + the module's `timemodified`, so a file
      is only ever downloaded and parsed once and re-parsed when the lecturer
      updates it. The in-memory TTL cache from item 7 is not enough here.
    - Build the index lazily (index a course the first time it's deep-searched)
      or behind an explicit `reindex_course()` call — don't index every course
      on first use and hang for minutes.
    - Cap per-file size and skip non-text types (images, .zip, video) so one
      500MB lecture recording can't stall the whole index.
    - Return the matching snippet with surrounding context plus the file URL
      and page number, not just "this file matched" — the snippet is the point.
    - Scanned/image-only PDFs extract as empty text; either skip them or note
      them, since silently returning nothing looks like a broken search.

## v2.1: tool *discoverability* — the model couldn't find what it had
Prompted by a real failure: asked "what are my tutorial test scores?", the
model had no idea where to look. Root cause was two separate holes, and both
are worth remembering because neither is about missing capability.

1. **MCP exposes functions, not a domain model.** The tools existed; nothing
   told the model how Moodle organises marks. Fixed with an `instructions`
   block on `FastMCP` (`INSTRUCTIONS` in `server.py`) — a routing table keyed
   on intent, surfaced once per session. Keep it short; it is paid forever.
2. **A tool reported a dead end as an answer.** `get_grades` returned
   `"Error"` for a tutorial test, which reads as "no mark recorded". The mark
   was really there — just only on the quiz attempt review.

Findings worth not rediscovering:
- Tutorial tests/tuts/practicals are usually `itemtype: "manual"` gradebook
  columns, **invisible** to `list_quizzes` and `list_assignments`. Naming
  differs from course to course for the same concept.
- `mod_quiz_get_attempt_review` is the only source for some quiz marks.
  Measured on one attempt: gradebook `Error`, `mod_quiz_get_user_best_grade`
  `hasgrade: false`, attempt `sumgrades: null`, review has the grade. Hence
  `get_quiz_results`, and the `mark_may_be_elsewhere` tag on gradebook rows.
- Rather than *tell* the model to go look, `get_grades` now looks itself:
  every quiz missing a gradebook mark is chased into its attempt review. The
  two-phase filter is what makes it affordable — dozens of candidates, but only a
  few with a finished attempt, so ~2s total. It recovers marks that were
  otherwise invisible.
- **"Not marked yet" was the real bug, not the missing tool.** The grade item
  carries `gradeishidden`, `status: "dropped"`, `gradedategraded` and
  `gradedatesubmitted` — enough to say what is actually true. That tutorial
  test was marked, then hidden and dropped. Unmarked rows now carry a
  `grade_status` built from those fields; nothing infers "not marked yet"
  unless `gradedatesubmitted` is set and `gradedategraded` is not.
- `graded_only` filters *after* recovery, or rescued marks would vanish from
  exactly the query most likely to want them.

Not done, deliberately: indexing grade-item names into `search_courses`. It
blurs "course material" with "my marks" and the above already fixes it.

## Review backlog — tracked as GitHub issues
Open findings from the July 2026 reviews (rechecked 2026-12-21), label
`review-backlog`:

- Before wider use: #1 `read_course_file` page cap, #2 deadline truncation,
  #3 `get_todo` cut-offs and abandoned attempts, #4 stray environment pairs
  becoming instances.
- Before any hosted deployment: #5 timezone-naive timestamps.
- Polish: #6 announcement/post limits, #7 preferences read-back, #8 search
  snippet anchor, #9 grade-row size, #10 `check_wsfunctions.py` coverage.

Accepted as designed: `get_quiz_results` shows at most 10 name matches and
says so in its `note` and `matched` count.

## Constraint to respect — tool count
There are now 103 tools: `server.py` 62, `extended_server.py` 31 and
`niche_server.py` 10. Toolsets (`src/lectern/toolsets.py`, `--toolsets` or
`LECTERN_TOOLSETS`) let a client load only the groups it needs, and
`tests/test_toolsets.py` fails if a new tool is not assigned to exactly one set.
Two pairs overlap and could be merged: `add_forum_post` / `reply_to_discussion`
and `get_quiz_attempt_view` / `get_quiz_attempt_review`.

## Verification
Same discipline that caught CodeRunner, global search and the silent
preference no-op: call it live against a real Moodle account, confirm state by
reading it back, and never trust a function just because it is listed.
