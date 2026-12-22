import { themeVars } from "./artifacts.js";
import { artifactEditor } from "./artifact-editor.js";
import { interactive } from "./artifact-runtime.js";
import { livePreview } from "./artifact-preview.js";

const sessions = new Map();
const filesOf = ({md, css, js}) => ({md, css, js});

// One ordered outbox across card, viewer and dock mounts in this tab.
// Never advance the base of an unacknowledged draft on reload.
async function open(storage, call) {
  const remote = await call("markdown.read", {});
  const draft = JSON.parse(sessionStorage.getItem(storage)) || {
    version: remote.version, state: remote.state, review: remote.review,
    revision: remote.revision, files: filesOf(remote), pending: [],
  };
  let busy = false;
  const model = {draft, status: "", update: () => {}, enqueue, flush};
  function persist() {
    if (draft.pending.length) sessionStorage.setItem(storage, JSON.stringify(draft));
    else sessionStorage.removeItem(storage);
  }
  function status(text) {
    model.status = text;
    model.update();
  }
  function enqueue(item) {
    draft.pending.push(item);
    persist();
    flush();
  }
  async function flush() {
    if (busy || model.conflict || model.error) return;
    busy = true;
    try {
      while (draft.pending.length) {
        const item = draft.pending[0];
        status("Saving…");
        const base = {revision:draft.revision, version:draft.version};
        const saved = item.files
          ? await call("markdown.save", {...base, ...item.files})
          : await call("markdown.state", {...base, ...item});
        if (saved.error === "conflict") {
          model.conflict = await call("markdown.read", {});
          status("Conflict");
          return;
        }
        draft.revision = saved.revision;
        draft.version = saved.version;
        draft.review = saved.review;
        if (item.decision) draft.state = saved.state;
        if (!item.files) model.notify?.(saved.state);
        draft.pending.shift();
        persist();
      }
      status("Saved r"+draft.revision);
    } catch (error) {
      model.error = error;
      status("Save failed: "+error.message);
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

export async function mountMarkdown(stage, storage, call) {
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
  const editor = await artifactEditor(edit, draft.files, () => {
    draft.files = editor.files();
    model.enqueue({files: draft.files});
    if (model.conflict) model.update();
  });
  const md = editor.show("md");
  md.dispatch({selection:{anchor:md.state.doc.length}});
  let mode, frame, capability;
  model.retire?.();
  function receive(event) {
    if (!frame?.isConnected || event.source !== frame.contentWindow) return;
    const message = event.data;
    if (message?.action === "ready" && !capability) capability = message.capability;
    if (!capability || message?.capability !== capability) return;
    if (message.action === "state") {
      draft.state = message.value;
      model.enqueue({value: message.value});
    }
  }
  window.addEventListener("message", receive);
  model.retire = () => window.removeEventListener("message", receive);
  model.notify = value => frame?.contentWindow?.postMessage({action:"saved",value}, "*");
  function launch() {
    if (mode !== "Interactive" || frame || draft.review || draft.pending.some(x => x.files)) return;
    frame = interactive(draft.files, {state:draft.state,theme:themeVars()});
    run.append(frame);
  }
  function show(next, file="md") {
    mode = next;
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
    controls.append(button(mode, () => show(mode)));
  controls.append(status);
  for (const file of Object.keys(draft.files))
    tabs.append(button("artifact."+file, () => show("Source", file)));
  model.update = () => {
    status.textContent = model.status;
    notice.replaceChildren();
    if (model.error) notice.append(button("Retry", () => {
      model.error = null;
      model.flush();
    }));
    if (!model.conflict) {
      if (draft.review && !draft.pending.length) {
        const previous = document.createElement("pre");
        previous.className = "markdown-decision";
        previous.textContent = "Structure changed. Previous answers: "+JSON.stringify(draft.state,null,2);
        notice.append(previous,
          button("Reuse answers", () => model.enqueue({decision:"reuse",value:null})),
          button("Reset answers", () => model.enqueue({decision:"reset",value:null})));
      }
      launch();
      return;
    }
    const remote = model.conflict;
    const compare = document.createElement("pre");
    compare.className = "markdown-conflict";
    compare.textContent = JSON.stringify({mine:draft.files, state:draft.state, published:remote}, null, 2);
    notice.append(compare, button("Keep mine", () => {
      draft.revision = remote.revision;
      draft.version = remote.version;
      const stateOnly = !draft.pending[0].files;
      if (stateOnly) draft.files = filesOf(remote);
      draft.pending = [];
      model.conflict = null;
      model.enqueue(stateOnly ? {value:draft.state} : {files:draft.files});
    }), button("Use published", () => {
      sessionStorage.removeItem(storage);
      location.reload();
    }));
  };
  model.update();
  show("Interactive");
}
