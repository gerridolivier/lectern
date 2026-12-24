# Plan: a hosted, browser-only Lectern

Status: **built, not launched.** Written 2026-12-21 as a proposal. The
"Status" section below says what exists and what changed; the rest is the
original plan.

## Goal

Students open a website, sign in to their own Moodle, and use the
dashboard. It should feel as simple as the Moodle app.

- **We never hold Moodle credentials.** A student's Moodle token is saved
  in that student's browser only. Every Moodle request goes straight from
  their device to their Moodle. Our server only serves static files.
- **It costs close to nothing to run.** Static hosting has no database and
  no per-user compute.
- **It works with any Moodle site** that enables the mobile web service,
  not just the sites it was tested on.

## Non-goals

- No accounts, no sign-up and no server-side storage of any kind.
- No ads, fonts or scripts from other sites, and no analytics beyond an
  anonymous daily visit count (see [the privacy page](../site/privacy.html)).
- The MCP server does not move to the web. It stays a local Python install
  for advanced users (see "The MCP server" below).
- No AI features on the website.

## Status

Phases 0 and 1 are built, and the small actions from phase 3 (stars, marking
things done, polls, forum posts, messages, settings), in
[`site/`](../site/README.md). [Hosting instructions](deploy-site.md) cover
Cloudflare and a VPS. Phase 2 (quizzes and handing in assignments) is built
too. Taking a quiz has also been tried on Moodle's public demo site; handing in
assignments has only been tested against a pretend Moodle. Phase 5 (public
launch) is what's left.

What Phase 0 found (2026-12-22, two public Moodle demo sites and Moodle's
own 4.5 source):

- **Sign-in type:** newer Moodles do let a web page read the public config,
  if the request is sent as `text/plain`. Lectern asks, and only falls back
  to asking the student when the site refuses.
- **Files:** `webservice/pluginfile.php` accepts the token in a POST body, so
  Lectern never puts the token in a URL, where server logs would keep it.
- **`web+lectern`:** Moodle's source accepts that scheme. Whether browsers
  hand the link back reliably is untested, so version 1 uses copy and paste.
- **SSO-only sites** can't be told apart from a wrong password by
  `token.php`, so the sign-in page offers both ways when it can't tell.

What changed from the plan below:

- **Moodle's HTML (reading pages)** is rebuilt from an allow-list of plain
  elements instead of shown in a sandboxed frame. Nothing is ever turned back
  into an HTML string, and Trusted Types blocks any code that tries. Quiz
  questions are drawn the same way, in Lectern's own style, with ordinary
  form fields added. Kinds that need Moodle's scripts (dragging, drawing,
  file answers) and quizzes that must be answered in order send the student
  to Moodle. Formulas in MathML and the common
  parts of TeX are drawn; TeX that Lectern doesn't know is shown as written.
- **Moodle's data** is kept in memory only, never in browser storage.
- **Two fixed lists of Moodle functions:** one that reads and one that
  changes something. The client refuses everything else. Changes are sent
  only from a click, once, and are never retried.

## What has been verified (2026-12-21)

These checks were run against two production Moodle 4.5 sites, with
requests that carried no credentials:

| Endpoint | Cross-origin from a browser? | Notes |
|---|---|---|
| `webservice/rest/server.php` | **Yes** (`Access-Control-Allow-Origin: *`) | The preflight allows no `Content-Type` header, so every call must be a "simple" request: a form-encoded POST (`application/x-www-form-urlencoded`), the same encoding the Python client already uses. |
| `login/token.php` | **Yes** | Username/password sign-in works from the page. |
| `webservice/pluginfile.php` | **Yes**, plus a `Range` allowance | Files, PDFs and question images can be fetched with the token. |
| `admin/tool/mobile/launch.php` | n/a | It's a page the student visits, not a fetch, so CORS doesn't apply. |
| `lib/ajax/service-nologin.php` (public config) | **No** | The page cannot ask a site which sign-in it uses. See "Sign-in" below. |

**Still unknown:** whether other Moodle sites behave the same. Moodle core
sends these headers itself, but a site's web server or proxy can strip or
change them. Phase 0 tests more sites. In the product, setup checks CORS
on the first call and, if it fails, says plainly that this site blocks
browser access and suggests the local install.

## Sign-in: kept simple

The page can't ask a site which sign-in it uses, so it asks the student,
once, in the simplest possible way:

1. **"What's your Moodle address?"** A single box. It accepts
   `moodle.example.edu`, a pasted course URL, or anything in between, and
   reduces it to the site's HTTPS root. Later we could add a short list of
   known sites to pick from.
2. **One sign-in screen.** It shows username and password fields, with one
   link underneath: **"My university signs in through its own page"**.
   - Most students use the fields. The page calls `login/token.php`. If the
     site refuses password sign-in for the mobile app (an SSO-only site),
     the page switches to the second option itself and says why in one
     sentence. The student never needs to know the word "SSO".
   - The link opens the university's sign-in page in a new tab (Moodle's
     `launch.php`). When it finishes, the student copies one address back
     into Lectern, as the local dashboard does today.
3. **The site's choice is remembered** in the browser, so next time only
   the right option is shown.

**To test in Phase 0: removing the paste step.** Browsers let a site
register a `web+lectern:` link handler (`navigator.registerProtocolHandler`).
If Moodle's `launch.php` accepts `urlscheme=web+lectern`, then the
university's sign-in page would hand the token straight back to Lectern,
with nothing to copy. Neither Moodle's acceptance nor every browser's
behaviour is verified yet. Copy and paste remains the fallback either way.

The rules that already exist in the local version carry over unchanged:

- The password goes only to the confirmed Moodle site and is never saved.
- The browser handoff is tied to the site and to a passport that Lectern
  generated, and anything else is rejected.
- The token is checked with `core_webservice_get_site_info` before it is
  saved.

## Where the token lives, and what protects it

The token is a password-equivalent for the student's Moodle account, so
the website's security is mostly about that one string.

- **Storage:** `localStorage`, under a "Keep me signed in on this device"
  toggle (on by default). With the toggle off, it uses `sessionStorage`,
  so closing the tab signs the student out. A shared or lab computer
  should use the toggle off, and the sign-in screen says so.
- **Sign out:** deletes the token and every cached Moodle response from the
  browser. Setup also links to the Moodle page where the student can
  revoke the key itself (Preferences → Security keys).
- **The real threat is cross-site scripting (XSS).** Any script that runs
  on our origin can read the token. Defences:
  - A strict Content-Security-Policy, sent as a response header:
    `default-src 'none'; script-src 'self'; style-src 'self';
    font-src 'self'; connect-src https:; img-src 'self' data: blob:; frame-src blob:;
    base-uri 'none'; form-action 'none'; frame-ancestors 'self'`.
    `connect-src` has to allow any HTTPS origin, because the student
    chooses their Moodle.
  - No inline scripts, no `eval` and no third-party code. There are no
    dependencies at all; the vanilla-JS, `h()`-only DOM rule carries over.
  - `Referrer-Policy: no-referrer`, so file URLs carrying `?token=` never
    leak to another site.
- **Moodle's own HTML is untrusted.** Course pages, forum posts and quiz
  questions are written by lecturers and other students. They keep
  rendering inside `<iframe sandbox srcdoc>` with no `allow-same-origin`,
  as they do today, so they can never reach the token.
  - **Question images:** the local version rewrites image URLs to its own
    proxy. In the browser, the parent page fetches each image with the
    token and passes it into the iframe as a `data:` URL. The token is
    never written into the sandboxed document.
- **Supply chain:** whoever can change the deployed files can steal every
  token. So the GitHub account and the host account both use two-factor
  authentication. Deploys only come from `main`, through CI, behind
  branch protection. A `SECURITY.md` explains how to report a problem.

## Hosting

The site is plain files, so any host that can send response headers works.
[Hosting instructions](deploy-site.md) cover Cloudflare and a VPS.

Recommendation: **Cloudflare Pages** (free tier). It can serve a static
site with custom response headers (`_headers`), which the CSP needs.
GitHub Pages can't set headers, so the CSP would be limited to a `<meta>`
tag, which can't enforce `frame-ancestors`. An add-on proxy (below)
can run as a Cloudflare Worker on the same account. A domain name is the
only expected cost.

## The MCP server

It stays a separate local Python install (`pip install lectern-study`) for
people who want an AI client to use Moodle. (The package isn't on PyPI yet;
install it from the repository for now.) It does not share code with
the website. Each Moodle quirk is recorded once in `AGENTS.md`, and each
side has its own tests for it. Two codebases that implement the same
traps is the accepted cost of keeping the website free of Python and of
any server.

The local dashboard (`lectern-web`) is retired once the website reaches
parity, so there is one dashboard to maintain.

## Repository layout

One repository, with separate folders and separate deploys:

```
site/        the static website (new, deployed to Pages)
src/lectern/ the MCP server (unchanged, published to PyPI)
addons/      optional proxy Workers, added in Phase 4
```

The Python package stays where it is, so nothing breaks. If the two
halves later gain different contributors or release cycles, `site/` can
move to its own repository.

## What gets ported

Today's local version is about 22,700 lines: 88 dashboard routes calling
about 150 Moodle functions. Most of the logic is in `moodle_service.py`
(3,900 lines) and the `modules/` package (8,500 lines). The frontend
(`app.js`, 3,750 lines) is already browser JavaScript, and most of it
carries over. Its `api()` calls are rewired from our routes to direct
Moodle calls.

The hard-won rules must survive the port. Each becomes a JS test before
the code that relies on it is written:

- Booleans are sent as `"1"`/`"0"`, inside lists too.
- Quiz saves send every answered field plus each `sequencecheck`, read
  back to confirm, and refuse a partial gather.
- A submit never carries an empty page.
- Instance ids, cmids and context ids are never mixed up.
- The "wrong Moodle" check runs before a refusal is reported as a
  permission problem.
- One error layer turns Moodle codes into sentences.

## Phases

Each phase ends in something usable and is reviewed before the next one
starts.

0. **Verification spike, about a day, no product code.**
   - Test CORS on at least three more Moodle sites, including Moodle's
     public demo.
   - Test whether `launch.php` accepts `web+lectern` and whether browsers
     follow the handoff.
   - Record which `login/token.php` error codes mean "this site is
     SSO-only".
   - Write down every answer in this file.
1. **Sign-in and read-only basics:** setup, sign-out, courses, grades,
   deadlines and to-do, calendar, announcements, course contents, and
   opening files. Then the rest of the reading side: search, bookmarks,
   activities, assignment instructions, PDF preview, forums, filters and
   several Moodles at once. That alone is a useful site.
2. **Quizzes and assignments:** attempts, saving, review, and assignment
   status. These are the most fragile parts, so they get the most tests.
3. **Everything else** from the `modules/` package, plus writes that
   happen only when the student clicks (forum replies, polls, completion,
   favourites).
4. **Server-side add-ons**, if any are needed (see below).
5. **Public launch:**
   - done: a privacy page (what stays in the browser, what we never see)
   - the "unofficial" disclaimer
   - done: `SECURITY.md`
   - a domain
   - a short write-up of the "an AI can act as you" issue for institutions

## Server-side add-ons: the only server code

Some services a student may want next to Moodle send no CORS headers, so
the browser can't reach them directly. An add-on for one of those needs a
small proxy. The design goal for every add-on: **the proxy stores nothing,
and logs nothing personal.**

- A Cloudflare Worker that forwards to **one fixed upstream host only**.
  It is not an open proxy. It allowlists the few paths the add-on uses.
- **Sign-in:** the student's credentials for that service pass through the
  Worker once, on their way upstream, and are never stored. The session
  that comes back goes to the student's browser and is kept there, like
  the Moodle token.
- **Each later request:** the browser sends its session to the Worker in a
  request header, and the Worker attaches it upstream as the service's
  cookie. There is no server-side session table.
- **Logging:** Worker request logging stays off, or records the path and
  status code only, never headers or bodies.
- **Abuse:** a per-IP rate limit and a response-size cap.
- **Processing** (merging PDFs, parsing pages) runs in the browser, not in
  the Worker, so the Worker only streams bytes.

**What remains our responsibility:** while a request passes through, the
Worker does briefly see a credential or session. It is less exposure than
holding tokens, but more than none. The privacy page must say so for each
add-on.

## Open decisions

- Which add-ons, if any, ship with the public site.
- A domain name.
