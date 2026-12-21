import "./pick.js";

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
  function picker(key) {
    const label = element("label", key);
    const chip = element("pick-chip");
    chip.setAttribute("aria-label", t(prefix + key));
    label.append(chip);
    return [label, chip];
  }
  const [recipientLabel, recipients] = picker("recipient");
  const [permissionLabel, permissions] = picker("permission");
  permissions.options = ["manual", "automatic", "disabled"].map((value) => ({
    value, label: t(prefix + value),
  }));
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
      recipients.options = choices.map(({ id, label }) => ({ value: id, label }));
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

  recipients.onPick = (_event, value) => {
    if (!recipients.disabled) choose(value);
    show(current);
  };
  permissions.onPick = (event, value) => save(event, "permission", value);
  stop.onclick = (event) => save(event, "permission", "manual");

  function requestSendApproval(data, recipient, signal) {
    if (signal.aborted) return Promise.resolve(false);
    root.open = true;
    const description = element("p");
    const label = recipients.label(recipient);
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
    root: container, show, requestSendApproval, current: () => current,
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
