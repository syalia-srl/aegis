import { stageFile } from "./attach.js";

// Canvas owns editing and sending in the parent document. The iframe can
// contribute state and target suggestions, but cannot call the send function.
const editors = new WeakMap();
let invoke;
let currentKey;
let online;

export function setupCanvas(call, key, waitOnline) {
  invoke = call;
  currentKey = key;
  online = waitOnline;
}

function element(tag, label, cls) {
  const node = document.createElement(tag);
  if (label) node.textContent = label;
  if (cls) node.className = cls;
  return node;
}

function button(label, action) {
  const node = element("button", label, "btn");
  node.type = "button";
  node.onclick = action;
  return node;
}

function difference(before, after) {
  const left = Array.from(before);
  const right = Array.from(after);
  let start = 0;
  let end = left.length;
  let tail = right.length;
  while (start < end && start < tail && left[start] === right[start]) start++;
  while (end > start && tail > start && left[end - 1] === right[tail - 1]) {
    end--;
    tail--;
  }
  return { start, end, text: right.slice(start, tail).join("") };
}

function patchField(field, text) {
  const previous = field.value;
  if (previous === text) return;
  const { start, end, text: inserted } = difference(previous, text);
  const chars = Array.from(previous);
  const from = chars.slice(0, start).join("").length;
  const to = chars.slice(0, end).join("").length;
  const top = field.scrollTop;
  const left = field.scrollLeft;
  const { selectionStart, selectionEnd, selectionDirection } = field;
  const shift = inserted.length - (to - from);
  const position = (offset) => {
    if (offset >= to) return offset + shift;
    if (offset <= from) return offset;
    return from;
  };
  field.setRangeText(inserted, from, to, "preserve");
  if (selectionStart >= from && selectionEnd <= to && to > from) {
    field.setSelectionRange(from, from);
  } else {
    field.setSelectionRange(position(selectionStart), position(selectionEnd), selectionDirection);
  }
  field.scrollTop = top;
  field.scrollLeft = left;
}

export function mountCanvas(stage, frame, entry, markdown) {
  const key = currentKey();
  const id = entry.id;
  const call = (op, params) => invoke(op, { ...params, artifact_id: id }, key);
  const storage = "aegis.canvas." + key + "." + id;
  const queue = JSON.parse(sessionStorage.getItem(storage) || "[]");
  const controls = element("div", "", "canvas-controls");
  const body = element("div", "", "canvas-document");
  const component = element("div", "", "canvas-component");
  const comments = element("div", "", "canvas-comments");
  const markers = element("div", "", "canvas-markers");
  const status = element("span");
  status.setAttribute("role", "status");
  const comment = element("textarea", "", "canvas-comment");
  comment.setAttribute("aria-label", "Anchored comment in Markdown");
  comment.hidden = true;
  const overlay = element("button", "Mark a region of the component", "canvas-annotation");
  overlay.type = "button";
  overlay.hidden = true;
  frame.replaceWith(component);
  component.append(frame, markers, overlay);
  stage.classList.add("canvas-stage");
  stage.prepend(controls, body);
  body.append(component);
  stage.append(comment, comments);
  const fields = new Map();
  let snapshot;
  let working = false;
  let composing = 0;
  let anchor;
  let suggestedTarget;
  let lastState;
  let lastComments;
  let commentId;
  let dragStart;
  let attachment;
  let uploading = false;

  function persist() {
    sessionStorage.setItem(storage, JSON.stringify(queue));
  }

  function enqueue(edit, baseText) {
    if (!snapshot) return;
    queue.push({ nonce: crypto.randomUUID(), edit, baseText, ...(queue.length ? {} : { since: snapshot.revision }) });
    persist();
    void sync();
  }

  function flush(field, model) {
    const value = field.value;
    if (model.text === value) return;
    enqueue({ kind: "text", block: model.id, ...difference(model.text, value) }, model.text);
    model.text = value;
  }

  function editor(block) {
    const wrapper = element("section", "", "canvas-block");
    const field = element("textarea");
    const preview = element("div", "", "canvas-preview md");
    const model = { ...block };
    field.setAttribute("aria-label", "Markdown block " + (block.target || block.id));
    field.rows = 3;
    field.value = model.text;
    field.oncompositionstart = () => composing++;
    field.oncompositionend = () => {
      composing--;
      flush(field, model);
    };
    field.oninput = (event) => {
      if (!event.isComposing) flush(field, model);
      preview.replaceChildren(markdown(field.value));
    };
    wrapper.append(field, preview, button("Insert Markdown below", () =>
      enqueue({ kind: "insert", block: block.id, text: "" })));
    return { wrapper, field, model, preview };
  }

  function draw(next) {
    snapshot = next;
    const visible = document.activeElement?.closest(".canvas-block") || body.firstElementChild;
    const position = visible?.getBoundingClientRect().top;
    let previous = null;
    for (const block of next.blocks) {
      let node = component;
      if (block.kind === "text") {
        if (!fields.has(block.id)) fields.set(block.id, editor(block));
        const { wrapper, field, model, preview } = fields.get(block.id);
        model.text = block.text;
        if (field.value !== block.text || !preview.firstChild) {
          patchField(field, block.text);
          preview.replaceChildren(markdown(block.text));
        }
        node = wrapper;
      }
      if ((previous ? previous.nextElementSibling : body.firstElementChild) !== node) {
        body.insertBefore(node, previous ? previous.nextElementSibling : body.firstElementChild);
      }
      previous = node;
    }
    const focused = document.activeElement?.closest(".canvas-block");
    if (focused && position !== undefined && visible.isConnected) {
      const offset = visible.getBoundingClientRect().top - position;
      if (offset) {
        for (let parent = stage; parent; parent = parent.parentElement) {
          if (parent.scrollHeight > parent.clientHeight && /auto|scroll/.test(getComputedStyle(parent).overflowY)) {
            parent.scrollTop += offset;
            break;
          }
        }
      }
    }
    updateProse();
    const state = JSON.stringify(next.state);
    if (state !== lastState) {
      lastState = state;
      frame.contentWindow?.postMessage({ jsonrpc: "2.0", method: "aegis/state", params: { state: next.state } }, "*");
    }
    const serializedComments = JSON.stringify(next.comments);
    if (serializedComments === lastComments) return;
    lastComments = serializedComments;
    const rows = [];
    const pins = [];
    for (const [id, item] of Object.entries(next.comments)) {
      const label = item.anchor?.quote || item.anchor?.target || "Component region";
      const open = () => {
        anchor = item.anchor;
        commentId = id;
        comment.value = item.text;
        comment.hidden = false;
        comment.focus();
      };
      const row = element("section", "", "canvas-comment-row");
      row.append(button("Edit comment · " + label, open), markdown(item.text));
      rows.push(row);
      if (Number.isFinite(item.anchor?.x) && Number.isFinite(item.anchor?.y)) {
        const pin = button(String(rows.length), open);
        pin.classList.add("canvas-pin");
        pin.setAttribute("aria-label", "Edit comment · " + label);
        pin.style.left = `${100 * item.anchor.x}%`;
        pin.style.top = `${100 * item.anchor.y}%`;
        pins.push(pin);
      }
    }
    comments.replaceChildren(...rows);
    markers.replaceChildren(...pins);
  }

  async function sync() {
    if (working || composing || !stage.isConnected) return;
    working = true;
    try {
      if (!snapshot) {
        const first = await call("canvas.read", {});
        if (!queue.length) draw(first);
        else snapshot = first;
      }
      while (queue.length) {
        const item = queue[0];
        if (item.send) {
          item.revision ??= snapshot.revision;
          persist();
          const receipt = await call("canvas.send", {
            nonce: item.nonce, revision: item.revision, attachments: item.attachments,
          });
          status.textContent = receipt.accepted ? "Accepted" : "No new changes";
        } else {
          if (item.since === undefined) {
            if (item.baseText !== undefined) {
              const current = snapshot.blocks.find((block) => block.id === item.edit.block)?.text;
              if (current !== undefined && current !== item.baseText) {
                const remote = difference(item.baseText, current);
                if (remote.end <= item.edit.start) {
                  const shift = Array.from(remote.text).length - (remote.end - remote.start);
                  item.edit.start += shift;
                  item.edit.end += shift;
                } else if (remote.start < item.edit.end) {
                  throw new Error("This passage changed while your edit was pending. Your draft is still here.");
                }
              }
            }
            item.since = snapshot.revision;
          }
          persist();
          snapshot = await call("canvas.edit", { nonce: item.nonce, since: item.since, edit: item.edit });
        }
        queue.shift();
        persist();
      }
      const next = await call("canvas.read", { since: snapshot.revision });
      if (!queue.length && !composing) draw(next);
    } catch (error) {
      status.textContent = error.code === "offline"
        ? "Pending connection"
        : error.message || "Waiting to reconnect";
    } finally {
      working = false;
    }
  }

  function send(event) {
    if (!event.isTrusted || !snapshot || composing || uploading) return;
    event.preventDefault();
    queue.push({ nonce: crypto.randomUUID(), send: true, attachments: attachment ? [attachment] : [] });
    attachment = null;
    file.value = "";
    persist();
    status.textContent = "Pending delivery";
    void sync();
  }

  const file = element("input");
  file.type = "file";
  file.hidden = true;
  file.onchange = async () => {
    if (!file.files.length) return;
    if (attachment) await invoke("attachment.drop", { upload_id: attachment }, key);
    attachment = null;
    uploading = true;
    try {
      const picked = file.files[0];
      attachment = await stageFile((op, params) => invoke(op, params, key), online, picked, picked.name);
      status.textContent = "Attached: " + picked.name;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      uploading = false;
    }
  };
  controls.append(file, button("Attach file", () => file.click()));
  controls.append(button("Send to Agent", send), button("Annotate component", () => {
    overlay.hidden = !overlay.hidden;
    if (!overlay.hidden) overlay.focus();
  }), status);
  stage.addEventListener("keydown", (event) => {
    if (event.altKey && event.key === "Enter" && !event.repeat) send(event);
  });
  function relative(event, rect) {
    return {
      x: Math.max(0, Math.min(1, (event.clientX - rect.x) / rect.width)),
      y: Math.max(0, Math.min(1, (event.clientY - rect.y) / rect.height)),
    };
  }
  overlay.onpointerdown = (event) => {
    dragStart = relative(event, overlay.getBoundingClientRect());
    overlay.setPointerCapture(event.pointerId);
  };
  overlay.onclick = (event) => {
    const rect = overlay.getBoundingClientRect();
    const point = event.detail ? relative(event, rect) : { x: 0.5, y: 0.5 };
    const start = event.detail && dragStart ? dragStart : point;
    anchor = {
      revision: snapshot?.revision,
      viewport: { width: rect.width, height: rect.height },
      x: Math.min(start.x, point.x),
      y: Math.min(start.y, point.y),
      width: Math.abs(start.x - point.x),
      height: Math.abs(start.y - point.y),
      ...suggestedTarget,
    };
    suggestedTarget = null;
    dragStart = null;
    commentId = crypto.randomUUID();
    comment.value = "";
    comment.hidden = false;
    overlay.hidden = true;
    comment.focus();
  };
  comment.oninput = () => enqueue({ kind: "comment", block: commentId, text: comment.value, value: anchor });
  function updateProse() {
    const edits = snapshot?.blocks.filter((block) => block.target);
    if (edits?.length) frame.contentWindow?.postMessage({ method: "canvas/prose", params: edits }, "*");
  }
  frame.addEventListener("load", updateProse);
  editors.set(frame, {
    refresh: sync,
    shortcut() {
      status.textContent = "Focus the Canvas editor or toolbar to use Alt+Enter.";
    },
    state: () => snapshot?.state,
    componentState(value) {
      const serialized = JSON.stringify(value);
      if (serialized === lastState) return;
      const previous = lastState === undefined ? undefined : JSON.parse(lastState);
      lastState = serialized;
      if (previous && value && !Array.isArray(previous) && !Array.isArray(value)
          && typeof previous === "object" && typeof value === "object"
          && Object.keys(previous).every((key) => Object.hasOwn(value, key))) {
        for (const [key, next] of Object.entries(value)) {
          if (JSON.stringify(previous[key]) !== JSON.stringify(next)) {
            enqueue({ kind: "state", block: "component", path: [key], value: next });
          }
        }
      } else {
        enqueue({ kind: "state", block: "component", value });
      }
    },
    target(value) {
      const loc = value.locator || {};
      suggestedTarget = {
        quote: String(value.text || "").slice(0, 1000),
        target: String(loc.id || loc.heading || loc.css || "").slice(0, 300),
        locator: Object.fromEntries(["id", "heading", "css"].map((key) =>
          [key, String(loc[key] || "").slice(0, 300)])),
      };
    },
  });
  queueMicrotask(() => {
    void sync();
    const timer = setInterval(() => {
      if (stage.isConnected) void sync();
      else clearInterval(timer);
    }, 750);
  });
}

export function canvasOf(frame) {
  return editors.get(frame);
}
