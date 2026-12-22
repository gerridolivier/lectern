// The question sheet of an open attempt: answering, saving and handing in.
import { h } from "../core/dom.js";
import { explain, showable } from "../core/errors.js";
import { renderQuestion } from "../core/question.js";
import { changedElsewhere, saveAnswers, submitAttempt } from "../data/attempt.js";
import { actionButton, chip, count, format } from "./parts.js";

const PAUSE = 800; // after the last keystroke
const LEAVE = 4000; // how long leaving waits for a save
const RETRY = 15000; // saving an answer twice is harmless, so this may repeat

const clock = (seconds) => {
  const parts = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
  return (parts[0] ? parts : parts.slice(1)).map((n, i) => (i ? String(n).padStart(2, "0") : n)).join(":");
};
const LATE = {
  autosubmit: "Time is up. Moodle hands in the answers it has saved by itself.",
  graceperiod: "Time is up. Hand in now, or it may not count.",
  autoabandon: "Time is up. Answers that weren't handed in don't count.",
};

// Saves still on their way when a page was left. The attempt isn't loaded
// again until they are done, so an old answer can't land on a new one.
const inFlight = new Map();
const keyOf = (site, id) => `${site.id}:${id}`;
export const finishedSaving = (site, id) => inFlight.get(keyOf(site, id)) ?? Promise.resolve();

export function sheet({ client, site, go, hold, tell }, quiz, attempt, { password, ends }) {
  const dirty = new Set(); // slots changed since the last confirmed save
  const lost = new Set(); // slots Moodle said it saved, but didn't
  const known = new Map(); // slot -> the answers Moodle may be holding
  let timer = null;
  let every = null;
  let running = null;
  let handing = false;
  let over = false; // handed in, or the student left
  let skew = 0; // Moodle's clock minus this one, in seconds
  let late = "";
  let problem = "";

  const status = h("span", { role: "status" }, "Your answers save as you go.");
  const trouble = h("p", { class: "form-status", role: "alert" });
  const left = h("strong", { class: "clock" });
  const root = h("div", {});

  const items = attempt.questions.map((question) => {
    const drawn = renderQuestion(question, client, { prefix: question.prefix });
    const mark = h("span", {});
    const clear = h("button", { type: "button", class: "link-button", hidden: true, onclick: () => { drawn.clear(); changed(); } }, "Clear my choice");
    const show = () => {
      mark.replaceChildren(!drawn.asks() || !drawn.answerable ? "" : drawn.answered() ? chip("Answered", "good") : chip("Not answered yet"));
      clear.hidden = !drawn.answerable || !drawn.canClear();
    };
    const changed = () => {
      show();
      if (!drawn.answerable) return;
      dirty.add(question.slot);
      status.textContent = "Saving…";
      schedule(PAUSE);
    };
    drawn.node.addEventListener("input", changed);
    drawn.node.addEventListener("change", changed);
    show();
    return { question, drawn, clear, mark };
  });
  // A question with nothing to fill in can't be lost.
  const inMoodle = items.filter(({ question, drawn }) => question.type !== "description" && !drawn.answerable);
  const whole = ({ question, drawn }) => ({ slot: question.slot, number: question.number, fields: drawn.fields() });
  const names = (list) => list.map(({ question }) => question.number).join(", ");
  const read = (copy) => {
    const question = attempt.questions.find((q) => q.slot === copy.slot);
    return renderQuestion({ html: copy.html, type: copy.type }, client, { prefix: question.prefix, silent: true }).fields();
  };

  for (const item of items) if (item.drawn.answerable) known.set(item.question.slot, [item.drawn.fields()]);

  function report() {
    const missing = items.filter(({ question }) => lost.has(question.slot));
    const text = [late, problem, missing.length && `Moodle didn't keep your answer to question ${names(missing)}. Change it, or answer it in Moodle.`].filter(Boolean).join(" ");
    if (trouble.textContent !== text) trouble.textContent = text;
  }

  function schedule(wait) {
    clearTimeout(timer);
    if (!over) timer = setTimeout(save, wait);
  }

  function save() {
    clearTimeout(timer);
    if (running) return running.then(save);
    if (!dirty.size || handing || over) return Promise.resolve();
    const sending = items.filter(({ question }) => dirty.has(question.slot)).map(whole);
    dirty.clear();
    for (const { slot, fields } of sending) known.get(slot).push(fields);
    const key = keyOf(site, attempt.id);
    running = saveAnswers(client, attempt.id, sending, password, read).then((result) => {
      if (result.serverTime) skew = result.serverTime - Math.floor(Date.now() / 1000);
      problem = "";
      for (const { slot, fields } of sending) {
        if (result.lost.includes(slot)) lost.add(slot);
        else {
          lost.delete(slot);
          known.set(slot, [fields]);
        }
      }
      if (!dirty.size) status.textContent = lost.size ? "Not everything is saved." : `Saved at ${format(Date.now() / 1000, { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
    }, (error) => {
      for (const { slot } of sending) dirty.add(slot);
      status.textContent = "Not saved.";
      const again = ["unsure", "network", "timeout", "badresponse"].includes(error.code);
      problem = again ? "Couldn't reach Moodle. Your latest answers are only on this page. Trying again shortly." : explain(error);
      if (again) schedule(RETRY);
    }).finally(() => {
      running = null;
      inFlight.delete(key);
      report();
    });
    inFlight.set(key, running);
    return running;
  }

  async function handIn() {
    handing = true;
    clearTimeout(timer);
    list.inert = true; // nothing typed now would be handed in
    try {
      await running;
      const moved = await changedElsewhere(client, attempt.id, known, password, read);
      if (moved.length) {
        throw showable(`Your answer to question ${names(items.filter(({ question }) => moved.includes(question.slot)))} was changed in another tab or on another device. Reload the page to see it, then hand in. Nothing was handed in.`);
      }
      await submitAttempt(client, attempt.id, items.filter(({ drawn }) => drawn.answerable).map(whole), password);
    } catch (error) {
      tell(h("p", {}, `“${quiz.name}” may not have been handed in. `, h("a", { href: `#/quiz/${quiz.cmid}?m=${encodeURIComponent(site.name)}` }, "Check it"), "."));
      handing = false;
      list.inert = false;
      if (dirty.size) schedule(0);
      throw error;
    }
    over = true;
    go(`#/quiz/${quiz.cmid}/review/${attempt.id}`);
  }

  const unsaved = () => !over && (handing || dirty.size > 0 || running !== null);
  hold({
    unsaved,
    async leave() {
      if (unsaved() && !handing) await Promise.race([save(), new Promise((done) => { setTimeout(done, LEAVE); })]);
      return !unsaved() || confirm(handing
        ? "Your attempt is still being handed in. If you leave now, it may not be. Leave anyway?"
        : "Your latest answers aren't saved in Moodle yet. Leave anyway?");
    },
    stop() {
      over = true;
      clearTimeout(timer);
      clearInterval(every);
    },
  });

  // Handing in from here would finish questions Lectern can't show.
  const end = h("section", { class: "card confirm-hand-in" });
  if (inMoodle.length) {
    end.append(h("p", {}, `Question ${names(inMoodle)} can't be answered here. Your other answers are saved to Moodle, so finish and hand in there. `, h("a", { href: quiz.url }, "Continue in Moodle")));
  } else {
    const ask = () => end.replaceChildren(h("button", { type: "button", class: "primary", onclick: confirm }, "Finish and hand in"));
    const confirm = () => {
      const blank = items.filter(({ drawn }) => drawn.asks() && !drawn.answered());
      end.replaceChildren(
        h("h2", {}, "Hand in this attempt?"),
        h("p", {}, "You can't change your answers after this."),
        blank.length ? h("p", {}, h("strong", {}, `${count(blank.length, "question")} not answered: ${names(blank)}.`)) : h("p", {}, "Every question has an answer."),
        h("p", { class: "actions" }, actionButton("Yes, hand it in", "Handing in…", handIn, { primary: true }), h("button", { type: "button", onclick: ask }, "Keep working")));
      end.querySelector("button").focus();
    };
    ask();
  }

  if (ends) {
    let warned = false;
    const tick = () => {
      const seconds = Math.max(0, Math.round(ends - skew - Date.now() / 1000));
      left.textContent = clock(seconds);
      if (seconds <= 10 && !warned) {
        warned = true;
        save(); // don't lose what was typed last
      }
      if (seconds === 0) {
        late = LATE[quiz.whenLate] ?? LATE.autosubmit;
        report();
        clearInterval(every);
      }
    };
    if (!over) every = setInterval(tick, 1000);
    tick();
  }

  let lastPage = null;
  const list = h("ol", { class: "list questions" });
  list.append(...items.flatMap(({ question, drawn, clear, mark }) => {
      const divider = lastPage !== null && question.page !== lastPage;
      lastPage = question.page;
      return [divider ? h("li", { class: "page-divider" }, `Page ${question.page + 1}`) : null,
        h("li", { class: "card question" },
          h("h2", {}, question.type === "description" ? "Information" : `Question ${question.number}`),
          h("p", { class: "meta" }, mark, question.outOf ? h("span", {}, count(Math.round(question.outOf * 100) / 100, "mark")) : null, question.flagged ? chip("Flagged") : null),
          drawn.node,
          clear,
          question.type !== "description" && !drawn.answerable ? h("p", { class: "notice" }, drawn.reason || "This question can't be changed.", " ", h("a", { href: quiz.url }, "Open the quiz in Moodle")) : null)];
    }).filter(Boolean));
  root.append(
    h("div", { class: "quiz-bar" }, status, ends ? h("span", {}, "Time left ", left) : null, trouble),
    list,
    end);
  return root;
}
