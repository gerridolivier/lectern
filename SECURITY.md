# Security

Lectern handles students' Moodle sign-ins, so please report problems privately.

## Report a problem

Use **[Report a vulnerability](https://github.com/gerridolivier/lectern/security/advisories/new)**
on GitHub. Only the maintainer can see it. Please don't open a public issue.

Tell us:

- which part it affects: the website, the local dashboard or the MCP server
- what someone could do with it
- the steps to reproduce it, using made-up data or
  [Moodle's public demo site](https://school.moodledemo.net)

**Never include a real token, password, sign-in link or another person's data.**
Only test with your own account, or one you have permission to use. If your own
token may have leaked, reset it first on Moodle's Security keys page.

Lectern is maintained by one person in their spare time. You'll get a reply as
soon as possible, but there's no guaranteed time and no paid reward. Please
allow time for a fix before you publish anything.

## What gets fixed

Only the newest version on the `main` branch gets fixes. The local dashboard is
deprecated, but security problems in it are still fixed while it's here.

Especially useful to hear about:

- anything that exposes a token, a password or someone's Moodle data
- Moodle content (a post, a file, a quiz question) running code in Lectern
- a request with a token going anywhere except the student's own Moodle
- something changing in Moodle without the student asking for it
- the local dashboard being reachable from another computer or website

An AI assistant acting on instructions hidden in course content is a
[known risk](README.md#an-ai-can-act-as-you-on-moodle) of the MCP server. Please
still report any way around the protections described there.

Problems in Moodle itself go to
[Moodle's security team](https://moodledev.io/general/development/process/security),
and problems with a university's site go to that university.
