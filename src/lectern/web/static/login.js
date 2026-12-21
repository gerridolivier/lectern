(() => {
  "use strict";
  const byId = (id) => document.getElementById(id);
  const siteInput = byId("moodle-url");
  const siteSubmit = byId("site-submit");
  const siteError = byId("site-error");
  const dialog = byId("connection-dialog");
  const help = byId("help-dialog");
  const browser = byId("browser-login");
  const paste = byId("paste-form");
  const direct = byId("direct-form");
  const handoff = byId("login-link");
  const username = byId("moodle-username");
  const password = byId("moodle-password");
  const launch = byId("moodle-launch");
  const error = byId("login-error");
  const pasteSubmit = byId("paste-submit");
  const directSubmit = byId("direct-submit");
  const retry = byId("fresh-link");
  const close = dialog.querySelector("[data-close]");
  let baseUrl = "";
  let busy = false;

  async function post(action, data) {
    let response;
    try {
      response = await fetch("/api/setup/login-link/" + action, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        cache: "no-store",
        body: JSON.stringify(data),
      });
    } catch {
      throw new Error("Could not reach the local dashboard. Check that the server is running.");
    }
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || "Could not connect. Try again.");
    return result;
  }

  async function prepare(url) {
    const result = await post("start", { baseUrl: url });
    baseUrl = result.baseUrl;
    siteInput.value = baseUrl;
    byId("sign-in-site").textContent = baseUrl;
    browser.hidden = result.mode !== "browser";
    direct.hidden = result.mode !== "direct";
    if (result.mode === "browser") {
      launch.href = result.url;
      launch.hidden = false;
    }
    pasteSubmit.disabled = false;
    if (!dialog.open) dialog.showModal();
    (browser.hidden ? username : launch).focus();
  }

  byId("connect-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    siteError.textContent = "";
    error.textContent = "";
    siteSubmit.disabled = true;
    siteSubmit.textContent = "Checking Moodle…";
    try {
      await prepare(siteInput.value);
    } catch (err) {
      siteError.textContent = err.message;
    } finally {
      siteSubmit.disabled = false;
      siteSubmit.textContent = "Continue";
    }
  });

  retry.addEventListener("click", async () => {
    error.textContent = "";
    handoff.value = "";
    retry.disabled = pasteSubmit.disabled = close.disabled = busy = true;
    try {
      await prepare(baseUrl);
    } catch (err) {
      error.textContent = err.message;
    } finally {
      retry.disabled = close.disabled = busy = false;
    }
  });

  async function connect(data, button, field) {
    if (busy) return;
    busy = true;
    const original = button.textContent;
    error.textContent = "";
    button.textContent = "Checking your sign-in…";
    button.disabled = retry.disabled = close.disabled = true;
    try {
      const { id } = await post("connect", { baseUrl, ...data });
      handoff.value = password.value = username.value = "";
      location.replace("/#/today?i=" + encodeURIComponent(id));
    } catch (err) {
      password.value = "";
      error.textContent = err.message;
      field.focus();
    } finally {
      busy = button.disabled = retry.disabled = close.disabled = false;
      button.textContent = original;
    }
  }

  paste.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!pasteSubmit.disabled) void connect({ handoff: handoff.value }, pasteSubmit, handoff);
  });
  direct.addEventListener("submit", (event) => {
    event.preventDefault();
    void connect({ username: username.value, password: password.value }, directSubmit, password);
  });
  dialog.addEventListener("cancel", (event) => {
    if (busy) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    handoff.value = username.value = password.value = "";
  });

  const renewal = new URLSearchParams(location.search).get("site");
  if (renewal) {
    const query = new URLSearchParams({ instance: renewal });
    fetch("/api/instance-base-url?" + query)
      .then((response) => response.ok ? response.json() : {})
      .then(({ base_url }) => { if (base_url && !siteInput.value) siteInput.value = base_url; })
      .catch(() => {});
  }

  byId("help-open").addEventListener("click", () => help.showModal());
  for (const modal of [dialog, help]) {
    for (const button of modal.querySelectorAll("[data-close]")) {
      button.addEventListener("click", () => modal.close());
    }
  }
})();
