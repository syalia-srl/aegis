// Serialized into QuickJS. All browser values cross as bounded JSON.
export function guest(exchange) {
  const stringify = JSON.stringify;
  const parse = JSON.parse;
  const nodes = new Map();
  const handlers = new Map();
  const timers = new Map();
  const requests = new Map();
  const ready = [];
  const state = [];
  let sequence = 0;
  let initial;

  function op(...args) {
    return invoke(stringify(args));
  }

  function invoke(message) {
    const reply = parse(exchange(message));
    if (reply.error) throw Error(reply.error);
    return reply.value;
  }

  const cssName = (name) => name.replace(/[A-Z]/g, (c) => "-" + c.toLowerCase());
  function style(read, write) {
    return new Proxy({
      getPropertyValue: read,
      setProperty: write,
      removeProperty(name) { const old = read(name); write(name, ""); return old; },
    }, {
      get(target, key) { return target[key] ?? read(cssName(key)); },
      set(_, key, value) { write(cssName(key), String(value)); return true; },
    });
  }

  class Element {
    #id;
    #listeners = [];
    constructor(id) { this.#id = id; }
    querySelector(s) { return wrap(op("query", this.#id, String(s))); }
    querySelectorAll(s) { return op("queryAll", this.#id, String(s)).map(wrap); }
    closest(s) { return wrap(op("closest", this.#id, String(s))); }
    matches(s) { return op("matches", this.#id, String(s)); }
    get children() { return op("children", this.#id).map(wrap); }
    get childNodes() { return op("children", this.#id, null, true).map(wrap); }
    get firstChild() { return wrap(op("relative", this.#id, "first")); }
    get nextSibling() { return wrap(op("relative", this.#id, "next")); }
    get parentNode() { return wrap(op("relative", this.#id, "parent")); }
    get parentElement() { return this.parentNode; }
    get tagName() { return op("tag", this.#id); }
    get style() {
      return style((key) => op("style", this.#id, key),
        (key, value, priority) => op("style", this.#id, key, String(value), priority));
    }
    get classList() {
      const current = () => (this.getAttribute("class") ?? "").match(/\S+/g) ?? [];
      const save = (items) => this.setAttribute("class", [...new Set(items)].join(" "));
      return {
        contains: (name) => current().includes(name),
        add: (...names) => save([...current(), ...names]),
        remove: (...names) => save(current().filter((item) => !names.includes(item))),
        toggle: (name, force = !current().includes(name)) => {
          if (force) save([...current(), name]);
          else save(current().filter((item) => item !== name));
          return !!force;
        },
      };
    }
    get dataset() {
      return new Proxy({}, {
        get: (_, key) => this.getAttribute("data-" + cssName(key)) ?? undefined,
        set: (_, key, value) => { this.setAttribute("data-" + cssName(key), value); return true; },
        deleteProperty: (_, key) => { this.removeAttribute("data-" + cssName(key)); return true; },
      });
    }
    get src() { return this.getAttribute("src") ?? ""; }
    set src(value) { this.setAttribute("src", value); }
    get srcset() { return this.getAttribute("srcset") ?? ""; }
    set srcset(value) { this.setAttribute("srcset", value); }
    get poster() { return this.getAttribute("poster") ?? ""; }
    set poster(value) { this.setAttribute("poster", value); }
    get innerHTML() { return op("html", this.#id); }
    set innerHTML(text) { op("html", this.#id, String(text), true); }
    getBoundingClientRect() { return op("rect", this.#id); }
    computedStyle() { return style((key) => op("computed", this.#id, key)); }
    focus() { op("focus", this.#id); }
    remove() { op("remove", this.#id); }
    appendChild(child) { op("append", this.#id, child.#id); return child; }
    insertBefore(child, reference) {
      if (!reference) return this.appendChild(child);
      op("insert", this.#id, child.#id, reference.#id);
      return child;
    }
    append(...children) {
      for (const child of children) this.appendChild(child instanceof Element ? child : document.createTextNode(String(child)));
    }
    replaceChildren(...children) { this.textContent = ""; this.append(...children); }
    getAttribute(name) { return op("attr", this.#id, String(name)); }
    hasAttribute(name) { return this.getAttribute(name) !== null; }
    setAttribute(name, value) { op("attr", this.#id, String(name), String(value)); }
    removeAttribute(name) { op("dropAttr", this.#id, String(name)); }
    addEventListener(type, fn, options) {
      if (typeof fn !== "function") return;
      const capture = typeof options === "boolean" ? options : !!options?.capture;
      if (this.#listeners.some((item) => item.type === type && item.fn === fn && item.capture === capture)) return;
      const key = ++sequence;
      op("listen", this.#id, type, key, capture);
      this.#listeners.push({ type, fn, capture, key });
      handlers.set(key, { node: this, fn, once: options?.once, capture });
    }
    removeEventListener(type, fn, options) {
      const capture = typeof options === "boolean" ? options : !!options?.capture;
      const index = this.#listeners.findIndex((item) => item.type === type && item.fn === fn && item.capture === capture);
      if (index < 0) return;
      const [{ key }] = this.#listeners.splice(index, 1);
      handlers.delete(key);
      op("unlisten", this.#id, key);
    }
    dispatchEvent(event) { return op("emit", this.#id, event.type, event.bubbles, event.cancelable); }
    getContext(type) {
      if (!op("context", this.#id, type)) return null;
      const context = {
        canvas: this,
        measureText: (text) => op("measureText", this.#id, String(text)),
      };
      for (const name of "beginPath closePath moveTo lineTo bezierCurveTo quadraticCurveTo arc arcTo ellipse rect roundRect fill stroke clip fillRect strokeRect clearRect fillText strokeText save restore rotate scale translate transform setTransform resetTransform setLineDash".split(" ")) {
        context[name] = (...args) => op("draw", this.#id, name, args);
      }
      for (const name of "fillStyle strokeStyle font lineWidth lineCap lineJoin miterLimit lineDashOffset textAlign textBaseline globalAlpha globalCompositeOperation shadowColor shadowBlur shadowOffsetX shadowOffsetY".split(" ")) {
        Object.defineProperty(context, name, {
          get: () => op("paint", this.#id, name),
          set: (value) => op("paint", this.#id, name, value),
        });
      }
      return context;
    }
    static install() {
      for (const name of "textContent id className value valueAsNumber checked disabled selected selectedIndex name type min max step placeholder hidden open tabIndex title width height clientWidth clientHeight offsetWidth offsetHeight scrollWidth scrollHeight scrollTop scrollLeft".split(" ")) {
        Object.defineProperty(Element.prototype, name, {
          get() { return op("get", this.#id, name); },
          set(value) { op("set", this.#id, name, value); },
        });
      }
      for (const type of "click input change submit reset keydown keyup pointerdown pointerup pointermove mousedown mouseup mousemove touchstart touchend".split(" ")) {
        const callbacks = new WeakMap();
        Object.defineProperty(Element.prototype, "on" + type, {
          get() { return callbacks.get(this) ?? null; },
          set(fn) {
            this.removeEventListener(type, callbacks.get(this));
            callbacks.set(this, fn);
            this.addEventListener(type, fn);
          },
        });
      }
    }
  }
  Element.install();

  function wrap(id) {
    if (id === null) return null;
    if (!nodes.has(id)) nodes.set(id, new Element(id));
    return nodes.get(id);
  }

  const root = wrap(1);
  const loaded = [];
  const document = {
    body: root,
    get readyState() { return initial ? "complete" : "loading"; },
    querySelector: (s) => s === "body" ? root : root.querySelector(s),
    querySelectorAll: (s) => s === "body" ? [root] : root.querySelectorAll(s),
    getElementById: (id) => wrap(op("byId", 1, String(id))),
    createElement: (tag) => wrap(op("create", 1, "http://www.w3.org/1999/xhtml", String(tag).toLowerCase())),
    createElementNS: (ns, tag) => wrap(op("create", 1, String(ns), String(tag))),
    createTextNode: (text) => wrap(op("textNode", 1, String(text))),
    addEventListener(type, fn, options) {
      if (type === "DOMContentLoaded") loaded.push(fn);
      else root.addEventListener(type, fn, options);
    },
    removeEventListener: root.removeEventListener.bind(root),
  };

  function timer(repeat, fn, delay, args) {
    if (typeof fn !== "function") throw TypeError("Canvas timers require a function");
    const id = ++sequence;
    op("timer", id, repeat, Number(delay) || 0);
    timers.set(id, { fn, args, repeat });
    return id;
  }
  function cancel(id) { timers.delete(id); op("cancelTimer", id); }
  function response(data) {
    const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    const bytes = () => {
      const encoded = data.body_base64;
      const size = encoded.length / 4 * 3 - (encoded.endsWith("==") ? 2 : Number(encoded.endsWith("=")));
      const output = new Uint8Array(size);
      for (let i = 0, j = 0; i < encoded.length; i += 4) {
        const word = alphabet.indexOf(encoded[i]) << 18 | alphabet.indexOf(encoded[i + 1]) << 12 |
          (alphabet.indexOf(encoded[i + 2]) & 63) << 6 | (alphabet.indexOf(encoded[i + 3]) & 63);
        output[j++] = word >> 16;
        output[j++] = word >> 8;
        output[j++] = word;
      }
      return output;
    };
    async function text() {
      const input = bytes();
      const parts = [];
      let part = "";
      for (let i = 0; i < input.length; i++) {
        const a = input[i];
        if (a < 0x80) {
          part += String.fromCharCode(a);
          if (part.length >= 4096) { parts.push(part); part = ""; }
          continue;
        }
        const count = a >= 0xc2 && a < 0xe0 ? 1 : a >= 0xe0 && a < 0xf0 ? 2 : a >= 0xf0 && a < 0xf5 ? 3 : 0;
        let code = a & (127 >> (count + 1));
        let next = 1;
        while (next <= count && (input[i + next] & 0xc0) === 0x80 &&
          !(next === 1 && ((a === 0xe0 && input[i + next] < 0xa0) || (a === 0xed && input[i + next] >= 0xa0) ||
            (a === 0xf0 && input[i + next] < 0x90) || (a === 0xf4 && input[i + next] >= 0x90)))) {
          code = (code << 6) | (input[i + next] & 63);
          next++;
        }
        i += next - 1;
        part += count && next > count ? String.fromCodePoint(code) : "\ufffd";
        if (part.length >= 4096) { parts.push(part); part = ""; }
      }
      return (parts.join("") + part).replace(/^\ufeff/, "");
    }
    return {
      status: data.status,
      ok: data.status >= 200 && data.status < 300,
      url: data.url,
      headers: { get: (name) => String(name).toLowerCase() === "content-type" ? data.content_type || null : null },
      text,
      json: async () => parse(await text()),
      arrayBuffer: async () => bytes().buffer,
    };
  }

  function encode(operation, args) {
    return stringify(args, (_key, item) => {
      const type = typeof item;
      if (type === "undefined" || type === "function" || type === "symbol"
          || (type === "number" && !Number.isFinite(item))) {
        throw new TypeError("Canvas " + operation + " requires a JSON value");
      }
      return item;
    });
  }

  function submit(id, message) {
    return new Promise((resolve, reject) => {
      const rejection = invoke(message);
      if (rejection) resolve(rejection);
      else requests.set(id, { resolve, reject });
    });
  }

  for (const name of ["innerWidth", "innerHeight", "devicePixelRatio"]) {
    Object.defineProperty(globalThis, name, { get: () => op("viewport", 1, name) });
  }

  Object.assign(globalThis, {
    window: globalThis, document,
    Event: class { constructor(type, options = {}) { Object.assign(this, options, { type }); } },
    getComputedStyle: (node) => node.computedStyle(),
    setTimeout: (fn, delay, ...args) => timer(false, fn, delay, args),
    setInterval: (fn, delay, ...args) => timer(true, fn, delay, args),
    clearTimeout: cancel, clearInterval: cancel,
    requestAnimationFrame: (fn) => timer(false, () => fn(Date.now()), 16, []),
    cancelAnimationFrame: cancel,
    addEventListener(type, fn, options) {
      if (type === "load") loaded.push(fn);
      else root.addEventListener(type === "resize" ? "viewport-resize" : type, fn, options);
    },
    removeEventListener(type, fn, options) {
      root.removeEventListener(type === "resize" ? "viewport-resize" : type, fn, options);
    },
    fetch: async (url, options) => {
      const id = ++sequence;
      return new Promise((resolve, reject) => {
        op("fetch", id, String(url), options);
        requests.set(id, { resolve, reject });
      });
    },
    aegis: Object.freeze({
      ready(fn) { if (initial) return fn(...initial); ready.push(fn); },
      onState(fn) { state.push(fn); },
      async state(value, options) {
        const base = options?.base;
        if (!Number.isSafeInteger(base) || base < 0) throw new TypeError("Canvas state requires an integer base");
        const id = ++sequence;
        return submit(id, encode("state", ["state", id, value, base]));
      },
      async send(value) {
        const id = ++sequence;
        let message;
        try { message = encode("send", ["send", id, value]); }
        catch { return { status: "rejected", reason: "invalid_json" }; }
        if (message.length > 65536) {
          return { status: "rejected", reason: "message_too_large" };
        }
        try { return await submit(id, message); }
        catch { return { status: "rejected", reason: "delivery_unconfirmed" }; }
      },
    }),
  });
  return (message) => {
    const [kind, ...args] = parse(message);
    if (kind === "fetch" || kind === "state-result" || kind === "send-result") {
      const [id, data, error] = args;
      const pending = requests.get(id);
      if (!pending) return;
      requests.delete(id);
      if (error) pending.reject(new TypeError(error));
      else pending.resolve(kind === "fetch" ? response(data) : data);
    }
    if (kind === "event") {
      const [id, target, info] = args;
      const handler = handlers.get(id);
      if (!handler) return;
      const { node, fn, once, capture } = handler;
      if (once) node.removeEventListener(info.type, fn, capture);
      const result = {};
      const resize = info.type === "viewport-resize";
      const currentTarget = resize ? globalThis : node;
      fn.call(currentTarget, {
        ...info, type: resize ? "resize" : info.type,
        target: resize ? globalThis : wrap(target), currentTarget,
        preventDefault() { result.prevent = true; },
        stopPropagation() { result.stop = true; },
      });
      return stringify(result);
    }
    if (kind === "timer") {
      const timer = timers.get(args[0]);
      if (!timer) return;
      if (!timer.repeat) timers.delete(args[0]);
      timer.fn(...timer.args);
    }
    if (kind === "ready") {
      initial = args;
      const results = ready.map((fn) => fn(...args));
      const outcome = (values) => values.some((value) => value?.status === "incompatible")
        ? "incompatible" : "ready";
      const finish = (values) => {
        const status = outcome(values);
        if (status === "ready") {
          for (const fn of loaded) fn({ type: "DOMContentLoaded", target: document });
        }
        op("launch", status);
      };
      Promise.all(results).then(finish).catch(() => op("launch", "failed"));
    }
    if (kind === "theme" && initial) initial[1] = args[0];
    if (kind === "state") for (const fn of state) fn(...args);
  };
}
