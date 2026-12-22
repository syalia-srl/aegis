import { artifactMarkdown } from "./artifact-ranges.js";

// A new opaque window for every run. Only the supplied JS file executes.
// Pass CSS and JS as data so closing tags in either file remain literal.
export function interactive({ md, css, js }, initial = null) {
  const frame = document.createElement("iframe");
  frame.title = "Interactive document";
  frame.sandbox = "allow-scripts";
  const nonce = crypto.randomUUID();
  const data = JSON.stringify([css, js, initial]).replaceAll("<", "\\u003c");
  frame.srcdoc = `<!doctype html><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-${nonce}'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'">
    <script nonce="${nonce}">
      (() => {
      const [sheet, program, initial] = JSON.parse(${JSON.stringify(data)});
      if (initial) (${bootstrap})(initial);
      const style = document.createElement("style");
      style.textContent = sheet;
      document.head.append(style);
      document.addEventListener("DOMContentLoaded", () => {
        const script = document.createElement("script");
        script.nonce = "${nonce}";
        script.textContent = program;
        document.body.append(script);
      });
      })();
    </script><body>${artifactMarkdown.render(md)}`;
  return frame;
}

// Serialized into the parser-first script in the opaque document. The
// capability is generated here and never stored in the markup.
function bootstrap(initial) {
  const post = parent.postMessage.bind(parent);
  const capability = crypto.randomUUID();
  const encode = JSON.stringify;
  const decode = JSON.parse;
  const subscribers = [];
  let latest = initial.state;
  const publish = (action) => post({capability, action, value:latest}, "*");
  // Bind these before author JS can change the prototypes.
  const read = name => Function.prototype.call.bind(
    Object.getOwnPropertyDescriptor(KeyboardEvent.prototype, name).get);
  const alt = read("altKey"), key = read("key"), repeat = read("repeat");
  const prevent = Function.prototype.call.bind(Event.prototype.preventDefault);
  const stop = Function.prototype.call.bind(Event.prototype.stopImmediatePropagation);
  window.addEventListener("keydown", event => {
    if (!event.isTrusted || !alt(event) || key(event) !== "Enter") return;
    prevent(event);
    stop(event);
    if (!repeat(event)) publish("shortcut");
  }, true);
  window.addEventListener("message", event => {
    if (event.source === parent && event.data?.action === "capture")
      post({action:"captured", capability, request:event.data.request, value:latest}, "*");
  });
  publish("ready");
  window.aegis = Object.freeze({
    ready(fn) { fn({state:structuredClone(latest), theme:initial.theme}); },
    state(value) {
      latest = decode(encode(value));
      publish("state");
    },
    onState(fn) { subscribers.push(fn); },
  });
  window.addEventListener("message", event => {
    if (event.source !== parent || event.data?.action !== "saved") return;
    for (const fn of subscribers) fn(event.data.value);
  });
}
