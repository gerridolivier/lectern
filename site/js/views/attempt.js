// The question sheet of an open attempt: answering, saving and handing in.
import { h } from "../core/dom.js";
import { explain } from "../core/errors.js";
import { renderQuestion } from "../core/question.js";
import { saveAnswers, submitAttempt } from "../data/attempt.js";
import { actionButton, chip, count, format } from "./parts.js";

const PAUSE = 800; // after the last keystroke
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

export function sheet({ client, go }, quiz, attempt, { password, ends }) {
  const dirty = new Set(); // slots changed since the last confirmed save
  let timer = null;
  let running = null;
  let done = false;
  let skew = 0; // Moodle's clock minus this one, in seconds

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
      if (!drawn.answerable || done) return;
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

  function schedule(wait) {
    clearTimeout(timer);
    timer = setTimeout(save, wait);
  }

  function save() {
    clearTimeout(timer);
    if (running) return running.then(save);
    if (!dirty.size || done) return Promise.resolve();
    const sending = items.filter(({ question }) => dirty.has(question.slot));
    dirty.clear();
    running = saveAnswers(client, attempt.id, sending.map(whole), password, read).then(({ lost, serverTime }) => {
      if (serverTime) skew = serverTime - Math.floor(Date.now() / 1000);
      const missing = sending.filter(({ question }) => lost.includes(question.slot));
      trouble.textContent = missing.length ? `Moodle didn't keep your answer to question ${names(missing)}. Change it, or answer it in Moodle.` : "";
      if (!dirty.size) status.textContent = missing.length ? "Not everything is saved." : `Saved at ${format(Date.now() / 1000, { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`;
    }, (error) => {
      for (const { question } of sending) dirty.add(question.slot);
      status.textContent = "Not saved.";
      const again = ["unsure", "network", "timeout", "badresponse"].includes(error.code);
      trouble.textContent = again ? "Couldn't reach Moodle. Your latest answers are only on this page. Trying again shortly." : explain(error);
      if (again) schedule(RETRY);
    }).finally(() => { running = null; });
    return running;
  }

  async function handIn() {
    clearTimeout(timer);
    await running;
    clearTimeout(timer);
    done = true;
    try {
      await submitAttempt(client, attempt.id, items.filter(({ drawn }) => drawn.answerable).map(whole), password);
    } catch (error) {
      done = false;
      throw error;
    }
    dirty.clear();
    go(`#/quiz/${quiz.cmid}/review/${attempt.id}`);
  }

  // Handing in from here would finish questions Lectern can't show.
  const end = h("section", { class: "card" });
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
      if (done || (root.dataset.shown && !root.isConnected)) return clearInterval(every);
      if (root.isConnected) root.dataset.shown = "1";
      const seconds = Math.max(0, Math.round(ends - skew - Date.now() / 1000));
      left.textContent = clock(seconds);
      if (seconds <= 10 && !warned) {
        warned = true;
        save(); // don't lose what was typed last
      }
      if (seconds === 0) {
        trouble.textContent = LATE[quiz.whenLate] ?? LATE.autosubmit;
        clearInterval(every);
      }
    };
    const every = setInterval(tick, 1000);
    tick();
  }
  // Leaving inside Lectern saves at once; closing the page asks first.
  const leave = () => { save(); removeEventListener("hashchange", leave); };
  const unload = (event) => {
    if (dirty.size || running) event.preventDefault();
    if (!root.isConnected && !dirty.size) removeEventListener("beforeunload", unload);
  };
  addEventListener("hashchange", leave);
  addEventListener("beforeunload", unload);

  let lastPage = null;
  root.append(
    h("div", { class: "quiz-bar" }, status, ends ? h("span", {}, "Time left ", left) : null, trouble),
    h("ol", { class: "list questions" }, items.map(({ question, drawn, clear, mark }) => {
      const divider = lastPage !== null && question.page !== lastPage;
      lastPage = question.page;
      return [divider ? h("li", { class: "page-divider" }, `Page ${question.page + 1}`) : null,
        h("li", { class: "card question" },
          h("h2", {}, question.type === "description" ? "Information" : `Question ${question.number}`),
          h("p", { class: "meta" }, mark, question.outOf ? h("span", {}, count(Math.round(question.outOf * 100) / 100, "mark")) : null, question.flagged ? chip("Flagged") : null),
          drawn.node,
          clear,
          question.type !== "description" && !drawn.answerable ? h("p", { class: "notice" }, drawn.reason || "This question can't be changed.", " ", h("a", { href: quiz.url }, "Open the quiz in Moodle")) : null)];
    })),
    end);
  return root;
}
