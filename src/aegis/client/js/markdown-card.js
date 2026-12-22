import { themeVars } from "./artifacts.js";
import { artifactEditor } from "./artifact-editor.js";
import { interactive } from "./artifact-runtime.js";
import { livePreview } from "./artifact-preview.js";

const sessions = new Map();
const same = (left, right) => JSON.stringify(left) === JSON.stringify(right);
const filesOf = ({md, css, js}) => ({md, css, js});

// One ordered outbox across card, viewer and dock mounts in this tab.
// Never advance the base of an unacknowledged draft on reload.
async function open(storage, call) {
  const remote = await call("markdown.read", {});
  const local = JSON.parse(sessionStorage.getItem(storage));
  // Older tabs may have queued a review choice ahead of a real edit.
  // Never mount the blocked state. Keep actual edits for conflict recovery.
  if (local?.pending[0]?.decision) local.pending.shift();
  const draft = local?.pending.length ? local : {
    version: remote.version, state: remote.state,
    confirmed: {files:filesOf(remote), state:remote.state},
    revision: remote.revision, files: filesOf(remote), pending: [],
  };
  if (draft.review) {
    draft.state = null;
    delete draft.review;
  }
  if (local && !draft.pending.length) sessionStorage.removeItem(storage);
  let busy = false;
  const model = {draft, status: "", update: () => {}, enqueue, flush, keep, cancel};
  function persist() {
    if (draft.pending.length) sessionStorage.setItem(storage, JSON.stringify(draft));
    else sessionStorage.removeItem(storage);
  }
  function status(text) {
    model.status = text;
    model.update();
  }
  function enqueue(item) {
    // Replace only unsent drafts of the same kind after the last barrier.
    const last = draft.pending.at(-1);
    if (draft.pending.length > 1 &&
        ((item.files && last.files) || ("value" in item && "value" in last)))
      draft.pending.pop();
    draft.pending.push(item);
    resume();
  }
  function resume() {
    try { persist(); }
    catch {
      model.error = new Error("Browser storage full");
      status("Draft in memory only. Free browser storage before reloading.");
      return;
    }
    flush();
  }
  function keep() {
    if (busy || !model.conflict) return;
    const remote = model.conflict;
    // A replay has a different base. Require the exact captured snapshot.
    for (const item of draft.pending) delete item.reconcile;
    // Replay the old base, then the original queue. draft.files can already
    // include edits made *after* a gesture waiting in that queue.
    const original = draft.confirmed.files;
    draft.revision = remote.revision;
    draft.version = remote.version;
    draft.confirmed = {files:filesOf(remote), state:remote.state};
    if (!draft.pending[0].files && !same(original, draft.confirmed.files))
      draft.pending.unshift({files:original});
    model.conflict = null;
    resume();
  }
  function cancel() {
    if (busy || !model.invalid) return;
    draft.pending.shift();
    model.invalid = false;
    resume();
  }
  async function flush() {
    if (busy || model.conflict || model.error || model.invalid) return;
    busy = true;
    let accepted = false;
    try {
      while (draft.pending.length) {
        const item = draft.pending[0];
        status(item.nonce ? "Sending…" : "Saving…");
        const base = {revision:draft.revision, version:draft.version};
        if (item.nonce) {
          const reconciled = item.reconcile?.version === base.version &&
            same(item.snapshot.files, draft.confirmed.files);
          if (!reconciled && !same(item.snapshot, draft.confirmed)) {
            model.invalid = true;
            status("Content changed. Discard this request and send again.");
            return;
          }
          await call("markdown.send", {...base, nonce:item.nonce, attachments:item.attachments});
          draft.pending.shift();
          persist();
          accepted = true;
          continue;
        }
        accepted = false;
        const saved = item.files
          ? await call("markdown.save", {...base, ...item.files})
          : await call("markdown.state", {...base, ...item});
        if (saved.error === "conflict") {
          model.conflict = await call("markdown.read", {});
          status("Conflict");
          return;
        }
        // Only a local grid save can advance a captured answer. Follow
        // its exact input through consecutive saves, never a later edit.
        if (item.files && saved.reconciled) {
          let files = item.files;
          for (const next of draft.pending) {
            if ("value" in next) break;
            if (next.files) files = next.files;
            if (!next.reconcile || !same(next.snapshot.files, files)) continue;
            const matches = next.reconcile.version == null
              ? same(next.snapshot.state, draft.confirmed.state)
              : next.reconcile.version === base.version;
            if (matches) next.reconcile.version = saved.version;
            else delete next.reconcile;
          }
        }
        draft.revision = saved.revision;
        draft.version = saved.version;
        draft.confirmed = {files:item.files ?? draft.confirmed.files, state:saved.state};
        draft.pending.shift();
        if (!draft.pending.some(x => "value" in x)) draft.state = saved.state;
        if (!item.files) model.notify?.(saved.state);
        persist();
      }
      status(accepted ? "Accepted" : "Saved r"+draft.revision);
    } catch (error) {
      if (draft.pending[0]?.nonce && ["table_policy","bad_params"].includes(error.code)) {
        model.invalid = true;
        status(error.message+" Discard this request, correct the data and send again.");
        return;
      }
      model.error = error;
      status((draft.pending[0]?.nonce ? "Send failed: " : "Save failed: ")+error.message);
    } finally { busy = false; }
  }
  flush();
  return model;
}

function button(label, fn) {
  const b = document.createElement("button");
  b.className = "btn";
  b.textContent = label;
  b.onclick = fn;
  return b;
}

export async function mountMarkdown(stage, storage, call, upload) {
  stage.classList.add("markdown-stage");
  const controls = document.createElement("div");
  controls.className = "canvas-controls";
  const tabs = controls.cloneNode();
  const status = document.createElement("span");
  status.setAttribute("role", "status");
  const notice = document.createElement("div");
  const edit = document.createElement("div");
  edit.className = "markdown-edit";
  const run = document.createElement("div");
  run.className = "markdown-run";
  stage.append(controls, tabs, notice, run, edit);
  if (!sessions.has(storage)) sessions.set(storage, open(storage, call));
  const model = await sessions.get(storage);
  const {draft} = model;
  if (!stage.isConnected) return;
  // Move the existing CodeMirror views to retain selection, composition and undo.
  const editor = await (model.editor ??= artifactEditor(edit, draft.files, () => {
    draft.files = editor.files();
    model.enqueue({files: draft.files});
    if (model.conflict) model.update();
  }));
  if (!stage.isConnected) return;
  if (model.edit) edit.append(...model.edit.childNodes);
  else {
    const md = editor.show("md");
    md.dispatch({selection:{anchor:md.state.doc.length}});
  }
  model.edit = edit;
  let mode, frame, capability;
  model.retire?.();
  const captures = new Map();
  function capture(fn) {
    if (!frame) return fn();
    const request = crypto.randomUUID();
    captures.set(request, fn);
    frame.contentWindow.postMessage({action:"capture", request}, "*");
    setTimeout(() => {
      if (captures.delete(request)) status.textContent = "Capture failed. Try again.";
    }, 3000);
  }

  const picker = document.createElement("input");
  picker.type = "file";
  picker.setAttribute("aria-label", "Attach to next send");
  picker.onchange = async () => {
    if (!picker.files.length) return;
    submit.disabled = picker.disabled = model.uploading = true;
    try {
      model.attachment = await upload(picker.files[0]);
      model.attachmentName = picker.files[0].name;
    } catch (error) {
      model.status = error.message;
      picker.value = "";
      picker.disabled = false;
    } finally { model.uploading = false; model.update(); }
  };
  function send() {
    if (model.uploading || model.conflict || model.invalid || model.error) return;
    const attachments = model.attachment ? [model.attachment] : [];
    model.attachment = null;
    picker.value = "";
    picker.disabled = false;
    const snapshot = {files:draft.files, state:draft.state};
    const reconcile = draft.pending.some(item => item.files) ? {} : null;
    model.enqueue({nonce:crypto.randomUUID(),attachments,snapshot,reconcile});
  }
  function receive(event) {
    if (!frame?.isConnected || event.source !== frame.contentWindow) return;
    const message = event.data;
    if (message?.action === "ready" && !capability) capability = message.capability;
    if (!capability || message?.capability !== capability) return;
    // A capture follows its state proposals on the same postMessage queue.
    // Refuse to send or unmount if the host did not receive that exact value.
    if (["shortcut","captured"].includes(message.action) &&
        JSON.stringify(message.value) !== JSON.stringify(draft.state)) {
      status.textContent = "State changed during capture. Try again.";
      return;
    }
    if (message.action === "shortcut" && document.activeElement === frame) send();
    if (message.action === "captured") {
      const fn = captures.get(message.request);
      captures.delete(message.request);
      fn?.();
    }
    if (message.action === "state") {
      draft.state = message.value;
      model.enqueue({value: message.value});
    }
  }
  const listeners = new AbortController();
  const {signal} = listeners;
  window.addEventListener("message", receive, {signal});
  model.retire = () => listeners.abort();
  model.notify = value => frame?.contentWindow?.postMessage({action:"saved",value}, "*");
  function launch() {
    if (mode !== "Interactive" || frame || draft.pending.some(x => x.files)) return;
    frame = interactive(draft.files, {state:draft.state,theme:themeVars()});
    run.append(frame);
  }
  let composing = false, deferred;
  edit.addEventListener("compositionstart", () => composing = true);
  edit.addEventListener("compositionend", () => {
    composing = false;
    if (deferred) setTimeout(() => { deferred?.(); deferred = null; }, 0);
  });
  function show(next, file="md") {
    if (composing) {
      deferred = () => show(next, file);
      return;
    }
    model.mode = mode = next;
    model.file = file;
    frame = capability = null;
    tabs.hidden = mode !== "Source";
    edit.hidden = mode === "Interactive";
    run.hidden = !edit.hidden;
    for (const b of controls.querySelectorAll("button"))
      b.setAttribute("aria-pressed", b.textContent === mode);
    for (const b of tabs.children)
      b.setAttribute("aria-pressed", b.textContent === "artifact." + file);
    run.replaceChildren();
    if (!run.hidden) launch();
    else editor.show(file, mode === "Rich Edit" ? livePreview(draft.files.css) : []);
  }
  for (const mode of ["Interactive","Rich Edit","Source"])
    controls.append(button(mode, () => capture(() => show(mode))));
  const submit = button("Send to Agent", event => {
    if (event.isTrusted && event.currentTarget.isConnected) capture(send);
  });
  stage.addEventListener("keydown", event => {
    if (event.isTrusted && event.altKey && event.key === "Enter" && !event.repeat &&
        stage.contains(document.activeElement)) {
      event.preventDefault();
      capture(send);
    }
  }, {capture:true, signal});
  controls.append(submit, status, picker);
  for (const file of Object.keys(draft.files))
    tabs.append(button("artifact."+file, () => show("Source", file)));
  // An agent update can arrive while a control has focus, or while a
  // human save is waiting for its reply. Never exchange that draft for
  // the agent's snapshot. A stale write will enter the normal conflict UI.
  function published() {
    const revision = Number(stage.dataset.published);
    if (revision <= draft.revision || !stage.isConnected) return;
    if (draft.pending.length || captures.size || composing || model.uploading || model.attachment ||
        stage.contains(document.activeElement)) {
      model.update();
      return;
    }
    refresh();
  }
  function refresh() {
    if (draft.pending.length || captures.size || composing || model.uploading || model.attachment) return;
    model.retire();
    sessions.delete(storage);
    stage.replaceChildren();
    mountMarkdown(stage, storage, call, upload).catch(error => { stage.textContent = error.message; });
  }
  stage.addEventListener("markdown-published", published, {signal});
  model.update = () => {
    submit.disabled = Boolean(model.uploading || model.conflict || model.invalid || model.error);
    picker.disabled = Boolean(model.uploading || model.attachment);
    status.textContent = model.attachment ? "Attached: "+model.attachmentName : model.status;
    notice.replaceChildren();
    const revision = Number(stage.dataset.published);
    if (revision > draft.revision && !model.conflict) {
      status.textContent = "Published r"+revision+" · editing r"+draft.revision;
      if (!draft.pending.length && !model.uploading && !model.attachment)
        notice.append(button("Load published", refresh));
    }
    if (model.invalid) notice.append(button("Discard send", model.cancel));
    if (model.error) notice.append(button("Retry", () => {
      model.error = null;
      model.flush();
    }));
    if (!model.conflict) {
      launch();
      return;
    }
    const remote = model.conflict;
    const compare = document.createElement("pre");
    compare.className = "markdown-conflict";
    compare.textContent = JSON.stringify({mine:draft.files, state:draft.state, published:remote}, null, 2);
    notice.append(compare, button("Keep mine", model.keep), button("Use published", () => {
      sessionStorage.removeItem(storage);
      location.reload();
    }));
  };
  model.update();
  show(model.mode || "Interactive", model.file);
  published();
}
