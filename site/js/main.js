// Router, navigation and error display.
import { h } from "./core/dom.js";
import { explain, isSignedOutError } from "./core/errors.js";
import { releasePageImages } from "./core/files.js";
import { createClient } from "./core/moodle.js";
import { forgetSite, loadSite, onSiteChange } from "./core/storage.js";
import * as signin from "./views/signin.js";
import * as today from "./views/today.js";
import * as courses from "./views/courses.js";
import * as course from "./views/course.js";
import * as assignments from "./views/assignments.js";
import * as grades from "./views/grades.js";
import * as calendar from "./views/calendar.js";
import * as news from "./views/news.js";
import * as notifications from "./views/notifications.js";
import * as account from "./views/account.js";

const ROUTES = { today, courses, course, assignments, grades, calendar, news, notifications, account };
const NAV = [
  ["today", "Today"], ["courses", "Courses"], ["assignments", "Assignments"], ["grades", "Grades"],
  ["calendar", "Calendar"], ["news", "News"], ["notifications", "Notifications"],
];

const main = document.getElementById("main");
const header = document.getElementById("header");
let session = null; // {site, client}
let navigation = 0;

function parseRoute() {
  const [path, query = ""] = location.hash.replace(/^#\/?/, "").split("?", 2);
  const [name, ...params] = path.split("/").filter(Boolean);
  return { name: Object.hasOwn(ROUTES, name) ? name : "today", params, query: new URLSearchParams(query) };
}

function brand() {
  return h("a", { class: "brand", href: "#/today" }, h("img", { src: "img/icon.svg", alt: "", width: 32, height: 32 }), "Lectern");
}

function signInBrand() {
  return h("a", { class: "brand", href: "#/today" }, h("img", { src: "img/flower.svg", alt: "", width: 40, height: 40 }),
    h("span", {}, "Lectern", h("span", { class: "brand-dot", "aria-hidden": "true" }, ".")));
}

function drawHeader(current) {
  header.replaceChildren(h("div", { class: session ? "header-row" : "header-row signin-header" },
    session ? brand() : [signInBrand(), signin.help()],
    session && h("nav", { class: "nav", "aria-label": "Pages" }, NAV.map(([name, label]) =>
      h("a", { href: `#/${name}`, "aria-current": (name === current || (name === "courses" && current === "course")) && "page" }, label))),
    session && h("a", { class: "account-link", href: "#/account", "aria-current": current === "account" && "page" },
      session.site.fullname || "Account")));
  // The page list scrolls sideways on phones; keep the current page in sight.
  const nav = header.querySelector(".nav");
  const here = nav?.querySelector("[aria-current]");
  if (here) nav.scrollLeft = here.offsetLeft - nav.offsetLeft - (nav.clientWidth - here.offsetWidth) / 2;
}

function endSession() {
  session?.client.close();
  session = null;
  forgetSite();
}

function showSignIn(notice = "") {
  navigation++;
  releasePageImages();
  drawHeader("");
  main.removeAttribute("aria-busy");
  document.title = "Sign in · Lectern";
  main.replaceChildren(signin.render({ notice, onSignedIn: () => { location.hash = "#/today"; begin(); } }));
}

async function show() {
  if (!session) return showSignIn();
  const mine = ++navigation;
  const { name, params, query } = parseRoute();
  const view = ROUTES[name];
  document.title = `${view.title} · Lectern`;
  drawHeader(name);
  releasePageImages();
  main.setAttribute("aria-busy", "true");
  main.replaceChildren(h("p", { class: "loading", role: "status" }, "Loading…"));
  let content;
  try {
    content = await view.render({
      client: session.client, site: publicSite(session.site), params, query,
      now: Math.floor(Date.now() / 1000), signOut,
    });
  } catch (error) {
    if (mine !== navigation) return;
    if (isSignedOutError(error)) {
      endSession();
      return showSignIn(explain(error));
    }
    content = h("div", { class: "error", role: "alert" }, h("p", {}, explain(error)),
      h("button", { type: "button", onclick: show }, "Try again"));
  }
  if (mine !== navigation) return; // the student has moved on
  main.removeAttribute("aria-busy");
  main.replaceChildren(content);
  main.focus({ preventScroll: true });
  scrollTo(0, 0);
}

// Pages get everything about the site except the token.
const publicSite = ({ id, label, base, fullname }) => ({ id, label, base, fullname });

function signOut() {
  const base = session?.site.base;
  endSession();
  history.replaceState(null, "", location.pathname);
  showSignIn([h("p", {}, "You're signed out. Lectern has removed your sign-in from this browser."),
    base && h("p", {}, "On a shared computer, ", h("a", { href: base + "/login/logout.php" }, "sign out of Moodle"), " too. That is separate.")]);
}

function begin() {
  const site = loadSite();
  session?.client.close();
  session = site && { site, client: createClient(site) };
  show();
}

addEventListener("hashchange", show);
// "Skip to content" must move focus, not change the page.
document.querySelector(".skip-link").addEventListener("click", (event) => {
  event.preventDefault();
  main.focus();
});
onSiteChange(() => location.reload());
// A page restored by the back button after sign-out must not show old data.
addEventListener("pageshow", (event) => event.persisted && location.reload());
begin();
