// Router, navigation and error display.
import { h, route, setMoodleName } from "./core/dom.js";
import { explain, isSignedOutError } from "./core/errors.js";
import { releasePageImages } from "./core/files.js";
import { createClient } from "./core/moodle.js";
import { makePhoneCode, takePhoneLink } from "./core/phone.js";
import { activeSite, loadFont, loadSites, loadTheme, onSiteChange, removeSite, saveFont, saveTheme, savedFor, setActive } from "./core/storage.js";
import { countVisits } from "./core/visits.js";
import * as settings from "./views/settings.js";
import * as signin from "./views/signin.js";
import * as today from "./views/today.js";
import * as courses from "./views/courses.js";
import * as course from "./views/course.js";
import * as assignments from "./views/assignments.js";
import * as grades from "./views/grades.js";
import * as calendar from "./views/calendar.js";
import * as announcements from "./views/announcements.js";
import * as notifications from "./views/notifications.js";
import * as account from "./views/account.js";
import * as assignment from "./views/assignment.js";
import * as bookmarks from "./views/bookmarks.js";
import * as discussion from "./views/discussion.js";
import * as forum from "./views/forum.js";
import * as forums from "./views/forums.js";
import * as messages from "./views/messages.js";
import * as quiz from "./views/quiz.js";
import * as quizzes from "./views/quizzes.js";
import * as search from "./views/search.js";

const add = { title: "Add a Moodle", render: () => signin.render({ onSignedIn, cancel: "#/account" }) };
const ROUTES = {
  today, courses, course, assignments, assignment, grades, calendar, announcements, notifications, account,
  forums, forum, discussion, search, bookmarks, messages, settings, quizzes, quiz, add,
};
const NAV = [
  ["today", "Today"], ["courses", "Courses"], ["assignments", "Assignments"], ["quizzes", "Quizzes"], ["calendar", "Calendar"],
  ["grades", "Grades"], ["announcements", "Announcements"],
];
// Phones have room for these; the others move into "More".
const PHONE = ["today", "courses", "assignments"];
const MORE = [["search", "Search"], ["bookmarks", "Bookmarks"], ["notifications", "Notifications"], ["messages", "Messages"], ["settings", "Settings"]];
// The list a detail page belongs to. Its number means nothing on another Moodle.
const PARENT = { course: "courses", assignment: "assignments", quiz: "quizzes", forums: "courses", forum: "courses", discussion: "announcements", add: "account" };

const main = document.getElementById("main");
const header = document.getElementById("header");
let session = null; // {site, client, saved}
let navigation = 0;
let flash = null; // a message for the top of the next page
// Work on the current page that would be lost by leaving it: {unsaved(),
// leave() -> true to go on, stop()}. See `hold` below.
let guard = null;
let leaving = false;

const nameOf = (site) => site.base.replace("https://", "");
// Pages get everything about a site except the token.
const publicSite = (site) => ({ id: site.id, name: nameOf(site), label: site.label, base: site.base, fullname: site.fullname });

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

function moreMenu(current) {
  const menu = h("details", { class: "more" },
    h("summary", {}, "More"),
    h("div", { class: "more-links" }, [...NAV.filter(([name]) => !PHONE.includes(name)).map((item) => [...item, "phone-only"]), ...MORE].map(([name, label, only]) =>
      h("a", { class: only, href: `#/${name}`, "aria-current": name === current && "page" }, label,
        name === "bookmarks" ? [" ", h("span", { class: "muted", id: "mark-count" })] : null))));
  if (MORE.some(([name]) => name === current)) menu.classList.add("current");
  else if (NAV.some(([name]) => name === current) && !PHONE.includes(current)) menu.classList.add("current-on-phone");
  return menu;
}
addEventListener("click", (event) => {
  const menu = header.querySelector(".more[open]");
  if (menu && !menu.querySelector("summary").contains(event.target)) menu.open = false;
});
addEventListener("keydown", (event) => {
  const menu = event.key === "Escape" && header.querySelector(".more[open]");
  if (!menu) return;
  menu.open = false;
  menu.querySelector("summary").focus();
});

function drawMarkCount() {
  const count = session?.saved.marks().length;
  const badge = document.getElementById("mark-count");
  if (badge) badge.textContent = count ? `(${count})` : "";
}

function sitePicker(current) {
  const sites = loadSites();
  if (sites.length < 2) return null;
  return h("select", { class: "site-picker", "aria-label": "Moodle to show", onchange: (event) => {
    const next = sites.find((s) => s.id === event.target.value);
    if (next) location.hash = `#/${PARENT[current] || current}?m=${encodeURIComponent(nameOf(next))}`;
  } }, sites.map((s) => h("option", { value: s.id, selected: s.id === session.site.id }, s.label)));
}

// "Sam Rivera" -> "SR", for the round account button on phones.
function initials(name) {
  const words = name.split(/\s+/).filter(Boolean);
  return [words[0], words.length > 1 && words.at(-1)].filter(Boolean).map((word) => Array.from(word)[0].toUpperCase()).join("");
}

function drawHeader(current) {
  if (!session) {
    header.replaceChildren(h("div", { class: "header-row signin-header" }, signInBrand(), signin.help()));
    return;
  }
  const here = PARENT[current] || current;
  header.replaceChildren(h("div", { class: "header-row" },
    brand(),
    h("nav", { class: "nav-row", "aria-label": "Pages" },
      h("div", { class: "nav" }, NAV.map(([name, label]) =>
        h("a", { class: !PHONE.includes(name) && "wide-only", href: `#/${name}`, "aria-current": name === here && "page" }, label))),
      moreMenu(here)),
    h("div", { class: "account-row" }, sitePicker(current),
      h("a", { class: "account-link", href: "#/account", "aria-current": here === "account" && "page" },
        h("span", { class: "avatar", "aria-hidden": "true" }, initials(session.site.fullname || "Account")),
        h("span", { class: "account-name" }, session.site.fullname || "Account")))));
  drawMarkCount();
  // The page list scrolls sideways on phones; keep the current page in sight.
  const nav = header.querySelector(".nav");
  const link = nav.querySelector("[aria-current]");
  if (link) nav.scrollLeft = link.offsetLeft - nav.offsetLeft - (nav.clientWidth - link.offsetWidth) / 2;
}

function onSignedIn(message = "") {
  if (message) flash = message;
  history.pushState(null, "", "#/today");
  begin();
}

function endSession(options) {
  session.client.close();
  removeSite(session.site.id, options);
  session = null;
  setMoodleName("");
}

function showSignIn(notice = "") {
  showLook(); // signing out forgets the choices
  navigation++;
  releasePageImages();
  drawHeader("");
  main.removeAttribute("aria-busy");
  document.title = "Sign in · Lectern";
  const others = loadSites();
  main.replaceChildren(signin.render({
    notice: others.length ? [h("p", {}, notice), others.map((s) => h("p", {}, h("a", { href: `#/today?m=${encodeURIComponent(nameOf(s))}` }, `Go to ${s.label}`)))] : notice,
    onSignedIn,
  }));
}

function letGo() {
  guard?.work.stop?.();
  guard = null;
}

// The address changed. Give unfinished work a chance before anything closes.
async function navigate() {
  if (leaving) return; // the newest address is used once that is settled
  if (guard) {
    leaving = true;
    const { work, address } = guard;
    const on = await work.leave().catch(() => true);
    leaving = false;
    if (!on) {
      history.replaceState(null, "", address);
      return drawHeader(parseRoute().name);
    }
    letGo();
  }
  return show();
}

const notice = (message) => h("div", { class: "page flash" }, h("div", { class: "notice", role: "status" }, message));

// The student scanned a QR code from their other device.
function showPhoneSignIn(phoneLink) {
  showSignIn();
  main.replaceChildren(signin.render({ phoneLink, onSignedIn, cancel: loadSites().length ? "#/today" : "" }));
}

async function show() {
  const phoneLink = takePhoneLink();
  if (phoneLink) {
    session?.client.close();
    session = null;
    return showPhoneSignIn(phoneLink);
  }
  if (!session) return loadSites().length ? begin() : showSignIn();
  const { name, params, query } = parseRoute();
  const wanted = query.get("m");
  if (wanted !== null && wanted !== nameOf(session.site)) return begin();
  if (wanted === null) history.replaceState(null, "", route(location.hash.startsWith("#/") ? location.hash : "#/today"));

  const mine = ++navigation;
  const here = () => mine === navigation;
  const view = ROUTES[name];
  document.title = `${view.title} · Lectern`;
  drawHeader(name);
  releasePageImages();
  main.setAttribute("aria-busy", "true");
  main.replaceChildren(h("p", { class: "loading", role: "status" }, "Loading…"));
  main.dataset.filling = "";
  let placed = null;
  const place = (content) => {
    if (!here() || content === placed) return; // the student has moved on
    placed = content;
    main.removeAttribute("aria-busy");
    main.replaceChildren(...[flash && notice(flash), content].filter(Boolean));
    flash = null;
    scrollTo(0, 0);
    const target = content.querySelector("[data-focus]");
    (target || main).focus({ preventScroll: true });
    target?.scrollIntoView({ block: "center" });
  };
  let content;
  try {
    session.client.startPage();
    content = await view.render({
      // Shows a page that is still being filled in. Return the same node.
      show: place,
      client: session.client, site: publicSite(session.site), sites: loadSites().map(publicSite), params, query,
      now: Math.floor(Date.now() / 1000), saved: session.saved, signOut, 
      // A page the student has left can't redraw or move them.
      refresh: () => { if (here()) { letGo(); show(); } },
      go: (hash) => { if (here()) location.hash = route(hash); },
      hold: (work) => { if (here()) guard = { work, address: location.hash }; else work.stop?.(); },
      phoneCode: () => makePhoneCode(session.site),
      font: loadFont(),
      setFont: (name) => { saveFont(name); showLook(); },
      theme: loadTheme(),
      setTheme: (name) => { saveTheme(name); showLook(); },
      // For news about a page the student has already left.
      tell: (message) => {
        if (here()) return;
        if (main.hasAttribute("aria-busy")) flash = message;
        else main.prepend(notice(message));
      },
    });
  } catch (error) {
    if (mine !== navigation) return;
    if (isSignedOutError(error)) {
      endSession({ keepSaved: true });
      return showSignIn(explain(error));
    }
    content = h("div", { class: "page" }, h("h1", {}, view.title), h("div", { class: "error", role: "alert" }, h("p", {}, explain(error)),
      h("button", { type: "button", onclick: show }, "Try again")));
  }
  place(content);
  if (here()) delete main.dataset.filling;
}

// css/app.css has the fonts and colours for each name.
const deviceDark = matchMedia("(prefers-color-scheme: dark)");
function showLook() {
  const theme = loadTheme();
  document.documentElement.dataset.font = loadFont();
  document.documentElement.dataset.theme = theme === "device" ? (deviceDark.matches ? "dark" : "light") : theme;
}
deviceDark.addEventListener("change", showLook);

function signOut(id) {
  const gone = loadSites().find((s) => s.id === id);
  if (session?.site.id === id) endSession();
  else removeSite(id);
  const message = [h("p", {}, "You're signed out. Lectern has removed your sign-in from this browser."),
    gone && h("p", {}, "On a shared computer, ", h("a", { href: gone.base + "/login/logout.php" }, "sign out of Moodle"), " too. That is separate.")];
  if (loadSites().length) {
    flash = message;
    history.replaceState(null, "", "#/account");
    return begin();
  }
  history.replaceState(null, "", location.pathname);
  showSignIn(message);
}

// Opens the Moodle that the address names, or the last one used.
function begin() {
  if (location.hash.startsWith("#phone=")) return show();
  const wanted = parseRoute().query.get("m");
  const named = wanted === null ? null : loadSites().find((s) => nameOf(s) === wanted);
  const site = named || activeSite();
  session?.client.close();
  session = null;
  if (!site) return showSignIn();
  // Another Moodle's page numbers would show the wrong course, so start over.
  if (wanted !== null && !named) {
    flash = h("p", {}, "That link is for a Moodle you aren't signed in to here.");
    history.replaceState(null, "", "#/today");
  }
  setActive(site.id);
  showLook();
  setMoodleName(nameOf(site));
  const saved = savedFor(site);
  session = { site, client: createClient(site), saved: { ...saved, toggleMark: (mark) => {
    const marked = saved.toggleMark(mark);
    drawMarkCount();
    return marked;
  } } };
  show();
}

addEventListener("hashchange", navigate);
addEventListener("beforeunload", (event) => { if (guard?.work.unsaved()) event.preventDefault(); });
// "Skip to content" must move focus, not change the page.
document.querySelector(".skip-link").addEventListener("click", (event) => {
  event.preventDefault();
  main.focus();
});
onSiteChange(() => session?.site, () => { letGo(); location.reload(); });
// A page restored by the back button after sign-out must not show old data.
addEventListener("pageshow", (event) => event.persisted && location.reload());
begin();
countVisits();
