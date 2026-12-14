// Inlined before author code by the Canvas preview response. The host pins
// the first capability from this fresh frame. Keep it and the native methods
// in this closure. Window messages share a queue with component state updates.
(() => {
  const post = parent.postMessage.bind(parent);
  const bytes = crypto.getRandomValues(new Uint8Array(24));
  const capability = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
  const read = (name) => Function.prototype.call.bind(
    Object.getOwnPropertyDescriptor(KeyboardEvent.prototype, name).get,
  );
  const key = read("key");
  const alt = read("altKey");
  const repeat = read("repeat");
  const prevent = Function.prototype.call.bind(Event.prototype.preventDefault);
  const stop = Function.prototype.call.bind(Event.prototype.stopImmediatePropagation);

  window.addEventListener("keydown", (event) => {
    if (!event.isTrusted || !alt(event) || key(event) !== "Enter") return;
    prevent(event);
    stop(event);
    if (!repeat(event)) {
      // A component may still have a state update queued for its next paint.
      window.dispatchEvent(new Event("aegis:flush-state"));
      post({ jsonrpc: "2.0", method: "canvas/keyboard", capability }, "*");
    }
  }, true);
  post({ jsonrpc: "2.0", method: "canvas/keyboard-ready", capability }, "*");
})();
