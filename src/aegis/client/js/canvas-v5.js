import { CanvasDraft } from "./canvas-v5-drafts.js";
import { runtimeOrigins } from "./canvas-v5-origins.js";
import { CanvasV5Editor } from "./canvas-v5-editor.js";
import { messageControls } from "./canvas-v5-messages.js";
import { captureDocument, markdownFile, restoreDocument, runtimePosition } from "./canvas-v5-position.js";
import { networkControls, resourceProjection } from "./canvas-v5-network.js";

// One controller per owner/artifact in this tab. The existing hold protocol
// gives it one connected stage at a time, including chat, viewer and dock.
const controllers = new Map();
const stages = new WeakMap();
let host;
let observer;
let parking;
const offline = new Set();

export function setupCanvasV5(options) { host = options; }

function reconcile() {
  for (const [key, view] of controllers) {
    const next = [...view.slots].findLast((slot) => slot.isConnected);
    if (!next) {
      view.stop();
      view.shortcut?.abort();
      view.transferResize?.disconnect();
      clearInterval(view.messagePoll);
      view.messagePoll = null;
      view.frame?.remove();
      view.frame = null;
      view.stage = null;
      view.parked = null;
      view.mode = "interact";
      view.editor.show("interact");
      view.editor.root.remove();
      view.slots.clear();
      if (!view.editor.pending && !view.editor.restoring && !view.notices.length) {
        view.editor.storage.release?.();
        controllers.delete(key);
      }
      continue;
    }
    for (const slot of view.slots) if (!slot.isConnected) view.slots.delete(slot);
    view.attach(next);
  }
  if (!controllers.size) {
    observer?.disconnect();
    observer = null;
    parking?.remove();
    parking = null;
  }
}

export function parkCanvasV5(container) {
  if (!parking?.moveBefore || !container) return;
  // A normal DOM removal destroys the iframe's browsing context, even when
  // a replacement slot for this artifact is connected in the same task.
  // Keep the frame connected until reconcile can move it to the next slot.
  const slots = container.matches?.(".canvas-v5") ? [container] : container.querySelectorAll(".canvas-v5");
  for (const stage of slots) {
    const view = stages.get(stage);
    if (!view) continue;
    if (view.stage === stage && (view.frame?.parentElement === stage ||
        view.editor.root.parentElement === stage)) view.parked = view.capturePosition();
    if (view.frame?.parentElement === stage) parking.moveBefore(view.frame, null);
    if (view.editor.root.parentElement === stage) parking.moveBefore(view.editor.root, null);
  }
}

export function updateCanvasV5(container, entry) {
  const stage = container?.matches(".canvas-v5") ? container : container?.querySelector(".canvas-v5");
  const view = stages.get(stage);
  if (!view || entry.status !== "live") return false;
  view.update(entry);
  return true;
}

export function mountCanvasV5(stage, entry, base) {
  stage.classList.add("canvas-v5");
  stage.dataset.mode = "interact";
  stage.dataset.canvasArtifact = entry.id;
  const owner = entry.detail.manifest?.owner;
  if (!owner || entry.status !== "live") return;
  const server = base.startsWith("/via/") ? base.slice(5) : null;
  const key = JSON.stringify([server, owner, entry.id]);
  let view = controllers.get(key);
  if (!view) {
    view = new View(entry, owner, server);
    controllers.set(key, view);
  }
  view.slots.add(stage);
  stages.set(stage, view);
  view.update(entry);
  if (!observer) {
    parking = document.createElement("div");
    parking.hidden = true;
    document.body.append(parking);
    observer = new MutationObserver(reconcile);
    observer.observe(document.body, { childList: true, subtree: true });
  }
  queueMicrotask(reconcile);
}

export function canvasV5Mode(stage, mode) {
  stages.get(stage)?.setMode(mode);
}

// Trusted editor/notice callers only. The guest never receives this reference.
export async function canvasV5Identity(stage) {
  const view = stages.get(stage);
  const run = view?.run;
  if (!run?.started) return null;
  const identity = await view.call("status", run.ref);
  return view.run === run ? identity : null;
}

export function canvasV5Recipient(stage) {
  return stages.get(stage)?.messages.visibleRecipient() ?? null;
}

function reserveShortcut(event, stage) {
  if (event.key !== "Enter" || !event.altKey) return;
  const view = stages.get(stage);
  if (!view || view.stage !== stage || event.isComposing || event.keyCode === 229 ||
      view.editor.composing) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  if (event.isTrusted && !event.repeat && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
    view.registerNotice();
  }
}

export function canvasV5Theme(vars) {
  for (const view of controllers.values()) view.theme(vars);
}

export function canvasV5Connection(server, connected) {
  if (connected) offline.delete(server);
  else offline.add(server);
  for (const view of controllers.values()) {
    if (server !== null && view.server !== server) continue;
    const available = !offline.has(null) && !offline.has(view.server);
    view.editor.connection(available);
    if (available && !view.available) {
      view.checkedNotices.clear();
      view.deliverNotices();
    }
    view.available = available;
    view.syncDestination();
    if (view.notices.length) view.showNotices();
    if (!available) view.disconnect();
    else if (view.stage && !view.run && view.mode === "interact") view.start();
  }
}

function viewId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  return hex.replace(/^(........)(....)(....)(....)(............)$/, "$1-$2-$3-$4-$5");
}

class View {
  slots = new Set();
  mode = "interact";
  checkedNotices = new Set();

  get notices() { return this.editor.notices; }

  constructor(entry, owner, server) {
    this.server = server;
    this.address = { log_id: owner, artifact_id: entry.id };
    this.title = entry.title;
    this.available = !offline.has(null) && !offline.has(this.server);
    this.status = document.createElement("div");
    this.status.setAttribute("role", "status");
    this.status.className = "canvas-v5-runtime-status";
    this.status.hidden = true;
    this.network = networkControls(host.label, async (origin, enabled) => {
      const result = await this.call("grant", { origin, enabled });
      this.setGrants(result.origins);
      this.channel?.postMessage(null);
    }, () => this.refreshGrants(this.run));
    this.messages = messageControls(host.label, async (params) => {
      const result = await this.call("message.settings", params);
      this.messageRefresh = (this.messageRefresh ?? 0) + 1;
      this.rememberDestination(result);
      return result;
    }, (recipient) => this.chooseDestination(recipient));
    this.noticeStatus = document.createElement("div");
    this.noticeStatus.className = "canvas-v5-notice-status";
    this.noticeStatus.setAttribute("role", "status");
    this.noticeStatus.hidden = true;
    this.noticeDetails = document.createElement("details");
    this.noticeDetails.className = "canvas-notice-details";
    this.noticeDetails.open = true;
    this.noticeDetails.hidden = true;
    this.noticeSummary = document.createElement("summary");
    this.noticeSummary.textContent = host.label("canvas.notice.destinations");
    this.noticeList = document.createElement("div");
    this.noticeRows = new Map();
    this.noticeDetails.append(this.noticeSummary, this.noticeList);
    this.warnNotices = (event) => {
      event.preventDefault();
      event.returnValue = true;
    };
    this.editor = new CanvasV5Editor({
      label: host.label,
      storage: new CanvasDraft([server, owner, entry.id], crypto.randomUUID?.() ?? viewId()),
      call: (op, params) => host.call("canvas." + op, { ...this.address, ...params }, this.server),
      mode: (mode) => canvasV5Mode(this.stage, mode),
      requestId: () => crypto.randomUUID?.() ?? viewId(),
      theme: host.theme,
      shortcut: (event) => reserveShortcut(event, this.stage),
      settled: () => { if (!this.stage) queueMicrotask(reconcile); },
    });
    this.editor.noticeContext = this.editor.storage.destination();
    this.syncDestination();
    this.editor.noticesChanged = () => {
      this.syncDestination();
      if (this.notices.length) this.showNotices();
      queueMicrotask(() => this.deliverNotices());
    };
    this.editor.noticeStorageChanged = () => {
      if (this.notices.length) this.showNotices();
    };
    this.editor.connection(this.available);
  }

  call(op, params) {
    return host.call("canvas.runtime." + op, { ...this.address, ...params }, this.server);
  }

  async refreshMessages() {
    if (offline.has(null) || offline.has(this.server) || this.readingMessages) return;
    this.readingMessages = true;
    const version = this.messageRefresh;
    try {
      const result = await this.call("messages", {});
      if (version === this.messageRefresh) {
        this.messages.show(result);
        await this.confirmDestination(result);
        if (this.notices.length) this.showNotices();
        this.deliverNotices();
      }
    } catch {
      // Retain the visible destination while offline so it cannot silently change.
    } finally { this.readingMessages = false; }
  }

  syncDestination() {
    const cached = this.editor.noticeContext;
    this.messages.destination(cached, cached?.proposed, this.available);
  }

  rememberDestination(settings, proposed = this.editor.noticeContext?.proposed) {
    const { recipient, version, recipients } = settings;
    const label = recipients.find(({ id }) => id === recipient)?.label ?? this.destinationLabel(recipient);
    this.editor.noticeContext = { recipient, label, version, recipients, proposed };
    this.editor.storage.destination(this.editor.noticeContext);
    this.syncDestination();
  }

  chooseDestination(recipient) {
    const cached = this.editor.noticeContext;
    if (!cached?.recipients?.some(({ id }) => id === recipient)) return;
    this.messages.destinationError(null);
    this.rememberDestination(cached, { recipient, version: cached.proposed?.version ?? cached.version });
    this.refreshMessages();
  }

  async confirmDestination(settings) {
    const proposed = this.editor.noticeContext?.proposed;
    if (!proposed) {
      this.rememberDestination(settings);
      return;
    }
    let error = null;
    if (!settings.recipients.some(({ id }) => id === proposed.recipient)) {
      error = "destinationUnavailable";
    } else if (settings.recipient !== proposed.recipient) {
      if (settings.version !== proposed.version) {
        error = "destinationConflict";
      } else {
        try {
          settings = await this.noticeCall("message.settings", proposed);
          this.messages.show(settings);
        } catch (failure) {
          if (failure.code === "recipient_unavailable" || failure.code === "recipient_forbidden") {
            this.messages.destinationError("destinationUnavailable");
            this.rememberDestination(settings, null);
          } else if (failure.code !== "offline" && failure.code !== "settings_changed") {
            this.messages.destinationError("settingsError");
          }
          return;
        }
      }
    }
    this.messages.destinationError(error);
    this.rememberDestination(settings, null);
  }

  registerNotice() {
    // The toolbar may be restored before authoritative settings arrive. Its
    // cached destination is only for human notices, never guest permissions.
    const recipient = this.messages.visibleRecipient();
    this.editor.noticeCut({
      request_id: crypto.randomUUID?.() ?? viewId(),
      recipient: recipient ?? null,
      recipientLabel: this.destinationLabel(recipient),
      attempts: 0,
    }, this.published);
  }

  destinationLabel(recipient) {
    const cached = this.editor.noticeContext;
    return cached?.recipients?.find(({ id }) => id === recipient)?.label ??
      (recipient && cached?.recipient === recipient ? cached.label : recipient);
  }

  showNotices() {
    const head = this.notices.find((intent) => !intent.status && intent.recipient) ?? this.notices[0];
    const state = !head ? "accepted" : this.editor.storageFailed ? "unsaved" :
      !head.recipient ? "unknown" : head.status ?? "pending";
    this.noticeStatus.dataset.status = state;
    this.noticeStatus.hidden = false;
    this.noticeStatus.textContent = host.label("canvas.notice." + state, {
      count: this.notices.length,
    });
    this.noticeDetails.hidden = !head;
    const active = new Set(this.notices);
    for (const [intent, { row }] of this.noticeRows) {
      if (!active.has(intent)) {
        row.remove();
        this.noticeRows.delete(intent);
      }
    }
    const choices = this.messages.current()?.recipients ?? [];
    let next = this.noticeList.firstChild;
    for (const intent of this.notices) {
      const route = intent.receipt?.recipient ?? intent.recipient;
      const state = !intent.recipient ? "unknown" : intent.status ?? "pending";
      // A choice belongs to this failed route and attempt. Refreshing other
      // notices or eligible recipients must not replace its focused controls.
      const key = JSON.stringify([state, route, intent.receipt?.attempt]);
      let controls = this.noticeRows.get(intent);
      if (controls?.key !== key) {
        const previous = controls?.row;
        controls = this.noticeRow(intent, state);
        controls.key = key;
        this.noticeRows.set(intent, controls);
        if (previous && previous === next) next = next.nextSibling;
        previous?.remove();
      }
      const { row, update } = controls;
      update(route, choices);
      if (row !== next) this.noticeList.insertBefore(row, next);
      next = row.nextSibling;
    }
    if (!head && this.lastNoticeReceipt) {
      this.noticeStatus.textContent = host.label("canvas.notice.destinationState", {
        recipient: this.destinationLabel(this.lastNoticeReceipt.recipient),
        state: host.label("canvas.notice.accepted"),
      });
    }
    if (head && this.editor.storageFailed) window.addEventListener("beforeunload", this.warnNotices);
    else window.removeEventListener("beforeunload", this.warnNotices);
  }

  noticeRow(intent, state) {
    const row = document.createElement("div");
    const line = document.createElement("p");
    const unavailable = document.createElement("p");
    unavailable.textContent = host.label("canvas.messages.destinationUnavailable");
    row.append(line, unavailable);

    const button = (label, action) => {
      const control = document.createElement("button");
      control.type = "button";
      control.className = "btn";
      control.textContent = host.label("canvas.notice." + label);
      control.onclick = (event) => {
        if (event.isTrusted && !control.disabled) this.recoverNotice(intent, action());
      };
      return control;
    };
    const recovery = state === "uncertain" ? button("check", () => null) :
      state === "undelivered" ? button("retry", () => "retry") : null;
    if (recovery) row.append(recovery);

    let updateRedirect;
    if (state === "undelivered" && intent.receipt) {
      const label = document.createElement("label");
      label.textContent = host.label("canvas.notice.redirectTo");
      const select = document.createElement("pick-chip");
      select.setAttribute("aria-label", label.textContent);
      let selected = "";
      let choicesKey;
      const redirect = button("redirect", () => selected);
      select.onPick = (_event, value) => {
        selected = value;
        redirect.disabled = !selected || !this.available || Boolean(this.deliveringNotices);
      };
      label.append(select);
      const form = document.createElement("form");
      form.onsubmit = (event) => event.preventDefault();
      form.append(label, redirect);
      row.append(form);
      updateRedirect = (alternatives, disabled) => {
        const key = JSON.stringify(alternatives);
        if (key !== choicesKey) {
          choicesKey = key;
          if (!alternatives.some(({ id }) => id === selected)) selected = "";
          select.options = [{ value: "", label: host.label("canvas.notice.choose") },
            ...alternatives.map(({ id, label }) => ({ value: id, label }))];
          select.value = selected;
        }
        form.hidden = !alternatives.length;
        select.disabled = !this.available;
        redirect.disabled = disabled || !selected;
      };
    }

    return {
      row,
      update: (route, choices) => {
        const text = host.label("canvas.notice.destinationState", {
          recipient: route === intent.recipient ? intent.recipientLabel ?? this.destinationLabel(route) ??
            host.label("canvas.notice.noDestination") : this.destinationLabel(route),
          state: host.label("canvas.notice." + state, { count: 1 }),
        });
        if (text !== line.textContent) line.textContent = text;
        unavailable.hidden = !intent.actionUnavailable;
        const disabled = !this.available || Boolean(this.deliveringNotices);
        if (recovery) recovery.disabled = disabled;
        updateRedirect?.(choices.filter(({ id }) => id !== route), disabled);
      },
    };
  }

  async noticeCall(op, params) {
    let timer;
    try {
      return await Promise.race([
        this.call(op, params),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error("Notice reply timed out")), 10000);
        }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  }

  applyNoticeResult(intent, result) {
    intent.receipt = result.receipt ?? intent.receipt;
    intent.reason = result.reason;
    if (result.status === "accepted") {
      this.lastNoticeReceipt = result.receipt;
      this.notices.splice(this.notices.indexOf(intent), 1);
      this.checkedNotices.delete(intent.request_id);
    } else if (result.status === "undelivered" ||
        result.status === "rejected" && result.reason !== "no_receipt") {
      intent.status = "undelivered";
    }
  }

  async recoverNotice(intent, action) {
    if (!this.available || this.deliveringNotices || !this.notices.includes(intent)) return;
    this.deliveringNotices = true;
    this.showNotices();
    const { request_id, recipient, cutoff, local_unpublished } = intent;
    const lookup = () => this.noticeCall("notice.receipt", { request_id, recipient });
    const expected = intent.receipt;
    delete intent.actionUnavailable;
    try {
      let result = await lookup();
      const route = result.receipt;
      const sameRoute = route?.recipient === expected?.recipient && route?.attempt === expected?.attempt;
      const absent = result.status === "rejected" && result.reason === "no_receipt";
      if (action && (result.status === "undelivered" && sameRoute || action === "retry" && absent && !expected)) {
        intent.status = "uncertain";
        this.editor.persist();
        this.showNotices();
        if (this.editor.storageFailed) return;
        if (!route) {
          intent.attempts++;
          this.editor.persist();
          if (this.editor.storageFailed) return;
          result = await this.noticeCall("notice.send", { request_id, recipient, cutoff, local_unpublished });
        } else {
          const params = { request_id, recipient: route.recipient, attempt: route.attempt };
          result = action === "retry" ? await this.noticeCall("notice.retry", params) :
            await this.noticeCall("notice.redirect", { ...params, new_recipient: action });
        }
        if (result.status === "rejected") {
          intent.actionUnavailable = ["recipient_unavailable", "recipient_forbidden"].includes(result.reason);
        }
        if (result.status === "rejected" || result.status === "uncertain") result = await lookup();
      }
      intent.status = absent && !action ? "undelivered" : "uncertain";
      this.applyNoticeResult(intent, result);
    } catch {
      intent.status = "uncertain";
    } finally {
      this.deliveringNotices = false;
      this.editor.persist();
      this.showNotices();
      this.deliverNotices();
    }
  }

  async deliverNotices() {
    const head = this.notices.find((intent) => intent.recipient &&
      (!intent.status || intent.status === "uncertain" && !this.checkedNotices.has(intent.request_id)));
    if (this.deliveringNotices || this.editor.restoring || !head?.cutoff ||
        offline.has(null) || offline.has(this.server)) return;
    this.deliveringNotices = true;
    const { request_id, recipient, cutoff, local_unpublished } = head;
    const submit = async () => {
      head.attempts++;
      head.status = "uncertain";
      this.editor.persist();
      if (this.editor.storageFailed) {
        head.attempts--;
        head.status = head.attempts ? "uncertain" : undefined;
        return;
      }
      return this.noticeCall("notice.send", { request_id, recipient, cutoff, local_unpublished });
    };
    const lookup = () => this.noticeCall("notice.receipt", { request_id, recipient });
    try {
      let result;
      if (!head.attempts) {
        try {
          result = await submit();
        } catch {
          // A lost reply leaves the original submission potentially accepted.
        }
        if (!head.attempts) return;
      }
      this.checkedNotices.add(request_id);
      if (!result || result.status === "uncertain") {
        if (result?.receipt) {
          head.receipt = result.receipt;
          this.editor.persist();
        }
        result = await lookup();
        // Definitive absence allows one exact replay. Another lost reply can
        // still be reconciled, but cannot create an automatic retry loop.
        if (result.status === "rejected" && result.reason === "no_receipt" && head.attempts === 1) {
          result = await submit();
        }
      }
      if (result) this.applyNoticeResult(head, result);
    } catch {
      // Retain the uncertain attempt and reconcile on reopening or reconnect.
    } finally {
      this.deliveringNotices = false;
      this.editor.persist();
      this.showNotices();
      if (!this.notices.length && !this.stage) queueMicrotask(reconcile);
    }
    if (!this.editor.storageFailed) this.deliverNotices();
  }

  async sendMessage(run, data, gesture) {
    const settings = this.messages.current();
    if (!run.started || this.run !== run) return { status: "rejected", reason: "stale_mount" };
    if (run.adoption) return { status: "rejected", reason: "revision_transition" };
    if (!settings || this.editor.noticeContext?.proposed) return { status: "rejected", reason: "recipient_unavailable" };
    const request_id = crypto.randomUUID?.() ?? viewId();
    const params = {
      ...run.ref, request_id, data, gesture, recipient: settings.recipient,
      version: settings.version, revision: run.revision,
    };
    try {
      const result = await this.call("message.send", params);
      if (result.status !== "confirmation_required") return result;
      const allow = await this.messages.requestSendApproval(data, params.recipient, run.abort.signal);
      return await this.call("message.confirm", { ...run.ref, request_id, allow });
    } catch {
      try {
        const { status } = await this.call("message.receipt", { request_id, recipient: params.recipient });
        if (status === "accepted") return { status, receipt: request_id };
      } catch {
        // A transport failure can leave acceptance unknown until reconnect.
      }
      return { status: "rejected", reason: "delivery_unconfirmed", requestId: request_id };
    } finally { this.refreshMessages(); }
  }

  attach(stage) {
    if (!this.messagePoll) {
      this.refreshMessages();
      this.messagePoll = setInterval(() => this.refreshMessages(), 750);
    }
    if (this.stage === stage && this.status.parentNode === stage &&
        this.editor.root.parentNode === stage && (!this.frame || this.frame.parentNode === stage)) return;
    const moving = !!this.stage;
    const position = this.parked ?? (moving ? this.capturePosition() : null);
    this.parked = null;
    this.transferResize?.disconnect();
    let needsMount = !this.stage;
    this.shortcut?.abort();
    this.shortcut = new AbortController();
    stage.addEventListener("keydown", (event) => reserveShortcut(event, stage),
      { capture: true, signal: this.shortcut.signal });
    this.stage = stage;
    stage.dataset.mode = this.mode;
    this.network.root.hidden = this.mode !== "interact";
    if (this.executed) stage.dataset.revision = String(this.executed);
    if (this.published) stage.dataset.publishedRevision = String(this.published);
    stage.prepend(this.editor.toolbar, this.messages.root, this.noticeStatus, this.noticeDetails, this.network.root);
    if (this.editor.root.isConnected && stage.moveBefore) stage.moveBefore(this.editor.root, null);
    else stage.append(this.editor.root);
    if (needsMount && this.mode !== "interact" && this.editor.original) this.editor.render();
    stage.append(this.status);
    if (this.frame && this.frame.parentNode !== stage) {
      if (this.frame.isConnected && stage.moveBefore) stage.moveBefore(this.frame, this.status);
      else {
        this.stop();
        this.frame.remove();
        this.frame = null;
        needsMount = true;
      }
    }
    // A transfer can carry a failed view and its explicit Reload action.
    if (needsMount && this.mode === "interact") this.start();
    else if (position) this.restoreTransfer(position);
  }

  restoreTransfer(position) {
    const mode = this.mode;
    const target = mode === "interact" ? this.frame : this.editor.root;
    if (!target) return;
    const restore = () => {
      if (mode === "interact") {
        restoreDocument(target.contentDocument, this.run?.position, position, false);
      } else this.editor.restorePosition(false);
    };
    if (target.clientHeight) restore();
    else {
      this.transferResize = new ResizeObserver(() => {
        if (!target.clientHeight) return;
        this.transferResize.disconnect();
        restore();
      });
      this.transferResize.observe(target);
    }
  }

  button(label, action) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn";
    button.textContent = host.label(label);
    button.addEventListener("click", action);
    this.status.append(" ", button);
    return button;
  }

  notice(message, reload = false) {
    if (this.noticeMessage === message && this.noticeReload === reload) return;
    this.noticeMessage = message;
    this.noticeReload = reload;
    this.status.replaceChildren();
    this.status.hidden = !message;
    if (!message) return;
    this.status.textContent = host.label(message);
    if (reload) this.button("canvas.runtime.reload", () => {
      this.capturePosition();
      this.stop();
      this.start(true);
    });
  }

  recover(run, recovery, published) {
    if (run.recovering || run.recovery?.published >= published) return;
    run.recovery = { ...recovery, published };
    this.noticeMessage = null;
    this.notice(recovery.reason === "incompatible"
      ? "canvas.runtime.incompatible" : "canvas.runtime.failed");
    const choose = async (action) => {
      if (run.recovering || this.run !== run) return;
      run.recovering = true;
      for (const button of this.status.querySelectorAll("button")) button.disabled = true;
      try {
        const result = await this.call("recover", { ...run.ref, action,
          ...(action === "restore" ? { expected_revision: published } : {}) });
        if (this.run !== run) return;
        if (result.status === "stale_revision") {
          run.recovering = false;
          this.recover(run, recovery, result.published_revision);
          return;
        }
        this.stop();
        this.start(true);
      } catch {
        if (this.run !== run) return;
        run.recovering = false;
        run.recovery = null;
        this.recover(run, recovery, published);
        this.status.append(" ", host.label("canvas.runtime.recoveryError"));
      }
    };
    this.button("canvas.runtime.reset", () => choose("reset"));
    if (recovery.restore) {
      const restore = this.button("canvas.runtime.restore", () => choose("restore"));
      if (published > recovery.revision) {
        this.status.append(" ", host.label("canvas.runtime.newer", {
          failed: recovery.revision, published,
        }));
        restore.textContent = host.label("canvas.runtime.replace", { published });
      }
    }
  }

  update(entry) {
    const revision = entry.detail.canvas_revision ?? entry.detail.manifest.revision;
    if (revision <= (this.published ?? 0)) return;
    this.published = revision;
    this.editor.published(revision);
    if (this.stage) this.stage.dataset.publishedRevision = String(revision);
    if (this.run?.ref) this.check(this.run);
    if (this.messages) this.refreshMessages();
  }

  identities(executed, published) {
    this.executed = executed;
    this.messages.revision(executed);
    this.published = Math.max(this.published ?? 0, published);
    this.stage.dataset.revision = String(executed);
    this.stage.dataset.publishedRevision = String(this.published);
  }

  async check(run) {
    if (this.run !== run || run.checking || !run.checkedLaunch) return;
    run.checking = true;
    try {
      if (run.adoption) await this.settleAdoption(run);
      if (this.run !== run) return;
      const result = await this.call("state.status", { ...run.ref, after: run.version });
      if (this.run !== run) return;
      this.published = Math.max(this.published ?? 0, result.published_revision);
      this.stage.dataset.publishedRevision = String(this.published);
      if (run.recovery && !result.recovery && !run.recovering) {
        this.stop();
        this.start(true);
        return;
      }
      if (result.generation_changed) {
        this.notice("canvas.runtime.available", true);
        return;
      }
      if (result.recovery?.revision === run.revision && !run.started) {
        this.recover(run, result.recovery, result.published_revision);
        return;
      }
      if (result.overflow) {
        this.notice("canvas.runtime.eventsLost", true);
        return;
      }
      for (const { external, data, version } of result.events) {
        if (this.run !== run) return;
        run.version = version;
        if (external) run.engine?.dispatch("state", data, version);
      }
      if (this.run !== run || run.recovering) return;
      if (result.compatible) {
        run.adoption = { base: run.revision, target: result.published_revision, phase: "prepare" };
        await this.settleAdoption(run);
        if (this.run !== run) return;
      }
      if (this.published > run.revision || !run.started || result.recovery) {
        this.notice("canvas.runtime.available", true);
      } else {
        this.notice("");
      }
    } catch {
      if (this.run === run && !run.recovery) this.notice("canvas.runtime.refreshError", true);
    } finally { run.checking = false; }
  }

  async settleAdoption(run) {
    const adoption = run.adoption;
    if (adoption.phase === "prepare") {
      const offer = await this.call("adopt", { ...run.ref, ...adoption });
      if (this.run !== run) return;
      if (offer.status !== "ok") {
        run.adoption = null;
        return;
      }
      adoption.phase = "cancel";
      if (this.published <= adoption.target && this.mode === "interact") {
        const position = this.capturePosition();
        if (run.applyRevision(offer.markdown, offer.css)) {
          adoption.phase = "confirm";
          restoreDocument(this.frame.contentDocument, run.position, position, false);
        }
      }
    }
    const result = await this.call("adopt", { ...run.ref, ...adoption });
    if (this.run !== run) return;
    if (result.status !== "ok") {
      this.stop();
      this.notice("canvas.runtime.refreshError", true);
      return;
    }
    run.adoption = null;
    if (adoption.phase === "confirm") {
      run.revision = result.executing_revision;
      this.identities(result.executing_revision, result.published_revision);
    }
  }

  setGrants(origins) {
    if (JSON.stringify(this.origins) === JSON.stringify(origins)) return;
    this.origins = origins;
    this.grantVersion = (this.grantVersion ?? 0) + 1;
    this.network.show(origins);
    this.run?.resources?.grants(origins ?? []);
  }

  async refreshGrants(run) {
    if (!run?.ref || this.run !== run || run.readingGrants) return;
    run.readingGrants = true;
    const version = this.grantVersion;
    try {
      const { origins } = await this.call("grants", {});
      if (this.run === run && version === this.grantVersion) this.setGrants(origins);
    } catch {
      if (this.run === run && version === this.grantVersion) this.setGrants(null);
    } finally { run.readingGrants = false; }
  }

  stop() {
    const run = this.run;
    if (!run) return;
    this.run = null;
    if (run.origins) {
      const { locations, unknown } = run.origins.snapshot();
      this.editor.generated = {
        revision: run.adoption ? null : run.revision, locations, unknown,
      };
    }
    run.abort.abort();
    this.setGrants(null);
    if (run.ref) this.call("unmount", run.ref).catch(() => {});
  }

  disconnect() {
    this.capturePosition();
    this.stop();
    if (this.mode === "interact") this.notice("canvas.runtime.disconnected");
  }

  capturePosition() {
    if (this.mode !== "interact") return this.editor.capturePosition();
    const run = this.run;
    const doc = this.frame?.contentDocument;
    if (!doc?.body || !run?.position || !this.frame.getBoundingClientRect().height) return;
    const position = captureDocument(doc, run.position);
    this.editor.position.remember("interact", markdownFile, run.source, position);
    return position;
  }

  setMode(mode) {
    if (!["interact", "edit", "source"].includes(mode) || this.mode === mode ||
        this.editor.composing) return;
    this.capturePosition();
    this.transferResize?.disconnect();
    this.mode = mode;
    this.stage.dataset.mode = mode;
    this.network.root.hidden = mode !== "interact";
    if (mode === "interact") this.start(true);
    else {
      this.stop();
      if (this.frame) {
        this.frame.remove();
        this.frame = null;
      }
      this.notice("");
    }
    this.editor.show(mode);
  }

  theme(vars) {
    this.editor.setTheme(vars);
    if (!this.frame?.contentDocument || !this.applyTheme) return;
    this.applyTheme(this.frame.contentDocument, vars);
    this.run?.engine?.dispatch("theme", vars);
  }

  async start(reload = false) {
    if (this.run || !this.stage?.isConnected || offline.has(null) || offline.has(this.server)) return;
    if (!reload && this.executed && this.published > this.executed) {
      this.notice("canvas.runtime.available", true);
      return;
    }
    const run = { abort: new AbortController() };
    this.run = run;
    const { signal } = run.abort;
    this.notice("canvas.runtime.loading");
    try {
      const revision = await this.call("mount", { view_id: crypto.randomUUID?.() ?? viewId() });
      const ref = { mount_id: revision.mount_id };
      if (signal.aborted) {
        this.call("unmount", ref).catch(() => {});
        return;
      }
      run.ref = ref;
      run.revision = revision.executing_revision;
      run.version = revision.state_version;
      this.published = Math.max(this.published ?? 0, revision.published_revision);
      this.setGrants(revision.network_origins);
      const channel = new BroadcastChannel("canvas-https:" + JSON.stringify([this.server, this.address]));
      this.channel = channel;
      const refresh = () => this.refreshGrants(run);
      const sync = () => this.check(run);
      channel.addEventListener("message", refresh);
      const interval = setInterval(refresh, 2000);
      const stateInterval = setInterval(sync, 350);
      window.addEventListener("focus", sync, { signal });
      window.addEventListener("focus", refresh, { signal });
      signal.addEventListener("abort", () => {
        channel.close();
        this.channel = null;
        clearInterval(interval);
        clearInterval(stateInterval);
      }, { once: true });
      const request = async (request) => {
        if (signal.aborted) throw Error("Canvas mount ended");
        const response = await this.call("https", { ...ref, request });
        if (signal.aborted) throw Error("Canvas mount ended");
        return response;
      };
      if (!revision.recovery && !reload && this.executed && revision.executing_revision !== this.executed) {
        this.published = revision.published_revision;
        this.stop();
        this.notice("canvas.runtime.available", true);
        return;
      }
      const { project, shell, themeDocument } = await import("./canvas-v5-dom.js");
      if (signal.aborted) return;

      const frame = document.createElement("iframe");
      frame.title = this.title;
      frame.dataset.canvasFrame = "";
      frame.dataset.canvasStyles = revision.presentation.styles;
      frame.style.visibility = "hidden";
      frame.setAttribute("sandbox", "allow-same-origin");
      frame.srcdoc = shell;
      const loaded = new Promise((resolve) => {
        frame.addEventListener("load", resolve, { once: true, signal });
        signal.addEventListener("abort", resolve, { once: true });
      });
      this.frame?.remove();
      this.frame = frame;
      this.stage.insertBefore(frame, this.status);
      await loaded;
      if (signal.aborted) return;
      const doc = frame.contentDocument;
      doc.addEventListener("keydown", (event) => reserveShortcut(event, this.stage),
        { capture: true, signal });
      const vars = host.theme();
      this.applyTheme = themeDocument;
      themeDocument(doc, vars);
      const resources = run.resources = resourceProjection(doc, request, signal);
      resources.grants(this.origins ?? []);
      run.applyRevision = project(doc, revision.presentation.markdown, revision.files["artifact.css"],
        frame.dataset.canvasStyles === "replace", resources, signal);
      run.source = revision.files[markdownFile];
      try {
        const authored = this.editor.project(doc, run.source,
          run.source.length - revision.presentation.markdown.length);
        run.position = runtimePosition(doc, authored);
      } catch {
        // The richer position projection can exceed the inert node budget.
        // Interact can still run the original authored projection.
      }
      if (revision.recovery) {
        frame.style.removeProperty("visibility");
        run.checkedLaunch = true;
        this.recover(run, revision.recovery, revision.published_revision);
        return;
      }
      this.editor.generated = null;
      const source = revision.files["artifact.js"];
      let outcome = "ready";
      if (source.trim()) {
        const stateWrite = async (data, base) => {
          if (signal.aborted) throw Error("Canvas mount ended");
          if (!run.started) return { status: "reload_required" };
          const result = await this.call("state", { ...ref, base, data });
          if (signal.aborted) throw Error("Canvas mount ended");
          this.check(run);
          return result;
        };
        try {
          const { execute } = await import("./canvas-v5-engine.js");
          if (signal.aborted) return;
          run.origins = runtimeOrigins(doc, signal);
          run.engine = await execute(doc, source, [revision.state_data, vars, revision.state_version],
            signal, () => {
              if (this.run === run && run.started) {
                this.stop();
                this.notice("canvas.runtime.failed", true);
              }
            }, request, resources, stateWrite, (data, gesture) => this.sendMessage(run, data, gesture),
            run.origins);
          outcome = run.engine?.outcome ?? "failed";
        } catch { outcome = "failed"; }
        if (signal.aborted) return;
      }
      const result = await this.call("activate", { ...ref, outcome });
      if (signal.aborted) return;
      run.checkedLaunch = true;
      if (result.status === "ok") {
        run.started = true;
        frame.style.removeProperty("visibility");
        restoreDocument(doc, run.position, this.editor.position.get(markdownFile, run.source));
        this.identities(revision.executing_revision, revision.published_revision);
        this.notice("");
      } else {
        run.engine?.close();
        if (result.status === "recovery_required") {
          frame.style.removeProperty("visibility");
        }
      }
      this.check(run);
    } catch {
      if (this.run === run) {
        this.stop();
        this.notice("canvas.runtime.refreshError", true);
      }
    }
  }
}
