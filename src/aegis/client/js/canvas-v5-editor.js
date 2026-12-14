import markdownit from "../vendor/markdown-it.mjs";
import { inertDocument, shell, themeDocument } from "./canvas-v5-dom.js";

const md = markdownit({ html: true });
const markdown = "artifact.md";
const encoder = new TextEncoder();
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

function projection(source, prefix, marker) {
  const body = source.slice(prefix);
  const tokens = md.parse(body, {});
  const lines = [prefix, ...Array.from(body.matchAll(/\r\n|\r|\n/g),
    (match) => prefix + match.index + match[0].length)];
  const spans = new Map();
  for (const [index, token] of tokens.entries()) {
    if (!token.map || token.level) continue;
    const start = lines[token.map[0]];
    const end = lines[token.map[1]] ?? source.length;
    const raw = source.slice(start, end);
    if (token.type === "html_block" && /^<figure(?:\s[^<>]*)?>/i.test(raw)) {
      // Only a unique, plain caption inside a simple authored figure. Do not
      // infer offsets from recovered HTML or search globally for displayed text.
      const captions = [...raw.matchAll(/(<figcaption(?:\s[^<>]*)?>)([^<>&\r\n]+)<\/figcaption>/gi)];
      if (captions.length !== 1 || (raw.match(/<figcaption\b/gi) ?? []).length !== 1 ||
          /<(?:script|style|template|textarea|title|xmp|iframe|noscript)\b/i.test(raw)) continue;
      const match = captions[0];
      const at = start + match.index + match[1].length;
      spans.set(index, { start: at, end: at + match[2].length, text: match[2] });
      const open = match.index + match[1].length - 1;
      token.content = raw.slice(0, open) + ` ${marker}="${index}"` + raw.slice(open);
    } else if (["heading_open", "paragraph_open"].includes(token.type)) {
      const line = raw.replace(/(?:\r\n|\r|\n)$/, "");
      const inline = tokens[index + 1];
      if (/[\r\n]/.test(line) || inline?.children?.length !== 1 ||
          inline.children[0].type !== "text" || inline.children[0].content !== inline.content) continue;
      const at = line.indexOf(inline.content);
      if (at < 0 || at !== line.lastIndexOf(inline.content) || !inline.content) continue;
      spans.set(index, { start: start + at, end: start + at + inline.content.length, text: inline.content });
      token.attrSet(marker, String(index));
    }
  }
  return { html: md.renderer.render(tokens, md.options, {}), spans };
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
      this.base = result.revision;
      this.latest = Math.max(this.latest ?? 0, result.published_revision);
      this.original = result.files;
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

  changed(file, text, span) {
    this.draft[file] = text;
    if (file === markdown && !span) this.richChanges = null;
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
      if (file === markdown && this.richChanges?.size) {
        for (const { start: at, end, text: value } of this.richChanges.values()) {
          const previous = old.slice(at, end);
          if (previous === value) continue;
          const delta = difference(previous, value, Infinity, true);
          patches.push(patch(file, old, at + delta.start, at + delta.end, delta.text));
        }
        patches.sort((left, right) => left.start_byte - right.start_byte);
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
      this.richChanges = null;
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
      const { start, end, text } = difference(old, textarea.value, edge);
      this.changed(this.file, old.slice(0, start) + text + old.slice(end));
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
      this.rich = projection(this.draft[markdown], prefix, this.marker);
      inertDocument(doc, this.rich.html, this.draft["artifact.css"], this.replace);
      doc.body.contentEditable = "true";
      doc.body.setAttribute("aria-label", this.label("canvas.editor.edit"));
      doc.addEventListener("keydown", this.shortcut, true);
      let composition;
      doc.addEventListener("compositionstart", () => {
        const selection = doc.getSelection();
        if (!selection.rangeCount) return;
        const range = selection.getRangeAt(0);
        const nodes = [...doc.body.querySelectorAll(`[${this.marker}]`)];
        composition = {
          index: nodes.indexOf(range.startContainer.parentElement),
          start: range.startOffset, end: range.endOffset,
          valid: range.startContainer === range.endContainer,
          children: [...doc.body.childNodes].map((node) => node.cloneNode(true)),
        };
        this.composing = true;
        this.describe();
      });
      doc.addEventListener("compositionend", (event) => {
        if (!composition) return;
        const { index, start, end, valid, children } = composition;
        composition = null;
        this.composing = false;
        doc.body.replaceChildren(...children);
        const node = doc.body.querySelectorAll(`[${this.marker}]`)[index]?.firstChild;
        if (valid && node?.nodeType === 3 && event.data) {
          doc.getSelection().setBaseAndExtent(node, start, node, end);
          this.richInput(doc, {
            cancelable: true, preventDefault() {}, getTargetRanges: () => [],
            inputType: "insertText", data: event.data,
          }, prefix);
        } else this.describe(event.data ? "refused" : undefined);
      });
      doc.addEventListener("beforeinput", (event) => {
        if (!this.composing) this.richInput(doc, event, prefix);
      });
      doc.addEventListener("drop", (event) => { event.preventDefault(); this.describe("refused"); });
    }, { once: true });
    this.surface.append(frame);
  }

  richInput(doc, event, prefix) {
    if (!event.cancelable) return;
    event.preventDefault();
    if (this.saving || this.reading) return;
    const refuse = () => this.describe("refused");
    const selection = doc.getSelection();
    const range = event.getTargetRanges()[0] ?? (selection.rangeCount && selection.getRangeAt(0));
    if (!range) return refuse();
    const node = range.startContainer;
    const element = node.parentElement;
    const index = Number(element?.getAttribute(this.marker) ?? -1);
    const span = this.rich.spans.get(index);
    if (!span || node !== range.endContainer || node.nodeType !== 3 ||
        element.childNodes.length !== 1 || node.data !== span.text) return refuse();
    const { startOffset: start, endOffset: end } = range;
    const type = event.inputType;
    if (!["insertText", "deleteContentBackward", "deleteContentForward", "deleteContent"].includes(type)) return refuse();
    if (start === end && type !== "insertText") return refuse();
    const text = event.data ?? "";
    const boundary = (offset) => !/^[\uDC00-\uDFFF]/.test(node.data.slice(offset));
    if (!boundary(start) || !boundary(end) || /[\r\n]/.test(text)) return refuse();
    const value = node.data.slice(0, start) + text + node.data.slice(end);
    const source = this.draft[markdown];
    const next = source.slice(0, span.start + start) + text + source.slice(span.start + end);
    const updated = projection(next, prefix, this.marker);
    if (updated.spans.get(index)?.text !== value ||
        updated.html !== this.rich.html.replace(
          new RegExp(`(${this.marker}="${index}"[^>]*>)${escapePattern(md.utils.escapeHtml(node.data))}`),
          (_, opening) => opening + md.utils.escapeHtml(value))) {
      // Some HTML text is emitted verbatim rather than escaped by Markdown.
      if (updated.spans.get(index)?.text !== value ||
          updated.html !== this.rich.html.replace(
            new RegExp(`(${this.marker}="${index}"[^>]*>)${escapePattern(node.data)}`),
            (_, opening) => opening + value)) return refuse();
    }
    if (source === this.original[markdown]) this.richChanges = new Map();
    if (this.richChanges) {
      const original = projection(this.original[markdown], prefix, this.marker).spans.get(index);
      if (original) this.richChanges.set(index, { ...original, text: value });
    }
    this.rich = updated;
    node.data = value;
    selection.collapse(node, start + text.length);
    this.changed(markdown, next, span);
  }
}

function escapePattern(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
