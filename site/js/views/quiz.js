// One quiz: its rules, the student's attempts, taking it, and reviewing it.
//   quiz/<cmid>   quiz/<cmid>/attempt/<id>   quiz/<cmid>/review/<id>
import { h } from "../core/dom.js";
import { showable } from "../core/errors.js";
import { renderQuestion } from "../core/question.js";
import { renderMoodle } from "../core/sanitize.js";
import { positiveInt } from "../core/text.js";
import { startAttempt } from "../data/attempt.js";
import { access, attemptsOf, bestGrade, findQuiz, loadAttempt, review } from "../data/quizzes.js";
import { finishedSaving, sheet } from "./attempt.js";
import { actionButton, attempt, chip, count, courseLink, fact, facts, markText, moodleLink, page, when } from "./parts.js";

export const title = "Quiz";

// Quiz passwords are asked for again after a reload; they are never stored.
const passwords = new WeakMap();
const passwordFor = (client, quiz) => passwords.get(client)?.get(quiz.id);
function remember(client, quiz, password) {
  if (!passwords.has(client)) passwords.set(client, new Map());
  passwords.get(client).set(quiz.id, password);
}
const passwordField = () => h("input", { type: "password", autocomplete: "new-password" });

const STATES = { inprogress: ["In progress", "info"], overdue: ["Out of time", "warn"], finished: ["Handed in", "good"], abandoned: ["Not handed in", "warn"] };
const duration = (seconds) => (seconds % 3600 === 0 ? count(seconds / 3600, "hour") : seconds % 60 === 0 ? count(seconds / 60, "minute") : count(seconds, "second"));
const top = (quiz) => h("p", { class: "actions" }, h("a", { class: "tap", href: "#/quizzes" }, "All quizzes"), courseLink(quiz.courseId, quiz.courseName), moodleLink(quiz.url, quiz.name));

function startCard({ client, site, go, tell }, quiz, rules, attempts) {
  const left = quiz.maxAttempts ? quiz.maxAttempts - attempts.length : null;
  const password = rules.password ? passwordField() : null;
  const again = attempts.length > 0;
  const start = () => actionButton(again ? "Start a new attempt" : "Start the quiz", "Starting…", async () => {
    if (password && !password.value) throw showable("Type the quiz password first.");
    const id = await startAttempt(client, quiz, password?.value);
    if (password) remember(client, quiz, password.value);
    const href = `#/quiz/${quiz.cmid}/attempt/${id}`;
    tell(h("p", {}, `“${quiz.name}” has started. `, h("a", { href: `${href}?m=${encodeURIComponent(site.name)}` }, "Go to the quiz"), "."));
    go(href);
  }, { primary: true });
  const warnings = [
    quiz.timeLimit && `The clock starts straight away: you get ${duration(quiz.timeLimit)}, and it keeps running if you close the page.`,
    left !== null && (left === 1 ? "This is your last attempt." : `You have ${left} attempts left.`),
  ].filter(Boolean);
  return h("section", { class: "card" }, h("h2", {}, again ? "Try again" : "Ready?"),
    warnings.map((text) => h("p", {}, text)),
    password ? h("label", { class: "field" }, h("span", { class: "field-label" }, "Quiz password, from your lecturer"), password) : null,
    start());
}

async function overview(ctx, quiz) {
  const { client, now } = ctx;
  const [attempts, rules, best] = await Promise.all([attemptsOf(client, quiz), attempt(access(client, quiz)), attempt(bestGrade(client, quiz))]);
  const open = attempts.find((a) => a.state === "inprogress");
  const late = attempts.find((a) => a.state === "overdue");
  const reasons = rules.value ? [...rules.value.blocked, ...rules.value.noNew] : [];
  let next;
  if (quiz.inOrder && (open || !reasons.length)) next = h("section", { class: "card" }, h("p", {}, "This quiz makes you answer in order, one page at a time. ", h("a", { href: quiz.url }, "Take it in Moodle"), "."));
  else if (rules.error) next = rules.error;
  else if (open && !rules.value.blocked.length) next = h("section", { class: "card" }, h("p", {}, "You've already started this quiz."), h("p", {}, h("a", { class: "button primary", href: `#/quiz/${quiz.cmid}/attempt/${open.id}` }, "Continue")));
  else if (late) next = h("section", { class: "card" }, h("p", {}, "Your time ran out. ", h("a", { href: quiz.url }, "Hand it in on Moodle"), " as soon as you can."));
  else if (reasons.length) next = h("section", { class: "card" }, [...new Set(reasons)].map((text) => h("p", {}, text)));
  else next = startCard(ctx, quiz, rules.value, attempts);

  return page(quiz.name, top(quiz),
    h("section", { class: "card" },
      facts(
        fact(quiz.opens > now ? "Opens" : "Opened", quiz.opens && when(quiz.opens)),
        fact(quiz.closes > now ? "Closes" : "Closed", quiz.closes && when(quiz.closes)),
        fact("Time limit", quiz.timeLimit && duration(quiz.timeLimit)),
        fact("Attempts", quiz.maxAttempts ? `${attempts.length} of ${quiz.maxAttempts} used` : attempts.length ? `${attempts.length} so far, no limit` : "No limit"),
        fact("Best mark", best.value && markText({ grade: best.value.grade, outOf: quiz.outOf })),
        fact("Needed to pass", best.value?.toPass)),
      quiz.introHtml ? renderMoodle(quiz.introHtml, client) : null),
    next,
    attempts.length > 0 && h("section", { class: "card" }, h("h2", {}, "Your attempts"), h("ul", { class: "rows" }, [...attempts].reverse().map((a) => {
      const mark = markText({ grade: a.grade, outOf: quiz.outOf });
      return h("li", {},
        h("h3", {}, `Attempt ${a.number}`),
        h("p", { class: "meta" }, chip(...(STATES[a.state] ?? ["Status unknown"])), a.finished ? when(a.finished) : a.started ? h("span", {}, "Started ", when(a.started)) : null,
          mark ? h("span", {}, "Mark: ", h("strong", {}, mark)) : null),
        a.state === "finished" ? h("p", { class: "actions" }, h("a", { class: "button", href: `#/quiz/${quiz.cmid}/review/${a.id}`, "aria-label": `Review attempt ${a.number}` }, "Review")) : null);
    }))));
}

async function take(ctx, quiz, id) {
  const { client, refresh } = ctx;
  const rules = await access(client, quiz);
  const password = passwordFor(client, quiz);
  if (rules.password && !password) {
    const input = passwordField();
    return page(quiz.name, top(quiz), h("section", { class: "card" },
      h("label", { class: "field" }, h("span", { class: "field-label" }, "Quiz password, from your lecturer"), input),
      actionButton("Continue", "Opening…", async () => {
        if (!input.value) throw showable("Type the quiz password first.");
        await loadAttempt(client, quiz, id, input.value).catch((error) => { throw /\s/.test(error.code || "") ? showable("Moodle didn't accept that quiz password.") : error; });
        remember(client, quiz, input.value);
        refresh();
      }, { primary: true })));
  }
  await finishedSaving(ctx.site, id);
  const loaded = await loadAttempt(client, quiz, id, password);
  return page(quiz.name, top(quiz), sheet(ctx, quiz, loaded, { password, ends: rules.ends && rules.ends - ctx.now < 86400 ? rules.ends : null }));
}

async function look(ctx, quiz, id) {
  const { client } = ctx;
  const { value, error } = await attempt(review(client, quiz, id).catch((problem) => {
    throw problem.code === "nopermissions" ? showable("Your account can't review attempts at this quiz. Any mark is on the Grades page.") : problem;
  }));
  const back = h("p", {}, h("a", { class: "button", href: `#/quiz/${quiz.cmid}` }, "Back to the quiz"));
  if (error) return page(quiz.name, top(quiz), error, back);
  const mark = markText({ grade: value.grade, outOf: quiz.outOf });
  return page(`${quiz.name}: attempt ${value.number}`, top(quiz),
    h("section", { class: "card" }, facts(fact("Handed in", value.finished && when(value.finished)), fact("Mark", mark || "Not shown")),
      value.notes.map((note) => [h("h3", {}, note.title), renderMoodle(note.html, client)])),
    h("ol", { class: "list questions" }, value.questions.map((q) => {
      const drawn = renderQuestion(q, client, { prefix: q.prefix });
      for (const input of drawn.node.querySelectorAll("input, select, textarea")) input.disabled = true;
      return h("li", { class: "card question" },
        h("h2", {}, q.type === "description" ? "Information" : `Question ${q.number}`),
        h("p", { class: "meta" }, q.type === "description" ? null : chip(q.status || "No status"),
          q.mark && q.outOf ? h("span", {}, "Mark: ", h("strong", {}, `${q.mark} / ${Math.round(q.outOf * 100) / 100}`)) : null),
        drawn.node);
    })), back);
}

export async function render(ctx) {
  const cmid = positiveInt(ctx.params[0]);
  const quiz = cmid && await findQuiz(ctx.client, cmid);
  if (!quiz) throw showable("That quiz isn't in any of your courses.");
  const id = positiveInt(ctx.params[2]);
  if (id && ctx.params[1] === "attempt") return take(ctx, quiz, id).catch((error) => {
    if (error.code !== "attemptalreadyclosed") throw error;
    return look(ctx, quiz, id); // already handed in
  });
  if (id && ctx.params[1] === "review") return look(ctx, quiz, id);
  return overview(ctx, quiz);
}
