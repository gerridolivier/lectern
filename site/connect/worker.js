// Catches the link that ends a sign-in on the university's own page. The link
// has the student's sign-in in it, and an ordinary page would leave it in the
// browser's history even after clearing the address bar. This passes it to the
// open Lectern tab and answers "204 No Content", so the browser opens and
// records nothing. It only covers /connect/, stores nothing and fetches nothing.
addEventListener("install", () => skipWaiting());
addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") return;
  const { hash } = new URL(event.request.url);
  event.respondWith((async () => {
    const tabs = await clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const tab of tabs) if (tab.frameType === "top-level") tab.postMessage({ handoff: hash.slice(1) });
    return new Response(null, { status: 204 });
  })());
});
