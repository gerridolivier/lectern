// Counts visits: one random id that changes every day, and nothing else. It
// never knows which Moodle, page or student it is counting. It is off unless
// the host puts the counter's address in visits.txt (see docs/deploy-site.md),
// and for anyone whose browser asks not to be tracked.
const KEY = "lectern:visit:v1";
const EVERY = 60_000;

const today = () => new Date().toISOString().slice(0, 10);

// Today's id, shared by this browser's tabs. An older one is replaced.
export function visitId() {
  try {
    const [day, id] = (localStorage.getItem(KEY) || "").split(" ");
    if (day === today() && /^[0-9a-f-]{36}$/.test(id)) return id;
    const fresh = crypto.randomUUID();
    localStorage.setItem(KEY, `${today()} ${fresh}`);
    return fresh;
  } catch {
    return null; // storage is off: don't count, rather than count twice
  }
}

export const mayCount = ({ globalPrivacyControl, doNotTrack } = navigator) => globalPrivacyControl !== true && doNotTrack !== "1";

export async function countVisits() {
  if (location.protocol !== "https:" || !mayCount()) return;
  try {
    const answer = await fetch("visits.txt", { credentials: "omit" });
    const address = answer.ok ? (await answer.text()).trim() : "";
    if (!/^https:\/\/[^\s?#]+$/.test(address)) return;
    const send = () => {
      const id = document.visibilityState === "visible" && visitId();
      if (id) fetch(address, { method: "POST", body: JSON.stringify({ sessionId: id }), credentials: "omit", referrerPolicy: "no-referrer", redirect: "error" }).catch(() => {});
    };
    send();
    setInterval(send, EVERY);
  } catch { /* counting must never get in a student's way */ }
}
