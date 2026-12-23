import {
  Decoration, EditorView, Prec, StateField, WidgetType, ensureSyntaxTree, keymap, syntaxTree,
} from "../vendor/codemirror/core.mjs";
import { artifactMarkdown, htmlRanges } from "./artifact-ranges.js";

class Fragment extends WidgetType {
  constructor(from, html, css, block) {
    super();
    Object.assign(this, { from, html, css, block });
  }
  eq(other) {
    return this.from === other.from && this.html === other.html &&
      this.css === other.css && this.block === other.block;
  }
  toDOM(view) {
    const box = document.createElement(this.block ? "div" : "span");
    box.className = "art-html";
    const frame = document.createElement("iframe");
    frame.title = "HTML preview";
    // Same origin lets the host measure the fragment. No script capability.
    frame.sandbox = "allow-same-origin";
    frame.tabIndex = -1;
    frame.style.cssText = "border:0;pointer-events:none;vertical-align:middle;max-width:100%";
    frame.width = this.block ? "100%" : "1";
    frame.height = "1";
    frame.onload = () => {
      const body = frame.contentDocument?.body;
      if (!body) return;
      const style = body.ownerDocument.createElement("style");
      style.textContent = this.css + "\nbody{margin:0;display:flow-root;" + (this.block ? "" : "width:max-content;") + "}";
      body.before(style);
      if (!this.block) frame.width = body.scrollWidth;
      // Measure again when the pane changes width. A height adjustment
      // alone must not trigger another resize for viewport-relative CSS.
      let width;
      function measure() {
        if (!frame.clientWidth || frame.clientWidth === width) return;
        width = frame.clientWidth;
        frame.style.height = Math.ceil(body.getBoundingClientRect().height) + "px";
        view.requestMeasure();
      }
      measure();
      box.observer?.disconnect();
      box.observer = new ResizeObserver(measure);
      box.observer.observe(frame);
    };
    frame.srcdoc = '<!doctype html><meta http-equiv="Content-Security-Policy" ' +
      'content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:"><body>' + this.html;
    box.append(frame);
    box.onpointerdown = event => {
      event.preventDefault();
      view.dispatch({ selection: { anchor: this.from }, scrollIntoView: true });
      view.focus();
    };
    return box;
  }
  destroy(box) {
    box.firstChild.onload = null;
    box.observer?.disconnect();
  }
}

class Bullet extends WidgetType {
  toDOM() {
    const dot = document.createElement("span");
    dot.className = "art-bullet";
    return dot;
  }
}

class Picture extends WidgetType {
  constructor(from, alt, url) {
    super();
    Object.assign(this, { from, alt, url });
  }
  toDOM(view) {
    const img = document.createElement("img");
    img.alt = this.alt;
    if (URL.canParse(this.url, location.href) && new URL(this.url, location.href).origin === location.origin)
      img.src = this.url;
    img.onpointerdown = event => {
      event.preventDefault();
      view.dispatch({ selection: { anchor: this.from } });
      view.focus();
    };
    return img;
  }
}

const styles = { StrongEmphasis: "strong", Emphasis: "em", Link: "link", InlineCode: "code" };

function decorate(state, ranges, css) {
  const { doc } = state;
  const decorations = [];
  const selected = (from, to) => state.selection.ranges.some(r => r.from <= to && r.to >= from);
  function hide(from, to, widget, block = false) {
    if (to > from) decorations.push(Decoration.replace({ widget, block }).range(from, to));
  }
  function mark(from, to, style) {
    decorations.push(Decoration.mark({ class: "art-" + style }).range(from, to));
  }

  for (const { from, to, fragment, rawBlock } of ranges) {
    if (selected(from, to)) continue;
    const block = doc.lineAt(from).from === from && doc.lineAt(to).to === to;
    // Markdown-it emits HTML blocks verbatim, even inside a blockquote.
    // Reparse only inline Markdown and elements spanning multiple tokens.
    let html = fragment;
    if (!rawBlock) {
      html = block ? artifactMarkdown.render(fragment) : artifactMarkdown.renderInline(fragment);
    }
    hide(from, to, new Fragment(from, html, css, block), block);
  }

  const tree = ensureSyntaxTree(state, doc.length, 50) ?? syntaxTree(state);
  tree.iterate({ enter({ name, node, from, to }) {
    if (ranges.some(r => r.from <= from && to <= r.to)) return false;
    if (name.startsWith("ATXHeading")) mark(from, to, "heading");
    if (name === "HeaderMark" && !selected(from, to)) hide(from, to);
    if (name === "ListMark" && !selected(from, to) && /^[-+*]$/.test(doc.sliceString(from, to)))
      hide(from, to, new Bullet());
    if (name === "Image" && !selected(from, to)) {
      const match = /^!\[([^\]]*)\]\(([^)]+)\)$/.exec(doc.sliceString(from, to));
      if (match) hide(from, to, new Picture(from, match[1], match[2]));
      return false;
    }
    if (!styles[name]) return;
    mark(from, to, styles[name]);
    if (selected(from, to)) return;
    if (name === "Link") {
      const close = node.getChildren("LinkMark")[1];
      if (close) {
        hide(from, from + 1);
        hide(close.from, to);
      }
    } else {
      hide(from, node.firstChild.to);
      hide(node.lastChild.from, to);
    }
  }});
  return Decoration.set(decorations, true);
}

const theme = EditorView.theme({
  ".art-heading": { fontSize: "1.5em", fontWeight: "700" },
  ".art-strong": { fontWeight: "bold" },
  ".art-em": { fontStyle: "italic" },
  ".art-code": { fontFamily: "monospace", background: "#dde7f3" },
  ".art-link": { color: "#12665e", textDecoration: "underline" },
  ".art-bullet": { display: "inline-block", width: "6px", height: "6px", borderRadius: "50%",
    background: "currentColor", verticalAlign: "middle" },
  ".art-html": { cursor: "text" },
  ".cm-content": { fontFamily: "system-ui", fontSize: "16px", lineHeight: "1.6" },
  ".cm-gutters": { display: "none" },
  ".cm-content img": { maxWidth: "100%" },
});

export function livePreview(css) {
  function build(state, ranges = htmlRanges(state.doc.toString())) {
    return { ranges, decorations: decorate(state, ranges, css) };
  }
  const field = StateField.define({
    create: state => build(state),
    update(value, tr) {
      if (tr.docChanged) return build(tr.state);
      return tr.selection ? build(tr.state, value.ranges) : value;
    },
    provide: f => EditorView.decorations.from(f, value => value.decorations),
  });

  // A replaced block can be skipped entirely by native vertical movement.
  const arrows = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].map(key => {
    const forward = key === "ArrowRight" || key === "ArrowDown";
    const vertical = key === "ArrowUp" || key === "ArrowDown";
    function enter(view, extend) {
      const { state } = view;
      const { head, anchor, empty } = state.selection.main;
      if (!extend && !empty) return false;
      const line = state.doc.lineAt(head);
      const near = vertical ? (forward ? line.to : line.from) : head;
      const edge = near + (forward ? 1 : -1);
      const range = state.field(field).ranges.find(r => (forward ? r.from : r.to) === edge);
      if (!range) return false;
      view.dispatch({ selection: { anchor: extend ? anchor : edge, head: edge }, scrollIntoView: true });
      return true;
    }
    return { key, run: view => enter(view, false), shift: view => enter(view, true) };
  });
  return [field, theme, Prec.highest(keymap.of(arrows))];
}
