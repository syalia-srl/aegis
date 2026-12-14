import { completedMarkup, projectSource } from "./canvas-v5-spans.js";
import { inertDocument, shell, themeDocument } from "./canvas-v5-dom.js";

const markdown = "artifact.md";
const encoder = new TextEncoder();
const escape = (string) => string.replace(/[&<>"]/g, (char) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[char]);
const entity = (char) => `&#${char.charCodeAt(0)};`;
const lf = (text) => text.replace(/\r\n?/g, "\n");

function patch(file, source, start, end, text) {
  return {
    file, start_byte: encoder.encode(source.slice(0, start)).length,
    end_byte: encoder.encode(source.slice(0, end)).length, text,
  };
}

// Compare Unicode code points and keep CRLF indivisible. A textarea exposes
// LF, so add back the exact original spelling of the untouched prefix/suffix.
function difference(old, next, limit = Infinity, exact = false) {
  const comparable = exact ? (text) => text : lf;
  const parts = (text) => text.match(/\r\n|[\s\S]/gu) ?? [];
  const before = parts(old), after = parts(next);
  let first = 0, last = 0, start = 0, visible = 0, tail = 0;
  while (first < Math.min(before.length, after.length) &&
         visible + comparable(before[first]).length <= limit &&
         comparable(before[first]) === comparable(after[first])) {
    visible += comparable(before[first]).length;
    start += before[first++].length;
  }
  while (last < Math.min(before.length, after.length) - first &&
         comparable(before[before.length - last - 1]) === comparable(after[after.length - last - 1])) {
    tail += before[before.length - ++last].length;
  }
  return { start, end: old.length - tail, text: after.slice(first, after.length - last).join("") };
}

// Keep unchanged slices anchored to the acknowledged revision across edits.
function slices(pieces, from, to) {
  const result = [];
  let at = 0;
  for (const piece of pieces) {
    const length = typeof piece === "string" ? piece.length : piece.end - piece.start;
    const start = Math.max(0, from - at), end = Math.min(length, to - at);
    if (start < end) result.push(typeof piece === "string" ? piece.slice(start, end)
      : { start: piece.start + start, end: piece.start + end });
    at += length;
  }
  return result;
}

function sourcePatches(original, pieces) {
  const patches = [];
  let at = 0, text = "";
  for (const piece of [...pieces, { start: original.length, end: original.length }]) {
    if (typeof piece === "string") {
      text += piece;
      continue;
    }
    const previous = original.slice(at, piece.start);
    if (previous !== text) {
      const delta = difference(previous, text, Infinity, true);
      patches.push(patch(markdown, original, at + delta.start, at + delta.end, delta.text));
    }
    at = piece.end;
    text = "";
  }
  return patches;
}

const modes = ["interact", "edit", "source"];
const files = [markdown, "artifact.css", "artifact.js"];

export class CanvasV5Editor {
  constructor({ label, call, mode, requestId, theme, shortcut }) {
    Object.assign(this, { label, call, mode, requestId, theme, shortcut });
    this.marker = "data-span-" + requestId();
    this.toolbar = document.createElement("div");
    this.toolbar.className = "canvas-v5-toolbar";
    this.toolbar.setAttribute("role", "group");
    this.toolbar.setAttribute("aria-label", label("canvas.editor.mode"));
    this.buttons = modes.map((name) => this.button(this.toolbar, name, () => mode(name)));
    this.root = document.createElement("div");
    this.root.className = "canvas-v5-editor";
    this.controls = document.createElement("div");
    this.controls.className = "canvas-v5-toolbar";
    this.status = document.createElement("span");
    this.status.setAttribute("aria-live", "polite");
    this.controls.append(this.status);
    this.saveButton = this.button(this.controls, "save", () => this.save());
    this.refreshButton = this.button(this.controls, "refresh", () => this.read());
    this.undoButton = this.button(this.controls, "undoInterpretation", () => {
      const doc = this.frame?.contentDocument;
      if (doc && this.undo(doc)) doc.body.focus();
    });
    this.sourceButton = this.button(this.controls, "openSource", () => mode("source"));
    this.surface = document.createElement("div");
    this.root.append(this.controls, this.surface);
    this.file = markdown;
    this.show("interact");
  }

  button(parent, name, action) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn";
    button.textContent = this.label("canvas.editor." + name);
    button.addEventListener("click", (event) => {
      if (event.isTrusted) action();
    });
    parent.append(button);
    return button;
  }

  show(mode) {
    this.active = mode;
    this.typing = null;
    this.buttons.forEach((button, index) => button.setAttribute("aria-pressed", modes[index] === mode));
    this.root.hidden = mode === "interact";
    if (mode === "interact") return;
    this.render();
    if (!this.base) this.read();
  }

  setTheme(vars) {
    if (this.frame?.contentDocument?.documentElement) themeDocument(this.frame.contentDocument, vars);
  }

  published(revision) {
    this.latest = Math.max(this.latest ?? 0, revision);
    this.describe();
  }

  describe(message) {
    if (message !== undefined) this.message = message;
    const base = this.base ? this.label("canvas.editor.base", { revision: this.base }) : "";
    const update = this.latest > this.base ? this.label("canvas.editor.newer") : "";
    this.status.textContent = [base, this.message && this.label("canvas.editor." + this.message), update]
      .filter(Boolean).join(" · ");
    this.saveButton.disabled = !this.dirty || this.saving || this.reading || this.composing;
    this.refreshButton.disabled = this.dirty || this.saving || this.reading || this.composing;
    this.undoButton.hidden = this.active !== "edit" || !this.conversion;
    this.undoButton.disabled = !this.canUndo();
    this.sourceButton.hidden = this.active !== "edit" || this.message !== "refused";
  }

  async read(revision) {
    if (this.reading || this.dirty || this.composing) return;
    this.reading = true;
    const selection = this.textarea && [this.textarea.selectionStart, this.textarea.selectionEnd];
    this.describe("loading");
    try {
      const result = await this.call("source_read", revision ? { revision } : {});
      const merged = files.some((file) => result.files[file] !== this.draft?.[file]);
      if (!revision || merged) {
        this.conversion = null;
        this.blockCaret = undefined;
      }
      this.typing = null;
      this.base = result.revision;
      this.latest = Math.max(this.latest ?? 0, result.published_revision);
      this.original = result.files;
      this.pieces = [{ start: 0, end: result.files[markdown].length }];
      this.draft = { ...result.files };
      const header = encoder.encode(result.files[markdown]).subarray(0, result.presentation.start_byte);
      this.prefix = new TextDecoder("utf-8", { ignoreBOM: true }).decode(header).length;
      this.replace = result.presentation.styles === "replace";
      this.describe(revision ? "saved" : "");
      if (!revision || merged || this.active === "edit" && !this.frame?.isConnected) this.render();
      else if (this.active === "source" && selection && this.textarea) {
        this.textarea.value = this.draft[this.file];
        this.textarea.setSelectionRange(...selection);
      }
    } catch { this.describe("readError"); }
    finally { this.reading = false; this.describe(); }
  }

  change(file, { start, end, text }) {
    this.conversion = null;
    this.typing = null;
    this.blockCaret = undefined;
    const source = this.draft[file];
    if (file === markdown) {
      this.pieces = [...slices(this.pieces, 0, start), text, ...slices(this.pieces, end, source.length)];
    }
    this.draft[file] = source.slice(0, start) + text + source.slice(end);
    this.dirty = files.some((name) => this.draft[name] !== this.original[name]);
    this.proposal = null;
    this.describe(this.dirty ? "pending" : "");
  }

  async save() {
    if (this.saveButton.disabled) return;
    const patches = [];
    for (const file of files) {
      const old = this.original[file], next = this.draft[file];
      if (old === next) continue;
      if (file === markdown) {
        patches.push(...sourcePatches(old, this.pieces));
      } else {
        const { start, end, text } = difference(old, next, Infinity, true);
        patches.push(patch(file, old, start, end, text));
      }
    }
    const proposal = this.proposal ??= { base: this.base, request_id: this.requestId(), patches };
    this.saving = true;
    this.lockInput(true);
    this.describe("pending");
    try {
      const result = await this.call("source_edit", proposal);
      if (result.status !== "ok") {
        this.latest = Math.max(this.latest ?? 0, result.current ?? 0);
        this.describe("rejected");
        return;
      }
      this.dirty = false;
      this.proposal = null;
      await this.read(result.revision);
      // Source-read can fail after commit; the acknowledged revision remains
      // visible as pending refresh until its exact snapshot is available.
      if (this.base !== result.revision) {
        this.original = null;
        this.surface.replaceChildren();
      }
    } catch { this.describe("unconfirmed"); }
    finally {
      this.saving = false;
      this.lockInput(!this.original);
      this.describe();
    }
  }

  lockInput(locked) {
    if (this.textarea) this.textarea.readOnly = locked;
  }

  render() {
    this.surface.replaceChildren();
    this.textarea = null;
    this.frame = null;
    this.describe();
    if (!this.original || this.active === "interact") return;
    if (this.active === "source") this.renderSource();
    else this.renderRich();
  }

  renderSource() {
    const select = document.createElement("select");
    select.setAttribute("aria-label", this.label("canvas.editor.file"));
    for (const file of files) select.add(new Option(file, file));
    select.value = this.file;
    const textarea = this.textarea = document.createElement("textarea");
    textarea.setAttribute("aria-label", this.file);
    textarea.spellcheck = false;
    textarea.value = this.draft[this.file];
    this.lockInput(this.saving);
    select.addEventListener("change", () => {
      this.file = select.value;
      textarea.value = this.draft[this.file];
      textarea.setAttribute("aria-label", this.file);
    });
    textarea.addEventListener("compositionstart", () => {
      this.composing = true;
      select.disabled = true;
      this.describe();
    });
    textarea.addEventListener("compositionend", () => {
      this.composing = false;
      select.disabled = false;
      this.describe();
    });
    let edge = Infinity;
    textarea.addEventListener("beforeinput", (event) => {
      edge = textarea.selectionStart;
      if (event.inputType === "deleteContentBackward" && edge === textarea.selectionEnd) {
        edge = Math.max(0, edge - 1);
      }
    });
    textarea.addEventListener("input", () => {
      const old = this.draft[this.file];
      if (lf(old) === textarea.value) return;
      this.change(this.file, difference(old, textarea.value, edge));
      edge = Infinity;
    });
    this.surface.append(select, textarea);
  }

  renderRich() {
    const frame = this.frame = document.createElement("iframe");
    frame.title = this.label("canvas.editor.edit");
    frame.dataset.canvasEditor = this.replace ? "replace" : "extend";
    frame.setAttribute("sandbox", "allow-same-origin");
    frame.srcdoc = shell.replace("img-src blob:; font-src blob:;", "img-src 'none'; font-src 'none';");
    frame.addEventListener("load", () => {
      if (this.frame !== frame || !frame.isConnected) return;
      const doc = frame.contentDocument;
      themeDocument(doc, this.theme());
      const prefix = this.draft[markdown].slice(0, this.prefix) === this.original[markdown].slice(0, this.prefix)
        ? this.prefix : this.draft[markdown].length;
      const caretStyle = doc.createElement("style");
      caretStyle.textContent = ":where([" + this.marker + "-prose]) { white-space: break-spaces; }";
      doc.head.append(caretStyle);
      const rich = this.project(doc, this.draft[markdown], prefix, true);
      this.install(doc, rich);
      doc.body.contentEditable = "true";
      doc.body.setAttribute("aria-label", this.label("canvas.editor.edit"));
      doc.addEventListener("keydown", this.shortcut, true);
      doc.addEventListener("keydown", (event) => {
        if (event.isTrusted && !event.defaultPrevented && !event.isComposing &&
            !event.altKey && !event.shiftKey && (event.ctrlKey || event.metaKey) &&
            event.key.toLowerCase() === "z" && this.undo(doc, prefix)) event.preventDefault();
      });
      let composition;
      doc.addEventListener("compositionstart", () => {
        if (this.saving || this.reading) return;
        this.typing = null;
        const selection = doc.getSelection();
        if (!selection.rangeCount) return;
        const range = selection.getRangeAt(0);
        composition = {
          start: this.point(range.startContainer, range.startOffset),
          end: this.point(range.endContainer, range.endOffset),
        };
        this.composing = true;
        this.describe();
      });
      doc.addEventListener("compositionend", (event) => {
        if (!composition) return;
        const { start, end } = composition;
        composition = null;
        this.composing = false;
        this.install(doc, this.project(doc, this.draft[markdown], prefix), start?.at, end?.at);
        const selection = doc.getSelection();
        if (event.data && start && end && selection.rangeCount) {
          const range = selection.getRangeAt(0);
          this.edit(doc, prefix, "insertText", event.data,
            this.point(range.startContainer, range.startOffset),
            this.point(range.endContainer, range.endOffset));
        } else this.describe(event.data ? "refused" : undefined);
      });
      doc.addEventListener("beforeinput", (event) => {
        if (!this.composing) this.richInput(doc, event, prefix);
      });
      doc.addEventListener("drop", (event) => { event.preventDefault(); this.describe("refused"); });
    }, { once: true });
    this.surface.append(frame);
  }

  project(doc, source, prefix, initial = false, blockCaret = this.blockCaret) {
    const rich = projectSource(source, prefix, this.marker, blockCaret);
    rich.nodes = new WeakMap();
    rich.body = inertDocument(doc, rich.html, this.draft["artifact.css"], this.replace, (marker, node) => {
      if (!marker.startsWith(this.marker + ":")) return;
      const span = rich.spans[Number(marker.slice(this.marker.length + 1))];
      if (!span || span.text !== node.data || node.parentElement?.closest("[inert]")) return;
      span.node = node;
      rich.nodes.set(node, span);
    }, initial);
    for (const node of rich.body.querySelectorAll(`[${this.marker}]`)) {
      const span = rich.spans[Number(node.getAttribute(this.marker))];
      if (!span?.blank && !span?.edge) continue;
      node.removeAttribute(this.marker);
      span.node = node;
      if (span.edge) {
        span.node = doc.createTextNode("");
        node.replaceWith(span.node);
      }
      rich.nodes.set(span.node, span);
    }
    return rich;
  }

  install(doc, rich, at, end = at) {
    const win = doc.defaultView;
    const scroll = [win.scrollX, win.scrollY];
    doc.body.replaceChildren(rich.body);
    this.rich = rich;
    const start = this.locate(rich, at), finish = this.locate(rich, end);
    if (start && finish) doc.getSelection().setBaseAndExtent(...start, ...finish);
    win.scrollTo(...scroll);
  }

  locate(rich, at) {
    for (const span of rich.spans) {
      const offset = span.offsets.indexOf(at);
      if (offset >= 0 && span.node && !span.node.parentElement?.closest("[inert]")) return [span.node, offset];
    }
  }

  point(node, offset) {
    let span = this.rich.nodes.get(node);
    if (!span && node === this.frame?.contentDocument.body && node.children.length === 1) {
      span = this.rich.nodes.get(node.firstElementChild);
      if (span?.blank) offset = 0;
    }
    if (!span && node.nodeType === 1) {
      // Chromium may place a caret before or after a child at inline edges.
      const following = node.childNodes[offset];
      const previous = node.childNodes[offset - 1];
      span = this.rich.nodes.get(following) ?? this.rich.nodes.get(previous);
      offset = this.rich.nodes.has(following) ? 0 : span?.text.length;
    }
    const at = span?.offsets[offset];
    if (at !== undefined && !span.node.parentElement?.closest("[inert]")) return { at, span, offset };
  }

  richInput(doc, event, prefix) {
    if (!event.isTrusted || !event.cancelable) return;
    if (event.inputType === "historyUndo") {
      if (this.undo(doc, prefix)) event.preventDefault();
      return;
    }
    event.preventDefault();
    if (this.saving || this.reading) return;
    const selection = doc.getSelection();
    if (!selection.rangeCount) return;
    const live = selection.getRangeAt(0);
    const target = event.getTargetRanges()[0] ?? live;
    const point = (range, edge) => this.point(range[edge + "Container"], range[edge + "Offset"]);
    const deletion = /^deleteContent(?:Backward|Forward)$/.test(event.inputType);
    // Browser deletion ranges can cross block boundaries. Use the live caret
    // to distinguish that gesture from an explicit mixed selection.
    const caret = point(live, "start");
    let start = point(target, "start"), end = point(target, "end");
    if (deletion && live.collapsed && caret && start?.span.paragraph !== end?.span.paragraph) {
      start = end = caret;
    }
    if (event.inputType === "insertText" && live.collapsed && (caret?.span.edge || caret?.span.blank)) start = end = caret;
    this.edit(doc, prefix, event.inputType, event.data ?? "", start, end, live.collapsed,
      event.inputType === "insertText" && live.collapsed && !event.isComposing);
  }

  edit(doc, prefix, type, value, start, end, collapsed = false, typed = false) {
    const run = this.typing;
    this.typing = null;
    const refuse = () => this.describe("refused");
    if (!start || !end || this.saving || this.reading) return refuse();
    const source = this.draft[markdown];
    const span = start.span;
    const paragraph = span.paragraph;
    const backward = type === "deleteContentBackward";
    const deletion = backward || type === "deleteContentForward" || type === "deleteContent";
    const enter = type === "insertParagraph";
    if (!deletion && !enter && type !== "insertText" || /[\r\n\0]/.test(value)) return refuse();
    let from = start.at, to = end.at, text = value, caret;
    let structural = false;
    if (span.blank && start.span === end.span) {
      if (deletion || enter && span.blank.block) return;
      const { before, after } = span.blank;
      text = before + (enter ? "\n\n" : value) + after;
      caret = from + before.length + (enter ? 2 : value.length);
      structural = true;
    } else if (deletion && collapsed && start.at === end.at && paragraph?.ordinary) {
      const index = this.rich.paragraphs.indexOf(paragraph);
      const neighbor = this.rich.paragraphs[index + (backward ? -1 : 1)];
      if (!neighbor?.ordinary || (backward ? from !== paragraph.start : from !== paragraph.end)) return;
      from = backward ? neighbor.end : paragraph.end;
      to = backward ? paragraph.start : neighbor.start;
      if (!/^(?:\r\n|\r|\n)[ \t\r\n]*$/.test(source.slice(from, to))) return refuse();
      structural = true;
    } else if (enter && paragraph?.ordinary && paragraph === end.span.paragraph &&
               span.node.parentElement?.localName === "p" && end.span.node.parentElement?.localName === "p" &&
               (span === end.span || from === to)) {
      text = "\n\n";
      structural = true;
    } else {
      if (span !== end.span || enter) return refuse();
      if (deletion && from === to) return;
      if (span.html) text = value.replace(/[&<>]/g, (char) => `&#${char.charCodeAt(0)};`);
      if (paragraph?.ordinary && from === paragraph.start && to === paragraph.end && !text) structural = true;
    }
    const blockCaret = () => {
      if (span.blank?.block || this.blockCaret === undefined) return null;
      return this.blockCaret < to ? this.blockCaret : this.blockCaret + text.length - (to - from);
    };
    const project = () => this.project(doc, source.slice(0, from) + text + source.slice(to),
      prefix, false, blockCaret());
    let rich = project();
    caret ??= from + text.length;
    const index = this.rich.spans.indexOf(span);
    const expected = span.text.slice(0, start.offset) + value + span.text.slice(end.offset);
    const marker = `<!--${this.marker}:${index}-->`;
    const previous = span.edge ? `<span ${this.marker}="${index}"></span>` : marker + escape(span.text);
    const unchangedMarkup = this.rich.html.replace(previous, () => marker + escape(expected));
    const validText = () => rich.spans[index]?.text === expected && rich.spans[index].node &&
      rich.html === unchangedMarkup;
    const typing = typed && from === to && !span.html && !span.node.parentElement?.closest("code, pre")
      ? ((run?.node === span.node && run.end === from ? run.text : "") + value) : "";
    if (!structural && typing && this.complete(doc, prefix, span, start.offset, typing, from, value, previous)) return;
    const literal = (input) => input.replace(/[ -/:-@[-`{-~]/g, entity);
    const atCaret = () => this.locate(rich, caret);
    const validBlank = () => {
      const position = atCaret();
      const next = position && rich.nodes.get(position[0]);
      return next?.paragraph?.ordinary && next.text.slice(0, position[1]).endsWith(value);
    };
    const validInsertion = () => span.blank ? validBlank() : atCaret() && (structural || validText());
    if (!deletion && !enter && !span.html && (!validInsertion() || typing && value.includes("<"))) {
      const replacement = literal(value);
      if (replacement !== value) {
        const { before = "", after = "" } = span.blank ?? {};
        text = before + replacement + after;
        caret = from + before.length + replacement.length;
        rich = project();
      }
    }
    const position = atCaret();
    if (!position || structural && rich.nodes.get(position[0])?.paragraph?.ordinary === false ||
        span.blank && !enter && !validBlank()) return refuse();
    if (!structural) {
      if (!validText()) return refuse();
      const nodes = new WeakMap();
      for (const [at, nextSpan] of rich.spans.entries()) {
        nextSpan.node = this.rich.spans[at].node;
        if (nextSpan.node) nodes.set(nextSpan.node, nextSpan);
      }
      rich.nodes = nodes;
      this.rich = rich;
      if (span.html && / $/.test(expected)) span.node.parentElement?.setAttribute(this.marker + "-prose", "");
      span.node.data = expected;
      doc.getSelection().collapse(...this.locate(rich, caret));
    } else this.install(doc, rich, caret);
    const nextBlockCaret = blockCaret();
    this.change(markdown, { start: from, end: to, text });
    this.blockCaret = nextBlockCaret ?? undefined;
    if (typing) this.typing = { node: this.locate(rich, caret)[0], end: caret, text: typing };
  }

  // Check the whole projection for incidental parsing changes outside the
  // intended fragment. Source coordinates still come from the original run.
  projectionMarkup(html) {
    return html.replace(new RegExp(`<!--${this.marker}:\\d+-->| ${this.marker}-prose=""|<span ${this.marker}="\\d+"></span>`, "g"), "");
  }

  blockMarkup(doc, html) {
    const template = doc.createElement("template");
    const blank = new RegExp(`<p ${this.marker}="\\d+"><br></p>`, "g");
    template.innerHTML = this.projectionMarkup(html.replace(blank, ""));
    return Array.from(template.content.childNodes)
      .filter((node) => node.nodeType !== 3 || node.data.trim())
      .map((node) => node.nodeType === 1 ? node.outerHTML : node.nodeType + ":" + node.data)
      .join("\0");
  }

  complete(doc, prefix, span, offset, typing, end, value, previous) {
    const fragment = completedMarkup(doc, typing);
    if (!fragment) return false;
    const left = offset - (fragment.raw.length - value.length);
    if (left < 0 || !fragment.raw.endsWith(value) ||
        span.text.slice(left, offset) + value !== fragment.raw) return false;
    const start = span.offsets[left];
    if (start === undefined) return false;
    const source = this.draft[markdown];
    const replacement = escape(span.text.slice(0, left)) + fragment.html + escape(span.text.slice(offset));
    const caret = start + fragment.raw.length;
    const rich = this.project(doc, source.slice(0, start) + fragment.raw + source.slice(end),
      prefix, false, fragment.block ? caret : null);
    let expected = this.rich.html.replace(previous, () => replacement);
    if (fragment.block) {
      if (!span.paragraph?.ordinary || start !== span.paragraph.start || end !== span.paragraph.end) return false;
      const paragraph = `<p ${this.marker}-prose="">${previous}</p>`;
      if (!this.rich.html.includes(paragraph)) return false;
      expected = this.rich.html.replace(paragraph, () => fragment.html);
      if (this.blockMarkup(doc, rich.html) !== this.blockMarkup(doc, expected)) return false;
    } else if (this.projectionMarkup(rich.html) !== this.projectionMarkup(expected)) return false;
    if (!this.locate(rich, caret)) return false;
    const literalMarkup = this.projectionMarkup(this.rich.html.replace(previous, () =>
      escape(span.text.slice(0, offset) + value + span.text.slice(offset))));
    this.install(doc, rich, caret);
    this.change(markdown, { start, end, text: fragment.raw });
    if (fragment.block) this.blockCaret = caret;
    this.conversion = { start, end: caret, raw: fragment.raw, kind: fragment.kind, prefix, literalMarkup };
    this.describe();
    return true;
  }

  canUndo() {
    return !!this.conversion && !this.saving && !this.reading && !this.composing &&
      this.latest <= this.base;
  }

  undo(doc, prefix = this.conversion?.prefix) {
    if (!this.canUndo() || !this.rich || doc !== this.frame?.contentDocument) return false;
    const { start, end, raw, kind, literalMarkup } = this.conversion;
    const source = this.draft[markdown];
    if (source.slice(start, end) !== raw) return false;
    const project = (text) => this.project(doc, source.slice(0, start) + text + source.slice(end), prefix, false, null);
    let text = kind === "html" ? raw.replace(/[&<>]/g, escape) : raw.replace(/[*_~]/g, entity);
    let rich = project(text);
    if (this.projectionMarkup(rich.html) !== literalMarkup) {
      // Markup inside a fragment can also be significant in the surrounding
      // Markdown after the tags are escaped.
      text = raw.replace(/[!-\/:-@[-`{-~]/g, (char) => /[&<>]/.test(char) ? escape(char) : entity(char));
      rich = project(text);
    }
    const caret = start + text.length;
    const position = this.locate(rich, caret);
    const span = position && rich.nodes.get(position[0]);
    if (!span?.text.slice(0, position[1]).endsWith(raw) || this.projectionMarkup(rich.html) !== literalMarkup) {
      this.describe("refused");
      return false;
    }
    this.install(doc, rich, caret);
    this.change(markdown, { start, end, text });
    return true;
  }
}
