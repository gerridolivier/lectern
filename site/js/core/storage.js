// Signed-in Moodles. Stored in localStorage ("keep me signed in") or
// sessionStorage (this tab only; browsers may still restore a closed tab, so
// signing out is what really removes it). Nothing else is ever stored
// except a short-lived sign-in attempt; Moodle data is not.
import { normaliseAddress } from "./address.js";

const KEY = "lectern:site:v1";
const SIGNAL = "lectern:signed-out";
export const TOKEN = /^[a-zA-Z0-9]{32,128}$/;

function read(store) {
  try {
    const saved = JSON.parse(store.getItem(KEY));
    if (!saved || !TOKEN.test(saved.token) || !Number.isInteger(saved.userid) || saved.userid <= 0) return null;
    if (normaliseAddress(saved.base) !== saved.base) return null;
    return {
      base: saved.base,
      token: saved.token,
      userid: saved.userid,
      label: String(saved.label || "").slice(0, 128),
      fullname: String(saved.fullname || "").slice(0, 128),
    };
  } catch {
    return null;
  }
}

export const loadSite = () => read(sessionStorage) || read(localStorage);

export function saveSite({ base, token, userid, label, fullname }, { keep }) {
  forgetSite();
  (keep ? localStorage : sessionStorage).setItem(KEY, JSON.stringify({ base, token, userid, label, fullname }));
}

export function forgetSite() {
  for (const store of [localStorage, sessionStorage]) {
    for (const key of Object.keys(store)) {
      if (key.startsWith("lectern:")) store.removeItem(key);
    }
  }
  // Other tabs can hold their own session copy, for example a duplicated tab.
  localStorage.setItem(SIGNAL, crypto.randomUUID());
  localStorage.removeItem(SIGNAL);
}

// Another tab signed out or in: this tab must not carry on with the old one.
export function onSiteChange(callback) {
  addEventListener("storage", (event) => {
    if (event.storageArea !== localStorage || ![KEY, SIGNAL, null].includes(event.key)) return;
    sessionStorage.clear();
    callback();
  });
}
