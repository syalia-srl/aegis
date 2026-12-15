import { originBlocks } from "./canvas-v5-origins.js";

export const markdownFile = "artifact.md";

// Keep an exact source identity with each position. An offset from another
// revision is ambiguous even if the same words appear at that offset.
export class CanvasPosition {
  locations = new Map();

  remember(mode, file, source, location) {
    if (!location?.reading && !location?.selection) return;
    const key = mode + ":" + file;
    this.locations.delete(key);
    this.locations.set(key, { file, source, ...location });
  }

  get(file, source) {
    return [...this.locations.values()].findLast((position) =>
      position.file === file && position.source === source);
  }
}

function textNodes(root) {
  const walker = root.ownerDocument.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) => node.parentElement.closest("style") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT,
  });
  const result = [];
  while (walker.nextNode()) result.push(walker.currentNode);
  return result;
}

// Pair the two authored projections before guest execution. Compare each
// block at its original ordinal and keep only trusted text-node identities.
// Runtime nodes and changed text cannot supply source coordinates.
export function runtimePosition(doc, rich) {
  const expected = originBlocks(rich.body).filter((node) => !rich.nodes.get(node)?.blank);
  const live = originBlocks(doc.body);
  const pieces = [];
  if (expected.length !== live.length) return pieces;
  for (const [index, root] of live.entries()) {
    const projected = expected[index];
    if (root.localName !== projected.localName) continue;
    const left = textNodes(root), right = textNodes(projected);
    const authored = left.map((node) => node.data).join("");
    if (authored !== right.map((node) => node.data).join("")) continue;
    let liveStart = 0, mappedStart = 0, mappedIndex = 0;
    for (const node of left) {
      const limit = liveStart + node.length;
      while (mappedIndex < right.length && mappedStart < limit) {
        const mapped = right[mappedIndex];
        const span = rich.nodes.get(mapped);
        const start = Math.max(liveStart, mappedStart);
        const end = Math.min(limit, mappedStart + mapped.length);
        if (span && end > start) {
          pieces.push({
            node, root, value: node.data, from: start - liveStart,
            offsets: span.offsets.slice(start - mappedStart, end - mappedStart + 1),
          });
        }
        if (mappedStart + mapped.length > limit) break;
        mappedStart += mapped.length;
        mappedIndex += 1;
      }
      liveStart = limit;
    }
  }
  return pieces;
}

export function richPosition(rich) {
  return rich.spans.filter(({ node, text }) =>
    node && text && node.nodeType === 3 && !node.parentElement?.closest("[inert]"));
}

function valid(doc, piece) {
  const { node, root, value } = piece;
  return doc.body.contains(node) && (!root ||
    root.parentNode === doc.body && root.contains(node) && node.data === value);
}

function rectAt(range, node, offset) {
  range.setStart(node, offset);
  range.setEnd(node, offset);
  return range.getBoundingClientRect();
}

// Read from the first line crossing the top of the scrollport, or the
// nearest visible line below it. A binary search avoids scanning long lines.
function lineAt(start, end, top, rect) {
  while (start < end) {
    const middle = Math.floor((start + end) / 2);
    if (rect(middle).bottom < top) start = middle + 1;
    else end = middle;
  }
  return start;
}

export function captureDocument(doc, pieces) {
  const win = doc.defaultView;
  if (!win?.innerHeight || !pieces?.length) return;
  const selection = doc.getSelection();
  const range = doc.createRange();
  let reading, selected;
  const point = (node, offset) => {
    const piece = pieces.find((part) => part.node === node && valid(doc, part) &&
      part.offsets[offset - (part.from ?? 0)] !== undefined);
    return piece?.offsets[offset - (piece.from ?? 0)];
  };
  if (selection?.rangeCount) {
    const anchor = point(selection.anchorNode, selection.anchorOffset);
    const focus = point(selection.focusNode, selection.focusOffset);
    if (anchor !== undefined && focus !== undefined) {
      selected = [anchor, focus];
      const rect = rectAt(range, selection.focusNode, selection.focusOffset);
      if (rect.height && rect.bottom >= 0 && rect.top < win.innerHeight) {
        return { reading: { at: focus, fraction: rect.top / win.innerHeight }, selection: selected };
      }
    }
  }
  const boxes = new WeakMap();
  for (const piece of pieces) {
    if (!valid(doc, piece)) continue;
    const { node, offsets, from = 0 } = piece;
    const element = piece.root ?? node.parentElement;
    if (!boxes.has(element)) boxes.set(element, element.getBoundingClientRect());
    const box = boxes.get(element);
    if (box.height && (box.bottom < 0 || box.top >= win.innerHeight)) continue;
    const end = from + offsets.length - 1;
    if (rectAt(range, node, end).bottom < 0) continue;
    const offset = lineAt(from, end, 0, (at) => rectAt(range, node, at));
    const rect = rectAt(range, node, offset);
    if (!rect.height || rect.bottom < 0 || rect.top >= win.innerHeight) continue;
    if (!reading || rect.top / win.innerHeight < reading.fraction) {
      const at = offsets[offset - from];
      if (at !== undefined) reading = { at, fraction: rect.top / win.innerHeight };
    }
  }
  return { reading, selection: selected };
}

export function restoreDocument(doc, pieces, position, select = true) {
  if (!pieces?.length || !position) return;
  const win = doc.defaultView;
  const locate = (at, nearest = false) => {
    let candidate, distance = Infinity;
    for (const piece of pieces) {
      if (!valid(doc, piece)) continue;
      const { offsets, node, from = 0 } = piece;
      const index = offsets.indexOf(at);
      if (index >= 0) return [node, from + index];
      if (!nearest) continue;
      // Source can land on a delimiter between characters with a rich view.
      for (const edge of [0, offsets.length - 1]) {
        const delta = Math.abs(offsets[edge] - at);
        if (delta < distance) {
          candidate = [node, from + edge];
          distance = delta;
        }
      }
    }
    return candidate;
  };
  if (select && position.selection) {
    const anchor = locate(position.selection[0]), focus = locate(position.selection[1]);
    if (anchor && focus) doc.getSelection().setBaseAndExtent(...anchor, ...focus);
  }
  if (position.reading) {
    const { at, fraction } = position.reading;
    const target = locate(at, true);
    if (target) {
      const rect = rectAt(doc.createRange(), ...target);
      if (rect.height) win.scrollBy({
        top: rect.top - fraction * win.innerHeight, behavior: "instant",
      });
    }
  }
}

// Textareas normalize CRLF and bare CR. Coordinates shared with Edit and
// Interact refer to the unmodified UTF-16 source, including both CRLF bytes.
const visible = (text) => text.replace(/\r\n?/g, "\n");

function exactOffset(source, at) {
  let exact = at;
  for (const match of source.matchAll(/\r\n/g)) {
    if (match.index >= exact) break;
    exact += 1;
  }
  return exact;
}

// Measure the textarea's wrapped text without changing its selection, focus,
// value or scrollport. A terminal newline still has a visible empty line.
function measureTextarea(textarea, measure) {
  const doc = textarea.ownerDocument;
  const style = getComputedStyle(textarea);
  const mirror = doc.createElement("div");
  for (const property of [
    "font-family", "font-size", "font-weight", "font-style", "font-variant",
    "letter-spacing", "line-height", "padding", "tab-size", "text-indent",
    "text-align", "direction", "white-space", "overflow-wrap", "word-break",
  ]) mirror.style.setProperty(property, style.getPropertyValue(property));
  Object.assign(mirror.style, {
    position: "fixed", visibility: "hidden", left: "0", top: "0",
    boxSizing: "border-box", width: textarea.clientWidth + "px",
  });
  const node = doc.createTextNode(textarea.value + "\u200b");
  mirror.append(node);
  doc.body.append(mirror);
  const range = doc.createRange();
  try { return measure((at) => rectAt(range, node, at)); }
  finally { mirror.remove(); }
}

export function captureSource(textarea, source) {
  const { selectionStart: start, selectionEnd: end, selectionDirection: direction } = textarea;
  const reading = measureTextarea(textarea, (rect) => {
    const focus = direction === "backward" ? start : end;
    const target = rect(focus);
    const top = textarea.scrollTop;
    const at = target.bottom >= top && target.top < top + textarea.clientHeight
      ? focus : lineAt(0, textarea.value.length, top, rect);
    return {
      at: exactOffset(source, at),
      fraction: (rect(at).top - top) / textarea.clientHeight,
    };
  });
  const selection = [exactOffset(source, start), exactOffset(source, end)];
  if (direction === "backward") selection.reverse();
  return { reading, selection, horizontal: textarea.scrollLeft };
}

export function restoreSource(textarea, source, position) {
  if (!position) return;
  const offset = (at) => visible(source.slice(0, at)).length;
  if (position.selection) {
    const [anchor, focus] = position.selection.map(offset);
    textarea.setSelectionRange(Math.min(anchor, focus), Math.max(anchor, focus),
      anchor > focus ? "backward" : "forward");
  }
  if (position.reading) {
    const { at, fraction } = position.reading;
    textarea.scrollTop = measureTextarea(textarea, (rect) =>
      rect(offset(at)).top - fraction * textarea.clientHeight);
    textarea.scrollLeft = position.horizontal ?? 0;
  }
}
