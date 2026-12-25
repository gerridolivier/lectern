// Moves a sign-in to the student's other device. The QR code is a link to
// Lectern with the sign-in encrypted after the "#", which is never sent to a
// server. Phones and scanner apps keep the links they open, so the link alone
// must be worthless: it opens only with the short code, which is shown after
// the QR code is hidden and typed by hand.
import { normaliseAddress } from "./address.js";
import { showable } from "./errors.js";
import { qrCode } from "./qr.js";
import { TOKEN } from "./storage.js";

const MARK = "#phone=";
const LETTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"; // no 0/O or 1/I/L to mix up
const LENGTH = 8; // about 40 bits, and each guess costs ROUNDS
const ROUNDS = 600_000;
const LIFETIME = 10 * 60 * 1000;

function makeCode() {
  let code = "";
  while (code.length < LENGTH) {
    const [byte] = crypto.getRandomValues(new Uint8Array(1));
    if (byte < 256 - (256 % LETTERS.length)) code += LETTERS[byte % LETTERS.length]; // every letter equally likely
  }
  return code;
}

// Every link has its own salt, so its key is used once and a fixed IV is safe.
async function cipher(code, salt) {
  const secret = await crypto.subtle.importKey("raw", new TextEncoder().encode(code), "PBKDF2", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey({ name: "PBKDF2", hash: "SHA-256", salt, iterations: ROUNDS }, secret,
    { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  return [{ name: "AES-GCM", iv: new Uint8Array(12) }, key];
}

const encode = (bytes) => btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const decode = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

// Returns {link, code, cells}: `cells` is the QR code to draw.
export async function makePhoneCode({ base, token }, page = location.origin + location.pathname) {
  const code = makeCode();
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const text = new TextEncoder().encode([Date.now(), token, base].join("\n"));
  const locked = new Uint8Array(await crypto.subtle.encrypt(...await cipher(code, salt), text));
  const link = page + MARK + encode([...salt, ...locked]);
  try {
    return { link, code: `${code.slice(0, 4)}-${code.slice(4)}`, cells: qrCode(link) };
  } catch {
    throw showable("Your Moodle's address is too long for a QR code.");
  }
}

// Takes a scanned link out of the address bar. Returns its secret part, or "".
export function takePhoneLink() {
  if (!location.hash.startsWith(MARK)) return "";
  const sealed = location.hash.slice(MARK.length);
  history.replaceState(null, "", location.pathname);
  return sealed;
}

export async function openPhoneLink(sealed, typed) {
  const code = String(typed ?? "").toUpperCase().replace(/[^A-Z0-9]/g, "");
  if (code.length !== LENGTH) throw showable(`The code has ${LENGTH} letters and numbers.`);
  let fields;
  try {
    const bytes = decode(sealed);
    const text = await crypto.subtle.decrypt(...await cipher(code, bytes.slice(0, 16)), bytes.slice(16));
    fields = new TextDecoder().decode(text).split("\n");
  } catch {
    throw showable("That code doesn't match. Check it on your other screen. If it's right, show a new QR code and scan again.");
  }
  const [made, token, base] = fields;
  // Clocks differ a little between devices, so allow for one that runs behind.
  if (!(Math.abs(Date.now() - Number(made)) < LIFETIME)) throw showable("That QR code has expired. Show a new one on your other screen and scan it.");
  if (!TOKEN.test(token) || normaliseAddress(base) !== base) throw showable("That QR code isn't one Lectern can use.");
  return { base, token };
}
