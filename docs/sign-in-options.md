# Moodle sign-in options

Enter your Moodle HTTPS address at `/setup`. The dashboard checks the site's
public mobile configuration to choose direct username and password sign-in or
browser sign-in. This page covers the local dashboard first, then the website.

## Browser sign-in: copy and paste

1. Choose **Open Moodle sign-in** and sign in there.
2. Right-click Moodle’s app launch link and select **Copy link address**. On
   mobile, press and hold the link.
3. Paste the copied address in setup and select **Connect and open dashboard**.

Moodle accepts a scheme name for the launch link and generates
`<scheme>://token=…`. Using `https` as the scheme would place the credential
where an HTTPS URL expects a host. The app requests `lectern` and uses the
resulting address as text. The whole address is a credential. Keep it private.

The local setup page opens the university sign-in and validates the pasted
handoff against the chosen Moodle. It stores the verified connection locally
and opens the dashboard.

## The website: connecting automatically

The student allows Lectern to open `web+lectern:` links
(`navigator.registerProtocolHandler`), and Moodle is asked for a link with that
scheme. Selecting it hands the sign-in back with nothing to copy.

- **Where it works:** Chrome, Edge and Firefox on a computer. Safari and phone
  browsers can't, so there the option is switched off and says so.
- **What can't be checked:** whether the student allowed it. Some sites also
  force their own app's scheme. So the screen always has a place to paste.
- **Asking again:** Chrome and Brave can list Lectern without using it for
  these links. They then ignore every further request, so nothing would ever
  open. The first step removes the old entry before asking, so the browser asks
  each time.
- **Keeping the link out of the history:** a page that opens with the link in
  its address stays in the history of Chromium and Firefox even after
  `history.replaceState`. `site/connect/worker.js` catches the link and answers
  204, so no page opens and nothing is recorded. The tab that started the
  sign-in finishes it, with the same passport check as a pasted link.
- **Coming back:** because no page opens, Moodle's page looks unchanged. So it
  opens in a small window, with Lectern visible behind it. If the Lectern tab
  reloads meanwhile, it carries on with the same sign-in.
- **Checked** in Chromium, Brave and Firefox with their real link handling,
  against a made-up Moodle. A real one has been seen to give a `web+lectern` link.

## The website: a QR code for another device

Moodle's own login QR code can't be used. `get_tokens_for_qr_login` only
answers the Moodle app, on purpose, and Lectern doesn't pretend to be the app.

Lectern makes its own instead, in Settings. It is a link with the sign-in after
the `#`, encrypted with AES-GCM. The key comes from a random 8-character code
(PBKDF2, 600,000 rounds). The code appears only after the QR code is hidden, so
one photo isn't enough, and the link a phone keeps in its history is useless
alone. The website refuses it after 10 minutes. That limit is only a rule in
Lectern: somebody with both parts could still decrypt the sign-in, so the
remedy is to reset the key in Moodle.

## Open decisions and validation

- The local dashboard stores the token on your computer; the
  [website](../site/README.md) stores it in your browser only. No permanent
  session is promised; Moodle can expire or revoke a token.
- Every method should feed one validation/persistence path, with clear
  errors and no credential values returned in API responses.
- Direct sign-in and pasted browser links already share one path in
  `src/lectern/web/login_link.py`: validate with `core_webservice_get_site_info`,
  save the site record (mode 0600), and serve it from the instance registry
  without a restart.
- Test API absence, insecure context, registration refusal, cancelled login,
  mismatched handoffs, Moodle rejection, and successful
  save/reload. Automated tests must remain hermetic.
- Independent account/device testing is still required. This design does not
  authorize publication or convert the broader roadmap into an agreed schedule.

## References

- [Moodle launch endpoint](https://github.com/moodle/moodle/blob/MOODLE_405_STABLE/admin/tool/mobile/launch.php)
- [Browser protocol-handler API](https://developer.mozilla.org/en-US/docs/Web/API/Navigator/registerProtocolHandler)
- [HTML protocol-handler specification](https://html.spec.whatwg.org/multipage/system-state.html#custom-handlers)
- [Moodle QR token exchange](https://github.com/moodle/moodle/blob/MOODLE_405_STABLE/admin/tool/mobile/classes/external.php)
- [Moodle QR key lifetime and IP restrictions](https://github.com/moodle/moodle/blob/MOODLE_405_STABLE/admin/tool/mobile/classes/api.php)
