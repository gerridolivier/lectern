// "Connect automatically": the browser hands Moodle's sign-in link back to
// Lectern instead of the student copying it. connect/worker.js catches it.
export const SCHEME = "web+lectern";
const WORKER = "connect/worker.js";

// Phones are left out even where the function exists, because their browsers
// don't open these links. Whether the student allowed it can't be read, so
// pasting the link must always stay possible too.
export const canConnect = ({ registerProtocolHandler, serviceWorker, userAgent = "", userAgentData } = navigator, secure = globalThis.isSecureContext) =>
  Boolean(secure && serviceWorker && typeof registerProtocolHandler === "function"
    && !userAgentData?.mobile && !/Android|iPhone|iPad|Mobi/i.test(userAgent));

// Opens the university's page in a small window in front of Lectern. That page
// doesn't change when it hands the link over, so the student has to be able to
// see Lectern signing in behind it.
export function openSignInWindow(address) {
  const [width, height] = [560, Math.min(760, screen.availHeight)];
  const left = Math.round(screenX + Math.max(0, outerWidth - width - 24));
  window.open(address, "_blank", `popup,noopener,noreferrer,width=${width},height=${height},left=${left},top=${Math.round(screenY + 60)}`);
}

let policy;
// Resolves once the worker can catch links. Ask for the link only after this.
async function startWorker() {
  policy ??= globalThis.trustedTypes?.createPolicy("lectern-connect-worker", { createScriptURL: () => WORKER }) ?? { createScriptURL: () => WORKER };
  const { installing, waiting, active } = await navigator.serviceWorker.register(policy.createScriptURL(""), { scope: "connect/", updateViaCache: "none" });
  const worker = active || waiting || installing;
  if (worker.state === "activated") return;
  await new Promise((done, fail) => {
    const timer = setTimeout(() => fail(new Error("slow")), 10_000);
    worker.addEventListener("statechange", () => {
      if (worker.state === "activated") { clearTimeout(timer); done(); }
      if (worker.state === "redundant") { clearTimeout(timer); fail(new Error("refused")); }
    });
  });
}

// `onLink` gets each link that arrives. Returns {allow, stop}, or null when
// this browser turns out not to manage it, for example in a private window.
export async function prepareAutomatic(onLink) {
  if (!canConnect()) return null;
  try {
    await startWorker();
  } catch {
    return null;
  }
  const receive = ({ data }) => {
    if (typeof data?.handoff !== "string") return;
    try {
      onLink(decodeURIComponent(data.handoff));
    } catch { /* not a link */ }
  };
  navigator.serviceWorker.addEventListener("message", receive);
  navigator.serviceWorker.startMessages();
  return {
    // The browser asks the student. It never says what they answered.
    // Chrome and Brave can list Lectern without using it for these links, and
    // then ignore further requests without a word. Clearing the old entry
    // first makes them ask again. Firefox has no such function.
    allow: () => {
      const handler = new URL("connect/", document.baseURI).href + "#%s";
      navigator.unregisterProtocolHandler?.(SCHEME, handler);
      navigator.registerProtocolHandler(SCHEME, handler);
    },
    stop: () => navigator.serviceWorker.removeEventListener("message", receive),
  };
}
