# Lectern website

A static site. No runtime dependencies and no server code. It runs as it is,
and is [packed into fewer files](../docs/deploy-site.md#packing) for publishing. The
student's browser talks straight to their own Moodle. Lectern's host only
ever serves these files.

## Security rules (do not weaken these)

1. **One door to Moodle.** Only `js/core/` may call `fetch`. Everything else
   goes through the client from `js/core/moodle.js`, which refuses any Moodle
   function that isn't on one of its two lists.
   **Changes happen only on a click.** `WRITE_FUNCTIONS` lists the calls that
   change something. They go through `client.write()`, which only
   `actions.js`, `attempt.js` and `handin.js` in `js/data/` may use. It never
   repeats a request: no answer is reported as "check in Moodle", not tried
   again. The one exception is saving quiz answers, where sending the same
   answer twice is harmless. Opening a page must
   never change anything. Adding a function to either list is a security
   decision, and a test pins both.
2. **The token never goes in a URL**, a log, an error message, the DOM or
   `console`. It is sent in POST bodies only, to the signed-in Moodle only,
   and redirects are refused.
3. **No HTML strings.** Build DOM with `h()` from `js/core/dom.js`. Moodle's
   own HTML goes through `renderMoodle()` in `js/core/sanitize.js`, which
   rebuilds it from an allow-list. `innerHTML` and friends are banned and
   Trusted Types blocks them.
4. **No third-party anything**: no CDN, analytics or npm packages in `site/`, and
   nothing loads from another site. The one thing sent elsewhere is the visit
   count in `js/core/visits.js`: a random id that changes daily, and only if the
   host has a `visits.txt`. Never add anything else to it. The fonts in `fonts/` are our own copies,
   under the SIL Open Font License. No inline scripts or styles, no `style="..."` attributes.
5. **Files are downloaded, never opened on our origin.** A blob page would
   run with access to the token. The one exception is `previewPdf()` in
   `js/core/files.js`: it checks that the file starts like a PDF and always
   labels it as one, so the browser's PDF viewer opens it and nothing in it
   runs as a web page. This is why the headers say `frame-src blob:` and
   `frame-ancestors 'self'` (Safari needs the second).
6. **Nothing from the address bar is trusted.** Ids are parsed as positive
   integers. The Moodle address is never prefilled from a link. The one
   link that carries a sign-in is the QR code's (`#phone=`), which is encrypted
   and opens only with the code the student types (`js/core/phone.js`).
   Moodle's own sign-in link must never become a page, because browsers keep
   it in their history. `connect/worker.js` catches it and answers 204.
7. **Moodle responses are kept in memory only**, never written to storage.
   Storage holds the sign-ins, bookmarks, which course sections were open,
   the font, the colours and the day's visit id.
   Signing out removes them for that Moodle.
8. **Every link names its Moodle** (`?m=`). Course 5 on one Moodle is not
   course 5 on another, so a link for a Moodle that isn't signed in opens
   nothing.

## Layout

| Path | What it is |
|---|---|
| `js/core/` | Security-critical: address, client, sign-in, storage, DOM, sanitiser |
| `js/data/` | Pure functions: `(client, options) -> plain objects`. No DOM. |
| `js/views/` | One file per page: `render(ctx) -> Node`. No Moodle function names. |
| `js/main.js` | Router, navigation, error display |
| `connect/worker.js` | Service worker for `/connect/` only. Passes Moodle's sign-in link to the open tab |
| `privacy.html` | The privacy page. Plain HTML, no scripts. Update it in the same change as anything that alters what is kept, or who receives it |

## Data contract

All times are epoch **seconds** or `null`. All `...Html` fields are untrusted
and may only be passed to `renderMoodle()`. All other strings are plain text
(entities already decoded with `plain()`). Functions that read several
courses never fail because one course fails: they return what they have plus
`problems`, a list of plain sentences.

```
js/data/courses.js
  listCourses(client) -> [{id, shortname, name, visible, starred, lastAccess, categoryId, url}]
     starred first, then by most recent access, then by name
  categories(client, courses) -> Map(id -> {name, order}), empty if Moodle won't say
  courseContents(client, courseId) -> [{id, name, summaryHtml, modules: [Module]}]
     Module = {cmid, instance, name, type, typeName, url, link, available,
               descriptionHtml, chapters: [{name, url}], files: [File]}
     cmid is the item's place in the course; instance is the activity's own id
     File = {name, url, size, mimetype}

js/data/activity.js
  activity(client, courseId, module) -> {html, opens, closes, timeLimit, options}
  chapterHtml(client, url) -> untrusted HTML of a book chapter
  courseProgress(client, courseId) -> {states: Map(cmid -> state), progress: {done, total, manual} | null}

js/data/forums.js
  forums(client, courseId), forum(client, forumId), discussion(client, discussionId)

js/data/search.js
  search(client, query, {courseId}) -> {items: [{type, name, courseName, snippet, href, score}], total, problems}

js/data/work.js
  todo(client, {now, days = 60}) -> {items: [Item], problems, finished: [url]}
     Item = {kind: "assignment"|"quiz", cmid, courseId, courseName, name,
             due, overdue, state: "not_submitted"|"draft"|"not_started"|"in_progress", url}
     outstanding work only, soonest first, no-date items last
  assignment(client, cmid) -> one assignment with introHtml, dates and files, or null
  assignmentDetails(client) -> {items: [{cmid, courseId, courseName, name, due,
     state: "not_submitted"|"draft"|"submitted"|"graded"|"unknown",
     submittedAt, grade, outOf, gradeText, feedbackHtml, url}], problems}

js/data/grades.js
  grades(client) -> {courses: [{courseId, courseName, items: [GradeItem]}], problems}
     GradeItem = {name, type, isTotal, grade, outOf, gradeText, percentText,
                  feedbackHtml, note}
     note = why there is no mark, as far as Moodle actually says, or that the
            mark came from the quiz review; else ""

js/data/actions.js
  starCourse, markDone, vote, reply, startDiscussion, muteDiscussion,
  readAllNotifications, readConversation, sendMessage, savePreference
     change something in Moodle; throw if Moodle didn't confirm it

js/data/handin.js
  submissionForm(client, assignment, status) -> what can be handed in, or why not here
  saveSubmission(client, form, {text, keep, add, agreed}), handIn(client, form, {agreed})
     Moodle replaces the whole submission on every save, so everything is
     sent again, and the result is read back

js/data/quizzes.js
  listQuizzes, findQuiz, attemptsOf, withAttempts, bestGrade, access,
  loadAttempt(client, quiz, id, password), review(client, quiz, id)

js/data/attempt.js
  startAttempt, saveAnswers, submitAttempt
     a question is sent whole or not at all; every save is read back,
     because Moodle says "saved" even when it dropped the answer
  changedElsewhere: checked before handing in, which sends every question

A page that needs many answers calls `ctx.show(node)` as soon as it has
something to show, keeps filling in that node, and returns it at the end. Data
functions report each answer through `update`. Requests of the page on screen
go before those an earlier page still has waiting.

A page with work that could be lost calls `ctx.hold({unsaved, leave, stop})`.
The router waits for `leave()` before it closes anything. `ctx.tell()` reports
on something the student has already left.

js/core/question.js
  renderQuestion({html, type}, client, {prefix}) -> {node, answerable, reason,
     fields(), answered(), ...}. Draws a quiz question from the same allow-list
     as other Moodle HTML plus form fields whose names start with `prefix`.
     Question types that need Moodle's own scripts are shown but never sent

js/data/messages.js
  conversations(client) -> [...] or null when messaging is turned off
  conversation(client, id) -> {name, messages: [{id, mine, author, textHtml, time}]}

js/data/site.js
  preferences(client), calendarAddress(client) (a secret), checkConnection(client)

js/data/calendar.js
  upcoming(client, {now, days = 14}) -> [{name, kind, courseId, courseName, due, url}]
  events(client, {start, end}) -> [{id, name, start, duration, courseId, courseName, kind, descriptionHtml, url}]

js/data/news.js
  announcements(client, {courseId = null, perCourse = 10}) -> {items: [{id, courseId, courseName, title, author, time, messageHtml, url}], problems}
     newest first
  notifications(client, {limit = 50}) -> [{id, title, bodyHtml, time, read, url}]
```

## View contract

`export async function render(ctx) -> Node`, plus `export const title`.
`ctx = {client, site: {id, name, label, base, fullname}, sites, params: [string],
query: URLSearchParams, now, saved, signOut(id), go(hash), refresh()}`.
`saved` holds this Moodle's bookmarks and open sections. `font` and
`setFont(name)` are the font choice; `css/app.css` has the fonts for each name.
`params` is the hash path after the page name. Use `positiveInt()` on ids.
Throw on failure; `main.js` shows the message.

## Run and test

```bash
node tests_js/site/serve.mjs
```

serves `site/` on http://127.0.0.1:8820 with the real security headers.

```bash
node --test tests_js/site/*.test.mjs
```

```bash
cd tests_js && npm install && npx playwright install && npm run browser
```

checks the site in real browsers. Put `SITE_DIR=dist` before `npm run browser`
to check the packed copy that gets published.

Tests never touch the network.
