// Sign-in, one question at a time: address, then the right way in.
import { normaliseAddress } from "../core/address.js";
import { canConnect, openSignInWindow, prepareAutomatic, SCHEME } from "../core/automatic.js";
import { h } from "../core/dom.js";
import { explain } from "../core/errors.js";
import { beginBrowserSignIn, finishBrowserSignIn, forgetSignIn, lookUpSite, rememberKeep, signInFromPhoneLink, signInWithPassword, unfinishedSignIn } from "../core/signin.js";
import { saveSite } from "../core/storage.js";

// The sign-in page's header button and the window it opens.
export function help() {
  const dialog = h("dialog", { class: "bloom-dialog", "aria-labelledby": "help-title" },
    h("button", { type: "button", class: "dialog-close", "aria-label": "Close help", onclick: () => dialog.close() }, "×"),
    h("span", { class: "dialog-flower", "aria-hidden": "true" }, "✿"),
    h("p", { class: "eyebrow" }, "A little guidance"),
    h("h2", { id: "help-title" }, "You’re in the right place."),
    h("p", {}, "Start with the address of your Moodle site. Lectern then shows you how to sign in there."),
    h("p", {}, "If your university has its own sign-in page, you’ll sign in on that page, then copy a link from Moodle and paste it into Lectern. Keep that link private, because it works like a password. Some browsers can bring the link back for you: choose “Connect automatically”."),
    h("p", {}, "Already signed in on another device? Choose “Use a QR code”."),
    h("p", {}, "Your site must allow the Moodle app. If it doesn’t, Lectern can’t connect to it."),
    h("button", { type: "button", class: "primary", onclick: () => dialog.close() }, "Got it, thank you"));
  return [
    h("button", { type: "button", class: "help-button", onclick: () => dialog.showModal() },
      h("span", { class: "help-icon", "aria-hidden": "true" }, "?"), "Need a hand?"),
    dialog,
  ];
}

// Without `choose`, the option is shown as one this browser doesn't have.
const option = (id, title, description, choose) => h("button", { type: "button", class: "method-option", disabled: !choose, onclick: choose || null },
  h("span", { class: `method-icon ${id}` }, h("img", { src: `img/${id}.svg`, alt: "", width: 21, height: 21 })),
  h("span", { class: "method-copy" },
    h("span", { class: "method-title" }, title, choose ? null : [" ", h("span", { class: "availability" }, "Not in this browser")]),
    h("span", { class: "method-description" }, description)));

// `phoneLink` is set when the student arrived by scanning a QR code.
export function render({ notice = "", onSignedIn, cancel = "", phoneLink = "" }) {
  const card = h("div", {});
  const page = h("div", { class: "signin" },
    h("img", { class: "corner-blossoms", src: "img/bloom-branch.svg", alt: "" }),
    h("div", { class: "welcome-layout" },
      h("section", { class: "welcome-story" },
        h("p", { class: "eyebrow" }, "A softer start to your study day"),
        h("h1", {}, "Your studies,", h("br"), " in ", h("em", {}, "full bloom.")),
        h("p", { class: "welcome-copy" },
          h("span", { class: "copy-desktop" }, "Your courses, deadlines, and little wins.", h("br"), "All together, with a little room to breathe."),
          h("span", { class: "copy-mobile" }, "Your courses. Your pace. A fresh start.")),
        h("div", { class: "garden-wrap" },
          h("span", { class: "garden-spark spark-one", "aria-hidden": "true" }, "✧"),
          h("img", { class: "garden", src: "img/bloom-garden.svg", alt: "", width: 600, height: 440 }),
          h("span", { class: "garden-spark spark-two", "aria-hidden": "true" }, "✦"),
          h("p", { class: "garden-note" }, "One small step. A fresh beginning."))),
      h("section", { class: "connection-card" }, card,
        h("p", { class: "reassurance" }, "Lectern runs in your browser and talks straight to your Moodle. We never see your password, your sign-in or your work."))));

  // Runs a step with the form locked, and shows any failure in place. `work`
  // returns what to do next, which is dropped if the student has moved on: a
  // slow sign-in must never replace whoever signed in after it.
  let step = 0;
  let stopAutomatic = null;
  function form(fields, action, work) {
    const status = h("p", { class: "form-status", role: "alert" });
    const button = h("button", { type: "submit", class: "primary" }, action);
    const node = h("form", { novalidate: true, onsubmit: async (event) => {
      event.preventDefault();
      if (button.disabled) return;
      const mine = step;
      const current = () => mine === step && page.isConnected;
      status.textContent = "";
      button.disabled = true;
      button.textContent = "One moment…";
      try {
        const next = await work(node);
        if (current()) next();
      } catch (error) {
        if (current()) status.textContent = explain(error);
      } finally {
        button.disabled = false;
        button.textContent = action;
      }
    } }, fields, button, status);
    return node;
  }

  function show(...content) {
    step++;
    stopAutomatic?.();
    stopAutomatic = null;
    card.replaceChildren(...content.flat().filter(Boolean));
    (card.querySelector("input:not([type=checkbox])") || card.querySelector("h2"))?.focus();
  }

  const field = (label, props) => h("label", { class: "field" }, h("span", { class: "field-label" }, label), h("input", props));
  const keepBox = () => h("label", { class: "check" }, h("input", { type: "checkbox", name: "keep", checked: true }),
    h("span", {}, "Keep me signed in on this device", h("small", {}, "Untick this on a shared or lab computer, and always sign out when you finish.")));
  const back = (base) => h("p", { class: "site-chosen" }, "Signing in to ", h("strong", {}, base.replace("https://", "")), " ",
    h("button", { type: "button", class: "link-button", onclick: () => askAddress() }, "Change"));
  const done = (site, keep, message = "") => {
    saveSite(site, { keep });
    onSignedIn(message);
  };

  function askAddress(message = "") {
    forgetSignIn();
    let automatic = false; // which button sent the form
    const addressForm = form([
      field("Moodle site address", { name: "address", type: "text", inputmode: "url", autocomplete: "url", autocapitalize: "none", spellcheck: "false", placeholder: "https://moodle.example.edu", "aria-describedby": "address-hint" }),
      h("p", { class: "field-hint", id: "address-hint" }, "Copy it from your browser when Moodle is open. Any page will do."),
    ], "Continue", async (node) => {
      const wanted = automatic;
      const base = normaliseAddress(node.elements.address.value);
      const { mode } = await lookUpSite(base);
      if (mode === "password") return () => askPassword(base, false, wanted && "This Moodle takes your username and password right here, so there's no link to bring back.");
      if (wanted) return () => askAutomatic(base, mode === "unknown");
      return () => (mode === "browser" ? askBrowser(base) : askPassword(base, true));
    });
    const connect = canConnect() && (() => { automatic = true; addressForm.requestSubmit(); automatic = false; });
    show(
      message && h("div", { class: "notice", role: "status" }, message),
      h("h2", {}, "Connect your Moodle account"),
      h("p", { class: "muted" }, "Enter the Moodle site you use for your courses."),
      addressForm,
      h("fieldset", { class: "connection-methods" },
        h("legend", {}, "More sign-in options"),
        option("automatic", "Connect automatically", connect
          ? "For universities with their own sign-in page. Enter your address above first."
          : "You'll copy and paste one link instead. Chrome, Edge and Firefox on a computer can do it for you.", connect),
        option("qr", "Use a QR code", "Already signed in on another device? Bring it over.", explainQr)),
      cancel && h("p", { class: "actions" }, h("a", { class: "tap", href: cancel }, "Cancel")));
  }

  function askPassword(base, offerBrowser, message = "") {
    forgetSignIn();
    show(
      message && h("div", { class: "notice", role: "status" }, message),
      back(base),
      h("h2", {}, "Sign in with your Moodle details"),
      h("p", { class: "muted" }, "Your password goes straight to the address above and is never stored."),
      form([
        field("Username", { name: "username", type: "text", autocomplete: "username", autocapitalize: "none", spellcheck: "false" }),
        field("Password", { name: "password", type: "password", autocomplete: "current-password" }),
        keepBox(),
      ], "Sign in", async (node) => {
        const { username, password, keep } = node.elements;
        const secret = password.value;
        password.value = "";
        const stay = keep.checked;
        const site = await signInWithPassword({ base, username: username.value, password: secret });
        return () => done(site, stay);
      }),
      offerBrowser && h("button", { type: "button", class: "link-button", onclick: () => askBrowser(base, true) },
        "My university signs in through its own page"));
  }

  // The link the student pastes, or that the browser brings back.
  const linkForm = (base, keep, message = "") => form([
    field("Link from Moodle", { name: "link", type: "text", class: "masked", autocomplete: "off", autocapitalize: "none", spellcheck: "false", placeholder: "Paste the link" }),
    h("p", { class: "muted" }, "That link works like a password. Don't share it with anyone."),
    keep.parentNode ? null : keep,
  ], "Connect", async (node) => {
    const { link } = node.elements;
    const value = link.value;
    link.value = "";
    const stay = keep.querySelector("input").checked;
    const site = await finishBrowserSignIn({ base, link: value });
    return () => done(site, stay, message);
  });
  const passwordInstead = (base) => h("button", { type: "button", class: "link-button", onclick: () => askPassword(base, true) },
    "Use a username and password instead");

  function askBrowser(base, offerPassword = false, message = "") {
    show(
      message && h("div", { class: "notice", role: "status" }, message),
      back(base),
      h("h2", {}, "Sign in on your university's page"),
      h("ol", { class: "steps" },
        h("li", {}, h("a", { class: "button", href: beginBrowserSignIn(base) }, "Open the sign-in page"), " It opens in a new tab."),
        h("li", {}, "Sign in as usual. Moodle then shows a link to open its app."),
        h("li", {}, "Right-click that link (or press and hold), copy it, and paste it here.")),
      linkForm(base, keepBox()),
      canConnect() && h("button", { type: "button", class: "link-button", onclick: () => askAutomatic(base, offerPassword) }, "Connect automatically instead"),
      offerPassword && passwordInstead(base));
  }

  async function askAutomatic(base, offerPassword = false, unfinished = null) {
    show(back(base), h("p", { class: "muted", role: "status" }, "Checking your browser…"));
    const mine = step;
    const keep = keepBox();
    let arrived = () => {};
    const automatic = await prepareAutomatic((link) => arrived(link));
    if (mine !== step || !page.isConnected) return automatic?.stop();
    if (!automatic) return askBrowser(base, offerPassword, "This browser window can't connect automatically, so you'll copy one link instead.");
    const address = unfinished?.address || beginBrowserSignIn(base, SCHEME);
    const tick = keep.querySelector("input");
    if (unfinished) tick.checked = unfinished.keep;
    tick.addEventListener("change", () => rememberKeep(tick.checked));
    const pasted = h("details", { class: "paste-instead" }, h("summary", {}, "Nothing happened? Paste the link instead"));
    const asked = h("p", { class: "muted", role: "status" });
    show(
      back(base),
      h("h2", { tabindex: "-1" }, "Connect automatically"),
      keep,
      h("ol", { class: "steps" },
        h("li", {}, h("button", { type: "button", onclick: () => {
          try {
            automatic.allow();
            asked.textContent = "If your browser asked, choose Allow or Add. If it didn't ask, it may already be allowed, or its settings may block this.";
          } catch {
            asked.textContent = "Your browser refused. Use “Paste the link instead” below.";
          }
        } }, "Let Lectern open Moodle's link"), " You only need to do this once.", asked),
        h("li", {}, h("a", { class: "button", href: address, onclick: (event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey) return; // their own choice of tab or window
          event.preventDefault();
          openSignInWindow(address);
        } }, "Open the sign-in page"), " It opens in a small window. Sign in as usual."),
        h("li", {}, "Select the link Moodle shows to open its app. If your browser asks what to open it with, choose Lectern."),
        h("li", {}, "Moodle's page doesn't change after that. Come back to this one: you'll be signed in here.")),
      pasted,
      offerPassword && passwordInstead(base));
    stopAutomatic = automatic.stop;
    pasted.append(h("p", {}, "Go back to Moodle's page, right-click the link, copy it, and paste it here."), linkForm(base, keep, "You're signed in. You can close Moodle's window."));
    arrived = (link) => {
      pasted.open = true; // shows the progress, and any problem
      const node = pasted.querySelector("form");
      node.elements.link.value = link;
      node.requestSubmit();
    };
  }

  function explainQr() {
    show(
      h("h2", { tabindex: "-1" }, "Bring your sign-in over"),
      h("p", {}, "You need another device where you're already signed in to Lectern, such as your computer."),
      h("ol", { class: "steps" },
        h("li", {}, "On that device, open Lectern's Settings and find “Use Lectern on another device”."),
        h("li", {}, "Show the QR code, then scan it with this device's camera and open the link."),
        h("li", {}, "Type the short code from your other screen.")),
      h("p", { class: "muted" }, "Moodle's own QR code only works in the Moodle app."),
      h("button", { type: "button", onclick: () => askAddress() }, "Back"));
  }

  function askPhoneCode() {
    show(
      h("h2", {}, "Sign in on this device"),
      h("p", { class: "muted" }, "On your other screen, select “I've scanned it”. Then type the code it shows."),
      form([
        field("Code from your other screen", { name: "code", type: "text", class: "phone-code", autocomplete: "off", autocapitalize: "characters", spellcheck: "false", maxlength: 20, placeholder: "ABCD-2345" }),
        keepBox(),
      ], "Sign in", async (node) => {
        const { code, keep } = node.elements;
        const stay = keep.checked;
        const site = await signInFromPhoneLink({ sealed: phoneLink, code: code.value });
        return () => done(site, stay);
      }),
      h("button", { type: "button", class: "link-button", onclick: () => askAddress() }, "Sign in another way"),
      cancel && h("p", { class: "actions" }, h("a", { class: "tap", href: cancel }, "Cancel")));
  }

  const unfinished = !notice && canConnect() && unfinishedSignIn(SCHEME);
  if (phoneLink) askPhoneCode();
  else if (unfinished) askAutomatic(unfinished.base, false, unfinished);
  else askAddress(notice);
  return page;
}
