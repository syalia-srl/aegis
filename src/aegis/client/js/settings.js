// Settings: .aegis.yaml as a form. The server holds the file's parsed copy and
// sends it on the `config` channel; Save writes the whole form back through
// `config.write`, which refuses a stale write and validates first. The server
// re-reads the file after any write, so the page never patches server state.
// Nothing here decides what is valid: every finding names the row it marks.
//
// An agent is drawn as a card whose chips are the new-tab composer's, so a
// preset looks like the session it starts.
//
// this.t("settings.thisBrowser") comes first: the theme, which only this browser keeps
// (localStorage), so it is not part of the form and Save does not write it,
// then this device as an app: installed or not, and the build the service
// worker keeps for offline use (install.js, appworker.js).
//
// The Servers section lists the servers this one links (links.py), and a
// picker points the form at a linked server's .aegis.yaml: the same `config.*`
// operations and `config` channel, sent through the link.

import { elapsed } from "./gauges.js";
import { labelsFor } from "./labels.js";
import { modelMeta, modelPrice } from "./models.js";
import "./pick.js";
import { who } from "./me.js";
import { deviceCopy } from "./appworker.js";
import { installState, onInstallState, openInstallDialog } from "./install.js";
import { onPushState, pushState, unsubscribePush } from "./pushpanel.js";
import { markNeedsNet, offline } from "./net.js";
import { ask } from "./dialog.js";
import { MIN_SPEED } from "./speak.js";
import { serverNow } from "./clock.js";

const h = (tag, props = {}, ...kids) => {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...kids.filter((k) => k != null && k !== false));
  return el;
};

const button = (text, id, onclick, className = "btn") => {
  const b = h("button", { type: "button", textContent: text, onclick, className });
  if (id) b.id = id;
  return b;
};

function select(name, values, value, label = (v) => v) {
  const s = h("pick-chip", { name, className: "pick" });
  s.options = values.map((v) => ({ value: v, label: label(v) }));
  if (value && !values.includes(value)) s.options = [...s.options, { value, label: `${value} (unknown)` }];
  s.value = value || "";
  return s;
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

// One window's lines in words.
const readout = (l) => `start ${l.launch === "pace" ? "on pace" : `below ${l.launch}%`} · stop at ${l.stop}%`;

export class Settings {
  constructor(conn, box, { themes, setTheme, speaker = null, lastSession = () => null, openSession = () => {}, t = labelsFor("en") }) {
    this.conn = conn;
    this.t = t;
    // The session the person last looked at, and how to go to it: Sign in
    // opens its card there (signin.start).
    this.lastSession = lastSession;
    this.openSession = openSession;
    this.speaker = speaker; // app.js's Speaker: the Read aloud row chooses its voice (speak.js)
    this.box = box;
    this.themes = themes;
    this.setTheme = setTheme; // app.js's: the one path that changes the theme
    this.wire = null; // the config the server last sent
    this.doc = null; // what the form shows
    this.stamp = null; // the stamp of the file the form was loaded from
    this.dirty = false;
    this.saving = false;
    this.stale = false;
    this.found = []; // config.detect
    this.findings = null; // the last doctor run, or the last refused save
    this.checked = false; // whether `findings` is a doctor run
    this.allChecks = false; // the full list of checks is open
    this.status = "";
    this.server = null; // the server whose config the form edits; null: this one
    this.home = ""; // this server's name
    this.links = []; // the `links` channel
    this.chrome = { devices: [] }; // the `chrome` channel (chrome.py)
    this.chromeCode = null; // the pairing code shown, from chrome.code
    this.chromeError = "";
    this.homeWire = null;
    this.unsubFar = null;
    this.linkError = "";
    this.models = null; // models.list
    this.modelView = { harness: "", price: "", sort: "use" };
  }

  call(op, params = {}) {
    return this.conn.call(op, params, this.server);
  }

  // This server's config: shown unless the picker is on a linked server.
  onHomeConfig(wire) {
    this.homeWire = wire;
    if (this.server === null) this.onConfig(wire);
  }

  onLinks(links, home) {
    // A way back (links.py, Backlink) is listed under "links here", not as a link.
    links = links.filter((l) => !l.back);
    this.links = links;
    this.home = home;
    this.incoming = undefined; // a way back opened or went: read it again
    if (this.server && !links.some((l) => l.name === this.server)) this.pick(null);
    else if (this.box.isConnected && this.box.offsetParent !== null && !this.dirty) this.editing() ? this.later() : this.draw();
  }

  onChrome(snap) {
    this.chrome = snap;
    // A browser that paired used the code: stop showing it.
    if (this.chromeCode && snap.devices.some((d) => d.paired_at >= this.chromeCode.at)) this.chromeCode = null;
    if (this.box.isConnected && this.box.offsetParent !== null && !this.dirty) this.editing() ? this.later() : this.draw();
  }

  // Whether a field of the form has the focus. A chip's typed filter is not
  // an edit until Enter takes it, so the form is not dirty yet, and a redraw
  // would replace the chip and drop the choice (#284).
  editing() {
    const el = document.activeElement;
    return this.box.contains(el) && el.matches("input, textarea");
  }

  // Catch up with what the channels sent once the focus leaves the form.
  later() {
    if (this.waiting) return;
    this.waiting = true;
    const done = () =>
      setTimeout(() => {
        if (this.editing()) return this.box.addEventListener("focusout", done, { once: true });
        this.waiting = false;
        if (this.wire) this.onConfig(this.wire);
        else this.draw();
      });
    this.box.addEventListener("focusout", done, { once: true });
  }

  // Point the form at a server: its config replaces the form, edits and all.
  pick(server) {
    if (server === this.server) return;
    this.unsubFar?.();
    this.unsubFar = null;
    this.server = server;
    this.wire = null;
    this.doc = null;
    this.savedWf = undefined; // the saved workflows are that server's
    this.wfStatus = null;
    this.dirty = false;
    this.findings = null;
    this.found = [];
    this.models = null;
    if (server === null) {
      if (this.homeWire) this.onConfig(this.homeWire);
    } else
      this.unsubFar = this.conn.subscribe(
        "config",
        (w) => this.onConfig(w),
        (ops) => {
          for (const op of ops) if (op.set) this.onConfig(op.set);
        },
        (e) => {
          this.status = e.message;
          this.draw();
        },
        undefined,
        server,
      );
    this.draw();
    this.open();
  }

  // A config from the channel. An untouched form follows the file; an edited
  // one keeps its edits and says the file moved. Under a field being typed in
  // nothing is redrawn: the chips hold the doc they were drawn from. An edited
  // form says the file moved at once, in place; an untouched one waits.
  onConfig(wire) {
    const moved = wire.stamp !== this.wire?.stamp;
    this.wire = wire;
    if (this.saving) return;
    if (this.doc !== null && this.editing()) {
      if (this.dirty && wire.stamp !== this.stamp && !this.stale) {
        this.stale = true;
        this.box.querySelector(".set-checks")?.before(this.staleAlert());
      }
      return this.later();
    }
    if (moved && this.models) this.loadModels(); // who uses which model
    if (!this.dirty || this.doc === null) this.load(wire);
    else if (wire.stamp !== this.stamp) this.stale = true;
    if (this.box.isConnected && this.box.offsetParent !== null) this.draw();
  }

  load(wire) {
    this.doc = structuredClone(wire.doc);
    this.stamp = wire.stamp;
    this.dirty = false;
    this.stale = false;
  }

  // Entering the view. render() calls this only when the view changes, so a
  // sessions patch never redraws the form under the person's cursor.
  async open() {
    this.draw();
    this.loadNative();
    this.loadModels();
    if (this.found.length) return;
    try {
      this.found = await this.call("config.detect");
    } catch (e) {
      this.status = e.message;
    }
    if (this.dirty) return;
    // A redraw replaces the form: never under a field being typed in, which
    // would drop what was typed. It waits until the focus leaves the page.
    if (!this.box.contains(document.activeElement)) return this.draw();
    const later = () =>
      setTimeout(() => {
        if (this.box.contains(document.activeElement)) return this.box.addEventListener("focusout", later, { once: true });
        if (!this.dirty) this.draw();
      });
    this.box.addEventListener("focusout", later, { once: true });
  }

  touch() {
    this.dirty = true;
    this.status = "";
    this.drawBar();
  }

  draw() {
    // A redraw replaces the page, and with it the focus: while the theme chip
    // has it (its list open, say), wait until it leaves.
    if (this.browserNode?.contains(document.activeElement)) {
      this.drawLater = true;
      return;
    }
    this.drawLater = false;
    const w = this.wire;
    // The title first, then what this browser keeps, then the servers; the
    // loading and no-config pages keep the same width and order.
    const page = (...kids) => h("div", { className: "set-page" }, ...kids, this.browser(), this.knowledge(), this.servers(), this.chromeView());
    if (!w || !this.doc) return this.box.replaceChildren(page(h("p", { className: "notice", textContent: this.t("settings.loading") })));
    if (!w.exists && !this.dirty) return this.box.replaceChildren(page(this.empty()));
    const full = h(
      "div",
      { className: "set-page" },
      this.head(),
      this.browser(),
      this.knowledge(),
      this.servers(),
      this.chromeView(),
      this.pauseView(),
      w.error && h("p", { className: "set-alert err", id: "set-error", textContent: `The file on disk does not parse, so aegis is still using the last version that did. ${w.error}` }),
      this.stale && this.staleAlert(),
      this.checks(),
      this.agents(),
      this.modelsView(),
      this.fieldSection("ranking"),
      this.queues(),
      this.fieldSection("generators"),
      this.terminals(),
      this.mcp(),
      this.fieldSection("memory"),
      this.fieldSection("context"),
      this.fieldSection("nudges"),
      this.fieldSection("notices"),
      this.park(),
      this.untested(),
      this.harnesses(),
      this.workflows(),
      this.usage(),
      this.fieldSection("quota"),
      this.fieldSection("embeddings"),
      this.fieldSection("network"),
      this.fieldSection("host"),
    );
    this.box.replaceChildren(full, this.bar());
    this.mark();
  }

  staleAlert() {
    return h(
      "p",
      { className: "set-alert", id: "set-stale", textContent: "The file changed on disk since you opened it. " },
      button(this.t("settings.reload"), "set-reload", () => {
        this.load(this.wire);
        this.findings = null;
        this.draw();
      }),
    );
  }

  // What this browser alone keeps. Built once and moved into each draw, with
  // the chip set to the theme in use.
  browser() {
    if (!this.browserNode) {
      this.themeChip = h("pick-chip", { id: "set-theme", name: "theme", className: "pick" });
      this.themeChip.setAttribute("aria-label", this.t("settings.theme"));
      this.themeChip.options = this.themes;
      this.themeChip.addEventListener("change", () => this.setTheme(this.themeChip.value));
      this.speakNode = h("div", { id: "set-speak" });
      this.drawSpeak();
      this.appNode = h("div", { id: "set-app" });
      this.pushNode = h("div", { id: "set-push" });
      onInstallState(() => this.drawApp());
      onPushState(() => {
        this.drawApp();
        this.loadPush();
      });
      this.loadPush();
      this.browserNode = h(
        "section",
        { className: "set-browser", id: "set-browser" },
        h("h3", { textContent: this.t("settings.thisBrowser") }),
        h("div", { className: "set-browser-row" }, h("span", { className: "set-browser-k", textContent: this.t("settings.theme") }), this.themeChip),
        this.speakNode,
        this.appNode,
        this.pushNode,
        h("p", { className: "set-none", textContent: "Kept in this browser only: other browsers and devices keep their own." }),
      );
      // The draw that waited for the chip runs once the focus has left it.
      this.browserNode.addEventListener("focusout", () =>
        setTimeout(() => {
          if (this.drawLater) this.draw();
        }),
      );
    }
    this.themeChip.value = document.documentElement.dataset.theme;
    this.drawApp();
    return this.browserNode;
  }

  // The person's own knowledge switch (knowledge.setting): off, the harness
  // loads its own skills and memory beside aegis's; on, their sessions start
  // without them. Always this server's and the caller's own, whichever
  // server the form below edits; built once, like browser(), and read on
  // each open of Settings (loadNative).
  knowledge() {
    if (!this.knowledgeNode) {
      this.nativeBox = h("input", { type: "checkbox", id: "set-native" });
      this.nativeNote = h("p", { className: "set-none", id: "set-native-note" });
      this.nativeBox.disabled = true;
      this.nativeBox.addEventListener("change", async () => {
        const want = this.nativeBox.checked;
        this.nativeBox.disabled = true;
        try {
          const r = await this.conn.call("knowledge.setting", { native: want });
          this.drawNative(r.native, "Saved. A session already open keeps how it started; sessions you start from now on use this.");
        } catch (e) {
          this.nativeBox.checked = !want;
          this.drawNative(!want, String(e?.message || e), true);
        }
      });
      this.nativeRetry = button(this.t("settings.retry"), "set-native-retry", () => this.loadNative());
      this.nativeRetry.hidden = true;
      this.knowledgeNode = h(
        "section",
        { className: "set-knowledge", id: "set-knowledge" },
        h("h3", { textContent: this.t("settings.skillsMemory") }),
        h("label", { className: "set-browser-row set-native" }, this.nativeBox, h("span", { textContent: this.t("settings.onlyAegis") })),
        this.nativeNote,
        this.nativeRetry,
      );
    }
    return this.knowledgeNode;
  }

  // The switch as the server has it now. A failed read leaves the box usable,
  // as it last was, with a Retry: never stuck disabled.
  loadNative() {
    this.knowledge();
    if (this.nativeLoading) return;
    this.nativeLoading = true;
    this.conn
      .call("knowledge.setting", {})
      .then((r) => this.drawNative(r.native))
      .catch((e) => this.drawNative(this.nativeBox.checked, `The setting could not be read (${e?.message || e}).`, true, true))
      .finally(() => (this.nativeLoading = false));
  }

  drawNative(on, said = "", err = false, retry = false) {
    this.nativeBox.checked = on;
    this.nativeBox.disabled = false;
    this.nativeRetry.hidden = !retry;
    const what = on
      ? "On: Claude Code starts without its Skill tool and its auto-memory, Codex without its skills and memories, OpenCode without its skills. Your aegis skills and memories replace them."
      : "Off: each harness also loads its own skills and memory, beside aegis's. /setup moves them into aegis first.";
    this.nativeNote.textContent = said ? `${said} ${what}` : what;
    this.nativeNote.classList.toggle("err", err);
  }

  // Whether aegis is installed here, and what the service worker keeps.
  // Read aloud: the browser's own voice, or Phonon after its download and
  // speed check here (speak.js). `busy` is a line shown while one runs.
  drawSpeak(busy = null) {
    if (!this.speaker) return;
    const s = this.speaker.settings;
    const chip = h("pick-chip", { id: "set-speak-engine", name: "speech", className: "pick" });
    chip.setAttribute("aria-label", this.t("settings.voice"));
    chip.options = [
      { value: "builtin", label: this.t("settings.builtin") },
      { value: "phonon", label: "Phonon" },
    ];
    chip.value = s.engine;
    chip.addEventListener("change", () => this.chooseSpeech(chip.value));
    const m = s.measured;
    let note;
    if (busy) note = busy;
    else if (s.engine === "phonon") note = `Phonon for English replies, ${m.speed}× real time on ${m.device === "webgpu" ? "the GPU" : "the CPU"}; other languages use the browser's voice`;
    else if (m && m.speed < MIN_SPEED) note = `Phonon made speech at ${m.speed}× real time here, under ${MIN_SPEED}×: it would stutter`;
    else note = "the browser's own voice, in every language it has; Phonon sounds better: a 65 MB download, English only";
    const kids = [h("span", { className: "set-app-v set-speak-note", textContent: note })];
    if (!busy && s.engine !== "phonon" && m && m.speed < MIN_SPEED) {
      const b = button(this.t("settings.useAnyway"), null, () => this.chooseSpeech("phonon", true));
      b.dataset.act = "speak-anyway";
      kids.push(b);
    }
    this.speakNode.replaceChildren(
      h("div", { className: "set-browser-row" }, h("span", { className: "set-browser-k", textContent: this.t("settings.readAloud") }), chip),
      h("div", { className: "set-speak-line" }, ...kids),
    );
  }

  async chooseSpeech(engine, anyway = false) {
    if (this.speechBusy) return this.drawSpeak(this.speechBusy);
    const files = new Map();
    const onProgress = (p) => {
      files.set(p.file, p);
      const all = [...files.values()];
      const got = all.reduce((a, f) => a + f.loaded, 0) / 1e6;
      const total = all.reduce((a, f) => a + (f.total || f.loaded), 0) / 1e6;
      this.speechBusy = got < total ? `downloading Phonon: ${got.toFixed(1)} of ${total.toFixed(1)} MB` : `checking how fast this device speaks, on the ${p.device === "webgpu" ? "GPU" : "CPU"}…`;
      this.drawSpeak(this.speechBusy);
    };
    if (engine === "phonon" && !anyway) this.drawSpeak((this.speechBusy = "preparing Phonon's files on the server…"));
    try {
      await this.speaker.choose(engine, { onProgress, anyway });
      this.speechBusy = null;
      this.drawSpeak();
    } catch (e) {
      this.speechBusy = null;
      await this.speaker.choose("builtin");
      this.drawSpeak(`Phonon did not start: ${e.message || e}`);
    }
  }

  drawApp() {
    const row = (k, v) => h("div", { className: "set-browser-row" }, h("span", { className: "set-browser-k", textContent: k }), v);
    const { canPrompt, installed } = installState();
    let app;
    if (installed) app = h("span", { className: "set-app-v", textContent: this.t("settings.installed") });
    else if (canPrompt) {
      app = button(this.t("settings.install"), null, openInstallDialog);
      app.dataset.act = "install";
    } else app = h("span", { className: "set-app-v", textContent: this.t("settings.installMenu") });
    const copy = h("span", { className: "set-app-v", textContent: navigator.serviceWorker ? "downloading" : "not kept: needs https" });
    const push = pushState();
    const note = !push.supported
      ? "not here: push needs https"
      : push.subscribed
        ? `push on · ${push.sources.length} sources · the bell chooses them`
        : "push off · the bell turns it on";
    this.appNode.replaceChildren(row(this.t("settings.app"), app), row(this.t("settings.offline"), copy), row(this.t("settings.notifications"), h("span", { className: "set-app-v", textContent: note })));
    deviceCopy().then((c) => {
      if (c?.complete) copy.textContent = `build ${c.build} · ${Math.round(c.bytes / 1024).toLocaleString()} KB · ready`;
    });
  }

  // Every device this token gets push on (push.py), so a lost phone can be
  // cut off from another device. Always this server's: push is per server,
  // whichever server the form below edits.
  loadPush() {
    this.conn
      .call("push.list")
      .then(({ subscriptions }) => {
        this.pushRows = subscriptions.filter((r) => r.owner === who.name);
        this.drawPush();
      })
      .catch(() => {}); // offline: the list waits for the next change
  }

  drawPush() {
    const here = pushState().id;
    const when = (t) => (t ? new Date(t * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : "never");
    const rows = (this.pushRows || []).map((r) => {
      const remove = button(this.t("settings.remove"), null, async () => {
        remove.disabled = true;
        if (r.id === here) await unsubscribePush().catch(() => {});
        else await this.conn.call("push.remove", { id: r.id }).catch(() => {});
        this.loadPush();
      });
      const facts = [r.sources.join(", ") || "no sources", `last delivered ${when(r.last_ok_at)}`, r.failures ? `${r.failures} failed` : null].filter(Boolean);
      const el = h(
        "div",
        { className: "set-push-row" },
        h("span", { className: "set-push-dev" }, h("b", { textContent: r.device }), r.id === here && h("span", { className: "set-push-here", textContent: this.t("settings.thisDevice") })),
        h("span", { className: "set-push-facts", textContent: facts.join(" · ") }),
        remove,
      );
      el.dataset.id = r.id;
      return el;
    });
    this.pushNode.replaceChildren(...(rows.length ? [h("div", { className: "set-browser-k", textContent: this.t("settings.pushTo") }), ...rows] : []));
  }

  // What aegis starts from now on reaches the internet from this link (exit.py).
  async exitVia(name) {
    if (this.dirty) {
      this.status = "Save or discard your edits first";
      this.draw();
      return;
    }
    try {
      await this.call("link.exit", { name });
    } catch (e) {
      this.status = e.message;
      this.draw();
    }
  }

  // The servers: this one, each link with its state, and a form to add one.
  servers() {
    const exitButton = (...args) => {
      const b = button(...args);
      b.dataset.key = "exit_via";
      return b;
    };
    const since = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const state = (l) =>
      l.state === "linked"
        ? `linked${l.rtt_ms != null ? ` · ${l.rtt_ms} ms` : ""}`
        : l.state === "offline"
          ? `offline since ${since(l.since)}`
          : `${l.state}${l.error ? `: ${l.error}` : ""}`;
    // The servers that linked this one (links.py, Backlink).
    if (this.incoming === undefined) {
      this.incoming = [];
      this.conn
        .call("link.incoming")
        .then((rows) => {
          this.incoming = rows;
          if (rows.length && !this.dirty) this.editing() ? this.later() : this.draw();
        })
        .catch(() => {});
    }
    const rows = [
      h("tr", {}, h("td", {}, h("b", { textContent: this.home })), h("td", { className: "m", textContent: "this server" }), h("td", {}, h("span", { className: "set-pill ok", textContent: this.t("settings.serving") })), h("td")),
      ...this.links.map((l) =>
        h(
          "tr",
          { className: `set-link link-${l.name}` },
          h("td", {}, h("b", { textContent: l.name })),
          h("td", { className: "m", textContent: l.url }),
          h("td", {}, h("span", { className: `set-pill ${l.state === "linked" ? "ok" : "bad"}`, textContent: state(l) })),
          h("td", {}, !this.server && l.state === "linked" ? exitButton(l.name === this.doc?.exit_via ? "Stop exit" : "Exit here", null, () => this.exitVia(l.name === this.doc?.exit_via ? null : l.name)) : null, button(this.t("settings.remove"), null, () => this.unlink(l.name))),
        ),
      ),
      ...this.incoming.map((l) =>
        h(
          "tr",
          { className: `set-link set-incoming link-${l.name}` },
          h("td", {}, h("b", { textContent: l.name })),
          h("td", { className: "m", textContent: "links here" }),
          h("td", {}, h("span", { className: `set-pill ${l.state === "linked" ? "ok" : "bad"}`, textContent: l.exit_bytes ? `exit · ${Math.round(l.exit_bytes / 1e6)} MB` : l.state === "linked" ? "linked" : l.state })),
          h("td"),
        ),
      ),
    ];
    const url = h("input", { className: "set-in", id: "set-link-url", placeholder: "https://dev.example", spellcheck: false });
    const token = h("input", { className: "set-in", id: "set-link-token", placeholder: "its token; kept in links.json, never in .aegis.yaml", type: "password" });
    const add = button(this.t("settings.link"), "set-link-add", () => this.link(url.value.trim(), token.value.trim()), "btn primary");
    const via = this.doc?.exit_via;
    const exitLine = h("p", { className: "set-none", id: "set-exit", textContent: via ? `What aegis starts reaches the internet through ${via}.` : "What aegis starts uses this machine's route. A linked server's row can make it the exit." });
    exitLine.dataset.key = "exit_via";
    const picker =
      this.links.length > 0 &&
      h(
        "div",
        { className: "set-srvpick", id: "set-srvpick" },
        h("span", { textContent: this.t("settings.editingConfig") }),
        ...[null, ...this.links.map((l) => l.name)].map((name) => {
          const b = button(name ?? this.home, null, () => this.pick(name), `btn${name === this.server ? " primary" : ""}`);
          b.dataset.server = name ?? "";
          return b;
        }),
      );
    return h(
      "section",
      { className: "set-servers", id: "set-servers" },
      h("h3", { textContent: this.t("settings.servers") }),
      h("p", { className: "set-none", textContent: "A link joins two servers both ways: each one's sessions show in the other's Fleet and tab bar, and agents on each act on the other as at home." }),
      h("table", { className: "tbl" }, ...rows),
      exitLine,
      h("div", { className: "set-linkrow" }, url, token, add),
      this.linkError && h("p", { className: "err-text", id: "set-link-error", textContent: this.linkError }),
      picker,
    );
  }

  // The person's own Chrome (chrome.py): the extension to install, a code to
  // pair it, and the browsers paired with this server.
  chromeView() {
    const ago = (t) => new Date(t * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
    const rows = this.chrome.devices.map((d) =>
      h(
        "tr",
        { className: "set-chrome-device" },
        h("td", {}, h("b", { textContent: d.name })),
        h("td", { className: "m", textContent: d.version ? `extension ${d.version}` : "" }),
        h("td", {}, h("span", { className: `set-pill ${d.connected ? "ok" : "bad"}`, textContent: d.connected ? "connected" : `last seen ${ago(d.last_seen)}` })),
        h("td", {}, button(this.t("settings.unpair"), null, () => this.unpairChrome(d.id))),
      ),
    );
    const code = this.chromeCode;
    const until = code && new Date(code.expires_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const get = button(this.t("settings.pairCode"), "set-chrome-code", () => this.pairChrome(), code ? "btn" : "btn primary");
    const download = h("a", { className: "btn", id: "set-chrome-download", href: "chrome/extension.zip", download: "aegis-chrome.zip", textContent: this.t("settings.downloadExtension") });
    return h(
      "section",
      { className: "set-chrome", id: "set-chrome" },
      h("h3", { textContent: this.t("settings.chrome") }),
      h("p", { className: "set-none", textContent: "Pair your own Chrome, Edge or Brave with this server. Agents will use only the tabs you share with them, with your sign-ins. To install: download the extension, unzip it, open chrome://extensions, turn on Developer mode, choose Load unpacked and pick the aegis-chrome folder." }),
      rows.length ? h("table", { className: "tbl" }, ...rows) : h("p", { className: "set-none", id: "set-chrome-none", textContent: "No browser is paired." }),
      code &&
        h(
          "p",
          { className: "set-none set-chrome-pair", id: "set-chrome-pair" },
          document.createTextNode("In the extension's popup, enter the server "),
          h("code", { textContent: location.origin + location.pathname.replace(/[^/]*$/, "") }),
          document.createTextNode(" and the code "),
          h("b", { className: "set-chrome-codeval", textContent: code.code }),
          document.createTextNode(`, valid until ${until}.`),
        ),
      h("div", { className: "set-linkrow" }, download, get),
      this.chromeError && h("p", { className: "err-text", id: "set-chrome-error", textContent: this.chromeError }),
    );
  }

  async pairChrome() {
    this.chromeError = "";
    try {
      this.chromeCode = { ...(await this.conn.call("chrome.code")), at: Date.now() / 1000 - 1 };
    } catch (e) {
      this.chromeError = e.message;
    }
    this.draw();
  }

  async unpairChrome(id) {
    try {
      await this.conn.call("chrome.unpair", { id });
    } catch (e) {
      this.chromeError = e.message;
    }
    this.draw();
  }

  // Every session paused at once (pause.py): their processes end and nothing
  // new starts until Resume all, or a message to one session resumes it.
  pauseView() {
    if (this.paused === undefined) {
      this.paused = null;
      this.conn
        .call("server.paused")
        .then((r) => {
          this.paused = r.paused;
          if (r.paused && !this.dirty) this.editing() ? this.later() : this.draw();
        })
        .catch(() => {});
    }
    const act = async (op) => {
      this.pauseBusy = true;
      this.draw();
      try {
        this.paused = (await this.conn.call(op)).paused;
      } finally {
        this.pauseBusy = false;
        this.draw();
      }
    };
    const on = this.paused;
    const since = on && new Date(on.at * 1000).toLocaleString([], { dateStyle: "short", timeStyle: "short" });
    const b = on ? button(this.t("settings.resumeAll"), "set-resume-all", () => act("server.resume"), "btn primary") : button(this.t("settings.pauseAll"), "set-pause-all", () => act("server.pause"));
    b.disabled = !!this.pauseBusy;
    return h(
      "section",
      { className: "set-pause", id: "set-pause" },
      h("h3", { textContent: this.t("settings.sessions") }),
      h("p", {
        className: "set-none",
        textContent: on
          ? `Every session is paused, since ${since}${on.by.startsWith("aegis ") ? `, by ${on.by}` : ""}. Nothing runs until you resume it: here for all, or by writing to one.`
          : "Pause all ends every session's process, with what its agent left running, and holds new work, messages and spawns until you resume. It lasts across a restart.",
      }),
      h("div", { className: "set-linkrow" }, b),
    );
  }

  async link(url, token) {
    this.linkError = "";
    try {
      await this.conn.call("link.add", { url, token });
    } catch (e) {
      this.linkError = e.message;
    }
    this.draw();
  }

  async unlink(name) {
    try {
      await this.conn.call("link.remove", { name });
    } catch (e) {
      this.linkError = e.message;
    }
    this.draw();
  }

  head() {
    const harnesses = h(
      "div",
      { className: "set-harnesses" },
      ...this.found.map((f) =>
        h(
          "span",
          { className: (f.bin || f.builtin) && !f.error ? "set-harness" : "set-harness off" },
          h("b", { textContent: f.label }),
          " ",
          f.builtin ? this.t("settings.chromeDriver") : f.bin ? (f.error ? "cannot run" : `${f.version.replace(/\s*\(.*\)$/, "")}, ${plural(f.models.length, "model")}`) : "not installed",
          this.versionTag(f),
        ),
      ),
    );
    return h(
      "header",
      { className: "set-head" },
      h("div", {}, h("h2", { textContent: this.t("settings.title") }), h("code", { id: "set-path", textContent: this.wire.path })),
      harnesses,
    );
  }

  // A harness outside the versions this release was tested with
  // (harness_versions.py): a tag in the warning colour, or "accepted" when the
  // form's accepted list has it; opening it shows the binary and the command.
  versionTag(f) {
    const v = f.verdict;
    if (!v || v.state === "in_range") return null;
    const ok = v.version && (this.doc.harness_versions?.accepted?.[v.harness] || []).includes(v.version);
    const word = ok ? "accepted" : { newer: "newer than tested", older: "older than tested", unknown: "version unknown" }[v.state] || "accepted";
    const range = v.min === v.max ? v.max : `${v.min} – ${v.max}`;
    const d = h("details", { className: ok ? "set-vtag" : "set-vtag warn" });
    d.dataset.harness = v.harness;
    d.append(
      h("summary", { textContent: word, title: `tested ${range}` }),
      h("div", { className: "set-vline" }, h("code", { textContent: v.path || "" }), " · ", h("code", { textContent: v.install })),
    );
    return d;
  }

  // What a launch on an untested harness version does (harness_versions:),
  // and the versions a person allowed for good.
  untested() {
    const hv = (this.doc.harness_versions ||= { person: "ask", agent: "warn", startup: "warn", accepted: {} });
    hv.accepted ||= {};
    const pickRow = (key, values, words, path) => {
      // Named hv-*: a bare "agent" would match the queues' agent pickers.
      const sel = select(`hv-${key}`, values, hv[key]);
      sel.setAttribute("aria-label", `Untested versions ${words}`);
      sel.dataset.key = path;
      sel.addEventListener("input", () => {
        hv[key] = sel.value;
        this.touch();
      });
      return h("div", { className: "set-queue-line" }, h("span", { className: "set-name", textContent: words }), sel);
    };
    const rows = [
      pickRow("person", ["ask", "warn", "off"], "when a person starts one", "harness_versions.person"),
      pickRow("agent", ["warn", "off"], "when an agent starts one", "harness_versions.agent"),
      pickRow("startup", ["warn", "off"], "at startup", "harness_versions.startup"),
    ];
    const accepted = Object.entries(hv.accepted).flatMap(([harness, versions]) =>
      versions.map((v) =>
        h(
          "div",
          { className: "set-queue-line set-accepted" },
          h("span", { className: "set-name", textContent: `${harness} ${v}` }),
          button(this.t("settings.remove"), null, () => {
            hv.accepted[harness] = hv.accepted[harness].filter((x) => x !== v);
            if (!hv.accepted[harness].length) delete hv.accepted[harness];
            this.touch();
            this.draw();
          }, "link danger"),
        ),
      ),
    );
    const box = h("div", { className: "set-queue" }, ...rows);
    box.dataset.row = "harness_versions";
    const head = h("div", { className: "set-section-head" }, h("h3", { textContent: this.t("settings.untested") }));
    const note = h("p", { className: "set-none", textContent: "A harness version outside the ones this aegis release was tested with: ask asks the person first, warn starts it with a notice in the transcript, off says nothing." });
    const list = accepted.length
      ? h("div", { className: "set-queues", id: "set-accepted" }, h("p", { className: "set-none", textContent: this.t("settings.accepted") }), ...accepted)
      : h("p", { className: "set-none", id: "set-accepted", textContent: this.t("settings.noAccepted") });
    list.dataset.key = "harness_versions.accepted";
    return h("section", { id: "set-untested" }, head, note, h("div", { className: "set-queues" }, box), list);
  }

  // Each harness aegis can sign in (signin/status.py): installed, version,
  // and the sign-in aegis keeps. Sign in opens the card in the last session.
  harnesses() {
    const box = h("section", { id: "set-harnesses" }, h("div", { className: "set-section-head" }, h("h3", { textContent: this.t("settings.harnesses") })));
    const list = h("div", { className: "set-queues" }, h("p", { className: "set-none", textContent: this.t("settings.reading") }));
    const note = h("p", { className: "set-none" });
    box.append(list, note);
    const server = this.server;
    this.call("harness.status")
      .then((rows) => {
        if (server !== this.server) return;
        list.replaceChildren(...rows.map((r) => this.harnessRow(r, note)));
      })
      .catch((e) => list.replaceChildren(h("p", { className: "set-none", textContent: e.message })));
    return box;
  }

  harnessRow(r, note) {
    const name = { "claude-code": "Claude Code", opencode: "OpenCode" }[r.harness] || r.harness;
    const day = (t) => new Date(t * 1000).toISOString().slice(0, 10);
    const state = !r.installed
      ? "not installed"
      : r.problem
        ? r.problem
        : r.signed_in
          ? `token until ${day(r.expires)}`
          : "its own sign-in";
    const words = h("span", { className: "set-name", textContent: `${name}${r.version ? ` ${r.version.replace(/\s*\(.*\)$/, "")}` : ""} · ${state}` });
    const line = h("div", { className: "set-queue-line set-harness" }, words);
    line.dataset.harness = r.harness;
    if (!r.installed) return line;
    line.append(
      button(r.signed_in ? "Sign in again" : "Sign in", null, async () => {
        const log_id = this.lastSession();
        if (!log_id) {
          note.textContent = "Open a session first: the sign-in card opens in its transcript.";
          return;
        }
        try {
          await this.call("signin.start", { log_id, harness: r.harness });
          this.openSession(log_id);
        } catch (e) {
          note.textContent = e.message;
        }
      }),
    );
    return line;
  }

  // The doctor: one line until it finds something, the full list on demand.
  checks() {
    const f = this.findings;
    const line = h("div", { className: "set-summary", id: "set-summary" });
    if (f === null) line.append(h("span", { textContent: this.t("settings.notChecked") }));
    else {
      const errors = f.filter((x) => x.level === "error").length;
      const warns = f.filter((x) => x.level === "warn").length;
      const what = !this.checked ? `Not saved: ${plural(errors, "problem")}` : errors || warns ? [errors && plural(errors, "error"), warns && plural(warns, "warning")].filter(Boolean).join(", ") : `All ${f.length} checks pass`;
      line.append(h("span", { className: errors ? "err" : warns ? "warn" : "ok", textContent: what }));
      if (this.checked)
        line.append(
          button(this.allChecks ? "Hide checks" : `Show all ${f.length} checks`, "set-all", () => {
            this.allChecks = !this.allChecks;
            this.draw();
          }, "link"),
        );
    }
    line.append(button(this.t("settings.runDoctor"), "set-doctor", () => this.runDoctor(), "btn"));
    // Every check when asked; otherwise mark() lists the problems that have
    // no card or row to sit on.
    const list = h("ul", { id: "set-findings", className: "set-findings" });
    if (this.allChecks && this.checked) list.append(...f.map((x) => this.findingItem(x)));
    return h("section", { className: "set-checks" }, line, list);
  }

  findingItem(x) {
    return h("li", { className: x.level }, h("code", { textContent: x.where }), h("span", { textContent: x.message }));
  }

  harnessLabel(x) {
    const f = this.found.find((f) => f.harness === x);
    const name = f ? f.label : x;
    return f && !f.bin && !f.builtin ? `${name} (not installed)` : name;
  }

  modelOptions(harness) {
    const f = this.found.find((f) => f.harness === harness);
    return (f ? f.models : []).map((m) => ({ value: m.value, label: m.label, meta: modelMeta(m) }));
  }

  async loadModels() {
    const server = this.server;
    try {
      const m = await this.call("models.list");
      if (server !== this.server) return;
      this.models = m;
    } catch (e) {
      this.models = { error: e.message };
    }
    this.box.querySelector("#set-models")?.replaceWith(this.modelsView());
    for (const c of this.box.querySelectorAll(".set-casc")) c.draw(); // scores and cooling
  }

  // A model of a harness as models.list tells it (with when it stops
  // cooling), or as its catalog does until that answers.
  modelInfo(harness, value) {
    const same = (x) => x.value === value || x.resolved === value;
    return this.models?.models?.find((x) => x.harness === harness && same(x)) || this.found.find((f) => f.harness === harness)?.models.find(same);
  }

  // An agent's models in the order it tries them (its cascade): the first
  // at spawn, the next when one runs out of quota or its provider fails.
  // One model is written model:, two or more models: (config.py).
  cascade(a) {
    if (a.models && !Array.isArray(a.models)) {
      const link = document.createElement("a");
      link.href = "#models";
      link.textContent = `Free providers: ${a.models.providers.join(", ")} · edit in Models`;
      return link;
    }
    let list = a.models?.length ? [...a.models] : a.model ? [a.model] : [];
    const box = h("div", { className: "set-casc" });
    const rows = h("ul");
    const add = h("pick-chip", { name: "add-model", className: "pick" });
    add.setAttribute("aria-label", "Agent add model");
    add.setAttribute("placeholder", "Add model");
    add.addEventListener("input", (ev) => {
      ev.stopPropagation();
      if (add.value) set([...list, add.value]);
    });
    // An entry is a model string or a borrowed engine, {agent}.
    const name = (m) => (typeof m === "string" ? m : `agent:${m.agent}`);
    const info = (m) => (typeof m === "string" ? this.modelInfo(a.harness, m) : undefined);
    // Ranked before unranked, then Intelligence Index down, Coding Index
    // breaking ties: negative when p goes first.
    const key = (m) => ((x) => (x?.intelligence == null ? [0, 0, 0] : [1, x.intelligence, x.coding ?? 0]))(info(m));
    const order = (p, q) => {
      const [x, y] = [key(p), key(q)];
      return y[0] - x[0] || y[1] - x[1] || y[2] - x[2];
    };
    const sort = button(this.t("settings.sortRanking"), null, () => set([...list].sort(order)), "link set-casc-sort");
    const warn = h("p", { className: "set-casc-warn" });
    const attr = h("p", { className: "set-attr" });
    const set = (next, focus) => {
      list = next;
      a.models = list.length > 1 ? [...list] : [];
      a.model = typeof list[0] === "string" ? list[0] : ""; // the server rejects a head that is no model
      this.touch();
      box.draw();
      // The button pressed is gone with its row: the focus follows the model.
      if (focus) box.querySelector(`li[data-model="${CSS.escape(name(focus[0]))}"] button[data-a=${focus[1]}]:not(:disabled)`)?.focus();
    };
    box.clear = () => {
      list = [];
      a.model = "";
      a.models = [];
      box.draw();
    };
    box.draw = () => {
      const score = (x) => (x?.intelligence == null ? "unranked" : x.intelligence.toFixed(1));
      const now = serverNow();
      rows.replaceChildren(
        ...list.map((m, i) => {
          const x = info(m);
          const until = x?.cooling_until > now ? new Date(x.cooling_until * 1000).toTimeString().slice(0, 5) : "";
          const act = (kind, text, words, to) => {
            const b = button(text, null, () => set(to(), [m, kind]), "set-casc-btn");
            b.dataset.a = kind;
            b.setAttribute("aria-label", `${words} ${name(m)}`);
            return b;
          };
          const swap = (j) => () => {
            const next = [...list];
            [next[i], next[j]] = [next[j], next[i]];
            return next;
          };
          const up = act("up", "↑", "Move up", swap(i - 1));
          const down = act("down", "↓", "Move down", swap(i + 1));
          const rm = act("rm", "×", this.t("settings.remove"), () => list.filter((_, k) => k !== i));
          up.disabled = i === 0;
          down.disabled = i === list.length - 1;
          rm.disabled = list.length === 1; // an agent runs at least one model
          const lender = typeof m === "string" ? null : this.doc.agents.find((y) => y.name === m.agent);
          const li = h(
            "li",
            { className: until ? "cool" : "", title: lender === null ? x?.label || m : lender ? lender.harness : "not in agents" },
            h("span", { className: "i", textContent: i + 1 }),
            h("span", { className: "m", textContent: lender === null ? (until ? `${m} · cooling until ${until}` : m) : `→ ${m.agent}` }),
            h("span", { className: lender === null && x?.intelligence != null ? "sc" : "sc none", textContent: lender === null ? score(x) : "agent" }),
            h("span", { className: "mv" }, up, down, rm),
          );
          li.dataset.model = name(m);
          return li;
        }),
      );
      add.options = this.modelOptions(a.harness).filter((o) => !list.includes(o.value));
      add.value = "";
      sort.hidden = list.length < 2 || list.some((m) => typeof m !== "string");
      // The first pair out of ranking order, with both scores.
      let w = "";
      for (let i = 0; i < list.length && !w; i++)
        for (let j = i + 1; j < list.length && !w; j++)
          if (typeof list[i] === "string" && typeof list[j] === "string" && order(list[j], list[i]) < 0) w = `${list[i]} (${score(info(list[i]))}) is above ${list[j]} (${score(info(list[j]))})`;
      warn.textContent = w;
      warn.hidden = !w;
      const m = this.models;
      attr.hidden = !m || !!m.error;
      if (m && !m.error) {
        const link = h("a", { href: m.source_url, textContent: "Artificial Analysis", target: "_blank", rel: "noopener" });
        attr.replaceChildren("Scores by ", link, m.refreshed ? `, refreshed ${m.refreshed}` : ", not refreshed yet");
      }
    };
    box.append(rows, h("div", { className: "set-casc-tools" }, add, sort), warn, attr);
    box.draw();
    return box;
  }

  // Every model the installed harnesses run, the ones agents use first:
  // filtered by harness and price, sorted by any column (models.list).
  modelsView() {
    const head = h("div", { className: "set-section-head" }, h("h3", { textContent: this.t("settings.models") }));
    const box = h("section", { id: "set-models" }, head);
    const m = this.models;
    if (!m || m.error) {
      box.append(h("p", { className: "set-none", textContent: m ? m.error : this.t("settings.loading") }));
      return box;
    }
    const view = this.modelView;
    const label = (x) => this.found.find((f) => f.harness === x)?.label || x;
    const harnesses = [...new Set(m.models.map((x) => x.harness))];
    const chip = (name, words, options, key) => {
      const c = select(name, options.map((o) => o[0]), view[key], (v) => options.find((o) => o[0] === v)[1]);
      c.setAttribute("aria-label", words);
      c.addEventListener("input", () => {
        view[key] = c.value;
        rows.replaceWith((rows = this.modelRows(m.models, label)));
      });
      return c;
    };
    const tools = h(
      "div",
      { className: "set-mtools" },
      chip("models-harness", "Models harness", [["", "all harnesses"], ...harnesses.map((x) => [x, label(x)])], "harness"),
      chip("models-price", "Models price", [["", "any price"], ["free", "free only"]], "price"),
      h("span", { className: "set-none", textContent: "sort" }),
      chip("models-sort", "Models sort", [["use", "in use, then rank"], ["name", "name"], ["harness", "harness"], ["rank", "rank"], ["coding", "Coding Index"], ["intelligence", "Intelligence Index"], ["price", "price"]], "sort"),
    );
    let rows = this.modelRows(m.models, label);
    const link = h("a", { href: m.source_url, textContent: "Artificial Analysis", target: "_blank", rel: "noopener" });
    const attr = h("p", { className: "set-attr" }, "Scores by ", link, m.refreshed ? `, refreshed ${m.refreshed}` : ", not refreshed yet");
    box.append(tools, rows, attr);
    return box;
  }

  modelRows(models, label) {
    const { harness, price, sort } = this.modelView;
    // Unscored and unpriced models go last: scores are 0 to 100.
    const cost = (x) => (modelPrice(x) === "free" ? 0 : (x.price_out ?? x.price_in ?? 1e9));
    const down = (k) => (a, b) => (b[k] ?? -1) - (a[k] ?? -1);
    const by = {
      name: (a, b) => a.value.localeCompare(b.value),
      harness: (a, b) => label(a.harness).localeCompare(label(b.harness)),
      rank: (a, b) => (a.rank ?? 1e9) - (b.rank ?? 1e9),
      coding: down("coding"),
      intelligence: down("intelligence"),
      price: (a, b) => cost(a) - cost(b),
    }[sort];
    // models.list's order is "in use, then rank"; every other sort keeps it for ties.
    const list = models.filter((x) => (!harness || x.harness === harness) && (!price || modelPrice(x) === "free"));
    if (by) list.sort(by);
    const cell = (cls, text) => h("span", { className: cls, textContent: text });
    const hd = h("div", { className: "set-mrow hd" }, ...["model", "harness", "rank", "coding", "intel.", "price in / out", "used by"].map((t, i) => cell(["nm", "h", "rk", "ci", "ii", "pr", "by"][i], t)));
    const row = (x) => {
      const used = x.used_by.map((u) => `${u.agent} #${u.at + 1}`).join(", ");
      const cool = x.cooling_until ? `cooling until ${new Date(x.cooling_until * 1000).toTimeString().slice(0, 5)}` : "";
      const r = h(
        "div",
        { className: x.used_by.length ? "set-mrow use" : "set-mrow", title: x.label },
        cell("nm", x.value),
        cell("h", label(x.harness)),
        cell("rk", x.rank ? `#${x.rank}` : "—"),
        cell("ci", x.coding != null ? x.coding.toFixed(1) : "—"),
        cell("ii", x.intelligence != null ? x.intelligence.toFixed(1) : "unranked"),
        cell("pr", modelPrice(x) || "—"),
        cell("by", [used, cool].filter(Boolean).join(" · ")),
      );
      r.dataset.model = x.value;
      return r;
    };
    const body = list.length ? list.map(row) : [h("p", { className: "set-none", textContent: this.t("settings.noModel") })];
    return h("div", { className: "set-mrows" }, hd, ...body);
  }

  agents() {
    const v = this.wire.vocab;
    const head = h("div", { className: "set-section-head" }, h("h3", { textContent: this.t("settings.agents") }), button(this.t("settings.addAgent"), "set-add-agent", () => {
      this.doc.agents.push({ name: "", harness: v.harnesses[0], model: "", models: [], effort: "", permission: "", priming: null, keep_harness_tools: [], mcp: [] });
      this.touch();
      this.draw();
      this.box.querySelector(".set-agent:last-of-type input[name=name]")?.focus();
    }, "link"));
    head.dataset.row = "default_agent";
    const cards = this.doc.agents.map((a, i) => this.agentCard(a, i, v));
    return h("section", {}, head, h("div", { className: "set-agents", id: "set-agents" }, ...cards));
  }

  agentCard(a, i, v) {
    const card = h("div", { className: "set-agent" });
    card.dataset.row = `agents.${a.name}`;
    const isDefault = this.doc.default_agent === a.name && a.name !== "";
    const name = h("input", { name: "name", value: a.name, spellcheck: false, placeholder: "name", className: "set-name" });
    const harness = select("harness", v.harnesses, a.harness, (x) => this.harnessLabel(x));
    const casc = this.cascade(a);
    const effort = select("effort", ["", ...v.efforts], a.effort, (x) => (x ? `effort ${x}` : "effort?"));
    const permission = select("permission", ["", ...v.permissions], a.permission, (x) => (x ? `perm ${x}` : "perm?"));
    const description = h("textarea", { name: "description", className: "set-description", value: a.description || "", rows: 2, placeholder: "When to choose this agent." });
    description.dataset.key = "agents.*.description";
    const priming = h("textarea", { name: "priming", value: a.priming || "", rows: 4, placeholder: "A system prompt every session of this agent starts with." });
    // The key each control edits, which the coverage test looks for (#527).
    harness.dataset.key = "agents.*.harness";
    casc.dataset.key = "agents.*.model agents.*.models";
    effort.dataset.key = "agents.*.effort";
    permission.dataset.key = "agents.*.permission";
    priming.dataset.key = "agents.*.priming";
    for (const el of [name, harness, effort, permission, priming, description]) {
      el.setAttribute("aria-label", `Agent ${el.name}`);
      el.addEventListener("input", () => {
        const was = a.name;
        a[el.name] = el.name === "priming" ? el.value || null : el.value;
        if (el.name === "name") {
          card.dataset.row = `agents.${el.value}`;
          // A rename carries to the default and the queues that run it; its
          // place in the workflow pool moves once the name is changed.
          if (this.doc.default_agent === was) this.doc.default_agent = el.value;
          for (const q of this.doc.queues) if (q.agent === was) q.agent = el.value;
          this.refreshNames();
        }
        if (el.name === "harness") casc.clear();
        this.touch();
      });
    }
    // Moved on change, not on every key: a name typed through "total" or
    // another agent's name on its way would take that number over. The row
    // is renamed where it stands, so a click into it that ends the rename
    // still lands; a refused move redraws the rows, the old name a stray.
    let pooled = a.name;
    name.addEventListener("change", () => {
      const m = (this.doc.max_agents ||= {});
      const to = name.value;
      if (to === pooled) return;
      const row = this.box.querySelector(`#set-wf-pool [data-row="${CSS.escape(`workflows.${pooled}`)}"]`);
      if (row && to && to !== "total" && !(to in m)) {
        if (pooled in m) {
          m[to] = m[pooled];
          delete m[pooled];
        }
        row.dataset.row = `workflows.${to}`;
        row.querySelector(".set-name").textContent = to;
        row.querySelector("input").setAttribute("aria-label", `Workflow node sessions of ${to} at once`);
      } else this.box.querySelector("#set-wf-pool")?.replaceChildren(...this.poolRows());
      pooled = to;
    });
    const star = button(isDefault ? "default" : "make default", null, () => {
      this.doc.default_agent = a.name;
      this.touch();
      this.draw();
    }, isDefault ? "set-default on" : "set-default");
    star.disabled = isDefault || !a.name;
    star.dataset.key = "default_agent";
    const del = button(this.t("settings.remove"), null, () => {
      this.doc.agents.splice(i, 1);
      if (this.doc.default_agent === a.name) this.doc.default_agent = null;
      if (this.doc.max_agents) delete this.doc.max_agents[a.name];
      this.touch();
      this.draw();
    }, "link danger");
    const fold = h("details", { className: "set-priming", open: !!a.priming }, h("summary", { textContent: a.priming ? "Priming" : "Add a priming" }), priming);
    card.append(name, h("div", { className: "picks" }, harness, effort, permission), casc, description, h("div", { className: "set-card-foot" }, fold, this.keepFold(a), this.mcpFold(a), this.scopeFold(a), this.quotaFold(a.quota, "agents.*.quota"), this.budgetFold(a), this.connectionFold(a), this.productFold(a), this.exitFold(a), star, del));
    if (isDefault) card.classList.add("is-default");
    return card;
  }

  // The Claude Code tools aegis replaces that this agent keeps (agents.py
  // _keep): one toggle each.
  keepFold(a) {
    a.keep_harness_tools ||= [];
    const keep = a.keep_harness_tools;
    const tools = [...new Set([...(this.wire.vocab.tools || []), ...keep])];
    const summary = h("summary");
    const say = () => (summary.textContent = keep.length ? `Keeps ${keep.join(", ")}` : "Keep a Claude Code tool");
    say();
    const toggles = tools.map((t) => {
      const b = button(t, null, () => {
        const i = keep.indexOf(t);
        if (i < 0) keep.push(t);
        else keep.splice(i, 1);
        b.setAttribute("aria-pressed", String(i < 0));
        say();
        this.touch();
      }, "set-tool");
      b.setAttribute("aria-pressed", String(keep.includes(t)));
      return b;
    });
    const fold = h("details", { className: "set-priming set-keep", open: keep.length > 0 }, summary, h("p", { className: "set-none", textContent: "Claude Code sessions start without these, since aegis has its own; an agent whose work needs one keeps it." }), h("div", { className: "set-tools" }, ...toggles));
    fold.dataset.key = "agents.*.keep_harness_tools";
    return fold;
  }

  // The MCP servers this agent attaches (#960): one toggle per server the
  // mcp: map defines, and any the agent names that it does not.
  mcpFold(a) {
    a.mcp ||= [];
    const on = a.mcp;
    const names = [...new Set([...(this.doc.mcp || []).map((m) => m.name).filter(Boolean), ...on])];
    if (!names.length) return null;
    const summary = h("summary");
    const say = () => (summary.textContent = on.length ? `MCP ${on.join(", ")}` : "Attach an MCP server");
    say();
    const toggles = names.map((n) => {
      const b = button(n, null, () => {
        const i = on.indexOf(n);
        if (i < 0) on.push(n);
        else on.splice(i, 1);
        b.setAttribute("aria-pressed", String(i < 0));
        say();
        this.touch();
      }, "set-tool");
      b.setAttribute("aria-pressed", String(on.includes(n)));
      return b;
    });
    const fold = h("details", { className: "set-priming set-mcp", open: on.length > 0 }, summary, h("p", { className: "set-none", textContent: "Its sessions get these servers beside aegis's own, and call their tools without asking." }), h("div", { className: "set-tools" }, ...toggles));
    fold.dataset.key = "agents.*.mcp";
    return fold;
  }

  // The agent's tools: block (scopes.py, #1066), shown as the file has it; a
  // save writes it back unchanged. It is edited in .aegis.yaml.
  scopeFold(a) {
    const t = a.tools || {};
    const keys = ["allow", "deny", "queues", "agents"].filter((k) => k in t);
    if (!keys.length) return null;
    const lines = keys.map((k) => h("div", { className: "kv" }, h("span", { textContent: k }), h("span", { textContent: t[k].join(", ") || "none" })));
    const fold = h("details", { className: "set-priming set-scope" }, h("summary", { textContent: "Scope" }), ...lines, h("p", { className: "set-none", textContent: "Its sessions use only these aegis tools, queues and agents. Edit tools: in .aegis.yaml; help: config, Scope an agent." }));
    fold.dataset.key = "agents.*.tools";
    return fold;
  }

  // An agent's or queue's quota: block (guards.py, #1067), shown as the file
  // has it, with a queue's max_pending; a save writes both back unchanged.
  quotaFold(quota, key, maxPending) {
    const q = quota || {};
    const fmt = (v) => (v !== null && typeof v === "object" ? Object.entries(v).map(([k, x]) => `${k} ${x}`).join(", ") : String(v));
    const lines = Object.entries(q).flatMap(([k, v]) => (typeof v === "object" && v !== null && !Array.isArray(v) && !["on_closed", "advice"].includes(k)
      ? Object.entries(v).map(([w, line]) => h("div", { className: "kv" }, h("span", { textContent: `${k} ${w}` }), h("span", { textContent: fmt(line) })))
      : [h("div", { className: "kv" }, h("span", { textContent: k }), h("span", { textContent: fmt(v) }))]));
    if (maxPending != null) lines.push(h("div", { className: "kv" }, h("span", { textContent: "max_pending" }), h("span", { textContent: String(maxPending) })));
    if (!lines.length) return null;
    const fold = h("details", { className: "set-priming set-quota" }, h("summary", { textContent: "Quota guard" }), ...lines, h("p", { className: "set-none", textContent: "Work waits, is refused or runs with a notice while the pool is over these lines. Edit quota: in .aegis.yaml; help: config, Guard an agent or a queue." }));
    fold.dataset.key = key;
    return fold;
  }

  // An agent's budget: node (budgets.py, #1068), shown as the file has it,
  // whatever its shape; a save writes it back unchanged. A cap budgets.parse
  // would refuse shows as invalid, with what the file says.
  budgetFold(a) {
    if (a.budget == null) return null;
    const raw = Array.isArray(a.budget) ? a.budget : [a.budget];
    if (!raw.length) return null;
    const span = /^[1-9][0-9]*[hd]$/;
    const lines = raw.map((c) => {
      const named = c && typeof c === "object" && !Array.isArray(c) ? ["usd", "tokens"].filter((k) => k in c) : [];
      const v = named.length === 1 ? c[named[0]] : null;
      const ok = Array.isArray(a.budget) && named.length === 1 && Object.keys(c).every((k) => k === named[0] || k === "per")
        && typeof v === "number" && Number.isFinite(v) && v > 0 && (named[0] === "usd" || Number.isInteger(v))
        && (c.per === "session" || (typeof c.per === "string" && span.test(c.per)));
      if (!ok) return h("div", { className: "kv" }, h("span", { textContent: "invalid" }), h("span", { textContent: JSON.stringify(c) }));
      const m = named[0] === "usd" ? `$${v}` : `${v} tokens`;
      return h("div", { className: "kv" }, h("span", { textContent: `per ${c.per}` }), h("span", { textContent: m }));
    });
    const fold = h("details", { className: "set-priming set-budget" }, h("summary", { textContent: "Budget" }), ...lines, h("p", { className: "set-none", textContent: "Past a cap its sessions are told to finish, and no turn a person did not start runs until the cap has room. Edit budget: in .aegis.yaml; help: config, Budget an agent." }));
    fold.dataset.key = "agents.*.budget";
    return fold;
  }

  // A claude-code agent's connection (agents.py): the endpoint, the pool it
  // is metered on, its key file and its env, shown as the file has them; a
  // save writes them back unchanged. They are edited in .aegis.yaml.
  connectionFold(a) {
    const keys = ["base_url", "pool", "api_key_file"].filter((k) => a[k]);
    const env = a.env != null && typeof a.env === "object" && !Array.isArray(a.env) ? Object.entries(a.env) : null;
    if (!keys.length && a.env == null) return null;
    const lines = keys.map((k) => h("div", { className: "kv" }, h("span", { textContent: k }), h("span", { textContent: a[k] })));
    if (env) lines.push(...env.map(([k, v]) => h("div", { className: "kv" }, h("span", { textContent: `env ${k}` }), h("span", { textContent: String(v) }))));
    else if (a.env != null) lines.push(h("div", { className: "kv" }, h("span", { textContent: "env invalid" }), h("span", { textContent: JSON.stringify(a.env) })));
    const fold = h("details", { className: "set-priming set-connection" }, h("summary", { textContent: "Connection" }), ...lines, h("p", { className: "set-none", textContent: "Claude Code runs against this endpoint instead of Anthropic, metered on the pool. Edit base_url, pool, api_key_file and env in .aegis.yaml; help: config." }));
    fold.dataset.key = "agents.*.base_url agents.*.pool agents.*.api_key_file agents.*.env";
    return fold;
  }

  // A product agent's switches (#983): each toggle turns one away from its
  // default, so a pressed toggle is a key the file writes.
  productFold(a) {
    const switches = [
      ["harness_tools", true, "No harness tools"],
      ["isolated", false, "Isolated"],
      ["primer", true, "No aegis prompt"],
      ["notices", true, "No notices"],
    ];
    const summary = h("summary");
    const on = () => switches.filter(([k, d]) => (a[k] ?? d) !== d).map(([, , label]) => label);
    const say = () => (summary.textContent = on().length ? on().join(", ") : "Run as a product agent");
    say();
    const toggles = switches.map(([k, d, label]) => {
      const b = button(label, null, () => {
        a[k] = (a[k] ?? d) === d ? !d : d;
        b.setAttribute("aria-pressed", String(a[k] !== d));
        say();
        this.touch();
      }, "set-tool");
      b.setAttribute("aria-pressed", String((a[k] ?? d) !== d));
      return b;
    });
    const fold = h("details", { className: "set-priming set-product", open: on().length > 0 }, summary, h("p", { className: "set-none", textContent: "For an agent a program runs: only its MCP tools, none of this machine's harness config, the program's prompt alone, and no nudges or notices." }), h("div", { className: "set-tools" }, ...toggles));
    fold.dataset.key = "agents.*.harness_tools agents.*.isolated agents.*.primer agents.*.notices";
    return fold;
  }

  // The link this agent exits through (exit.py), or "off"; blank is the server's.
  exitFold(a) {
    const input = h("input", { className: "set-in", value: a.exit || "", spellcheck: false, placeholder: "the server's exit, or a link's name, or off" });
    input.addEventListener("input", () => {
      a.exit = input.value.trim();
      this.touch();
    });
    const fold = h("details", { className: "set-priming set-exit", open: !!a.exit }, h("summary", { textContent: a.exit ? `Exits through ${a.exit}` : "Exit through a link" }), input);
    fold.dataset.key = "agents.*.exit";
    return fold;
  }

  // The queues' agent pickers follow a rename in place. Redrawing the form
  // here would replace the Save button under a click that blurred the name.
  refreshNames() {
    const names = this.doc.agents.map((a) => a.name);
    this.box.querySelectorAll(".set-queue pick-chip[name=agent]").forEach((sel, i) => {
      sel.options = names;
      sel.value = this.doc.queues[i].agent;
    });
  }

  queues() {
    const names = this.doc.agents.map((a) => a.name);
    const rows = this.doc.queues.map((q, i) => {
      const row = h("div", { className: "set-queue" });
      row.dataset.row = `queues.${q.name}`;
      const name = h("input", { name: "name", value: q.name, spellcheck: false, placeholder: "queue", className: "set-name" });
      const description = h("textarea", { name: "description", className: "set-description", value: q.description || "", rows: 2, placeholder: "Which tasks belong on this queue.", "aria-label": "Queue description" });
      description.dataset.key = "queues.*.description";
      description.addEventListener("input", () => { q.description = description.value; this.touch(); });
      const agent = select("agent", names, q.agent);
      // Blank: left out, which reads as 1. Priority 0 pauses the queue.
      const priority = h("input", { name: "priority", type: "number", min: 0, value: q.priority ?? "", placeholder: "1", className: "pick set-limit" });
      // Left out reads as quiet: "" keeps a quiet: true the file spells out.
      const quiet = select("quiet", ["", "false"], q.quiet === false ? "false" : "", (x) => (x ? "with a tab" : "quiet"));
      quiet.setAttribute("aria-label", "Queue quiet");
      quiet.addEventListener("input", () => {
        q.quiet = quiet.value === "false" ? false : q.quiet === true ? true : null;
        this.touch();
      });
      agent.dataset.key = "queues.*.agent";
      priority.dataset.key = "queues.*.priority";
      quiet.dataset.key = "queues.*.quiet";
      for (const el of [name, agent, priority]) {
        el.setAttribute("aria-label", `Queue ${el.name}`);
        el.addEventListener("input", () => {
          q[el.name] = el.name === "priority" ? (el.value === "" ? null : Number(el.value)) : el.value;
          if (el.name === "name") row.dataset.row = `queues.${el.value}`;
          this.touch();
        });
      }
      const del = button(this.t("settings.remove"), null, () => {
        this.doc.queues.splice(i, 1);
        this.touch();
        this.draw();
      }, "link danger");
      row.append(h("div", { className: "set-queue-line" }, name, h("span", { textContent: "runs" }), agent, h("span", { textContent: "at priority" }), priority, quiet, del));
      row.append(description);
      const guard = this.quotaFold(q.quota, "queues.*.quota queues.*.max_pending", q.max_pending);
      if (guard) row.append(guard);
      return row;
    });
    const head = h("div", { className: "set-section-head" }, h("h3", { textContent: this.t("settings.queues") }), button(this.t("settings.addQueue"), "set-add-queue", () => {
      this.doc.queues.push({ name: "", agent: this.doc.default_agent || names[0] || "", priority: null });
      this.touch();
      this.draw();
    }, "link"));
    const body = rows.length
      ? h("div", { className: "set-queues", id: "set-queues" }, ...rows)
      : h("p", { className: "set-none", id: "set-queues", textContent: "No queues. A queue hands tasks to fresh worker sessions of one agent." });
    // Blank: left out, which reads as the server's default.
    const workers = h("input", { name: "max_workers", type: "number", min: 1, value: this.doc.max_workers ?? "", placeholder: String(this.wire.max_workers_default ?? 4), className: "pick set-limit" });
    workers.setAttribute("aria-label", "Queue workers at a time");
    workers.dataset.key = "max_workers";
    workers.addEventListener("input", () => {
      this.doc.max_workers = workers.value === "" ? null : Number(workers.value);
      this.touch();
    });
    const pool = h("div", { className: "set-queue-line", id: "set-max-workers" }, workers, h("span", { textContent: "workers at a time, every queue together. A queue's share of them follows its priority; priority 0 pauses it." }));
    pool.dataset.row = "max_workers";
    return h("section", {}, head, pool, body);
  }

  // Terminal profiles (term_profiles.py): a command, where it runs, when it
  // restarts, and its env and access maps as NAME=value lines.
  terminals() {
    this.doc.terminals ||= [];
    const restarts = this.wire.vocab?.restarts || ["no", "on-failure", "always"];
    const lines = (m) => Object.entries(m || {}).map(([k, v]) => `${k}=${v}`).join("\n");
    const parse = (text) =>
      Object.fromEntries(
        text.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
          const i = l.indexOf("=");
          return i < 0 ? [l, ""] : [l.slice(0, i).trim(), l.slice(i + 1).trim()];
        }),
      );
    const keys = { cmd: "terminals.*.cmd", cwd: "terminals.*.cwd", restart: "terminals.*.restart", env: "terminals.*.env", access: "terminals.*.access" };
    const rows = this.doc.terminals.map((t, i) => {
      const row = h("div", { className: "set-queue" });
      row.dataset.row = `terminals.${t.name}`;
      const name = h("input", { name: "name", value: t.name, spellcheck: false, placeholder: "profile", className: "set-name" });
      const cmd = h("input", { name: "cmd", value: t.cmd, spellcheck: false, placeholder: "command", className: "pick set-cmd" });
      const cwd = h("input", { name: "cwd", value: t.cwd, spellcheck: false, placeholder: "cwd", className: "pick set-cwd" });
      const restart = select("restart", ["", ...restarts.filter((r) => r !== "no")], t.restart === "no" ? "" : t.restart, (x) => (x ? `restart ${x}` : "no restart"));
      const env = h("textarea", { name: "env", value: lines(t.env), rows: 2, spellcheck: false, placeholder: "NAME=value, one a line" });
      const access = h("textarea", { name: "access", value: lines(t.access), rows: 2, spellcheck: false, placeholder: "name=level, one a line" });
      for (const el of [name, cmd, cwd, restart, env, access]) {
        el.setAttribute("aria-label", `Terminal ${el.name}`);
        if (keys[el.name]) el.dataset.key = keys[el.name];
        el.addEventListener("input", () => {
          t[el.name] = el.name === "env" || el.name === "access" ? parse(el.value) : el.value;
          if (el.name === "name") row.dataset.row = `terminals.${el.value}`;
          this.touch();
        });
      }
      const del = button(this.t("settings.remove"), null, () => {
        this.doc.terminals.splice(i, 1);
        this.touch();
        this.draw();
      }, "link danger");
      const more = h("details", { className: "set-priming", open: !!(Object.keys(t.env).length || Object.keys(t.access).length) }, h("summary", { textContent: this.t("settings.envAccess") }), env, access);
      row.append(h("div", { className: "set-queue-line" }, name, cmd, h("span", { textContent: "in" }), cwd, restart, del), more);
      return row;
    });
    const head = h("div", { className: "set-section-head" }, h("h3", { textContent: this.t("settings.terminals") }), button(this.t("settings.addTerminal"), "set-add-terminal", () => {
      this.doc.terminals.push({ name: "", cmd: "", cwd: ".", restart: "", env: {}, access: {} });
      this.touch();
      this.draw();
    }, "link"));
    const body = rows.length
      ? h("div", { className: "set-queues", id: "set-terminals" }, ...rows)
      : h("p", { className: "set-none", id: "set-terminals", textContent: "No terminal profiles. The + view still offers a login shell." });
    return h("section", {}, head, body);
  }

  // The mcp: map (#960): a server is a URL with headers or a command with
  // args and env. Test connects to it as the form holds it, saved or not.
  mcp() {
    this.doc.mcp ||= [];
    this.mcpTests ||= {};
    // A new entry's kind before any field says it; the document has no key for it.
    this.mcpKinds ||= new WeakMap();
    const lines = (m) => Object.entries(m || {}).map(([k, v]) => `${k}=${v}`).join("\n");
    const parse = (text) =>
      Object.fromEntries(
        text.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
          const i = l.indexOf("=");
          return i < 0 ? [l, ""] : [l.slice(0, i).trim(), l.slice(i + 1).trim()];
        }),
      );
    const keys = { url: "mcp.*.url", headers: "mcp.*.headers", command: "mcp.*.command", args: "mcp.*.args", env: "mcp.*.env" };
    const rows = this.doc.mcp.map((m, i) => {
      const row = h("div", { className: "set-queue set-mcp-row" });
      row.dataset.row = `mcp.${m.name}`;
      const kind = this.mcpKinds.get(m) || (m.command ? "command" : "url");
      const name = h("input", { name: "name", value: m.name, spellcheck: false, placeholder: "server", className: "set-name" });
      const pick = select("kind", ["url", "command"], kind, (x) => (x === "url" ? "URL" : "command"));
      const fields = kind === "url"
        ? [
            h("input", { name: "url", value: m.url, spellcheck: false, placeholder: "https://host/mcp", className: "pick set-cmd" }),
            h("textarea", { name: "headers", value: lines(m.headers), rows: 2, spellcheck: false, placeholder: "Header=value, one a line; ${VAR} reads aegis's environment" }),
          ]
        : [
            h("input", { name: "command", value: m.command, spellcheck: false, placeholder: "command", className: "pick set-cmd" }),
            h("textarea", { name: "args", value: (m.args || []).join("\n"), rows: 2, spellcheck: false, placeholder: "one argument a line" }),
            h("textarea", { name: "env", value: lines(m.env), rows: 2, spellcheck: false, placeholder: "NAME=value, one a line; ${VAR} reads aegis's environment" }),
          ];
      const result = h("p", { className: "set-none set-mcp-test", textContent: this.mcpTests[i] || "" });
      for (const el of [name, ...fields]) {
        el.setAttribute("aria-label", `MCP server ${el.name}`);
        if (keys[el.name]) el.dataset.key = keys[el.name];
        el.addEventListener("input", () => {
          const v = el.value;
          if (el.name === "name") {
            for (const a of this.doc.agents) if (a.mcp) a.mcp = a.mcp.map((n) => (n === m.name ? v : n));
            row.dataset.row = `mcp.${v}`;
          }
          m[el.name] = el.name === "headers" || el.name === "env" ? parse(v) : el.name === "args" ? v.split("\n").map((x) => x.trim()).filter(Boolean) : v;
          this.touch();
        });
      }
      pick.setAttribute("aria-label", "MCP server kind");
      pick.addEventListener("input", () => {
        this.mcpKinds.set(m, pick.value);
        Object.assign(m, pick.value === "url" ? { command: "", args: [], env: {} } : { url: "", headers: {} });
        this.touch();
        this.draw();
      });
      const test = button(this.t("settings.test"), null, async () => {
        result.textContent = "Connecting…";
        try {
          const r = await this.call("mcp.test", { entry: m });
          const n = r.tools.length;
          this.mcpTests[i] = `${n} ${n === 1 ? "tool" : "tools"}${n ? `: ${r.tools.join(", ")}` : ""}`;
        } catch (e) {
          this.mcpTests[i] = e.message;
        }
        result.textContent = this.mcpTests[i];
      }, "link");
      const del = button(this.t("settings.remove"), null, () => {
        this.doc.mcp.splice(i, 1);
        for (const a of this.doc.agents) if (a.mcp) a.mcp = a.mcp.filter((n) => n !== m.name);
        this.mcpTests = {};
        this.touch();
        this.draw();
      }, "link danger");
      const filled = kind === "url" ? Object.keys(m.headers || {}).length : (m.args || []).length + Object.keys(m.env || {}).length;
      const more = h("details", { className: "set-priming", open: !!filled }, h("summary", { textContent: kind === "url" ? "Headers" : "Arguments and environment" }), ...fields.slice(1));
      row.append(h("div", { className: "set-queue-line" }, name, pick, fields[0], test, del), more, result);
      return row;
    });
    const head = h("div", { className: "set-section-head" }, h("h3", { textContent: this.t("settings.mcp") }), button(this.t("settings.addMcp"), "set-add-mcp", () => {
      this.doc.mcp.push({ name: "", url: "", headers: {}, command: "", args: [], env: {} });
      this.touch();
      this.draw();
    }, "link"));
    const body = rows.length
      ? h("div", { className: "set-queues", id: "set-mcp" }, ...rows)
      : h("p", { className: "set-none", id: "set-mcp", textContent: "No MCP servers. An agent attaches one by name, and its sessions get it beside aegis's own." });
    return h("section", {}, head, body);
  }

  // A section drawn from the wire's schema (config.py fields()): a row per
  // key, blank for its default, which the placeholder shows. Each block is
  // one box, which a finding on it marks.
  fieldSection(id) {
    const sec = this.wire.sections?.[id];
    const fields = (this.wire.schema || []).filter((f) => f.section === id);
    if (!sec || !fields.length) return null;
    const s = (this.doc.settings ||= {});
    const boxes = new Map();
    // A key under a switch that is off has no row: it is not read.
    const off = (k) => k.split(".").some((_, i, parts) => i > 0 && s[parts.slice(0, i).join(".")] === false);
    for (const f of fields.filter((f) => !off(f.key))) {
      const block = f.key.split(".")[0];
      if (!boxes.has(block)) {
        const b = h("div", { className: "set-queue" });
        b.dataset.row = block;
        boxes.set(block, b);
      }
      boxes.get(block).append(this.fieldRow(f, s, sec.title, () => this.box.querySelector(`#set-${id}`)?.replaceWith(this.fieldSection(id))));
    }
    const head = h("div", { className: "set-section-head" }, h("h3", { textContent: sec.title }));
    return h("section", { id: `set-${id}` }, head, h("p", { className: "set-none", textContent: sec.note }), h("div", { className: "set-queues" }, ...boxes.values()));
  }

  fieldRow(f, s, title, redraw) {
    const k = f.key;
    const words = (k.includes(".") ? k.slice(k.indexOf(".") + 1) : k).replaceAll(/[._]/g, " ");
    const shown = (v) => (Array.isArray(v) ? v.join(", ") : v === false ? "off" : v == null ? "" : String(v));
    const set = (v) => {
      if (v === undefined) delete s[k];
      else s[k] = v;
      this.touch();
    };
    let el;
    if (f.kind === "agent") {
      const names = this.doc.agents.filter((a) => a.harness === "claude-code").map((a) => a.name);
      el = select(k, ["", ...names], s[k] || "", (x) => x || "off");
      el.addEventListener("input", () => set(el.value || undefined));
    } else if (f.kind === "switch") {
      el = select(k, ["", "off"], s[k] === false ? "off" : "", (x) => x || "on");
      el.addEventListener("input", () => {
        set(el.value === "off" ? false : undefined);
        redraw(); // the keys under it turn on or off
      });
    } else if (f.kind === "bool") {
      el = select(k, ["", "true", "false"], k in s ? String(s[k]) : "", (x) => x || `default, ${f.default}`);
      el.addEventListener("input", () => set(el.value ? el.value === "true" : undefined));
    } else if (f.kind === "json") {
      const value = s[k];
      el = h("textarea", { rows: 5, value: typeof value === "string" ? value : JSON.stringify(value ?? f.default, null, 2), spellcheck: false, className: "pick set-cmd" });
      el.addEventListener("input", () => {
        const raw = el.value.trim();
        if (!raw) return set(undefined);
        let parsed;
        try {
          parsed = JSON.parse(raw);
        } catch {
          // Keep invalid input so config.write can mark the block without saving.
          return set(raw);
        }
        set(parsed);
      });
    } else {
      const number = (f.kind === "int" || f.kind === "number") && !f.off;
      el = h("input", { type: number ? "number" : "text", step: "any", value: shown(s[k]), placeholder: shown(f.default), spellcheck: false, className: f.kind === "list" || f.kind === "text" ? "pick set-cmd" : "pick set-num" });
      if (f.off) el.title = "a number, or off";
      el.addEventListener("input", () => {
        const v = el.value.trim();
        if (v === "") return set(undefined);
        if (f.off && (v === "off" || v === "false")) return set(false);
        if (f.kind === "list") return set(v.split(/[,\s]+/).filter(Boolean));
        // A value that is not a number goes as typed, for the server to name.
        if (f.kind === "int" || f.kind === "number") return set(Number.isFinite(Number(v)) ? Number(v) : v);
        set(v);
      });
    }
    el.setAttribute("aria-label", `${title} ${words}`);
    el.dataset.key = k;
    const row = h("div", { className: "set-queue-line set-field" }, h("span", { className: "set-name", textContent: words }), el);
    if (f.kind === "switch") row.classList.add("set-switch");
    return row;
  }

  // One number per harness: the minutes a session of it must be safe to end
  // before aegis ends its process (park.py). Blank is off.
  park() {
    const harnesses = this.wire.vocab?.harnesses || ["claude-code", "opencode", "codex"];
    this.doc.park ||= {};
    const rows = harnesses.map((name) => {
      const mins = this.doc.park[name] ? Math.round(this.doc.park[name] / 60) : "";
      const input = h("input", { name, type: "number", min: 1, value: mins, className: "pick set-limit", placeholder: "off" });
      input.setAttribute("aria-label", `Park ${name} sessions after minutes`);
      input.dataset.key = "park.*";
      input.addEventListener("input", () => {
        if (input.value === "") delete this.doc.park[name];
        else this.doc.park[name] = Math.round(Math.max(1, Number(input.value)) * 60);
        this.touch();
      });
      const row = h("div", { className: "set-queue" });
      row.dataset.row = `park.${name}`;
      row.append(h("div", { className: "set-queue-line" }, h("span", { className: "set-name", textContent: name }), h("span", { textContent: "parks after" }), input, h("span", { textContent: "min idle" })));
      return row;
    });
    const head = h("div", { className: "set-section-head" }, h("h3", { textContent: this.t("settings.parking") }));
    const note = h("p", { className: "set-none", textContent: "An idle session that nothing needs gives its harness's memory back, and the next message resumes it. Blank keeps every session of that harness running." });
    return h("section", {}, head, note, h("div", { className: "set-queues", id: "set-park" }, ...rows));
  }

  // Workflows (workflows.py): the server's pool, which Save writes into
  // .aegis.yaml as it writes the rows above, and the saved workflows, whose
  // Import and Export act on their files at once (workflow_store.py).
  workflows() {
    const file = h("input", { type: "file", id: "set-wf-import", accept: ".yaml,.yml", hidden: true });
    file.addEventListener("change", () => file.files[0] && this.importWorkflow(file.files[0]).finally(() => (file.value = "")));
    const head = h("div", { className: "set-section-head" }, h("h3", { textContent: this.t("settings.workflows") }), button(this.t("settings.import"), "set-wf-import-btn", () => file.click()), file);
    const note = h("p", { className: "set-none", textContent: "The pool bounds the node sessions every workflow on this server has open at once; blank is the default, 4 in all, and an agent left blank is bound by the total. Saved workflows are files in .aegis/workflows beside .aegis.yaml: Import and Export act on them at once, without Save changes." });
    if (this.savedWf === undefined) this.loadSaved();
    const pool = h("div", { className: "set-queues", id: "set-wf-pool" }, ...this.poolRows());
    pool.dataset.key = "workflows.max_agents";
    return h("section", { id: "set-workflows" }, head, note, pool, h("div", { id: "set-wf-status" }, ...this.wfStatusNodes()), h("div", { id: "set-wf-list" }, ...this.savedRows()));
  }

  // A row per agent, keyed by its data-row, which an agent's rename moves.
  poolRows() {
    this.doc.max_agents ||= {};
    const m = this.doc.max_agents;
    const limit = (key, label, placeholder) => {
      const input = h("input", { name: key, type: "number", min: 1, value: m[key] ?? "", className: "pick set-limit", placeholder });
      input.setAttribute("aria-label", label);
      const row = h("div", { className: "set-queue" });
      row.dataset.row = `workflows.${key}`;
      input.addEventListener("input", () => {
        const at = row.dataset.row.slice("workflows.".length); // renamed in place
        if (input.value === "") delete m[at];
        else m[at] = Math.max(1, Math.round(Number(input.value)));
        this.touch();
      });
      row.append(h("div", { className: "set-queue-line" }, h("span", { className: "set-name", textContent: key === "total" ? "all agents" : key }), h("span", { textContent: "at most" }), input, h("span", { textContent: "node sessions" })));
      return row;
    };
    // A number for a name that is no agent (a hand edit, or a rename made
    // elsewhere) would refuse every save: it gets a row to clear it.
    const names = new Set(this.doc.agents.map((a) => a.name));
    const stray = Object.keys(m).filter((k) => k !== "total" && !names.has(k)).map((k) => {
      const row = h("div", { className: "set-queue" });
      row.dataset.row = `workflows.${k}`;
      row.append(h("div", { className: "set-queue-line" }, h("span", { className: "set-name", textContent: k }), h("span", { textContent: `at most ${m[k]}: not an agent` }), button(this.t("settings.clear"), null, () => {
        delete m[k];
        row.remove();
        this.touch();
      }, "link danger")));
      return row;
    });
    return [limit("total", "Workflow node sessions at once, all agents", "4"), ...this.doc.agents.map((a) => limit(a.name, `Workflow node sessions of ${a.name} at once`, "total")), ...stray];
  }

  // The usage: block (usage/owners.py): who owns a local repo, how an owner is
  // shown, and each subscription's name and monthly fee. Each map's rows write
  // the whole map back, so a row may be renamed in place.
  usage() {
    const u = (this.doc.usage ||= {});
    const map = (path, label, add, cols) => {
      const key = path.slice("usage.".length);
      u[key] ||= {};
      const list = Object.entries(u[key]).map(([k, v]) => ({ k, v }));
      const sync = () => {
        u[key] = Object.fromEntries(list.filter((r) => r.k).map((r) => [r.k, r.v]));
        this.touch();
      };
      const box = h("div", { className: "set-queues", id: `set-usage-${key}` });
      box.dataset.key = path;
      const rowOf = (r) => {
        const row = h("div", { className: "set-queue" });
        const name = h("input", { value: r.k, spellcheck: false, placeholder: cols[0], className: "set-name" });
        name.setAttribute("aria-label", `${label} ${cols[0]}`);
        name.addEventListener("input", () => {
          r.k = name.value.trim();
          sync();
        });
        const del = button(this.t("settings.remove"), null, () => {
          list.splice(list.indexOf(r), 1);
          row.remove();
          sync();
        }, "link danger");
        row.append(h("div", { className: "set-queue-line" }, name, ...cols.slice(1).map((c) => this.usageValue(key, r, c, label, sync)), del));
        return row;
      };
      box.append(...list.map(rowOf));
      const more = button(add, `set-usage-add-${key}`, () => {
        const r = { k: "", v: key === "subscriptions" ? {} : "" };
        list.push(r);
        box.append(rowOf(r));
        box.lastChild.querySelector("input").focus();
      }, "link");
      return h("div", {}, h("div", { className: "set-section-head" }, h("h4", { textContent: label }), more), box);
    };
    const head = h("div", { className: "set-section-head" }, h("h3", { textContent: this.t("settings.usage") }));
    const note = h("p", { className: "set-none", textContent: "How aegis usage and the usage page split the work. Owners name who owns each local repo, by its directory name; owner names are how each owner is shown. Subscriptions give an account, the part after the colon in aegis usage --split billing, a name and a monthly fee in USD, which is shared over the work that ran on it." });
    return h("section", { id: "set-usage" }, head, note,
      map("usage.owners", "Owners", "Add owner", ["repo", "owner"]),
      map("usage.owner_names", "Owner names", "Add owner name", ["owner", "shown as"]),
      map("usage.subscriptions", "Subscriptions", "Add subscription", ["account", "name", "fee"]));
  }

  // A value cell of a usage row: a name, or a subscription's name or fee.
  usageValue(key, r, col, label, sync) {
    const sub = key === "subscriptions";
    const fee = sub && col === "fee";
    const now = sub ? (fee ? r.v.fee : r.v.name) : r.v;
    const input = h("input", { type: fee ? "number" : "text", min: 0, step: "any", value: now ?? "", spellcheck: false, placeholder: fee ? "USD a month" : col, className: fee ? "pick set-limit" : "pick set-cmd" });
    input.setAttribute("aria-label", `${label} ${col}`);
    input.addEventListener("input", () => {
      const v = input.value.trim();
      if (!sub) r.v = v;
      else if (fee) {
        if (v === "") delete r.v.fee;
        else r.v.fee = Number(v);
      } else r.v.name = v;
      sync();
    });
    return input;
  }

  async loadSaved() {
    this.savedWf = null;
    this.savedWf = await this.call("workflow.list").catch(() => []);
    this.drawSaved();
  }

  // Only the list: a whole-page draw would drop what is being typed.
  drawSaved() {
    this.box.querySelector("#set-wf-list")?.replaceChildren(...this.savedRows());
  }

  savedRows() {
    return (this.savedWf || []).map((w) => {
      const by = w.saved_by;
      const who = w.source === "builtin" ? "built in" : by ? `saved by ${by.handle || by.principal} ${elapsed(w.saved_at)}` : "saved by hand";
      const row = h("div", { className: "set-wf" });
      row.dataset.wf = w.id;
      const steps = h("ul", { className: "set-wf-steps", hidden: true });
      const show = button(this.t("settings.steps"), null, async () => {
        if (steps.hidden && !steps.childElementCount) {
          const r = await this.call("workflow.read", { id: w.id });
          steps.replaceChildren(...(r.steps || []).map((s) => h("li", { textContent: s.say, style: `padding-left:${s.depth * 14}px` })));
        }
        steps.hidden = !steps.hidden;
      });
      const exp = button(this.t("settings.export"), null, () => this.exportWorkflow(w.id));
      row.append(
        h("div", { className: "set-wf-line" }, h("span", { className: "set-name", textContent: w.title || w.id }), h("code", { textContent: w.id }), h("span", { className: "set-none", textContent: who }), h("span", { className: "set-wf-acts" }, show, exp)),
        w.error ? h("p", { className: "set-why error", textContent: w.error }) : "",
        steps,
      );
      return row;
    });
  }

  async exportWorkflow(id) {
    const r = await this.call("workflow.read", { id });
    const a = h("a", { href: URL.createObjectURL(new Blob([r.text], { type: "application/yaml" })), download: `${id}.yaml` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 0);
  }

  // The last import's outcome, kept so a redraw of the page does not drop it.
  wfStatusNodes() {
    if (!this.wfStatus) return [];
    const { msg, lines } = this.wfStatus;
    return [h("p", { className: lines.length ? "set-why error" : "set-none", textContent: msg }), ...lines.map((l) => h("pre", { className: "set-wf-err", textContent: l }))];
  }

  // Linted first, so a file that does not lint writes nothing and shows its
  // errors; the save lints again on the server, as the person's own save.
  async importWorkflow(file) {
    const text = await file.text();
    const status = (msg, lines = []) => {
      this.wfStatus = { msg, lines };
      this.box.querySelector("#set-wf-status")?.replaceChildren(...this.wfStatusNodes());
    };
    try {
      const lint = await this.call("workflow.lint", { definition: text });
      if (lint.errors.length) return status(`${file.name} does not lint, so nothing was imported:`, lint.errors);
      const have = (this.savedWf || []).find((w) => w.id === lint.id);
      if (have?.source === "project" && !(await ask(`Replace the saved workflow ${lint.id}?`, { ok: "Replace" }))) return;
      await this.call("workflow.save", { definition: text });
      status(`Imported ${lint.id}.`);
    } catch (e) {
      status(`${file.name} was not imported:`, [e.message || String(e)]);
    }
    this.loadSaved();
  }

  bar() {
    const b = h("div", { className: "set-bar", id: "set-bar" });
    this.barEl = b;
    this.drawBar();
    return b;
  }

  drawBar() {
    const b = this.barEl;
    if (!b) return;
    const dirty = this.dirty;
    const status = this.status || (dirty ? "Unsaved changes" : "");
    b.classList.toggle("dirty", dirty);
    const save = button(this.t("settings.save"), "set-save", () => !offline() && this.save(), "btn primary needs-net");
    save.disabled = !dirty || this.saving;
    const discard = button(this.t("settings.discard"), "set-discard", () => {
      this.load(this.wire);
      this.findings = null;
      this.status = "";
      this.draw();
    }, "btn");
    discard.hidden = !dirty;
    b.replaceChildren(h("span", { id: "set-status", textContent: status }), discard, save);
    markNeedsNet(b);
  }

  // Each finding marks the card or row Python named; a problem with none to
  // sit on (the file, a harness, the state) goes in the list under the summary.
  mark() {
    if (!this.findings) return;
    const list = this.box.querySelector("#set-findings");
    for (const f of this.findings) {
      if (f.level === "ok") continue;
      const els = f.row ? this.box.querySelectorAll(`[data-row="${CSS.escape(f.row)}"]`) : [];
      for (const el of els) {
        if (!el.classList.contains("error")) el.classList.add(f.level);
        el.append(h("p", { className: `set-why ${f.level}`, textContent: f.message }));
      }
      if (!els.length && !(this.allChecks && this.checked)) list.append(this.findingItem(f));
    }
  }

  async save() {
    this.saving = true;
    this.drawBar();
    try {
      const r = this.dirty ? await this.call("config.write", { doc: this.doc, stamp: this.stamp }) : { saved: true };
      if (r.saved) {
        if (r.config) {
          this.wire = r.config;
          this.load(r.config);
        }
        this.findings = null;
        this.status = "Saved";
      } else {
        this.findings = r.problems;
        this.checked = false;
        this.status = `Not saved: ${plural(r.problems.length, "problem")}`;
      }
    } catch (e) {
      if (e.code === "stale") this.stale = true;
      this.status = e.message;
    } finally {
      this.saving = false;
    }
    this.draw();
  }

  async runDoctor() {
    const b = this.box.querySelector("#set-doctor");
    if (b) {
      b.disabled = true;
      b.textContent = "Checking…";
    }
    try {
      this.findings = await this.call("config.doctor");
      this.checked = true;
    } catch (e) {
      this.status = e.message;
    }
    this.draw();
  }

  empty() {
    const usable = this.found.filter((f) => f.bin && !f.error);
    const found = this.found.length
      ? usable.length
        ? `aegis found ${usable.map((f) => `${f.label} ${f.version.replace(/\s*\(.*\)$/, "")}`).join(" and ")} on this machine.`
        : "aegis found no harness on this machine. Install Claude Code or OpenCode, then reload this page."
      : "Looking for the harnesses installed on this machine…";
    const setup = button(this.t("settings.setup"), "set-setup", () => this.setup(), "btn primary");
    setup.disabled = !usable.length;
    return h(
      "div",
      { className: "set-empty" },
      h("h2", { textContent: this.t("settings.noConfig") }),
      h("p", {}, "There is no ", h("code", { textContent: ".aegis.yaml" }), ` in ${this.wire.root}. ${found}`),
      setup,
      h("p", { className: "set-none", textContent: this.t("settings.canChange") }),
    );
  }

  async setup() {
    try {
      this.doc = await this.call("config.propose");
    } catch (e) {
      this.status = e.message;
      return this.draw();
    }
    this.stamp = null;
    this.touch();
    this.draw();
  }
}
