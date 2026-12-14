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
      view.frame?.remove();
      controllers.delete(key);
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
  const stage = container?.matches(".canvas-v5") ? container : container?.querySelector(".canvas-v5");
  const frame = stages.get(stage)?.frame;
  if (frame && stage.contains(frame) && parking?.moveBefore) parking.moveBefore(frame, null);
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

export function canvasV5Theme(vars) {
  for (const view of controllers.values()) view.theme(vars);
}

export function canvasV5Connection(server, connected) {
  if (connected) offline.delete(server);
  else offline.add(server);
  for (const view of controllers.values()) {
    if (server !== null && view.server !== server) continue;
    if (offline.has(null) || offline.has(view.server)) view.disconnect();
    else if (!view.run && view.mode === "interact") view.start();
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
  viewId = crypto.randomUUID?.() ?? viewId();

  constructor(entry, owner, server) {
    this.server = server;
    this.address = { log_id: owner, artifact_id: entry.id };
    this.title = entry.title;
    this.status = document.createElement("div");
    this.status.setAttribute("role", "status");
    this.status.hidden = true;
    this.network = networkControls(host.label, async (origin, enabled) => {
      const result = await this.call("grant", { origin, enabled });
      this.setGrants(result.origins);
      this.channel?.postMessage(null);
    }, () => this.refreshGrants(this.run));
  }

  call(op, params) {
    return host.call("canvas.runtime_" + op, { ...this.address, ...params }, this.server);
  }

  attach(stage) {
    if (this.stage === stage && this.status.parentNode === stage) return;
    this.stage = stage;
    stage.dataset.mode = this.mode;
    if (this.executed) stage.dataset.revision = String(this.executed);
    stage.prepend(this.network.root);
    stage.append(this.status);
    if (this.frame && this.frame.parentNode !== stage) {
      if (this.frame.isConnected && stage.moveBefore) stage.moveBefore(this.frame, this.status);
      else {
        this.stop();
        this.frame.remove();
        this.frame = null;
      }
    }
    if (!this.run && this.mode === "interact") this.start();
  }

  notice(message, reload = false) {
    this.status.replaceChildren();
    this.status.hidden = !message;
    if (!message) return;
    this.status.textContent = message;
    if (reload) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn";
      button.textContent = "Reload";
      button.addEventListener("click", () => {
        this.stop();
        this.start(true);
      });
      this.status.append(" ", button);
    }
  }

  update(entry) {
    const revision = entry.detail.canvas_revision ?? entry.detail.manifest.revision;
    if (revision <= (this.published ?? 0)) return;
    this.published = revision;
    if (this.run?.ref) this.check(this.run);
  }

  async check(run) {
    try {
      const result = await this.call("status", run.ref);
      if (this.run !== run) return;
      this.published = Math.max(this.published, result.published_revision);
      if (result.published_revision > result.executing_revision) this.notice("New version available", true);
    } catch (error) {
      if (this.run === run) {
        this.stop();
        this.notice(error.message, true);
      }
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
    run.abort.abort();
    this.setGrants(null);
    if (run.ref) this.call("unmount", run.ref).catch(() => {});
  }

  disconnect() {
    this.stop();
    this.notice("Canvas disconnected");
  }

  setMode(mode) {
    if (!["interact", "edit", "source"].includes(mode) || this.mode === mode) return;
    this.mode = mode;
    this.stage.dataset.mode = mode;
    this.network.root.hidden = mode !== "interact";
    if (mode === "interact") this.start();
    else {
      this.stop();
      if (this.frame) this.frame.hidden = true;
      this.notice("");
    }
  }

  theme(vars) {
    if (!this.frame?.contentDocument || !this.applyTheme) return;
    this.applyTheme(this.frame.contentDocument, vars);
    this.run?.engine?.dispatch("theme", vars);
  }

  async start(reload = false) {
    if (this.run || !this.stage?.isConnected || offline.has(null) || offline.has(this.server)) return;
    if (!reload && this.executed && this.published > this.executed) {
      this.notice("New version available", true);
      return;
    }
    const run = { abort: new AbortController() };
    this.run = run;
    const { signal } = run.abort;
    this.notice("Loading Canvas…");
    try {
      const revision = await this.call("mount", { view_id: this.viewId });
      const ref = { mount_id: revision.mount_id };
      if (signal.aborted) {
        this.call("unmount", ref).catch(() => {});
        return;
      }
      run.ref = ref;
      this.setGrants(revision.network_origins);
      const channel = new BroadcastChannel("canvas-https:" + JSON.stringify([this.server, this.address]));
      this.channel = channel;
      const refresh = () => this.refreshGrants(run);
      channel.addEventListener("message", refresh);
      const interval = setInterval(refresh, 2000);
      window.addEventListener("focus", refresh, { signal });
      signal.addEventListener("abort", () => {
        channel.close();
        this.channel = null;
        clearInterval(interval);
      }, { once: true });
      const request = async (request) => {
        if (signal.aborted) throw Error("Canvas mount ended");
        const response = await this.call("https", { ...ref, request });
        if (signal.aborted) throw Error("Canvas mount ended");
        return response;
      };
      if (!reload && this.executed && revision.executing_revision !== this.executed) {
        this.published = revision.published_revision;
        this.stop();
        this.notice("New version available", true);
        return;
      }
      const { project, shell, themeDocument } = await import("./canvas-v5-dom.js");
      if (signal.aborted) return;

      const previous = this.frame?.contentDocument?.defaultView;
      const scroll = [previous?.scrollX ?? 0, previous?.scrollY ?? 0];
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
      doc.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" || !event.altKey) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        if (event.isTrusted && !event.repeat) host.onShortcut?.(this.stage);
      }, { capture: true, signal });
      const vars = host.theme();
      this.applyTheme = themeDocument;
      themeDocument(doc, vars);
      const resources = run.resources = resourceProjection(doc, request, signal);
      resources.grants(this.origins ?? []);
      project(doc, revision.presentation.markdown, revision.files["artifact.css"],
        frame.dataset.canvasStyles === "replace", resources);
      const source = revision.files["artifact.js"];
      if (source.trim()) {
        const { execute } = await import("./canvas-v5-engine.js");
        if (signal.aborted) return;
        run.engine = await execute(doc, source, [revision.initial_state, vars, revision.state_version],
          signal, (error) => this.fail(run, error), request, resources);
        if (signal.aborted) return;
      }
      frame.style.removeProperty("visibility");
      doc.defaultView.scrollTo(...scroll);
      this.executed = revision.executing_revision;
      this.stage.dataset.revision = String(this.executed);
      this.notice("");
      this.check(run);
    } catch (error) { this.fail(run, error); }
  }

  fail(run, error) {
    if (this.run !== run) return;
    this.stop();
    this.frame?.style.removeProperty("visibility");
    this.notice("Canvas could not run: " + (error.message || String(error)), true);
  }
}
