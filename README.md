# Lectern

A study dashboard and MCP server for Moodle. Lectern reads your courses,
content, marks, assignments, deadlines, quizzes, forums and announcements
through Moodle's official web-services API (the same one the Moodle mobile
app uses), on any Moodle site that enables mobile web services.

**Lectern is an independent, unofficial project. It is not affiliated with or
endorsed by Moodle Pty Ltd, Moodle HQ, or any university.** You sign in with
your own Moodle account; your token is stored on your own device and sent only
to your Moodle site.

> **Moodle behaviour varies from site to site.** Whenever this README or the
> other docs describe how Moodle responds — what a call returns, which
> features are blocked or disabled, what a student can or cannot do — that
> comes from the author's own experience on the sites Lectern was tested on.
> Every Moodle site is configured differently, so yours can, and will, differ.

## The three parts of Lectern

This repository holds three separate things. You only need the one that fits you.

| | What it is | Who it's for | Status | Code |
|---|---|---|---|---|
| **[1. The website](#1-the-website)** | The student dashboard. It runs entirely in your browser: nothing to install, and no server that sees your sign-in. | Students | In development, not online yet | [`site/`](site/README.md) (JavaScript) |
| **[2. The local dashboard](#2-the-local-dashboard-deprecated)** (deprecated) | The older dashboard. You install it and run it on your own computer. | Kept for reference | **Deprecated.** Still works, but the website replaces it | `src/lectern/web/` (Python) |
| **[3. The MCP server](#3-the-mcp-server)** | Lets an AI assistant such as Claude read and use your Moodle. It has no pages of its own. | People who use AI tools | Works | `src/lectern/` (Python) |

The local dashboard and the MCP server share their Moodle code and your saved
sign-ins. The website is separate: it shares no code with them, and you sign in
to it on its own.

All three need a Moodle site that allows the Moodle mobile app. To try any of
them without your own account, use the public demo at
`https://school.moodledemo.net` with the student login shown on its
[login page](https://school.moodledemo.net/login/index.php).

## An AI can act as you on Moodle

Lectern deliberately includes **write tools**: through it, an AI assistant can
post in forums, start and submit quiz attempts, hand in or withdraw
assignments, vote in polls and mark activities complete — as you, with your
account's permissions, and Moodle cannot tell it apart from you.

This is not a Lectern-specific trick. Any Moodle site that allows the mobile
app allows this, because the mobile app's API is what Lectern uses. Lectern
makes it visible on purpose, because universities, lecturers and Moodle
administrators should know that assessment and participation on Moodle can be
automated by any student with an AI tool. If you run Lectern:

- You are responsible for everything done with your account. Read what a tool
  will do before you let an assistant call it.
- Use [toolsets](#choose-which-mcp-tools-to-load-toolsets) to load only read
  tools if you don't want an assistant to be able to write.
- Follow your institution's rules on academic integrity and acceptable use.

## Setup

Start by downloading the code:

```sh
git clone https://github.com/gerridolivier/lectern
cd lectern
```

### 1. The website

You need [Node.js](https://nodejs.org). There is nothing else to install.

1. Start it:

   ```sh
   node tests_js/site/serve.mjs
   ```

2. Open <http://127.0.0.1:8820>, enter your Moodle address and sign in.

Press **Ctrl+C** in the terminal to stop it. Your sign-in stays in that browser
only. The website changes something in Moodle only when you click a button that
says so.

More: [how it's built](site/README.md), [the plan](docs/hosted-site-plan.md) and
[putting it online](docs/deploy-site.md).

### 2. The local dashboard (deprecated)

> **Deprecated:** the [website](#1-the-website) replaces this dashboard, which
> will be removed once the website covers everything it does. Don't build
> anything new on it. The MCP server is **not** deprecated, but for now it still
> uses this dashboard's sign-in page.

You need Python 3.10 or newer.

1. Install it:

   ```sh
   python3 -m venv .venv
   .venv/bin/pip install -e ".[web]"
   ```

2. Start it:

   ```sh
   .venv/bin/lectern-web
   ```

3. Open <http://127.0.0.1:8812>. The first time, it takes you to `/setup`. Enter
   your Moodle address, including the folder if it has one, and select
   **Continue**. The dashboard checks which sign-in your site offers:

   - **Username and password:** sent only to your Moodle, in exchange for a
     token. Only the token is saved.
   - **Browser sign-in:** sign in on your Moodle's own page, copy the app launch
     link it shows, and paste it into the dashboard.

Keep the terminal open while you use it, and press **Ctrl+C** to stop. To add
another Moodle or renew a sign-in, use **Site settings → Add instance**.

More: [the local dashboard in detail](#the-local-dashboard-in-detail).

### 3. The MCP server

You need Python 3.10 or newer and an MCP client. These steps use Claude Code.
Read [An AI can act as you on Moodle](#an-ai-can-act-as-you-on-moodle) first.

1. Install it. `images` lets the AI see PDF pages as pictures; leave it out if
   you don't need that.

   ```sh
   python3 -m venv .venv
   .venv/bin/pip install -e ".[web,images]"
   ```

2. Connect your Moodle. The MCP server has no sign-in page, so use the local
   dashboard's: do steps 2 and 3 of [its setup](#2-the-local-dashboard-deprecated). You
   can stop the dashboard afterwards.

3. Add it to Claude Code, from inside the `lectern` folder:

   ```sh
   claude mcp add --scope user lectern -- "$PWD/.venv/bin/python" -m lectern.server
   ```

   For another MCP client, use the same command: the full path to
   `.venv/bin/python`, then `-m lectern.server`.

4. Start a new Claude Code session and ask, for example, "What's due this week?"

More: [choose which tools to load](#choose-which-mcp-tools-to-load-toolsets) and
[the tools](#mcp-tools).

## How the Python side works

Moodle exposes a REST API at `/webservice/rest/server.php`. Each site
needs its own web service token, tied to your account on that site.
The server stores sites at `~/.config/lectern/sites/<id>.json`
(mode 0600) and exposes MCP tools that take an `instance` argument.

There are two ways to add a site:

- **Web dashboard:** the dashboard at `/setup` is the recommended
  end-user path. Open it after install; it walks you through adding a
  site.
- **`.env` fallback:** for developers, `<INSTANCE>_BASE_URL` and
  `<INSTANCE>_TOKEN` pairs in `.env` are auto-loaded into the sites
  list at startup. This is the legacy path; new users should use `/setup`.

  **Setting them anywhere else needs a `MOODLE_` prefix.** In the process
  environment, such as an MCP client's `env` block, the names are
  `MOODLE_<INSTANCE>_BASE_URL` and `MOODLE_<INSTANCE>_TOKEN`. Pairs without
  the prefix are ignored, so other programs' tokens are never mistaken for a
  Moodle site.

## Choose which MCP tools to load (toolsets)

The full surface is 104 tools across three servers. Loading them all costs
context on every message, so pick only the groups you use. `core` is always
included.

```
claude mcp add lectern-grades -- "$PWD/.venv/bin/python" -m lectern.server --toolsets grades,quizzes
claude mcp add lectern-all -e LECTERN_TOOLSETS=all -- "$PWD/.venv/bin/python" -m lectern.server
```

| Toolset | Tools | What it covers |
|---|---|---|
| `core` | 6 | Courses, course contents, to-do list, search, site navigation |
| `content` | 11 | Course files, pages, books, wikis, glossaries, lessons |
| `grades` | 4 | Gradebook, CSV export, mark projection, feedback summary |
| `assignments` | 13 | Assignments, rubrics, submissions (includes writes), workshops, journals |
| `quizzes` | 9 | Quiz dates, attempts, results and reviews |
| `community` | 19 | Forums, polls, comments, ratings (includes writes) |
| `calendar` | 7 | Deadlines, calendar events, iCal link, study load |
| `inbox` | 14 | Notifications, announcements, messages |
| `progress` | 8 | Completion, per-activity state, SCORM, attendance |
| `account` | 12 | Profile, preferences, enrolment, groups, badges |

`all` loads every toolset. With no `--toolsets` and no `LECTERN_TOOLSETS`, the
server loads the 63 tools in `server.py`. You can register several entries with
different toolsets and turn each one on or off in your client. A misspelt
toolset name stops the server with the list of valid names. The groups live in
`src/lectern/toolsets.py`.

## Helping the model pick the right tool

The server ships a short `instructions` block (`INSTRUCTIONS` in
`server.py`), which MCP hosts surface to the model once per session. Without
it the model sees dozens of function signatures and no map of how Moodle
organises things, so a question like *"what are my tutorial test scores?"*
becomes a guess. The block is a routing table keyed on user intent — any mark
goes to `get_grades`, "what must I do" to `get_todo`, "where is X explained"
to `search_courses` — plus the site facts that otherwise cause wasted calls.

Three findings behind it, all verified live:

- **Most marks are not activities.** Tutorial tests, tuts and practicals are
  usually `itemtype: "manual"` — columns the lecturer types into the
  gradebook. `list_quizzes` and `list_assignments` cannot see them. Naming is
  inconsistent across courses (`TT2`, `Tut Test 4 (out of 10)`,
  `Tutorial test 1`, `Tut 2 (2024)` are all the same idea), so match loosely.
- **The gradebook is not always the last word.** A quiz can render as `Error`
  in the gradebook while the mark exists on the attempt review — measured:
  gradebook `Error`, `mod_quiz_get_user_best_grade` `hasgrade: false`, attempt
  `sumgrades: null`, but `mod_quiz_get_attempt_review` returns the mark. So
  `get_grades` now follows every unmarked quiz into its review by itself.
  Usually only a few of those quizzes have a finished attempt, so filtering on
  attempts first keeps it to ~2s, and it recovers marks that were otherwise
  invisible.
- **"Not marked yet" is an inference, and usually a wrong one.** The raw row
  for that tutorial test says `gradeishidden: true`, `status: "dropped"` and
  `gradedategraded` set — it was marked, then hidden and dropped. Rows with no
  mark now carry a `grade_status` reporting what was actually looked at and
  what the data says ("hidden by the lecturer", "dropped from the course
  total", "submitted on X but not marked yet"), rather than a guess.

## The local dashboard in detail

> **Deprecated:** see [its setup section](#2-the-local-dashboard-deprecated).

A local, read-mostly web UI on top of the same data layer as the MCP tools (`moodle_service.py`).

The [startup command](#2-the-local-dashboard-deprecated) uses port `8812` by default.
Set `LECTERN_WEB_PORT` before running it to use another port.

It binds to localhost only and has no login, so don't expose it. `/api/*` mirrors the tools (`/api/todo`, `/api/grades`, `/api/courses/{id}/contents`, `/api/quizzes/results?quiz=...`, `/api/preferences`, ...), and every route takes `?instance=`. Errors come back as `{"error": "..."}` with a 4xx. Course files go through `/api/files/proxy?file_url=...`, which downloads server-side, so the token never reaches the browser. PDFs open inline; everything else downloads.

**Today** lists what's outstanding. Assignments past their cut-off date and closed quizzes appear under "No longer accepted" instead of "Overdue". If one source fails to load, the rest still shows, with a note about what is missing.

If no sites are configured, the dashboard opens `/setup`. Enter your Moodle site URL to connect, then switch between connected sites using the dashboard dropdown.

**Site settings** lists the Moodle connections. **Sign out** disconnects one
Moodle instance locally and keeps it disconnected across restarts. When no
instances remain, the dashboard opens setup. **Settings** contains the
selected Moodle's preferences and calendar subscription.

Sign-out removes the token saved through setup for the instance. Entries in
`.env` stay on disk but are disabled by the local record in
`~/.config/lectern/sites/<id>.json`. Connecting through setup replaces this
record. For a developer-configured Moodle that cannot sign in through setup, remove its
`signedOut` record to re-enable the environment credentials.

### Bookmarks

Right-click any card or row (course, assignment, quiz, calendar event, discussion, grade item) to bookmark it. A single-item context menu appears at the cursor with "Bookmark" / "Remove bookmark". Bookmarks live in localStorage, per-instance, and aggregate in the Bookmarks dashboard (`#/bookmarks`) grouped by type. The nav shows a small `(N)` count next to the link.

Storage shape: `lectern-web:bookmarks:v1:<instance>` contains a JSON array of `{type, id, href, label, addedAt}`. The pre-bookmarks pin-cards feature (`lectern-web:pinned_courses:v1:<instance>`) is migrated on first read — old pinned course ids are converted to typed entries with the legacy key then deleted. The data layer lives in `src/lectern/web/static/bookmarks.js` and has its own Node test suite (`tests_js/bookmarks.test.mjs`).

## MCP tools

These are the most used tools. For all 104, see `src/lectern/toolsets.py`.

Timestamps come back as `{epoch, iso, relative}` (e.g. `relative: "in 7 hours"`), and `iso` includes the UTC offset, so deadlines don't need date arithmetic. HTML fields (announcements, forum posts, descriptions) are flattened to plain text. Anything taking a `course_id` also accepts part of a course code or name (e.g. `"CS101"`); an ambiguous match lists the candidates.

- `list_instances()`
- `list_courses(instance="default")`
- `get_course_contents(course_id, instance="default")` — includes per-module `files` (filename/fileurl/mimetype)
- `read_course_file(file_url, start_page=1, max_pages=20, instance="default")` — downloads a file from `get_course_contents` and extracts text (PDF via pypdf, or plain text decode). Long PDFs come back in parts, at most 30 pages or about 60,000 characters per call, ending with the next `start_page`. Files over 200 MB are refused
- `read_course_file_as_images(file_url, instance="default", start_page=1, max_pages=8)` — renders PDF pages as PNG images (via pypdfium2, from the `images` extra), so the model reads layout/formulas/diagrams natively instead of lossy text extraction; capped per call, paginate with `start_page` for longer docs
- `search_courses(query, course=None, limit=25, instance="default")` — keyword search across activity/resource names, section headings, descriptions, assignment briefs and filenames. Client-side, because Moodle's own global search is often disabled. Searches titles/descriptions, **not** inside PDFs (see ROADMAP item 10 for the planned `deep=True`).
- `list_quizzes(course_id=None, include_grades=False, instance="default")` — quizzes with open/close dates and your attempt state. `include_grades=True` also reads the mark scored on each finished attempt (one extra call per attempt, hence opt-in). It lists every attempt unranked and does *not* say which one the gradebook awards — for marks, prefer `get_grades`.
- `get_quiz_results(quiz, course_id=None, include_questions=True, instance="default")` — opens a quiz's attempt review for the per-question right/wrong breakdown, and reports each finished attempt separately. `get_grades` already recovers review-only marks, so reach for this for the detail, not for the mark. `quiz` takes an id or a name fragment.
- `get_course_progress(course_id, instance="default")` — activity completion for a course. The completion API returns no activity names (only `cmid`/`modname`), so names are joined in from the cached course contents; `completed` uses Moodle's own `isoverallcomplete` rather than a truthy state, which would count "complete, failed" as done.
- `get_todo(days_ahead=14, include_overdue_days=14, instance="default")` — **start here for "what's due"**: assignments not yet submitted and quizzes not yet attempted, most urgent first, with already-handed-in work filtered out. Overdue-but-unsubmitted items are flagged `overdue`; work that can no longer be handed in is flagged `closed` instead. Older assignments stay listed while their cut-off date is ahead, and personal extensions count.
- `list_assignments(course_id=None, instance="default")` — every assignment regardless of submission state
- `get_grades(course_id=None, graded_only=False, check_quizzes=True, instance="default")` — **every mark, and the right tool for any "what did I get for X" question.** The gradebook holds far more than assignments and quizzes: most items are columns the lecturer types in by hand (tutorial tests, tuts, practicals, semester marks), which no other tool can see. Rows carry the course name. Any quiz missing a gradebook mark is chased into its attempt review (`check_quizzes`, on by default, ~2s); recovered marks carry `grade_source`. Anything still missing carries `grade_status` — never "not marked yet" unless the data says so. `graded_only=True` keeps only marked items, recovered ones included.
- `get_upcoming_deadlines(days_ahead=14, instance="default")` — every calendar deadline in the window, however many there are
- `list_forums(course_id, instance="default")`
- `get_forum_discussions(forum_id, instance="default")`
- `get_discussion_posts(discussion_id, limit=20, instance="default")` — newest first
- `get_announcements(course_id, limit=20, instance="default")` — newest first
- `get_notifications(limit=20, instance="default")` — recent Moodle notifications

### Settings / write tools

- `get_user_preferences(instance="default")` — read current preference keys/values
- `update_user_preferences(preferences, instance="default")` — set preferences,
  e.g. `[{"name": "message_provider_mod_forum_posts_enabled", "value": "popup"}]`
  to stop emailing forum notifications. Verified working end-to-end. Returns
  `applied`, `unchanged` (it already had that value) and `rejected`.
- `mute_forum_discussion(discussion_id, forum_id, instance="default")` /
  `unmute_forum_discussion(...)` — the per-thread notification bell: stop (or
  resume) getting notified about new posts and replies in one discussion.
  Chain it off `get_forum_discussions`, which returns both ids. Verified
  working end-to-end. Force-subscribed forums (usually Announcements) raise
  `cannotsubscribe`; use `update_user_preferences` to quiet forums globally.
- `submit_assignment_text(...)` / `submit_assignment_file(...)` — save an answer
  or a file as a **draft**. They hand it in only with `finalize=True`, which
  usually can't be undone. If the assignment has no drafts, so that saving hands
  it in, they refuse without `finalize=True`. The reply gives the status Moodle
  shows afterwards. Typed answers and files you don't replace stay as they are.
- `get_assignment_upload_link(assignment_id)` — replaces `submit_assignment_file`
  when the server runs remotely (`LECTERN_TRANSPORT=streamable-http`), where it
  can't see your files. Attach the file to the chat, and the assistant sends it
  to a private link with `curl`. For that, its code sandbox must be allowed to
  reach your server: in Claude, turn on network egress and add the server's
  domain in **Settings → Capabilities**. Otherwise, open the link and pick the
  file yourself. A link lasts 15 minutes, takes one file of up to 50 MB, and
  saves a draft. If the assignment has no drafts, uploading hands the file in,
  so it needs an extra confirmation.
- `hand_in_assignment(assignment_id)` — hands in the draft already in Moodle,
  unchanged. If the assignment has a statement to agree to, handing in returns
  its text first and goes ahead only with `accept_statement=True`.

Moodle's *messaging* mute (`core_message_mute_conversations`) is not wrapped
because some sites disable messaging — when that's the case, every call
returns `[disabled] Messaging is disabled on this site`. Forum thread muting
above is the feature that actually corresponds to the mute button you see
in Moodle.

### Token expiry / reauth

When a token is rejected, sign in again from **Site settings → Add instance**
(or `/setup`). The replacement is validated before it is saved, and a failed
validation keeps the old connection. `invalidtoken` means the configured token
was rejected, not necessarily that it expired; a future expiry date on Moodle's
Security keys page doesn't prove the stored token still works.

`scripts/get_token.py` is only for direct Moodle username/password login; it
does not implement single sign-on. See the [sign-in guide](docs/sign-in-options.md)
and the [setup page design](docs/login-visual-design.md).

### Checking access before adding new tools

A wsfunction only works if the plugin is installed, the function is enabled for
your token's service, **and** the plugin's own settings allow it. To check:

```
python scripts/check_wsfunctions.py [instance ...]
```

It compares every Moodle function Lectern uses (read from the source code)
with what your token may call, and lists the ones that are missing.

Verified on School (Moodle 4.5.8+, 449 functions enabled):

- `qtype_coderunner_run_in_sandbox` — listed, but returns *"Sandbox web service
  disabled. Talk to a sysadmin"* in every context. The CodeRunner plugin's
  `wsenabled` setting is off site-wide; a School admin would have to enable
  it (and grant `qtype/coderunner:sandboxwsaccess`). Not implemented as a tool
  because it cannot currently run.
- `aiplacement_editor_generate_text` / `_generate_image` /
  `aiplacement_courseassist_summarise_text` — listed, but all return
  "not available for this context" in system, course and module contexts, and
  `core_ai_get_policy_status` reports the AI policy as not accepted. The AI
  subsystem isn't available to this account. Not implemented as a tool.

## Self-enrolment and profile tools

- **`get_enrollment_methods`** lists a course's enrolment methods. It returns
  `[]` when a course offers no self-enrolment, and an `invalidrecord` error
  for a course id that doesn't exist on that site.
- **`self_enroll_in_course`** enrols you through a course's self-enrolment
  method, with the enrolment key if the course needs one.
- **There is no unenrol tool.** `core_enrol_unenrol_user` is normally not
  available to a student's token, so leaving a course happens in Moodle's
  own web pages.
- **`get_user_profile`** reads your profile, including which fields you may
  edit. **`update_user_profile`** changes only those fields. Accounts that
  sign in through single sign-on (`auth = oauth2`) usually have none, so
  every change is refused before anything reaches Moodle.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, the test suite and the rules
the code depends on. Report security problems privately, as [SECURITY.md](SECURITY.md) explains.
