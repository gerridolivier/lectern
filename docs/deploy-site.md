# Hosting the website

`site/` is plain files. There is nothing to build and no server code, so it
runs the same on Cloudflare or your own server. What matters is that the
security headers arrive, and that nobody else can change the files.

## Rules for any host

- **Give Lectern its own domain or subdomain.** Every page on the same origin
  can read students' sign-ins. Never host it in a folder next to another app.
- **HTTPS only.**
- **Protect whoever can deploy.** Changing one file is enough to steal every
  sign-in. Use two-factor authentication on GitHub, the host and the domain
  registrar, and protect the `main` branch.
- **Add nothing to the page:** no analytics, tag managers or chat widgets.

## Cloudflare

You need a Cloudflare account that has your domain. `wrangler.jsonc` publishes
`site/` as plain files, with no server code. From the repository folder:

1. Sign in. This opens Cloudflare in your browser.

   ```sh
   npx wrangler login
   ```

2. Publish, using your own address. Run it again to publish a new version.

   ```sh
   npx wrangler deploy --domain lectern.example.com
   ```

Nothing goes live until you run that, so merging a change doesn't publish it.

Cloudflare reads `site/_headers` by itself. In the domain's settings, turn off
anything that edits pages: Rocket Loader, Email Address Obfuscation, Web
Analytics' automatic setup, and Zaraz. If other sites on the domain need them,
you can leave them on: `no-transform` in `_headers` asks Cloudflare not to change
Lectern's pages, and the security policy blocks added scripts anyway. Check in a
browser's developer tools that no script from another site is listed.

## Your own server (VPS)

Copy `site/` to `/srv/lectern/site`, owned by an administrator and not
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
