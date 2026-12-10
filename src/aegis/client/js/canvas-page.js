// Proposals from this frame have no authority over the parent composer.
(() => {
  const selector = "h1,h2,h3,h4,h5,h6,p,figcaption";
  let nodes;
  const collect = () => { nodes = [...document.querySelectorAll(selector)]; };
  document.addEventListener("DOMContentLoaded", collect, { once: true });
  window.addEventListener("message", (event) => {
    if (event.source !== parent || event.data?.method !== "canvas/prose") return;
    if (!nodes) collect();
    for (const { target, original, text } of event.data.params) {
      const node = target.startsWith("@") ? nodes[Number(target.slice(1))] : document.getElementById(target);
      if (!node || !node.matches(selector) || node.childElementCount) continue;
      const current = node.textContent.trim();
      if (current === original || node.dataset.canvasApplied === current) {
        node.textContent = text;
        node.dataset.canvasApplied = text.trim();
      }
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.isTrusted && event.altKey && event.key === "Enter") {
      parent.postMessage({ jsonrpc: "2.0", method: "canvas/shortcut" }, "*");
    }
  }, true);
})();
