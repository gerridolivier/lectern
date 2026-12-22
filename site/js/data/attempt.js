// Taking a quiz. Three rules keep answers safe:
// - A question is sent whole or not at all. Moodle blanks any field that is
//   missing from a question it receives, and leaves questions it doesn't
//   receive alone.
// - Moodle answers "saved" even when it threw the answer away, so every save
//   is read back and compared.
// - Handing in sends every question again, so it first checks that nothing
//   was answered in another tab or on another device.
import { MoodleError, showable } from "../core/errors.js";
import { epoch, plain } from "../core/text.js";
import { preflight } from "./quizzes.js";

// Returns the new attempt's id.
export async function startAttempt(client, quiz, password) {
  let result;
  try {
    result = await client.write("mod_quiz_start_attempt", { quizid: quiz.id, preflightdata: preflight(password) });
  } catch (error) {
    // Moodle uses the sentence itself as the error code for a wrong password.
    if (password && error instanceof MoodleError && /\s/.test(error.code)) throw showable("Moodle didn't accept that quiz password.");
    throw error;
  }
  const id = result?.attempt?.id;
  if (id) return id;
  const reason = plain(result?.warnings?.[0]?.message).slice(0, 300);
  throw showable(reason ? `Moodle didn't start the quiz: ${reason}` : "Moodle didn't start the quiz. Check it in Moodle.");
}

const tidy = (value) => String(value).replace(/\r\n?/g, "\n").trim();
const compared = (fields) => new Map(fields.filter((f) => !/(?::sequencecheck|:itemid|format)$/.test(f.name)).map((f) => [f.name, tidy(f.value)]));

export function sameAnswer(sent, stored) {
  const a = compared(sent);
  const b = compared(stored);
  return a.size === b.size && [...a].every(([name, value]) => b.get(name) === value);
}

const payload = (answers) => answers.flatMap((a) => a.fields);

function check(answers) {
  for (const { fields } of answers) {
    if (!fields.some((f) => f.name.endsWith(":sequencecheck"))) throw showable("Lectern couldn't read one of the questions, so nothing was sent. Reload the page.");
  }
}

// `answers` are whole questions: {slot, number, fields}. `read(question)`
// gives the fields in Moodle's copy. Returns {lost: [slot], serverTime}.
export async function saveAnswers(client, attemptId, answers, password, read) {
  check(answers);
  const result = await client.write("mod_quiz_save_attempt", { attemptid: attemptId, data: payload(answers), preflightdata: preflight(password) });
  if (result?.status !== true) throw showable("Moodle didn't save that.");
  const { questions = [] } = await client.call("mod_quiz_get_attempt_summary", { attemptid: attemptId, preflightdata: preflight(password) });
  const stored = new Map(questions.map((q) => [q.slot, q]));
  const lost = answers.filter((a) => {
    const copy = stored.get(a.slot);
    return !copy?.html || !sameAnswer(a.fields, read(copy));
  }).map((a) => a.slot);
  const times = answers.map((a) => epoch(stored.get(a.slot)?.lastactiontime)).filter(Boolean);
  return { lost, serverTime: times.length ? Math.max(...times) : null };
}

// The slots whose answer in Moodle isn't one this page knows about. `known`
// maps each slot to the versions it loaded or sent.
export async function changedElsewhere(client, attemptId, known, password, read) {
  client.clear();
  const { questions = [] } = await client.call("mod_quiz_get_attempt_summary", { attemptid: attemptId, preflightdata: preflight(password) });
  const stored = new Map(questions.map((q) => [q.slot, q]));
  return [...known].filter(([slot, versions]) => {
    const copy = stored.get(slot);
    if (!copy?.html) return true;
    const fields = read(copy);
    return !versions.some((version) => sameAnswer(version, fields));
  }).map(([slot]) => slot);
}

// `answers` must hold every question of the attempt.
export async function submitAttempt(client, attemptId, answers, password) {
  check(answers);
  const result = await client.write("mod_quiz_process_attempt",
    { attemptid: attemptId, data: payload(answers), finishattempt: true, timeup: false, preflightdata: preflight(password) });
  if (result?.state !== "finished") throw showable("Moodle didn't take the quiz in. Check your attempt in Moodle.");
}
