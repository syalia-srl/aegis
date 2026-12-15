import markdownit from "../vendor/markdown-it.mjs";

const markdown = markdownit({ html: true });
const html = new Set("a abbr address article aside audio b bdi bdo blockquote br button canvas caption cite code col colgroup data datalist dd del details dfn dialog div dl dt em fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 header hgroup hr i img input ins kbd label legend li main mark meter nav ol optgroup option output p picture pre progress q rp rt ruby s samp section select small span strong sub summary sup table tbody td textarea tfoot th thead time tr u ul var video wbr".split(" "));
const svg = new Set("svg g defs symbol use image path rect circle ellipse line polyline polygon text tspan textPath title desc clipPath mask pattern marker linearGradient radialGradient stop filter feBlend feColorMatrix feComponentTransfer feComposite feFlood feImage feGaussianBlur feMerge feMergeNode feOffset".split(" "));
const svgNS = "http://www.w3.org/2000/svg";
const denied = /^(on|xmlns)|^(is|href|xlink:href|src|srcset|srcdoc|poster|ping|action|formaction|target|download|background|autofocus|accesskey|autoplay|attributionsrc|cite|manifest|data|codebase|archive|integrity|nonce|crossorigin|referrerpolicy)$/i;
const properties = new Set("textContent id className value valueAsNumber checked disabled selected selectedIndex name type min max step placeholder hidden open tabIndex title width height clientWidth clientHeight offsetWidth offsetHeight scrollWidth scrollHeight scrollTop scrollLeft".split(" "));
const eventNames = new Set("click dblclick input change submit reset focus blur focusin focusout keydown keyup pointerdown pointerup pointermove pointercancel pointerenter pointerleave mousedown mouseup mousemove mouseenter mouseleave touchstart touchend touchmove touchcancel wheel scroll".split(" "));
const drawing = new Set("beginPath closePath moveTo lineTo bezierCurveTo quadraticCurveTo arc arcTo ellipse rect roundRect fill stroke clip fillRect strokeRect clearRect fillText strokeText save restore rotate scale translate transform setTransform resetTransform setLineDash".split(" "));
const paint = new Set("fillStyle strokeStyle font lineWidth lineCap lineJoin miterLimit lineDashOffset textAlign textBaseline globalAlpha globalCompositeOperation shadowColor shadowBlur shadowOffsetX shadowOffsetY".split(" "));

// The trusted host can inspect this document. The document cannot execute
// native scripts or submit forms. CSP independently denies resource loads.
export const shell = `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy"
content="default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src blob:; font-src blob:; base-uri 'none'; form-action 'none'"><body></body>`;

const defaults = `
html { color: var(--ink, #222); background: var(--bg, white); }
body { margin: 0; padding: 1rem; color: var(--ink, #222); font: 16px/1.55 system-ui, sans-serif; overflow-wrap: anywhere; }
h1, h2, h3 { line-height: 1.2; }
p { margin: .75em 0; }
pre { overflow: auto; padding: .75em; }
img, svg, canvas { max-width: 100%; }
table { border-collapse: collapse; }
td, th { border: 1px solid currentColor; padding: .25em .5em; }
`;

function allowed(ns, tag) {
  return ns === svgNS ? svg.has(tag) : ns === "http://www.w3.org/1999/xhtml" && html.has(tag);
}

// Only the projected document can contain authored HTML and SVG.
function createDocumentElement(doc, ns, tag) {
  if (doc === document || !allowed(ns, tag)) throw Error("Unsupported Canvas element");
  return doc.createElementNS(ns, tag);
}

function resourceAttribute(node, name) {
  if (name === "style") return true;
  if (node.namespaceURI === svgNS) {
    if (["image", "feImage"].includes(node.localName) && /^(href|xlink:href)$/.test(name)) return true;
    return /^(fill|stroke|clip-path|mask|filter|marker(?:-start|-mid|-end)?|cursor)$/.test(name);
  }
  return node.localName === "img" && name === "src" ||
    ["img", "source"].includes(node.localName) && name === "srcset" ||
    node.localName === "video" && name === "poster";
}

function attribute(node, name, value, resources) {
  if (resourceAttribute(node, name)) {
    resources.set(node, name, value);
  } else if (node.namespaceURI === svgNS && /^(href|xlink:href)$/.test(name) && /^#[\w.-]+$/.test(value)) {
    if (name === "href") node.setAttribute(name, value);
    else node.setAttributeNS("http://www.w3.org/1999/xlink", name, value);
  } else if (!denied.test(name)) {
    if (node.localName === "canvas" && /^(width|height)$/i.test(name)) value = canvasDimension(value);
    if (node.localName === "input" && name.toLowerCase() === "type" && value.toLowerCase() === "file") return;
    node.setAttribute(name, value);
  }
}

const canvasDimension = (value) => String(Math.max(0, Math.min(2048, Number(value) || 0)));

function templateNodes(doc, source) {
  const template = doc.createElement("template");
  template.innerHTML = source;
  return Array.from(template.content.childNodes);
}

function fragment(doc, source, resources, authored, identifyText) {
  const children = typeof source === "string" ? templateNodes(doc, source) : source;
  const clean = doc.createDocumentFragment();
  let remaining = 12000;
  function append(children, target, depth) {
    if (depth > 64) return;
    let marker;
    for (const child of children) {
      if (--remaining < 0) throw Error("Canvas document node limit exceeded");
      if (child.nodeType === 3) {
        const node = doc.createTextNode(child.data);
        target.append(node);
        if (marker !== undefined) identifyText(marker, node);
      }
      marker = child.nodeType === 8 && identifyText ? child.data : undefined;
      if (child.nodeType !== 1) continue;
      const { namespaceURI: ns, localName: tag } = child;
      if (tag === "style" || ns === "http://www.w3.org/1999/xhtml" &&
        tag === "link" && child.rel.toLowerCase().split(/\s+/).includes("stylesheet")) {
        const style = doc.createElement("style");
        if (child.hasAttribute("media")) style.media = child.media;
        resources.set(style, tag === "link" ? "stylesheet" : "css",
          tag === "link" ? child.getAttribute("href") : child.textContent);
        target.append(style);
      } else if (allowed(ns, tag)) {
        const node = createDocumentElement(doc, ns, tag);
        for (const attr of child.attributes) attribute(node, attr.name, attr.value, resources);
        append(child.childNodes, node, depth + 1);
        target.append(node);
        if (depth === 0) authored?.set(child, node);
      }
    }
  }
  append(children, clean, 0);
  return clean;
}

function plainProse(node) {
  return node.nodeType === 1 && /^(p|h[1-6])$/.test(node.localName) &&
    !node.attributes.length && node.childNodes.length === 1 && node.firstChild.nodeType === 3;
}

function sourceSignature(node) {
  return node.nodeType === 1 ? node.outerHTML : [node.nodeType, node.data].join(":");
}

// Edit receives only authored markup. The shell blocks all network access,
// while this projection omits URL attributes and every active element.
export function inertDocument(doc, markup, css, replace, identifyText, installStyles) {
  const localStyles = {
    set(node, name, value) {
      if (name === "css") node.textContent = value;
      if (name === "style") node.setAttribute("style", value);
    },
  };
  for (const text of installStyles ? (replace ? [css] : [defaults, css]) : []) {
    const sheet = doc.createElement("style");
    sheet.textContent = text;
    doc.head.append(sheet);
  }
  const body = fragment(doc, markup, localStyles, undefined, identifyText);
  for (const control of body.querySelectorAll("input, button, select, textarea, audio, video, summary")) {
    control.inert = true;
  }
  return body;
}

export function inertMarkdown(doc, source) {
  return inertDocument(doc, markdown.render(source), "", false);
}

export function project(doc, source, css, replace, resources, signal) {
  const style = (text) => {
    const node = doc.createElement("style");
    resources.set(node, "css", text);
    doc.head.append(node);
    return node;
  };
  if (!replace) style(defaults);
  const authored = new WeakMap();
  let projected = templateNodes(doc, markdown.render(source));
  doc.body.append(fragment(doc, projected, resources, authored));
  // Capture exact Text identities before QuickJS can touch the document.
  const text = projected.map((node) => plainProse(node) ? authored.get(node)?.firstChild : null);
  const sheet = style(css);
  const moved = new WeakSet();
  function recordMoves(records) {
    for (const record of records) {
      for (const node of record.removedNodes) moved.add(node);
    }
  }
  const observer = new MutationObserver(recordMoves);
  observer.observe(doc.body, { childList: true });
  signal.addEventListener("abort", () => observer.disconnect(), { once: true });
  let composing = false;
  doc.addEventListener("compositionstart", () => { composing = true; }, { capture: true, signal });
  doc.addEventListener("compositionend", () => { composing = false; }, { capture: true, signal });

  function adopt(markup, css) {
    if (composing) return false;
    if (markup !== null) {
      const next = templateNodes(doc, markdown.render(markup));
      if (next.length !== projected.length) return false;
      const changes = [];
      recordMoves(observer.takeRecords());
      const selection = doc.getSelection();
      for (let index = 0; index < next.length; index++) {
        const old = projected[index], updated = next[index];
        if (sourceSignature(old) === sourceSignature(updated)) continue;
        const live = text[index];
        const parent = live?.parentNode;
        if (!plainProse(old) || !plainProse(updated) || old.localName !== updated.localName ||
            parent?.parentNode !== doc.body || moved.has(parent) || parent.localName !== old.localName ||
            !plainProse(parent) || live.data !== old.firstChild.data ||
            (selection?.rangeCount && selection.getRangeAt(0).intersectsNode(live))) return false;
        changes.push([live, updated.firstChild.data]);
      }
      const win = doc.defaultView;
      const scroll = [win.scrollX, win.scrollY];
      for (const [node, value] of changes) node.data = value;
      projected = next;
      if (win.scrollX !== scroll[0] || win.scrollY !== scroll[1]) win.scrollTo(...scroll);
    }
    if (css !== null) resources.set(sheet, "css", css);
    return true;
  }
  return adopt;
}

export function themeDocument(doc, vars) {
  for (const [key, value] of Object.entries(vars)) {
    if (key.startsWith("--")) doc.documentElement.style.setProperty(key, value);
  }
}

// Chromium renders fallback content when the frame disables scripting. Use the
// actual backing bitmap as replaced content on the same element. Encode at most
// once per animation frame and keep only one encode in flight per canvas.
function bitmapProjection(node, resources, signal) {
  let frame = null;
  let encoding = false;
  let dirty = false;
  let sizeVersion = 0;
  let width = node.width;
  let height = node.height;
  let url;
  function show(next) {
    resources.bitmap(node, next);
    if (url) URL.revokeObjectURL(url);
    url = next;
  }
  function schedule() {
    if (frame !== null || encoding || signal.aborted) return;
    frame = requestAnimationFrame(() => {
      frame = null;
      dirty = false;
      if (!width || !height) {
        show(undefined);
        return;
      }
      const captured = sizeVersion;
      encoding = true;
      node.toBlob((blob) => {
        encoding = false;
        if (signal.aborted) return;
        if (captured === sizeVersion && blob) show(URL.createObjectURL(blob));
        if (dirty) schedule();
      });
    });
  }
  signal.addEventListener("abort", () => {
    if (frame !== null) cancelAnimationFrame(frame);
    show(undefined);
  }, { once: true });
  return () => {
    if (node.width !== width || node.height !== height) {
      width = node.width;
      height = node.height;
      sizeVersion++;
      show(undefined);
    }
    dirty = true;
    schedule();
  };
}

export function domBridge(doc, dispatch, signal, resources, generated) {
  const viewport = doc.defaultView;
  const nodes = [null, doc.body];
  const ids = new WeakMap([[doc.body, 1]]);
  const contexts = new WeakMap();
  const bitmaps = new WeakMap();
  const authored = doc.createElement("div").style;
  let contextCount = 0;
  const listeners = new Map();
  function identify(node) {
    if (!node) return null;
    if (!ids.has(node)) {
      if (nodes.length >= 8192) throw Error("Canvas node limit exceeded");
      ids.set(node, nodes.push(node) - 1);
    }
    return ids.get(node);
  }
  function within(node) {
    return node && (doc.body.contains(node) || ids.has(node) && !node.isConnected);
  }
  const lookup = (node) => within(node) ? identify(node) : null;
  const many = (list) => Array.from(list, lookup).filter((id) => id !== null);
  doc.addEventListener("submit", (event) => event.preventDefault(), { capture: true, signal });
  doc.addEventListener("click", (event) => {
    if (event.target.closest?.("a")) event.preventDefault();
  }, { capture: true, signal });

  return (op, id, ...args) => {
    const node = nodes[id];
    if (!within(node)) throw Error("Unknown Canvas node");
    const [a, b, c] = args;
    switch (op) {
      case "query": return lookup(node.querySelector(a));
      case "queryAll": return many(node.querySelectorAll(a));
      case "byId": return lookup(doc.getElementById(a));
      case "closest": return lookup(node.closest(a));
      case "matches": return node.matches(a);
      case "children": return many(node[b ? "childNodes" : "children"] ?? []);
      case "relative": return lookup(node[a === "parent" ? "parentNode" : a === "first" ? "firstChild" : "nextSibling"]);
      case "create": return identify(createDocumentElement(doc, a, b));
      case "textNode": return identify(doc.createTextNode(a));
      case "append":
      case "insert": {
        if (!within(nodes[a]) || nodes[a] === doc.body) throw Error("Invalid child");
        if (op === "insert" && !within(nodes[b])) throw Error("Invalid reference node");
        node.insertBefore(nodes[a], op === "append" ? null : nodes[b]);
        return a;
      }
      case "remove": if (node !== doc.body) node.remove(); return;
      case "html": if (b) node.replaceChildren(fragment(doc, a, resources)); else return node.innerHTML;
        return;
      case "attr": {
        const name = node.namespaceURI === svgNS ? a : a.toLowerCase();
        if (b === undefined) {
          const value = resources.get(node, name);
          return value === undefined ? node.getAttribute(a) : value;
        }
        attribute(node, name, b, resources);
        if (node.namespaceURI === svgNS) generated(node);
        if (name === "width" || name === "height") bitmaps.get(node)?.();
        return;
      }
      case "dropAttr": {
        const name = node.namespaceURI === svgNS ? a : a.toLowerCase();
        if (resourceAttribute(node, name)) resources.set(node, name, null);
        else node.removeAttribute(a);
        if (node.namespaceURI === svgNS) generated(node);
        if (name === "width" || name === "height") bitmaps.get(node)?.();
        return;
      }
      case "get": if (properties.has(a)) return node[a]; return;
      case "set":
        if (!properties.has(a) || !["string", "number", "boolean"].includes(typeof b)) return;
        if (node.localName === "input" && a === "type" && String(b).toLowerCase() === "file") return;
        if (node.localName === "style" && a === "textContent") {
          resources.set(node, "stylesheet", null);
          resources.set(node, "css", String(b));
          return;
        }
        if (node.localName === "canvas" && (a === "width" || a === "height")) {
          node[a] = canvasDimension(b);
          bitmaps.get(node)?.();
        } else if (/^(value|valueAsNumber|checked|selected|selectedIndex)$/.test(a)) {
          const previous = node[a];
          node[a] = b;
          if (node[a] !== previous) generated(node);
        } else node[a] = b;
        return;
      case "tag": return node.tagName ?? null;
      case "style":
        authored.cssText = resources.get(node, "style") ?? "";
        if (b === undefined) return authored.getPropertyValue(a);
        authored.setProperty(a, b, c === "important" ? c : "");
        resources.set(node, "style", authored.cssText);
        return;
      case "viewport":
        if (id === 1 && ["innerWidth", "innerHeight", "devicePixelRatio"].includes(a)) return viewport[a];
        return;
      case "computed": return viewport.getComputedStyle(node).getPropertyValue(a);
      case "rect": return node.getBoundingClientRect().toJSON();
      case "focus": node.focus(); return;
      case "listen": {
        const resize = id === 1 && a === "viewport-resize";
        if (!resize && !eventNames.has(a)) throw Error("Unsupported Canvas event");
        if (listeners.size >= 256) throw Error("Canvas listener limit exceeded");
        const target = resize ? viewport : node;
        const typeName = resize ? "resize" : a;
        const listener = (event) => {
          if (resize) {
            if (event.isTrusted && event.target === viewport && !signal.aborted) {
              dispatch(null, "event", b, null, { type: a, isTrusted: true });
            }
            return;
          }
          const { type, isTrusted, key, code, button, buttons, clientX, clientY, offsetX, offsetY,
            pointerId, pointerType, altKey, ctrlKey, metaKey, shiftKey, deltaX, deltaY } = event;
          const touches = Array.from(event.touches ?? [], ({ identifier, clientX, clientY }) => ({ identifier, clientX, clientY }));
          const result = dispatch(event, "event", b, lookup(event.target), {
            type, isTrusted, key, code, button, buttons, clientX, clientY, offsetX, offsetY,
            pointerId, pointerType, altKey, ctrlKey, metaKey, shiftKey, deltaX, deltaY, touches,
          });
          if (result?.prevent) event.preventDefault();
          if (result?.stop) event.stopPropagation();
        };
        target.addEventListener(typeName, listener, { capture: Boolean(c), passive: false, signal });
        listeners.set(b, [target, typeName, listener, Boolean(c)]);
        return;
      }
      case "unlisten": {
        const listener = listeners.get(a);
        if (listener) listener[0].removeEventListener(...listener.slice(1));
        listeners.delete(a);
        return;
      }
      case "emit": {
        if (!eventNames.has(a)) throw Error("Unsupported Canvas event");
        return node.dispatchEvent(new Event(a, { bubbles: Boolean(b), cancelable: Boolean(c) }));
      }
      case "context": {
        if (node.localName !== "canvas" || a !== "2d") return false;
        if (contexts.has(node)) return true;
        if (contextCount >= 8) throw Error("Canvas drawing context limit exceeded");
        const context = node.getContext("2d");
        if (!context) return false;
        contexts.set(node, context);
        const bitmap = bitmapProjection(node, resources, signal);
        bitmaps.set(node, bitmap);
        bitmap();
        contextCount++;
        return true;
      }
      case "draw": {
        const context = contexts.get(node);
        if (context && drawing.has(a) && Array.isArray(b) && b.length <= 8) {
          context[a](...b);
          if (/^(fill|stroke|clearRect)/.test(a)) {
            bitmaps.get(node)();
            generated(node);
          }
        }
        return;
      }
      case "measureText": {
        const context = contexts.get(node);
        if (!context || typeof a !== "string") return;
        const { width, actualBoundingBoxLeft, actualBoundingBoxRight,
          actualBoundingBoxAscent, actualBoundingBoxDescent } = context.measureText(a);
        return { width, actualBoundingBoxLeft, actualBoundingBoxRight,
          actualBoundingBoxAscent, actualBoundingBoxDescent };
      }
      case "paint": {
        const context = contexts.get(node);
        if (!context || !paint.has(a)) return;
        if (b === undefined) return context[a];
        context[a] = b;
        return;
      }
      default: throw Error("Unsupported Canvas operation");
    }
  };
}
