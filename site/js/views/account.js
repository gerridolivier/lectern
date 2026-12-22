import { h } from "../core/dom.js";

export const title = "Account";

export async function render({ site, signOut }) {
  return h("div", { class: "page" },
    h("h1", {}, "Account"),
    h("section", { class: "card" },
      h("p", {}, "Signed in as ", h("strong", {}, site.fullname || "you"), " on ", h("a", { href: site.base }, site.label), "."),
      h("button", { type: "button", class: "primary", onclick: signOut }, "Sign out"),
      h("p", { class: "muted" }, "Signing out removes your sign-in from this browser.")),
    h("section", { class: "card" },
      h("h2", {}, "Lost a device, or used a shared one?"),
      h("p", {}, "Reset the “Moodle mobile web service” key on Moodle's Security keys page. That signs out Lectern and the Moodle app everywhere."),
      h("a", { class: "button", href: site.base + "/user/managetoken.php" }, "Open Security keys in Moodle")),
    h("section", { class: "card" },
      h("h2", {}, "Where your information goes"),
      h("p", {}, "Your sign-in is kept in this browser. Courses, marks and files come straight from your Moodle to this page and are forgotten when you close it. Lectern has no server that receives them.")));
}
