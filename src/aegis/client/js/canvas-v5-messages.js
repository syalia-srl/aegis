const prefix = "canvas.messages.";

export function messageControls(t, change, choose) {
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
  let online = false;
  let proposed;

  function show(settings) {
    current = settings;
    const visible = proposed?.recipient ?? current?.recipient ?? cached?.recipient;
    const choices = [...(current?.recipients ?? cached?.recipients ?? [])];
    if (visible && !choices.some(({ id }) => id === visible)) {
      choices.push({ id: visible, label: cached?.recipient === visible
        ? cached.label : t(prefix + "unavailable") });
    }
    const label = choices.find(({ id }) => id === visible)?.label;
    if (JSON.stringify(choices) !== recipients.dataset.choices) {
      recipients.dataset.choices = JSON.stringify(choices);
      recipients.replaceChildren(...choices.map(({ id, label }) => {
        const option = element("option");
        option.value = id;
        option.textContent = label;
        return option;
      }));
    }
    const stale = current?.permission === "automatic" && executing && executing < current.behavior;
    summary.textContent = proposed ? t(prefix + "destinationPending", { recipient: label }) :
      online && current ? t(prefix + "title", {
        recipient: label,
        permission: t(prefix + (stale ? "manualUntilReload" : current.permission)),
      }) : visible ? t(prefix + "lastDestination", { recipient: label }) : t(prefix + "loading");
    recipients.value = visible ?? "";
    permissions.value = current?.permission ?? "manual";
    recipients.disabled = saving || !choices.length || Boolean(online && proposed);
    permissions.disabled = stop.disabled = saving || !online || !current || Boolean(proposed);
    stop.hidden = !online || current?.permission !== "automatic";
  }

  async function save(event, field, value) {
    if (!event.isTrusted || !online || !current || saving || proposed) return;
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

  recipients.onchange = (event) => {
    if (event.isTrusted && !recipients.disabled) choose(recipients.value);
    show(current);
  };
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
    visibleRecipient: () => proposed?.recipient ?? current?.recipient ?? cached?.recipient,
    destination(destination, pending, connected) {
      cached = destination;
      proposed = pending;
      online = connected;
      show(current);
    },
    destinationError(key) { result.textContent = key ? t(prefix + key) : ""; },
    revision(value) { executing = value; show(current); },
  };
}
