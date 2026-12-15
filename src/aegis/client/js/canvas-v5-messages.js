const prefix = "canvas.messages.";

export function messageControls(t, change) {
  function element(tag, key) {
    const node = document.createElement(tag);
    if (key) node.textContent = t(prefix + key);
    return node;
  }
  const root = element("details");
  root.className = "canvas-messages";
  const summary = element("summary", "loading");
  const stop = element("button", "stop");
  stop.className = "btn";
  stop.hidden = true;
  const panel = element("div");
  const recipientLabel = element("label", "recipient");
  const recipients = element("select");
  recipientLabel.append(recipients);
  const permissionLabel = element("label", "permission");
  const permissions = element("select");
  permissionLabel.append(permissions);
  for (const permission of ["manual", "automatic", "disabled"]) {
    const option = element("option", permission);
    option.value = permission;
    permissions.append(option);
  }
  const result = element("p");
  result.setAttribute("role", "status");
  const prompt = element("div");
  const form = element("form");
  form.append(recipientLabel, permissionLabel);
  form.onsubmit = (event) => event.preventDefault();
  panel.append(form, result, prompt);
  root.append(summary, panel);
  let current;
  let cached;
  let saving = false;
  let executing;

  function show(settings) {
    if (JSON.stringify(current) !== JSON.stringify(settings)) {
      current = settings;
      if (settings) {
        const choices = [...settings.recipients];
        if (!choices.some(({ id }) => id === settings.recipient)) {
          choices.push({ id: settings.recipient, label: t("canvas.messages.unavailable") });
        }
        recipients.replaceChildren(...choices.map(({ id, label }) => {
          const option = element("option");
          option.value = id;
          option.textContent = label;
          return option;
        }));
      }
    }
    if (current) {
      const stale = current.permission === "automatic" && executing && executing < current.behavior;
      const label = Array.from(recipients.options).find(({ value }) => value === current.recipient).textContent;
      summary.textContent = t("canvas.messages.title", {
        recipient: label,
        permission: t(prefix + (stale ? "manualUntilReload" : current.permission)),
      });
    }
    recipients.value = current?.recipient ?? "";
    permissions.value = current?.permission ?? "manual";
    recipients.disabled = permissions.disabled = stop.disabled = saving || !current;
    stop.hidden = current?.permission !== "automatic";
  }

  async function save(event, field, value) {
    if (!event.isTrusted || !current || saving) return;
    saving = true;
    const version = current.version;
    show(current);
    try {
      show(await change({ version, [field]: value }));
      result.textContent = "";
    } catch {
      result.textContent = t("canvas.messages.settingsError");
    } finally {
      saving = false;
      show(current);
    }
  }

  recipients.onchange = (event) => save(event, "recipient", recipients.value);
  permissions.onchange = (event) => save(event, "permission", permissions.value);
  stop.onclick = (event) => save(event, "permission", "manual");

  function confirm(data, recipient, signal) {
    if (signal.aborted) return Promise.resolve(false);
    root.open = true;
    const description = element("p");
    const label = Array.from(recipients.options).find(({ value }) => value === recipient)?.textContent;
    description.textContent = t("canvas.messages.confirm", { recipient: label ?? recipient });
    const payload = element("p");
    payload.textContent = JSON.stringify(data);
    const allow = element("button", "allow");
    const cancel = element("button", "cancel");
    allow.className = cancel.className = "btn";
    prompt.replaceChildren(description, payload, allow, cancel);
    return new Promise((resolve) => {
      function finish(value) {
        signal.removeEventListener("abort", abort);
        prompt.replaceChildren();
        resolve(value);
      }
      const abort = () => finish(false);
      signal.addEventListener("abort", abort, { once: true });
      allow.onclick = (event) => { if (event.isTrusted) finish(true); };
      cancel.onclick = (event) => { if (event.isTrusted) finish(false); };
    });
  }

  const container = element("div");
  container.className = "canvas-message-controls";
  container.append(root, stop);
  return {
    root: container, show, confirm, current: () => current,
    cachedRecipient: () => cached?.recipient,
    showCached(destination) {
      if (current || !destination?.recipient) return;
      cached = destination;
      summary.textContent = t(prefix + "lastDestination", { recipient: destination.label });
    },
    revision(value) { executing = value; show(current); },
  };
}
