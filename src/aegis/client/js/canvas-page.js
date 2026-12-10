// Proposals from this frame have no authority over the parent composer.
(() => {
  const selector = "h1,h2,h3,h4,h5,h6,p,figcaption,li";
  let nodes;
  const originalMarkup = new WeakMap();
  let anchors = [];
  let tick;
  const resolveAnchors = () => {
    const positions = anchors.map(([id, anchor]) => {
      if (!anchor) return { id };
      const key = anchor.locator?.id || anchor.target;
      let target = key && (document.getElementById(key) ||
        document.querySelector(`[data-canvas-key="${CSS.escape(key)}"]`));
      if (!target && anchor.quote) {
        target = [...document.querySelectorAll(`${selector},button,td,th,[aria-label]`)].find(
          (node) => ((node.getAttribute("aria-label") || node.textContent).trim() === anchor.quote),
        );
      }
      const rect = target?.getBoundingClientRect();
      return rect?.width && rect?.height
        ? { id, x: (rect.left + rect.width / 2) / innerWidth, y: (rect.top + rect.height / 2) / innerHeight }
        : { id };
    });
    parent.postMessage({ jsonrpc: "2.0", method: "canvas/positions", params: positions }, "*");
  };
  const reanchor = () => {
    if (!anchors.length || tick) return;
    tick = requestAnimationFrame(() => { tick = 0; resolveAnchors(); });
  };
  document.addEventListener("DOMContentLoaded", () => {
    new MutationObserver(reanchor).observe(document.body, {
      childList: true, subtree: true, characterData: true,
    });
  });
  window.addEventListener("resize", reanchor);
  window.addEventListener("scroll", reanchor, true);
  const collect = () => { nodes = [...document.querySelectorAll(selector)]; };
  document.addEventListener("DOMContentLoaded", collect, { once: true });
  window.addEventListener("message", (event) => {
    if (event.source !== parent) return;
    if (event.data?.method === "canvas/anchors") {
      anchors = event.data.params;
      reanchor();
      return;
    }
    if (event.data?.method === "canvas/inspect") {
      const { id, x, y } = event.data.params;
      const element = document.elementFromPoint(x * innerWidth, y * innerHeight);
      if (!element) return;
      const target = element.closest("[data-canvas-key],[id]") || element;
      parent.postMessage({
        jsonrpc: "2.0", method: "canvas/target",
        params: {
          id, target: target.dataset.canvasKey || target.id || target.localName,
          quote: (target.getAttribute("aria-label") || target.textContent || "").trim().slice(0, 1000),
        },
      }, "*");
      return;
    }
    if (event.data?.method !== "canvas/prose") return;
    if (!nodes) collect();
    const located = new Map();
    const placed = new Map();
    for (const { id, target, original, text, after, html } of event.data.params) {
      if (after) {
        const anchor = placed.get(after) || located.get(after);
        if (!anchor?.isConnected) continue;
        let region = document.querySelector(`[data-canvas-insert="${CSS.escape(id)}"]`);
        if (!region) {
          region = document.createElement("div");
          region.dataset.canvasInsert = id;
        }
        if (anchor.nextElementSibling !== region) anchor.after(region);
        if (region.dataset.canvasText !== text) {
          region.innerHTML = html;
          region.dataset.canvasText = text;
        }
        located.set(id, region);
        placed.set(after, region);
        continue;
      }
      const node = target.startsWith("@") ? nodes[Number(target.slice(1))] : document.getElementById(target);
      if (!node || !node.matches(selector)) continue;
      located.set(id, node);
      const current = node.textContent.trim();
      if (current !== original && node.dataset.canvasApplied !== current) continue;
      if (html !== undefined && node.dataset.canvasMarkdown !== text) {
        if (!originalMarkup.has(node)) originalMarkup.set(node, node.innerHTML);
        node.innerHTML = html;
        node.dataset.canvasApplied = node.textContent.trim();
        node.dataset.canvasMarkdown = text;
      } else if (html === undefined && node.dataset.canvasMarkdown !== undefined) {
        node.innerHTML = originalMarkup.get(node) ?? "";
        delete node.dataset.canvasMarkdown;
        delete node.dataset.canvasApplied;
      }
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.isTrusted && event.altKey && event.key === "Enter") {
      parent.postMessage({ jsonrpc: "2.0", method: "canvas/shortcut" }, "*");
    }
  }, true);
})();
