// Serialized into the parser-first script in the opaque document. The
// capability is generated here and never stored in the markup.
export function bootstrap(initial) {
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
