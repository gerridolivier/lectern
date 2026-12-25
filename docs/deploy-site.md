# Hosting the website

Lectern is plain files with no server code, so it runs the same on Cloudflare
or your own server. Publish the packed copy in `dist/`, not `site/` (see
[Packing](#packing)). What matters is that the
security headers arrive, and that nobody else can change the files.

## Rules for any host

- **Give Lectern its own domain or subdomain.** Every page on the same origin
  can read students' sign-ins. Never host it in a folder next to another app.
- **HTTPS only.**
- **Protect whoever can deploy.** Changing one file is enough to steal every
  sign-in. Use two-factor authentication on GitHub, the host and the domain
  registrar, and protect the `main` branch.
- **Add nothing to the page:** no analytics, tag managers or chat widgets.
  The built-in visit count below is the only exception.

## Packing

`site/js` is 55 small files, which is easy to read but slow to load: a visit
makes about 65 requests, and many students can share one campus address.
Packing turns the scripts into one file, so a visit makes about 10. It needs
[Node.js](https://nodejs.org):

```sh
cd deploy/pack
npm ci --ignore-scripts
npm run pack
```

That writes `dist/`. The Cloudflare command below does it for you. The only tool
is [esbuild](https://esbuild.github.io), at the exact version and checksum in
`package-lock.json`. Whoever controls it could change what students run, so
update it deliberately. The same source always packs to the same file, so
anyone can pack a copy and compare it with the live `js/main.js`.

To check the packed copy in real browsers, run the browser check with
`SITE_DIR=dist` (see [`site/README.md`](../site/README.md)).

## Counting visits (optional)

Lectern counts nothing unless you ask it to. To turn it on, put the address of
your own counter in `site/visits.txt` before publishing, on one line:

```
https://counter.example.com/visits
```

Git ignores that file, so copies of Lectern never report to your counter. Each
open tab then sends `{"sessionId": "<random id>"}` as a POST when it opens and
once a minute while it is visible. The id changes every day (UTC). Your counter
must allow your Lectern address (CORS), and must not save IP addresses.

[`site/privacy.html`](../site/privacy.html) describes the counter used by the
author's own site. If you host a copy, change that page to match what you do.

## Cloudflare

You need a Cloudflare account that has your domain. `wrangler.jsonc` packs
the site and publishes `dist/` as plain files, with no server code. From the repository folder:

1. Sign in. This opens Cloudflare in your browser.

   ```sh
   npx wrangler login
   ```

2. Publish, using your own address. Run it again to publish a new version.

   ```sh
   npx wrangler deploy --domain lectern.example.com
   ```

Nothing goes live until you run that, so merging a change doesn't publish it.

Cloudflare reads `_headers` by itself. In the domain's settings, turn off
anything that edits pages: Rocket Loader, Email Address Obfuscation, Web
Analytics' automatic setup, and Zaraz. If other sites on the domain need them,
you can leave them on: `no-transform` in `_headers` asks Cloudflare not to change
Lectern's pages, and the security policy blocks added scripts anyway. Check in a
browser's developer tools that no script from another site is listed.

## Your own server (VPS)

[Pack the site](#packing), then copy `dist/` to `/srv/lectern/site`, owned by an administrator and not
writable by the web server. Then use one of:

- [`deploy/Caddyfile`](../deploy/Caddyfile): gets its HTTPS certificate itself.
- [`deploy/nginx.conf`](../deploy/nginx.conf): add your certificate lines.

A server you run needs security updates. Turn on automatic ones, and use SSH
keys instead of passwords.

## Check it after every change of host

```bash
curl -sI https://lectern.example.com/ | grep -iE 'content-security|strict-transport|nosniff|referrer'
```

All four must be there. The tests check that `_headers`, the Caddyfile and the
nginx file stay identical.
