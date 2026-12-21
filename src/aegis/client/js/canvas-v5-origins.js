// Nodes are used only while mounted. A stopped mount yields bounded positions
// in the original projection, without DOM, text, event data, or pixel values.
export function originBlocks(root) {
  return Array.from(root.children).filter((node) => node.localName !== "style");
}

export function runtimeOrigins(doc, signal) {
  const body = doc.body;
  const blocks = new WeakMap(originBlocks(body).map((node, index) => [node, index]));
  const locations = new Set();
  const limit = 64;
  let unknown = false;

  function record(node, before = false) {
    const index = blocks.get(node);
    if (index === undefined || locations.size >= limit) unknown = true;
    else locations.add(index * 2 + Number(before));
  }

  function mark(node) {
    if (!body.contains(node)) return;
    if (node === body) {
      unknown = true;
      return;
    }
    while (node.parentNode !== body) node = node.parentNode;
    record(node);
  }

  function mutations(records) {
    for (const { target, addedNodes, removedNodes, previousSibling, nextSibling } of records) {
      if (target !== body) {
        mark(target);
        continue;
      }
      for (const node of removedNodes) {
        if (blocks.has(node)) record(node);
      }
      if (!addedNodes.length) continue;
      const after = previousSibling?.nodeType === 1 ? previousSibling : previousSibling?.previousElementSibling;
      const before = nextSibling?.nodeType === 1 ? nextSibling : nextSibling?.nextElementSibling;
      if (Array.from(addedNodes).some((node) => node.nodeType !== 1 || blocks.has(node))) {
        unknown = true;
      } else if (blocks.has(before)) record(before, true);
      else record(after);
    }
  }

  // Drain synchronously around guest DOM operations. Browser input, resource
  // painting and host prose adoption between calls cannot acquire attribution.
  const observer = new MutationObserver(() => {});
  observer.observe(body, { childList: true, subtree: true, characterData: true });
  signal.addEventListener("abort", () => observer.disconnect(), { once: true });
  return {
    collect(operation) {
      observer.takeRecords();
      try { return operation(); }
      finally { mutations(observer.takeRecords()); }
    },
    mark,
    snapshot() {
      return { locations: [...locations], unknown };
    },
  };
}
