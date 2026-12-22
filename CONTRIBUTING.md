# Contributing to Lectern

Thanks for helping. Lectern is a student project that works with any Moodle
site, so the most useful contributions are fixes that hold up on sites other
than the ones it was tested on.

## Before you start

- **Check the issues** first. For anything bigger than a small fix, open an
  issue (or comment on one) before you write code, so we can agree on the
  approach.
- **Security problems** (anything that could expose a token, a password or
  another student's data): don't open a public issue. Report it privately
  through the repository's **Security → Report a vulnerability** page.
- Lectern is unofficial and isn't affiliated with Moodle HQ or any
  university. Don't add code or wording that suggests otherwise.

## Set up

You need Python 3.10 or newer. Node.js is optional: it runs the
dashboard's JavaScript tests, which are skipped without it.

```sh
git clone https://github.com/gerridolivier/lectern
cd lectern
python3 -m venv .venv
.venv/bin/pip install -e ".[web,dev]"
```

Run the dashboard with `.venv/bin/lectern-web` and open
<http://127.0.0.1:8812/>. To use a real Moodle, connect it through `/setup`
with your own account.

## Run the tests

```sh
.venv/bin/python -m pytest -q
```

The suite is **hermetic**. Every Moodle call goes to a fake client or
`httpx.MockTransport`, so it needs no network, no token and no `.env`.
Keep it that way: a pull request that adds a test which reaches a real
server won't be merged.

`pytest` also runs the Node tests in `tests_js/` (bookmarks, routing,
course sections and tiles) when `node` is installed.
The website in `site/` has its own tests, which `pytest` doesn't run:

```sh
node --test tests_js/site/*.test.mjs
```

`tests_js/browser-iframe-check.mjs` is a manual check against a real
Moodle. It isn't part of the suite; read its header before running it.

## Rules the code depends on

[`AGENTS.md`](AGENTS.md) has the full list, including the Moodle quirks
behind them. The ones that come up most:

- **Credentials:**
  - Never log a token, password or cookie.
  - Never return one in an HTTP response.
  - Never put one in an error message.
  - Write credential files with mode `0600`.
- **Every new MCP tool goes into exactly one toolset** in
  `src/lectern/toolsets.py`. `tests/test_toolsets.py` fails otherwise.
- **Write tools** (anything that changes something on Moodle) go in
  `extended_server.py`. Say plainly in the docstring that the tool writes,
  and that it should run only on an explicit request.
- **Moodle refusals are answers, not crashes.** Return
  `{"status": "error", "reason": ...}` with a readable reason.
  `web/errors.py` is the one place that turns Moodle error codes into
  sentences.
- **Read the Moodle source for a web-service function's parameters and
  return shape** (`*_parameters()` / `*_returns()`), rather than guessing
  from its name. `[invalidparameter]` doesn't say which parameter is wrong.
- **Frontend:**
  - `app.js` is vanilla JavaScript, with no build step and no framework.
  - Build DOM with the `h()` helper only. Never use `innerHTML` for text
    that came from a user or from Moodle.
  - Moodle's own HTML renders in sandboxed iframes without
    `allow-same-origin`.

## Test data and examples

Use made-up data everywhere: in tests, fixtures, docs, comments, issues
and pull requests.

- **Sites:** placeholder addresses such as `school.example.edu` or
  `moodle.test`.
- **Ids:** invented ids, not ones copied from a real course.
- **Content:** invented course names, people and course content.
- **No personal details:** no real student numbers, marks or account
  details, your own included.

When you describe how a Moodle site behaved, say which kind of setup it was
("a site with messaging disabled"), not which institution. Sites differ, so
a behaviour you saw is a data point, not a rule.

## Pull requests

- One change per pull request, with tests for the behaviour it adds or
  fixes.
- Run the full test suite before you push.
- Describe what changed and why. If you tested against a live Moodle, say
  what you checked, without pasting tokens, ids or personal data.
- Update `README.md`, `AGENTS.md` or `ROADMAP.md` when your change makes
  something in them wrong.

## Licence

Lectern is MIT licensed. By contributing, you agree that your contribution
is released under the same licence.
