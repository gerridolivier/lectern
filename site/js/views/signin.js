// Sign-in, one question at a time: address, then the right way in.
import { normaliseAddress } from "../core/address.js";
import { h } from "../core/dom.js";
import { explain } from "../core/errors.js";
import { beginBrowserSignIn, finishBrowserSignIn, lookUpSite, signInWithPassword } from "../core/signin.js";
import { saveSite } from "../core/storage.js";

export function render({ notice, onSignedIn }) {
  const card = h("section", { class: "connection-card" });
  const page = h("div", { class: "welcome-layout" },
    h("section", { class: "welcome-story" },
      h("h1", {}, "Your Moodle, ", h("em", {}, "made calmer.")),
      h("p", { class: "welcome-copy" }, "Your deadlines, marks and course files in one quiet place. Lectern runs in your browser and talks straight to your Moodle. We never see your password, your sign-in or your work."),
      h("img", { class: "garden", src: "img/bloom-garden.svg", alt: "" })),
    card);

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
      h("h2", {}, "What's your Moodle address?"),
      h("p", { class: "muted" }, "Copy it from your browser when Moodle is open. Any page will do."),
      form(field("Moodle address", { name: "address", type: "text", inputmode: "url", autocomplete: "url", autocapitalize: "none", spellcheck: "false", placeholder: "moodle.example.edu" }),
        "Continue", async (node) => {
          const base = normaliseAddress(node.elements.address.value);
          const { mode } = await lookUpSite(base);
          return () => (mode === "browser" ? askBrowser(base) : askPassword(base, mode === "unknown"));
        }));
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
        field("Link from Moodle", { name: "link", type: "password", autocomplete: "off", spellcheck: "false", placeholder: "Paste the link" }),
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
