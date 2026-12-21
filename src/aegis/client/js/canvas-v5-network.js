function element(tag, text) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  return node;
}

export function networkControls(t, change, refresh) {
  const root = element("details");
  root.className = "canvas-network";
  const summary = element("summary");
  const panel = element("div");
  const list = element("ul");
  const message = element("div");
  message.setAttribute("aria-live", "polite");
  const form = element("form");
  const label = element("label", t("canvas.network.origin"));
  const input = element("input");
  input.type = "url";
  input.required = true;
  input.maxLength = 8192;
  input.placeholder = "https://example.com";
  label.append(input);
  const grant = element("button", t("canvas.network.grant"));
  grant.className = "btn";
  form.append(label, grant);
  root.append(summary, panel);
  panel.append(element("p", t("canvas.network.explain")), list, form, message);

  let busy = false;
  let current = null;
  async function mutate(origin, enabled) {
    if (busy || !current) return;
    busy = true;
    form.inert = list.inert = true;
    try {
      await change(origin, enabled);
      if (enabled) input.value = "";
      message.textContent = t(enabled ? "canvas.network.granted" : "canvas.network.revoked", { origin });
    } catch (error) {
      message.textContent = error.message;
    } finally {
      busy = false;
      form.inert = !current;
      list.inert = false;
      if (root.open && !root.hidden) (enabled ? input : summary).focus();
    }
  }

  root.addEventListener("toggle", () => { if (root.open) refresh(); });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (event.isTrusted && navigator.userActivation.isActive) mutate(input.value.trim(), true);
  });
  function show(origins) {
    current = origins;
    summary.textContent = t("canvas.network.title", { count: origins?.length ?? "…" });
    form.inert = busy || !origins;
    list.replaceChildren();
    if (!origins?.length) {
      list.append(element("li", t(origins ? "canvas.network.none" : "canvas.network.loading")));
    }
    for (const origin of origins ?? []) {
      const row = element("li");
      const revoke = element("button", t("canvas.network.revoke"));
      revoke.className = "btn";
      revoke.type = "button";
      revoke.setAttribute("aria-label", t("canvas.network.revokeOrigin", { origin }));
      revoke.addEventListener("click", (event) => { if (event.isTrusted) mutate(origin, false); });
      row.append(element("code", origin), revoke);
      list.append(row);
    }
  }
  show(null);
  return { root, show };
}

export function responseBytes(result) {
  return Uint8Array.from(atob(result.body_base64), (char) => char.charCodeAt(0));
}

export function fetchRequest(url, options = {}) {
  const method = String(options.method ?? "GET").toUpperCase();
  const request = { url, method };
  // Only Content-Type is supported. Ambient and caller-supplied credentials
  // never enter the broker, including on redirects.
  for (const [name, value] of Object.entries(options.headers ?? {})) {
    if (name.toLowerCase() === "content-type") request.content_type = String(value);
  }
  if (options.body != null) {
    if (typeof options.body !== "string") throw TypeError("Canvas fetch requires a string body");
    const bytes = new TextEncoder().encode(options.body);
    if (bytes.length > 256 * 1024) throw Error("Canvas request exceeds the byte limit");
    let binary = "";
    for (let i = 0; i < bytes.length; i += 8192) binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
    request.body_base64 = btoa(binary);
    request.content_type ??= "text/plain;charset=UTF-8";
  }
  return request;
}

// Parse CSS comments, strings and url() arguments as units. CSP still denies
// any browser network load from CSS syntax outside this projection.
const escape = String.raw`\\(?:[\da-f]{1,6}(?:\r\n|\s)?|[^\r\n\f])`;
const string = String.raw`"(?:${escape}|[^"\\])*"|'(?:${escape}|[^'\\])*'`;
const url = String.raw`url\(\s*(${string}|(?:${escape}|[^\s"'()\\])*)\s*\)`;
const tokens = new RegExp(String.raw`\/\*[\s\S]*?\*\/|@import\s+(?:${url}|(${string}))([^;{}]*);|(?<![\w-])${url}|${string}`, "gi");
const decode = (value) => value.replace(/^(['"])([\s\S]*)\1$/, "$2").replace(
  /\\(?:([\da-f]{1,6})(?:\r\n|\s)?|([^\r\n\f]))/gi,
  (_, hex, char) => char ?? String.fromCodePoint(Math.min(parseInt(hex, 16) || 0xfffd, 0x10ffff)),
);

function rewriteCSS(text, load, base, depth, budget = { characters: 512 * 1024 }) {
  budget.characters -= text.length;
  if (budget.characters < 0) return "";
  return text.replace(tokens, (token, imported, quoted, media, reference, offset) => {
    if (imported !== undefined || quoted !== undefined) {
      const sheet = depth < 4 && load(decode(imported ?? quoted), "style", base);
      if (!sheet) return "";
      const css = rewriteCSS(sheet.text, load, sheet.url, depth + 1, budget);
      const query = media.trim();
      return query ? `@media ${query} {\n${css}\n}` : css;
    }
    if (reference === undefined) return token;
    const value = decode(reference);
    if (/^#[\w.-]+$/.test(value)) return `url("${value}")`;
    const declaration = text.slice(Math.max(text.lastIndexOf(";", offset), text.lastIndexOf("{", offset), text.lastIndexOf("}", offset)) + 1, offset);
    const kind = /^\s*src\s*:/i.test(declaration.replace(/\/\*[\s\S]*?\*\//g, "")) ? "font" : "image";
    const blob = load(value, kind, base)?.blob;
    return blob ? `url("${blob}")` : "url(about:blank)";
  });
}

// Entries are keyed by request kind and normalized URL. Only typed bytes from
// the authenticated broker become object URLs, scoped to this running mount.
export function resourceProjection(doc, request, signal) {
  const sources = new WeakMap();
  const active = new Set();
  const loaded = new Map();
  let origins = new Set();
  let scheduled = false;
  let running = false;
  let generation = 0;
  let budget = 0;

  function schedule() {
    if (scheduled || signal.aborted) return;
    scheduled = true;
    queueMicrotask(() => {
      scheduled = false;
      for (const node of active) {
        if (!node.isConnected) active.delete(node);
        else paint(node);
      }
      drain();
    });
  }

  function load(value, kind, base) {
    if (!value || value.length > 8192) return;
    let url;
    try { url = new URL(value, base); } catch { return; }
    if (!origins.has(url.origin) || url.username || url.password) return;
    const key = kind + ":" + url.href;
    if (!loaded.has(key) && loaded.size < 128) loaded.set(key, { url: url.href, kind, pending: true });
    const item = loaded.get(key);
    return item?.result;
  }

  async function drain() {
    if (running) return;
    running = true;
    try {
      for (const item of loaded.values()) {
        if (signal.aborted) return;
        if (!item.pending) continue;
        item.pending = false;
        const epoch = generation;
        try {
          const result = await request({ url: item.url, kind: item.kind });
          if (signal.aborted || epoch !== generation || result.status < 200 || result.status >= 300) continue;
          const bytes = responseBytes(result);
          if (bytes.length + budget > 12 * 1024 * 1024) continue;
          budget += bytes.length;
          item.result = item.kind === "style"
            ? { url: result.url, text: new TextDecoder().decode(bytes) }
            : { blob: URL.createObjectURL(new Blob([bytes], { type: result.content_type.split(";")[0] })) };
          for (const node of active) if (node.isConnected) paint(node);
        } catch { /* Denied or failed resources leave their fallback intact. */ }
      }
    } finally { running = false; }
  }

  function reset() {
    generation++;
    for (const item of loaded.values()) if (item.result?.blob) URL.revokeObjectURL(item.result.blob);
    loaded.clear();
    budget = 0;
  }

  const bitmapURLs = new WeakMap();
  const inlineStyles = new WeakMap();
  function paintInlineStyle(node) {
    const authored = inlineStyles.get(node);
    if (authored == null) node.removeAttribute("style");
    else node.setAttribute("style", authored);
    const bitmap = bitmapURLs.get(node);
    if (bitmap) node.style.setProperty("content", `url("${bitmap}")`, "important");
  }

  function paint(node) {
    for (const [name, source] of sources.get(node)) {
      let value;
      if (source !== null) {
        if (name === "stylesheet") {
          const sheet = load(source, "style");
          value = sheet ? rewriteCSS(sheet.text, load, sheet.url, 0) : "";
        } else if (name === "srcset") {
          value = source.split(",").map((candidate) => {
            const [url, ...descriptor] = candidate.trim().split(/\s+/);
            const blob = load(url, "image")?.blob;
            return blob ? [blob, ...descriptor].join(" ") : "";
          }).filter(Boolean).join(", ");
        } else if (name === "css" || name === "style" || !["src", "href", "xlink:href", "poster"].includes(name)) {
          value = rewriteCSS(source, load, undefined, 0);
        } else {
          const blob = load(source, "image")?.blob;
          value = blob ?? (/^#[\w.-]+$/.test(source) && node.namespaceURI === "http://www.w3.org/2000/svg" ? source : "");
        }
      }
      if (name === "stylesheet" || name === "css") {
        if (node.textContent !== (value ?? "")) node.textContent = value ?? "";
      } else if (name === "style") {
        if (inlineStyles.get(node) !== value) {
          inlineStyles.set(node, value);
          paintInlineStyle(node);
        }
      } else if (value) {
        if (node.getAttribute(name) === value) continue;
        if (name === "xlink:href") node.setAttributeNS("http://www.w3.org/1999/xlink", name, value);
        else node.setAttribute(name, value);
      } else if (node.hasAttribute(name)) node.removeAttribute(name);
    }
  }

  const observer = new MutationObserver((mutations) => {
    for (const change of mutations) {
      for (const node of change.addedNodes) {
        if (sources.has(node)) active.add(node);
        for (const element of node.querySelectorAll?.("*") ?? []) if (sources.has(element)) active.add(element);
      }
    }
    schedule();
  });
  observer.observe(doc, { childList: true, subtree: true });
  signal.addEventListener("abort", () => {
    observer.disconnect();
    origins.clear();
    reset();
    for (const node of active) if (node.isConnected) paint(node);
    active.clear();
  }, { once: true });
  return {
    get(node, name) {
      const source = sources.get(node)?.get(name);
      return name === "style" && bitmapURLs.get(node) ? source ?? null : source;
    },
    set(node, name, source) {
      if (!sources.has(node)) sources.set(node, new Map());
      sources.get(node).set(name, source);
      if (node.isConnected) {
        active.add(node);
        paint(node);
        schedule();
      }
    },
    bitmap(node, url) {
      if (url) {
        bitmapURLs.set(node, url);
        node.style.setProperty("content", `url("${url}")`, "important");
      } else if (bitmapURLs.delete(node)) paintInlineStyle(node);
    },
    grants(next) {
      if (next.length === origins.size && next.every((origin) => origins.has(origin))) return;
      origins = new Set(next);
      reset();
      schedule();
    },
  };
}
