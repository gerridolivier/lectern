import { h } from "../core/dom.js";

import { checkConnection } from "../data/site.js";
import { actionButton, chip } from "./parts.js";

export const title = "Account";

export async function render({ client, site, sites, signOut }) {
  const report = h("div", { role: "status" });
  const check = actionButton("Check the connection", "Checking…", async () => {
    report.replaceChildren();
    const { milliseconds, release, features } = await checkConnection(client);
    report.append(
      h("p", {}, `${site.label} answered in ${(milliseconds / 1000).toFixed(1)} seconds.`, release ? ` It runs Moodle ${release}.` : ""),
      h("ul", { class: "rows" }, features.map((f) => h("li", {}, f.name, " ", f.works ? chip("Available", "good") : chip("Not offered by this Moodle", "warn")))));
  });
  return h("div", { class: "page" },
    h("h1", {}, "Account"),
    h("section", { class: "card" },
      h("h2", {}, "Your Moodles"),
      h("ul", { class: "rows" }, sites.map((s) => h("li", { class: "row" },
        h("div", {}, h("strong", {}, s.label), h("p", { class: "muted" }, `${s.fullname || "You"} on ${s.name}`)),
        h("p", { class: "actions" },
          s.id === site.id ? h("span", { class: "chip chip-info" }, "Showing now") : h("a", { class: "button", href: `#/today?m=${encodeURIComponent(s.name)}`, "aria-label": `Show ${s.label}` }, "Show"),
          h("button", { type: "button", "aria-label": `Sign out of ${s.label}`, onclick: () => signOut(s.id) }, "Sign out"))))),
      h("p", {}, h("a", { class: "button", href: "#/add" }, "Add another Moodle")),
      h("p", { class: "muted" }, "Signing out removes that sign-in and its bookmarks from this browser.")),
    h("section", { class: "card" }, h("h2", {}, "Is it working?"), check, report),
    h("section", { class: "card" },
      h("h2", {}, "Lost a device, or used a shared one?"),
      h("p", {}, "Reset the “Moodle mobile web service” key on Moodle's Security keys page. That signs out Lectern and the Moodle app everywhere."),
      h("a", { class: "button", href: site.base + "/user/managetoken.php" }, "Open Security keys in Moodle")),
    h("section", { class: "card" },
      h("h2", {}, "Where your information goes"),
      h("p", {}, "Your sign-in and your bookmarks are kept in this browser. Courses, marks and files come straight from your Moodle to this page and are forgotten when you close it. Lectern has no server that receives them."),
      h("a", { class: "button", href: "privacy.html", target: "_blank", rel: "noopener noreferrer" }, "Read the privacy page")));
}
