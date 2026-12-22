// Sign-in, one question at a time: address, then the right way in.
import { normaliseAddress } from "../core/address.js";
import { h } from "../core/dom.js";
import { explain } from "../core/errors.js";
import { beginBrowserSignIn, finishBrowserSignIn, lookUpSite, signInWithPassword } from "../core/signin.js";
import { saveSite } from "../core/storage.js";

// The sign-in page's header button and the window it opens.
export function help() {
  const dialog = h("dialog", { class: "bloom-dialog", "aria-labelledby": "help-title" },
    h("button", { type: "button", class: "dialog-close", "aria-label": "Close help", onclick: () => dialog.close() }, "×"),
    h("span", { class: "dialog-flower", "aria-hidden": "true" }, "✿"),
    h("p", { class: "eyebrow" }, "A little guidance"),
    h("h2", { id: "help-title" }, "You’re in the right place."),
    h("p", {}, "Start with the address of your Moodle site. Lectern then shows you how to sign in there."),
    h("p", {}, "If your university has its own sign-in page, you’ll sign in on that page, then copy a link from Moodle and paste it into Lectern. Keep that link private, because it works like a password."),
    h("p", {}, "Your site must allow the Moodle app. If it doesn’t, Lectern can’t connect to it."),
    h("button", { type: "button", class: "primary", onclick: () => dialog.close() }, "Got it, thank you"));
  return [
    h("button", { type: "button", class: "help-button", onclick: () => dialog.showModal() },
      h("span", { class: "help-icon", "aria-hidden": "true" }, "?"), "Need a hand?"),
    dialog,
  ];
}

// A sign-in option that doesn't work yet.
const soon = (id, title, description) => h("label", { class: "method-option" },
  h("input", { type: "radio", name: "method", disabled: true, "aria-describedby": `${id}-description` }),
  h("span", { class: `method-icon ${id}` }, h("img", { src: `img/${id}.svg`, alt: "", width: 21, height: 21 })),
  h("span", { class: "method-copy" },
    h("span", { class: "method-title" }, title, " ", h("span", { class: "availability" }, "Coming soon")),
    h("span", { class: "method-description", id: `${id}-description` }, description)),
  h("span", { class: "radio-indicator", "aria-hidden": "true" }));

export function render({ notice = "", onSignedIn, cancel = "" }) {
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
    card.replaceChildren(...content.flat().filter(Boolean));
    card.querySelector("input:not([type=checkbox])")?.focus();
  }

  const field = (label, props) => h("label", { class: "field" }, h("span", { class: "field-label" }, label), h("input", props));
  const keepBox = () => h("label", { class: "check" }, h("input", { type: "checkbox", name: "keep", checked: true }),
    h("span", {}, "Keep me signed in on this device", h("small", {}, "Untick this on a shared or lab computer, and always sign out when you finish.")));
  const back = (base) => h("p", { class: "site-chosen" }, "Signing in to ", h("strong", {}, base.replace("https://", "")), " ",
    h("button", { type: "button", class: "link-button", onclick: () => askAddress() }, "Change"));
  const done = (site, keep) => {
    saveSite(site, { keep });
    onSignedIn();
  };

  function askAddress(message = "") {
    show(
      message && h("div", { class: "notice", role: "status" }, message),
      h("h2", {}, "Connect your Moodle account"),
      h("p", { class: "muted" }, "Enter the Moodle site you use for your courses."),
      form([
        field("Moodle site address", { name: "address", type: "text", inputmode: "url", autocomplete: "url", autocapitalize: "none", spellcheck: "false", placeholder: "https://moodle.example.edu", "aria-describedby": "address-hint" }),
        h("p", { class: "field-hint", id: "address-hint" }, "Copy it from your browser when Moodle is open. Any page will do."),
      ],
        "Continue", async (node) => {
          const base = normaliseAddress(node.elements.address.value);
          const { mode } = await lookUpSite(base);
          return () => (mode === "browser" ? askBrowser(base) : askPassword(base, mode === "unknown"));
        }),
      h("fieldset", { class: "connection-methods" },
        h("legend", {}, "More sign-in options"),
        soon("automatic", "Connect automatically", "Let your browser bring you back here."),
        soon("qr", "Use a QR code", "Scan or import a Moodle login code.")),
      cancel && h("p", { class: "actions" }, h("a", { class: "tap", href: cancel }, "Cancel")));
  }

  function askPassword(base, offerBrowser) {
    show(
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

  function askBrowser(base, offerPassword = false) {
    show(
      back(base),
      h("h2", {}, "Sign in on your university's page"),
      h("ol", { class: "steps" },
        h("li", {}, h("a", { class: "button", href: beginBrowserSignIn(base) }, "Open the sign-in page"), " It opens in a new tab."),
        h("li", {}, "Sign in as usual. Moodle then shows a link to open its app."),
        h("li", {}, "Right-click that link (or press and hold), copy it, and paste it here.")),
      form([
        field("Link from Moodle", { name: "link", type: "text", class: "masked", autocomplete: "off", autocapitalize: "none", spellcheck: "false", placeholder: "Paste the link" }),
        h("p", { class: "muted" }, "That link works like a password. Don't share it with anyone."),
        keepBox(),
      ], "Connect", async (node) => {
        const { link, keep } = node.elements;
        const value = link.value;
        link.value = "";
        const stay = keep.checked;
        const site = await finishBrowserSignIn({ base, link: value });
        return () => done(site, stay);
      }),
      offerPassword && h("button", { type: "button", class: "link-button", onclick: () => askPassword(base, true) },
        "Use a username and password instead"));
  }

  askAddress(notice);
  return page;
}
