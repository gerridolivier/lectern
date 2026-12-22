# Moodle sign-in options

Enter your Moodle HTTPS address at `/setup`. The dashboard checks the site's
public mobile configuration to choose direct username and password sign-in or
browser sign-in. QR import is marked “Coming soon.”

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

## QR import: separate site and device checks

Do not label QR login as working solely because a browser can display or scan an
image. Moodle must provide a login QR code, the exchange must be permitted, and
the returned token must validate for the chosen site. The upstream exchange has
app-client checks, a one-use key, and potentially IP restrictions.

Scanning and importing an image are separate capabilities from protocol
handling. A proposed implementation should check QR-decoding support separately
and explain any unavailable scan action. Whether to provide camera scanning,
image upload, a pasted QR-link fallback, or a bundled decoder remains undecided.
QR data may contain a credential and needs the same protection as a handoff URL.

## Open decisions and validation

- The local dashboard stores the token on your computer; the
  [website](../site/README.md) stores it in your browser only. No permanent
  session is promised; Moodle can expire or revoke a token.
- All three methods should feed one validation/persistence path, with clear
  errors and no credential values returned in API responses.
- Direct sign-in and pasted browser links already share one path in
  `src/lectern/web/login_link.py`: validate with `core_webservice_get_site_info`,
  save the site record (mode 0600), and serve it from the instance registry
  without a restart. QR import should join the same path rather than add one.
- Test API absence, insecure context, registration refusal, cancelled login,
  mismatched handoffs, invalid/expired QR keys, Moodle rejection, and successful
  save/reload. Automated tests must remain hermetic.
- Independent account/device testing is still required. This design does not
  authorize publication or convert the broader roadmap into an agreed schedule.

## References

- [Moodle launch endpoint](https://github.com/moodle/moodle/blob/MOODLE_405_STABLE/admin/tool/mobile/launch.php)
- [Browser protocol-handler API](https://developer.mozilla.org/en-US/docs/Web/API/Navigator/registerProtocolHandler)
- [HTML protocol-handler specification](https://html.spec.whatwg.org/multipage/system-state.html#custom-handlers)
- [Moodle QR token exchange](https://github.com/moodle/moodle/blob/MOODLE_405_STABLE/admin/tool/mobile/classes/external.php)
- [Moodle QR key lifetime and IP restrictions](https://github.com/moodle/moodle/blob/MOODLE_405_STABLE/admin/tool/mobile/classes/api.php)
