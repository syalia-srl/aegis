import "./pick.js";
import { originBlocks } from "./canvas-v5-origins.js";
import { completedMarkup, moveBlocks, projectSource } from "./canvas-v5-spans.js";
import { inertDocument, inertMarkdown, shell, themeDocument } from "./canvas-v5-dom.js";

import {
  CanvasPosition, captureDocument, captureSource, markdownFile as markdown, restoreDocument,
  restoreSource, richPosition,
} from "./canvas-v5-position.js";

const encoder = new TextEncoder();
const escape = (string) => string.replace(/[&<>"]/g, (char) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[char]);
const entity = (char) => `&#${char.charCodeAt(0)};`;
const lf = (text) => text.replace(/\r\n?/g, "\n");

// Match markdown_header's delimiters without normalizing the source. Only LF
// starts a delimiter line, and the closing line can also end at EOF.
const header = /^---[ \t]*\r?\n([\s\S]*?)(?<=\n)---[ \t]*(?:\r?\n|(?![\s\S]))/;

function draftPresentation(source, original, presentation) {
  const match = header.exec(source);
  if (!match) return { prefix: 0, replace: false };
  if (match[0] === header.exec(original)?.[0]) {
    const bytes = encoder.encode(match[0]).length;
    return {
      prefix: presentation.start_byte === bytes ? match[0].length : 0,
      replace: presentation.styles === "replace",
    };
  }

  // The server uses ruamel's base loader. For changed headers, recognize only
  // a flat mapping of simple scalars and comments whose meaning is unambiguous
  // offline. Tags, aliases, multiline values and duplicate keys need the
  // server's result before Edit can decide what belongs to the body.
  const fields = new Map();
  for (const line of match[1].split(/\r?\n/)) {
    if (/[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\ufeff]/.test(line)) return null;
    if (/^ *(?:#.*)?$/.test(line)) continue;
    const field = /^(?:([A-Za-z_][\w-]*)|'([A-Za-z_][\w-]*)'|"([A-Za-z_][\w-]*)"): +(?:([A-Za-z0-9_][\w.-]*)|'([A-Za-z0-9_][\w.-]*)'|"([A-Za-z0-9_][\w.-]*)")(?: +#.*| *)$/.exec(line);
    if (!field) return null;
    const key = field[1] ?? field[2] ?? field[3];
    if (fields.has(key)) return null;
    fields.set(key, field[4] ?? field[5] ?? field[6]);
  }
  return { prefix: match[0].length, replace: fields.get("styles") === "replace" };
}

const literalText = (text) => text.replace(/[!-/:-@[-`{-~]/g, entity);
const formats = {
  bold: { tag: "strong", aliases: "strong,b", delimiter: "**" },
  emphasis: { tag: "em", aliases: "em,i", delimiter: "*" },
  inlineCode: { tag: "code", aliases: "code", delimiter: "`" },
};

// Template contents never join the document. Rebuild text, paragraph
// boundaries and supported marks without copying any clipboard attributes.
function clipboardMarkup(doc, html) {
  const template = doc.createElement("template");
  template.innerHTML = html;
  const blocks = new Set("p div h1 h2 h3 h4 h5 h6 blockquote li pre tr".split(" "));
  function visit(node, encode) {
    if (node.nodeType === 3) return encode(node.data);
    if (node.nodeType !== 1 || /^(script|style|template|iframe|object|svg|math)$/.test(node.localName)) return "";
    const tag = node.localName;
    if (tag === "br") return "<br>";
    const content = Array.from(node.childNodes, (child) => visit(child, encode)).join("");
    if (blocks.has(tag)) return "\n\n" + content.trim() + "\n\n";
    const style = node.style;
    const marks = [
      /^(b|strong)$/.test(tag) || /^(bold|[6-9]00)$/.test(style.fontWeight) ? "strong" : "",
      /^(i|em)$/.test(tag) || /^(italic|oblique)$/.test(style.fontStyle) ? "em" : "",
      tag === "code" ? "code" : "",
    ];
    return marks.filter(Boolean).reduceRight((text, mark) => text ? `<${mark}>${text}</${mark}>` : "", content);
  }
  const render = (encode) => Array.from(template.content.childNodes, (node) => visit(node, encode))
    .join("").trim().replace(/\n{3,}/g, "\n\n");
  return { text: render(literalText), rendered: render(escape) };
}

// Keep one atomic request even when a draft exceeds the ordinary patch
// limit. Byte gaps are relative to the preceding end in the original file.
function sourcePatches(original, pieces, guarded) {
  const ranges = files.map((file) => pieceEdits(original[file], pieces[file]));
  const count = ranges.reduce((sum, edits) => sum + edits.length, 0);
  if (!count && guarded) return [{ file: markdown, start_byte: 0, end_byte: 0, text: "" }];
  const compact = count > 1024;
  const patches = [], groups = {};
  for (const [index, edits] of ranges.entries()) {
    if (!edits.length) continue;
    const file = files[index], source = original[file];
    const group = [];
    let prior = 0, offset = 0;
    for (const { start, end, text, inferred } of edits) {
      const gap = encoder.encode(source.slice(prior, start)).length;
      const size = encoder.encode(source.slice(start, end)).length;
      prior = end;
      offset += gap;
      if (!compact) {
        patches.push({ file, start_byte: offset, end_byte: offset + size, text,
          ...(inferred ? { inferred } : {}) });
      } else {
        const last = group.at(-1);
        // Keep the width of each deletion so another editor's insertion
        // between two removed characters can still merge independently.
        if (!gap && size && !text && last?.[1] === size && last[2] === "") {
          last[3] = (last[3] ?? 1) + 1;
        } else {
          group.push(inferred ? [gap, size, text, "inferred"] : [gap, size, text]);
        }
      }
      offset += size;
    }
    if (compact) groups[file] = group;
  }
  return compact ? groups : patches;
}

function offsets(units) {
  const result = [0];
  for (const unit of units) result.push(result.at(-1) + unit.length);
  return result;
}

// Compare Unicode code points and keep CRLF indivisible. A textarea exposes
// LF, so add back the exact original spelling of the untouched prefix/suffix.
const sourceUnits = (text) => text.match(/\r\n|[\s\S]/gu) ?? [];

function difference(old, next, limit = Infinity, exact = false, tailLimit = Infinity) {
  const comparable = exact ? (text) => text : lf;
  const before = sourceUnits(old), after = sourceUnits(next);
  let first = 0, last = 0, start = 0, visible = 0, tail = 0, visibleTail = 0;
  while (first < Math.min(before.length, after.length) &&
         visible + comparable(before[first]).length <= limit &&
         comparable(before[first]) === comparable(after[first])) {
    visible += comparable(before[first]).length;
    start += before[first++].length;
  }
  while (last < Math.min(before.length, after.length) - first) {
    const unit = comparable(before[before.length - last - 1]);
    if (visibleTail + unit.length > tailLimit ||
        unit !== comparable(after[after.length - last - 1])) break;
    visibleTail += unit.length;
    tail += before[before.length - ++last].length;
  }
  return { start, end: old.length - tail, text: after.slice(first, after.length - last).join("") };
}

// A textarea displays a standalone CR and an LF as separate breaks. If
// an edit brings them together, spell the second break as CRLF so they
// stay distinct without widening the original source selection.
function separateBreaks(before, text, after) {
  const separate = (left, right) => left === "\r" && right === "\n" ? "\r" : "";
  return separate(before, text[0]) + text + separate(text.at(-1) ?? before, after);
}

function textareaEdit(old, next, limit, tailLimit) {
  const { start, end, text } = difference(old, next, limit, false, tailLimit);
  return { start, end, text: separateBreaks(old[start - 1], text, old[end]) };
}

// Strings are unanchored text from snapshot alignment or an older draft.
// Authored text keeps its own identity when sliced or stored for recovery.
const inserted = (piece) => typeof piece === "string" || piece.text !== undefined;
const pieceText = (piece) => typeof piece === "string" ? piece : piece.text;
const pieceLength = (piece) => pieceText(piece)?.length ?? piece.end - piece.start;

const includePoints = { leading: true, trailing: true };

// A deletion can leave two source boundaries at one visible caret. Keep
// its left boundary before any text typed back into the emptied range.
function sourceSpan(start, end, before) {
  return start === end && before ? { start, end, before: true } : { start, end };
}

function slices(pieces, from, to, { cut, leading, trailing, deleting } = {}) {
  const result = [];
  let at = 0;
  for (const piece of pieces) {
    const length = pieceLength(piece);
    const start = Math.max(0, from - at), end = Math.min(length, to - at);
    if (start < end) {
      if (typeof piece === "string") result.push(piece.slice(start, end));
      else if (inserted(piece)) result.push({
        ...piece, start: piece.start + start, text: piece.text.slice(start, end),
      });
      else result.push({ start: piece.start + start, end: piece.start + end });
    } else if (start === end && !inserted(piece)) {
      // Removing the last surviving text between two edits still leaves a
      // known source boundary. Only a new cut creates such a point.
      const keep = (leading || from < at) && (trailing || at < to);
      if (cut || (!length && keep)) {
        const point = piece.start + start;
        let before = piece.before;
        if (deleting && !trailing && at === to) before = true;
        if (deleting && !leading && at === from) before = false;
        result.push(sourceSpan(point, point, before));
      }
    }
    at += length;
  }
  return result;
}

function pieceEdits(original, pieces) {
  const patches = [];
  let at = 0, text = "", additions = [];
  for (const piece of [...pieces, { start: original.length, end: original.length }]) {
    if (inserted(piece)) {
      text += pieceText(piece);
      additions.push(piece);
      continue;
    }
    // Equal characters in a replacement do not restore a removed anchor.
    if (original.slice(at, piece.start) !== text) {
      // A remote deletion can leave an empty slice between insertions.
      // Send one patch at that point, retaining each piece for later cuts.
      const last = patches.at(-1);
      if (at === piece.start && last?.start === at && last.end === at) {
        last.text += text;
        last.additions.push(...additions);
      } else {
        patches.push({ start: at, end: piece.start, text, additions });
      }
    }
    at = piece.end;
    text = "";
    additions = [];
  }
  for (const edit of patches) {
    if (edit.additions.some((piece) => piece.inferred)) edit.inferred = true;
  }
  return patches;
}

// Map shared pieces to coordinates in the frozen cut. Undefined origin
// identifies old source. Within each origin, surviving slices stay in order.
function piecesAfterCut(original, frozen, later) {
  const origins = new Map();
  let at = 0;
  for (const piece of frozen) {
    const length = pieceLength(piece);
    if (typeof piece !== "string" && length) {
      if (!origins.has(piece.origin)) origins.set(piece.origin, { spans: [], index: 0 });
      origins.get(piece.origin).spans.push({ start: piece.start, end: piece.start + length, at });
    }
    at += length;
  }
  return later.flatMap((piece) => {
    if (typeof piece === "string") return [piece];
    const end = piece.start + pieceLength(piece);
    const origin = origins.get(piece.origin);
    const next = [];
    let cursor = piece.start;
    const retain = (stop) => {
      if (cursor >= stop) return;
      next.push(inserted(piece)
        ? { ...piece, start: cursor, text: piece.text.slice(cursor - piece.start, stop - piece.start) }
        : original.slice(cursor, stop));
    };
    while (origin && origin.index < origin.spans.length) {
      const span = origin.spans[origin.index];
      if (piece.start === end && span.start <= end && end <= span.end) {
        const point = span.at + end - span.start;
        return [sourceSpan(point, point, piece.before)];
      }
      if (span.start >= end) break;
      if (span.end > cursor) {
        const start = Math.max(cursor, span.start), stop = Math.min(end, span.end);
        retain(start);
        next.push({ start: span.at + start - span.start, end: span.at + stop - span.start });
        cursor = stop;
      }
      if (span.end > end) break;
      origin.index++;
    }
    retain(end);
    return next;
  });
}

// A full published snapshot does not identify which copy of repeated text
// was edited. Keep only the common outer coordinates. Where prefix and
// suffix compete for the same characters, include them in the changed range.
function publicationEdit(before, after) {
  const forward = difference(before, after, Infinity, true);
  const backward = difference(before, after, 0, true);
  const suffix = before.length - backward.end;
  const start = Math.min(forward.start, before.length - suffix, after.length - suffix);
  const limit = Math.max(0, Math.min(before.length, after.length) - forward.start);
  const tail = Math.min(suffix, limit);
  const end = before.length - tail;
  return { start, end, text: after.slice(start, after.length - tail) };
}

// Match complete words in a mixed paste so a shared letter inside two
// changed words cannot split a comparison. With dense rewrites, try whole
// lines before treating the selection as one unresolved replacement.
const bulkWords = (text) => text.match(/[\p{L}\p{M}\p{N}_]+|[\s\S]/gu) ?? [];
const bulkLines = (text) => text.match(/[^\n]+|\n/g) ?? [];

function bulkEdits(old, visible, next) {
  const edit = difference(old, next);
  if (!old) return [edit];
  const mixed = edit.start !== edit.end && !!edit.text;
  const lines = () => publicationEdits(visible, next, bulkLines,
    () => [{ start: 0, end: visible.length, text: next }]);
  const gaps = publicationEdits(visible, next, mixed ? bulkWords : sourceUnits,
    mixed ? lines : () => [publicationEdit(visible, next)]);
  // Textarea offsets count UTF-16 units with each CRLF displayed as one LF.
  // Apply edits from the end so earlier coordinates stay valid for Undo.
  const at = old === visible ? null : offsets(old.match(/\r\n|[\s\S]/g) ?? []);
  return gaps.reverse().map((gap) => {
    const start = at ? at[gap.start] : gap.start;
    const end = at ? at[gap.end] : gap.end;
    const prior = old.slice(start, end);
    // Keep the entire ambiguous range as one edit. Use matching edges only
    // to restore the spelling of line endings inside a repeated phrase.
    const delta = difference(prior, gap.text);
    const prefix = prior.slice(0, delta.start), suffix = prior.slice(delta.end);
    const before = prefix.at(-1) ?? old[start - 1], after = suffix[0] ?? old[end];
    const text = prefix + separateBreaks(before, delta.text, after) + suffix;
    const inferred = delta.start === delta.end ||
      (text.length > prior.length && (delta.start > 0 || delta.end < prior.length));
    return { start, end, text, inferred };
  });
}

// Keep a match only when every shortest insertion/deletion path uses
// the same pair at that match rank. Ambiguous repeats stay in a single gap.
// Bound the diagonal band and its total size so a publication cannot tie
// up the editor. Outside that budget the conservative outer range still works.
function publicationEdits(before, after, units = sourceUnits,
  fallback = () => [publicationEdit(before, after)]) {
  const left = units(before), right = units(after);
  const n = left.length, m = right.length;
  const band = Math.max(0, Math.min(128, Math.floor((2000000 / (n + 1) - 1) / 2)));
  if (!band || Math.abs(n - m) > band) return fallback();

  const width = 2 * band + 1;
  const index = (i, j) => i * width + (j - i + band);
  const outside = 65535;
  const from = new Uint16Array((n + 1) * width).fill(outside);
  const to = new Uint16Array(from.length).fill(outside);
  const distance = (grid, i, j) => i >= 0 && i <= n && j >= 0 && j <= m && Math.abs(i - j) <= band
    ? grid[index(i, j)] : outside;
  for (const [grid, step] of [[from, 1], [to, -1]]) {
    const row = step === 1 ? 0 : n;
    const column = step === 1 ? 0 : m;
    grid[index(row, column)] = 0;
    for (let i = row; i >= 0 && i <= n; i += step) {
      const first = Math.max(0, i - band), last = Math.min(m, i + band);
      for (let j = step === 1 ? first : last; j >= first && j <= last; j += step) {
        if (i === row && j === column) continue;
        const a = i - step, b = j - step;
        const same = left[Math.min(i, a)] === right[Math.min(j, b)];
        grid[index(i, j)] = Math.min(outside, distance(grid, a, j) + 1,
          distance(grid, i, b) + 1, same ? distance(grid, a, b) : outside);
      }
    }
  }

  const cost = from[index(n, m)];
  // A path leaving the band already needs more edits than this.
  if (cost > band) return fallback();
  const matches = new Int32Array((n + m - cost) / 2).fill(-1);
  for (let i = 0; i < n; i++) {
    for (let j = Math.max(0, i - band); j <= Math.min(m - 1, i + band); j++) {
      const prefix = from[index(i, j)];
      if (left[i] !== right[j] || prefix + to[index(i + 1, j + 1)] !== cost) continue;
      const rank = (i + j - prefix) / 2;
      matches[rank] = matches[rank] === -1 ? index(i, j) : -2;
    }
  }

  const old = offsets(left), next = offsets(right);
  const edits = [];
  let i = 0, j = 0;
  const gap = (a, b) => {
    const text = after.slice(next[j], next[b]);
    if (before.slice(old[i], old[a]) !== text) edits.push({ start: old[i], end: old[a], text });
    i = a + 1;
    j = b + 1;
  };
  for (const match of matches) {
    if (match < 0) continue;
    const row = Math.floor(match / width);
    gap(row, row + match % width - band);
  }
  gap(n, m);
  return edits;
}

const shift = ({ start, end, text }) => text.length - (end - start);
const moveEdit = (edit, offset) => ({ ...edit, start: edit.start + offset, end: edit.end + offset });

function rebaseFile(original, published, draft, pieces, remote) {
  if (!remote.length) return { draft, pieces, edits: [] };
  let localShift = 0, remoteShift = 0, at = 0, index = 0;
  const next = [], edits = [];
  const takeRemote = () => {
    const edit = remote[index++];
    edits.push(moveEdit(edit, localShift));
    remoteShift += shift(edit);
  };
  for (const local of pieceEdits(original, pieces)) {
    const { start, end } = local;
    while (remote[index]?.end <= start) {
      if (overlap(local, remote[index])) return;
      takeRemote();
    }
    if (remote[index] && overlap(local, remote[index])) return;
    next.push(sourceSpan(at, start + remoteShift, !local.text), ...local.additions);
    at = end + remoteShift;
    localShift += shift(local);
  }
  while (index < remote.length) takeRemote();
  next.push({ start: at, end: published.length });

  let cursor = 0;
  const chunks = [];
  for (const { start, end, text } of edits) {
    chunks.push(draft.slice(cursor, start), text);
    cursor = end;
  }
  chunks.push(draft.slice(cursor));
  return { draft: chunks.join(""), pieces: next, edits };
}

function applyRanges(source, edits, start = 0, end = source.length) {
  const chunks = [];
  for (const edit of edits) {
    chunks.push(source.slice(start, edit.start), edit.text);
    start = edit.end;
  }
  return chunks.concat(source.slice(start, end)).join("");
}

function overlap(left, right) {
  // An inferred insertion can be a prefix or suffix. Repeated text can
  // also place it at either edge of a nonempty ambiguous range.
  if ((left.inferred || right.inferred) && (left.start === left.end || right.start === right.end)) {
    return left.start <= right.end && right.start <= left.end;
  }
  return left.start < right.end && right.start < left.end ||
    left.start === left.end && right.start === right.end && left.start === right.start;
}

// Keep independent local edits and unresolved choices in published coordinates.
// A shared edit is already in the published file and shifts later ranges once.
function compareFile(source, local, remote) {
  const edits = [
    ...local.map((edit) => ({ edit, side: "local" })),
    ...remote.map((edit) => ({ edit, side: "published" })),
  ].sort((a, b) => a.edit.start - b.edit.start || a.edit.end - b.edit.end ||
    Number(!!b.edit.inferred) - Number(!!a.edit.inferred));
  const groups = [], incoming = [];
  let group = [], offset = 0, localOffset = 0;
  const finish = () => {
    if (!group.length) return;
    if (group.length === 1) {
      const { edit, side } = group[0];
      if (side === "local") {
        groups.push(moveEdit(edit, offset));
        localOffset += shift(edit);
      } else {
        incoming.push(moveEdit(edit, localOffset));
        offset += shift(edit);
      }
    } else {
      const start = group[0].edit.start;
      const end = group.reduce((maximum, { edit }) => Math.max(maximum, edit.end), start);
      const value = (side) => applyRanges(source,
        group.filter((entry) => entry.side === side).map(({ edit }) => edit), start, end);
      const local = value("local"), published = value("published");
      if (local !== published) {
        const choice = {
          start: start + offset, end: start + offset + published.length,
          originalStart: start, originalEnd: end, original: source.slice(start, end), local, published,
        };
        groups.push(choice);
        incoming.push({ start: start + localOffset, end: start + localOffset + local.length, choice });
      }
      localOffset += local.length - (end - start);
      offset += published.length - (end - start);
    }
    group = [];
  };
  for (const entry of edits) {
    if (!group.some(({ edit, side }) => side !== entry.side && overlap(edit, entry.edit))) finish();
    group.push(entry);
  }
  finish();
  return { groups, incoming };
}

function resolvedFile(published, groups) {
  const pieces = [];
  let at = 0;
  for (const { start, end, text, additions } of groups) {
    if (text === published.slice(start, end)) continue;
    pieces.push(sourceSpan(at, start, !text), ...(additions ?? [text]));
    at = end;
  }
  pieces.push({ start: at, end: published.length });
  return { draft: applyRanges(published, groups), pieces };
}

// Match the owner's merge rule for typing that continued during a save.
// Each map uses final offsets, so a CRLF new on both sides is a pair of
// independent breaks. Keep intentional CRLFs from either writer intact.
function newCRLFs(source, edits, merged) {
  const joins = new Map();
  let offset = 0;
  for (const edit of edits) {
    const edge = (point, prepend) => {
      const at = point + offset;
      if (merged[at - 1] === "\r" && merged[at] === "\n" &&
          !(source[point - 1] === "\r" && source[point] === "\n")) {
        joins.set(at, () => {
          edit.text = prepend ? "\r" + edit.text : edit.text + "\r";
          if (edit.additions) edit.additions.splice(prepend ? 0 : edit.additions.length, 0, "\r");
        });
      }
    };
    edge(edit.start, true);
    offset += shift(edit);
    edge(edit.end, false);
  }
  return joins;
}

function preserveBreaks(published, draft, merged) {
  if (!merged.edits.length || !merged.draft.includes("\r\n")) return merged;
  const local = pieceEdits(published, merged.pieces);
  if (!local.length) return merged;
  const incoming = newCRLFs(draft, merged.edits, merged.draft);
  let changed = false;
  for (const [at, separate] of newCRLFs(published, local, merged.draft)) {
    if (!incoming.has(at)) continue;
    separate();
    incoming.get(at)();
    changed = true;
  }
  return changed ? { ...resolvedFile(published, local), edits: merged.edits } : merged;
}

function applyComparison(published, draft, { groups, incoming }) {
  const edits = incoming.map(({ start, end, choice, text }) =>
    ({ start, end, text: choice ? choice.text : text }));
  return preserveBreaks(published, draft, { ...resolvedFile(published, groups), edits });
}

function mergeFile(original, published, draft, pieces, remote) {
  const rebased = rebaseFile(original, published, draft, pieces, remote);
  if (rebased) return preserveBreaks(published, draft, rebased);
  const comparison = compareFile(original, pieceEdits(original, pieces), remote);
  if (comparison.groups.some((group) => group.text === undefined)) return comparison;
  return applyComparison(published, draft, comparison);
}

function piecesFor(source, value) {
  let at = 0;
  const pieces = [];
  for (const { start, end, text } of publicationEdits(source, value)) {
    // These gaps came from snapshots. Refine their shared edges before
    // building pieces, while no event anchors claim the changed text.
    const delta = publicationEdit(source.slice(start, end), text);
    pieces.push(sourceSpan(at, start + delta.start, !delta.text), delta.text);
    at = start + delta.end;
  }
  pieces.push({ start: at, end: source.length });
  return pieces;
}

function remapPosition(position, edits) {
  if (!position || !edits.length) return position;
  const at = (point) => {
    let offset = 0;
    for (const edit of edits) {
      if (point < edit.start) break;
      if (point <= edit.end) return;
      offset += shift(edit);
    }
    return point + offset;
  };
  const selection = position.selection?.map(at);
  if (selection?.includes(undefined) || position.selection && edits.some(({ start, end }) =>
    Math.min(...position.selection) < start && Math.max(...position.selection) > end)) return;
  const reading = position.reading && at(position.reading.at);
  if (position.reading && reading === undefined) return;
  return { ...position, selection, reading: position.reading && { ...position.reading, at: reading } };
}

const modes = ["interact", "edit", "source"];
const files = [markdown, "artifact.css", "artifact.js"];
const saveInterval = 350;
const saveDeadline = 15000;
const rejectedEdits = new Set([
  "bad_params", "bad_revision", "forbidden", "invalid_encoding", "invalid_range",
  "not_live", "person_only", "refused", "request_reused", "too_large",
]);
const anchors = (snapshot) => Object.fromEntries(
  files.map((file) => [file, [{ start: 0, end: snapshot[file].length }]]),
);
const sameFiles = (a, b) => files.every((file) => a[file] === b[file]);

export class CanvasV5Editor {
  publicationRanges = new WeakMap();
  noticeCuts = [];
  notices = [];

  constructor({ label, call, mode, requestId, theme, shortcut, settled, storage }) {
    Object.assign(this, { label, call, mode, requestId, theme, shortcut, settled, storage });
    this.marker = "data-span-" + requestId();
    this.toolbar = document.createElement("div");
    this.toolbar.className = "canvas-v5-toolbar";
    this.toolbar.setAttribute("role", "group");
    this.toolbar.setAttribute("aria-label", label("canvas.editor.mode"));
    this.buttons = modes.map((name) => this.button(this.toolbar, name, () => mode(name)));
    this.recoveryStatus = document.createElement("span");
    this.recoveryStatus.setAttribute("role", "status");
    this.toolbar.append(this.recoveryStatus);
    this.copyButton = this.button(this.toolbar, "copyDraft", () => this.copyDraft());
    this.copyField = document.createElement("textarea");
    this.copyField.hidden = true;
    this.copyField.readOnly = true;
    this.copyField.setAttribute("aria-label", label("canvas.editor.copyDraft"));
    this.toolbar.append(this.copyField);
    this.warnExit = (event) => {
      event.preventDefault();
      event.returnValue = true;
    };
    this.root = document.createElement("div");
    this.root.className = "canvas-v5-editor";
    this.controls = document.createElement("div");
    this.controls.className = "canvas-v5-toolbar";
    this.status = document.createElement("span");
    this.status.setAttribute("aria-live", "polite");
    this.controls.append(this.status);
    this.saveButton = this.button(this.controls, "save", () => this.flush());
    this.compareButton = this.button(this.controls, "compare", () => this.openComparison());
    this.refreshButton = this.button(this.controls, "refresh", () => this.read());
    this.undoButton = this.button(this.controls, "undoInterpretation", () => {
      const doc = this.frame?.contentDocument;
      if (doc && this.undo(doc)) doc.body.focus();
    });
    this.sourceButton = this.button(this.controls, "openSource", () => {
      if (this.projectionBlocked) this.file = markdown;
      mode("source");
    });
    this.commands = document.createElement("div");
    this.commands.className = "canvas-v5-toolbar canvas-v5-commands";
    for (const name of Object.keys(formats)) {
      this.button(this.commands, name, () => {
        const doc = this.frame?.contentDocument;
        if (doc) this.format(doc, this.richPrefix, name);
      });
    }
    this.pasteButton = this.button(this.commands, "pasteLiteral", () => this.pasteFromHost());
    this.commands.addEventListener("pointerdown", (event) => {
      if (event.target.closest("button")) event.preventDefault();
    });
    this.surface = document.createElement("div");
    this.root.append(this.controls, this.commands, this.surface);
    this.file = markdown;
    this.position = new CanvasPosition();
    this.connected = true;
    this.editVersion = 0;
    this.show("interact");
    this.restoring = true;
    this.restore();
  }

  async restore() {
    const draft = await this.storage.open();
    this.restoring = false;
    if (draft?.base) {
      this.adopt({
        revision: draft.base, files: draft.original,
        published_revision: draft.base, presentation: draft.presentation,
      });
      Object.assign(this, {
        draft: draft.draft, pieces: draft.pieces, editVersion: draft.version,
        frozen: draft.frozen, acknowledged: draft.acknowledged, blocked: draft.blocked,
        saveError: draft.error, visibleSaved: draft.visibleSaved,
        guarded: draft.guarded, needsComparison: draft.needsComparison, comparisonInput: draft.comparisonInput,
      });
      const target = draft.comparisonTarget;
      if (target) {
        this.latest = Math.max(this.latest, target.published_revision);
        if (target.saved) this.savedSnapshot = target;
        else this.publication = target;
      }
      this.recovered = true;
      this.noticeCuts = (draft.noticeCuts ?? []).map((cut) => ({
        ...cut, baseFiles: this.frozen?.files ?? this.original,
      }));
    }
    this.notices = draft?.notices ?? [];
    // Earlier clients persisted definitively rejected proposals as frozen.
    if (this.blocked && this.frozen) this.rejectProposal(this.frozen);
    this.noticeContext ??= draft?.noticeContext;
    for (const [intent, revision] of this.openingNotices ?? []) {
      this.noticeCut(intent, revision);
    }
    this.openingNotices = null;
    this.noticesChanged?.();
    this.render();
    if (this.active !== "interact") this.openEditor();
    if (!this.pending) this.settled();
  }

  openEditor() {
    if (this.restoring) return;
    if (!this.base) this.read();
    if (this.recovered) {
      this.recovered = false;
      if (this.saveError === "unconfirmed") this.saveError = null;
      this.describe();
      this.schedule();
    }
    this.syncPublished();
  }

  async copyDraft() {
    const text = JSON.stringify(this.draft, null, 2);
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      this.copyField.value = text;
      this.copyField.hidden = false;
      this.copyField.focus();
      this.copyField.select();
    }
  }

  persist() {
    const failed = this.storageFailed;
    const pending = this.pending || this.noticeCuts.length;
    this.storageFailed = pending || this.notices.length
      ? !this.storage.write({
        ...(pending ? this.pendingSnapshot() : {}),
        notices: this.notices, noticeContext: this.noticeContext,
      })
      : !this.storage.remove();
    if (this.storageFailed) window.addEventListener("beforeunload", this.warnExit);
    else window.removeEventListener("beforeunload", this.warnExit);
    if (failed !== this.storageFailed) this.noticeStorageChanged?.();
  }

  button(parent, name, action) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn";
    button.textContent = this.label("canvas.editor." + name);
    button.addEventListener("click", (event) => {
      if (event.isTrusted) action();
    });
    parent.append(button);
    return button;
  }

  show(mode) {
    if (mode === "interact") this.cancelDrag?.();
    this.active = mode;
    this.literalPaste = this.literalChord = false;
    this.commands.hidden = mode !== "edit";
    this.typing = null;
    this.buttons.forEach((button, index) => button.setAttribute("aria-pressed", modes[index] === mode));
    if (this.dialog?.open) this.dialog.close();
    this.root.hidden = mode === "interact";
    this.describe();
    if (mode === "interact") return;
    this.render();
    this.openEditor();
  }

  setTheme(vars) {
    if (this.frame?.contentDocument?.documentElement) themeDocument(this.frame.contentDocument, vars);
  }

  published(revision) {
    this.latest = Math.max(this.latest ?? 0, revision);
    this.describe();
    this.syncPublished();
  }

  describe(message) {
    if (message !== undefined) this.message = message;
    const base = this.base ? this.label("canvas.editor.base", { revision: this.base }) : "";
    const update = this.latest > this.base ? this.label("canvas.editor.newer") : "";
    const saving = this.storageFailed ? "unsaved" :
      this.pending || this.composing ? "pending" : this.acknowledged ? "saved" : "";
    const status = saving && this.label("canvas.editor." + saving);
    this.recoveryStatus.textContent = this.active === "interact" && this.pending ? status : "";
    this.recoveryStatus.hidden = !this.recoveryStatus.textContent;
    this.recoveryStatus.dataset.saveState = this.recoveryStatus.textContent ? saving : "";
    this.copyButton.hidden = !this.storageFailed;
    if (!this.storageFailed) {
      this.copyField.hidden = true;
      this.copyField.value = "";
    }
    this.status.dataset.saveState = saving;
    this.status.textContent = [base, status,
      this.saveError && this.label("canvas.editor." + this.saveError),
      (this.projectionBlocked && this.active === "edit" || this.message) &&
      this.label("canvas.editor." + (this.projectionBlocked && this.active === "edit" ? "refused" : this.message)), update].filter(Boolean).join(" · ");
    this.compareButton.hidden = !this.comparison && !this.needsComparison;
    this.compareButton.disabled = this.composing || !!this.saving || this.syncing;
    this.saveButton.disabled = !this.pending || this.saving || this.reading || this.composing ||
      !this.connected || this.blocked || !!this.savedSnapshot || !!this.comparison || this.needsComparison;
    this.refreshButton.disabled = this.pending || this.reading || this.composing;
    this.undoButton.hidden = this.active !== "edit" || !this.conversion;
    this.undoButton.disabled = !this.canUndo();
    this.pasteButton.setAttribute("aria-pressed", String(this.literalPaste));
    for (const button of this.commands.children) {
      button.disabled = !this.original || this.composing || this.projectionBlocked;
    }
    this.sourceButton.hidden = this.active !== "edit" || (!this.projectionBlocked && this.message !== "refused");
  }

  adopt(result) {
    this.base = result.revision;
    this.latest = Math.max(this.latest ?? 0, result.published_revision);
    this.original = result.files;
    this.presentation = { start_byte: result.presentation.start_byte, styles: result.presentation.styles };
    const header = encoder.encode(result.files[markdown]).subarray(0, result.presentation.start_byte);
    this.prefix = new TextDecoder("utf-8", { ignoreBOM: true }).decode(header).length;
  }

  async read() {
    if (this.restoring || this.reading || this.pending || this.composing) return;
    this.reading = true;
    const version = this.editVersion;
    this.describe("loading");
    try {
      const result = await this.call("source.read", {});
      // A person can start typing while an explicit refresh is in flight.
      if (version !== this.editVersion || this.composing) return;
      this.capturePosition();
      this.publication = null;
      this.conversion = null;
      this.blockCaret = undefined;
      this.typing = null;
      this.acknowledged = null;
      this.visibleSaved = null;
      this.blocked = false;
      this.saveError = null;
      this.adopt(result);
      this.draft = { ...result.files };
      this.pieces = anchors(result.files);
      this.render();
    } catch {
      if (version === this.editVersion && !this.composing) this.describe("readError");
    } finally {
      this.reading = false;
      if (this.message === "loading") this.message = "";
      this.describe();
      this.syncPublished();
      this.schedule();
    }
  }

  change(file, { start, end, text }) {
    this.applyChanges(file, [{ start, end, text }]);
  }

  applyChanges(file, edits, history, basis) {
    this.comparison = null;
    this.conversion = null;
    this.typing = null;
    this.blockCaret = undefined;
    for (const edit of edits) {
      const { start, end, text } = edit;
      const source = this.draft[file];
      const pieces = this.pieces[file];
      // Capture the removed spans before each step of a grouped Undo or Redo.
      history?.push({
        start, end: start + text.length, text: source.slice(start, end),
        basis, pieces: slices(pieces, start, end, includePoints),
      });
      const restored = history && edit.basis === basis ? edit.pieces : null;
      // A history entry already owns both endpoints. Copying them into
      // either neighboring slice as well can repeat a deletion on Undo.
      // Consecutive Undo deletions of saved keystrokes form one deletion.
      const cut = !restored && start < end && !(edit.basis && !text);
      const leading = !restored && start === end;
      const deleting = cut && !text;
      const left = slices(pieces, 0, start, { cut, leading: true, deleting });
      const right = slices(pieces, end, source.length, { cut, leading, trailing: true, deleting });
      // Ordinarily typing extends the preceding edit. At a deletion, put
      // the new text between its boundaries instead of before both.
      if (leading && right[0]?.before) {
        let count = 1;
        while (right[count]?.before) count++;
        left.push(...right.splice(0, count));
      }
      this.pieces[file] = [
        ...left,
        ...(restored ?? (text ? [{
          origin: this.requestId(), start: 0, text, inferred: edit.inferred,
        }] : [])),
        ...right,
      ];
      this.draft[file] = source.slice(0, start) + text + source.slice(end);
    }
    this.editVersion += 1;
    if (this.blocked) {
      this.blocked = false;
      this.saveError = null;
    }
    // Rich input finishes installing its projection before retrying a held snapshot.
    if (this.savedSnapshot || this.publication) queueMicrotask(() => this.retryPublication());
    this.persist();
    this.describe("");
    this.schedule();
  }

  get dirty() {
    return !!this.original && !sameFiles(this.draft, this.frozen?.files ?? this.visibleSaved ?? this.original);
  }

  get pending() {
    return !!this.frozen || this.dirty || !!this.guarded;
  }

  // Pending ranges use the frozen files while a proposal is outstanding.
  pendingSnapshot() {
    // Combination fields identify ranges in a particular published snapshot.
    // Rebuild that comparison after reload, even if the owner has moved on.
    const target = this.comparisonInput && (this.savedSnapshot ?? this.publication);
    const comparisonTarget = target ? {
      revision: target.revision, published_revision: target.published_revision,
      files: target.files, changes: target.changes,
      presentation: target.presentation, saved: !!this.savedSnapshot,
    } : undefined;
    return structuredClone({
      base: this.base, original: this.original, presentation: this.presentation,
      draft: this.draft, pieces: this.pieces,
      version: this.editVersion, frozen: this.frozen, acknowledged: this.acknowledged,
      blocked: this.blocked, error: this.saveError, visibleSaved: this.visibleSaved,
      guarded: this.guarded, needsComparison: this.needsComparison,
      comparisonInput: this.comparisonInput, comparisonTarget,
      // Every unresolved cut is anchored to the current frozen batch or base.
      noticeCuts: this.noticeCuts.map(({ baseFiles, ...cut }) => cut),
    });
  }

  noticeCut(intent, published) {
    if (this.restoring) {
      (this.openingNotices ??= []).push([intent, published]);
      return;
    }
    intent.edit_version = this.editVersion;
    this.notices.push(intent);
    if (!this.pending && !this.noticeCuts.length) {
      intent.cutoff = Math.max(published ?? 0, this.base ?? 0);
      intent.local_unpublished = false;
    } else {
      this.noticeCuts.push({
        request_id: intent.request_id,
        version: this.editVersion, files: { ...this.draft }, pieces: { ...this.pieces },
        baseFiles: this.frozen?.files ?? this.original,
      });
    }
    this.persist();
    this.noticesChanged();
    if (this.noticeCuts.length) this.flush();
  }

  settleNoticeCut(cut, revision, unpublished) {
    const intent = this.notices.find(({ request_id }) => request_id === cut.request_id);
    intent.cutoff = revision;
    intent.local_unpublished = unpublished;
  }

  settleNoticeCuts(revision, version, unpublished) {
    if (!(this.noticeCuts[0]?.version <= version)) return;
    while (this.noticeCuts[0]?.version <= version) {
      this.settleNoticeCut(this.noticeCuts.shift(), revision, unpublished);
    }
    this.persist();
    this.noticesChanged();
  }

  rebaseNoticeCuts(original, published, ranges) {
    for (const cut of this.noticeCuts) {
      if (cut.baseFiles !== original || cut.conflict) continue;
      const updates = files.map((file, index) =>
        mergeFile(original[file], published[file], cut.files[file], cut.pieces[file], ranges[index]));
      if (updates.some((update) => update.groups)) {
        cut.conflict = true;
        continue;
      }
      cut.baseFiles = published;
      cut.files = Object.fromEntries(files.map((file, index) => [file, updates[index].draft]));
      cut.pieces = Object.fromEntries(files.map((file, index) => [file, updates[index].pieces]));
    }
  }

  schedule() {
    if (this.noticeCuts.length && !this.saving && this.saveError !== "unconfirmed") {
      this.flush();
    }
    if (this.timer || this.composing || this.recovered || this.savedSnapshot || !this.connected ||
        this.blocked || this.comparison || this.needsComparison || this.saveError === "unconfirmed" || !this.pending) return;
    this.timer = setTimeout(() => this.flush(), saveInterval);
  }

  connection(connected) {
    const reconnected = connected && !this.connected;
    this.connected = connected;
    if (reconnected && this.frozen && this.saveError === "unconfirmed" && !this.frozen.retried) {
      this.frozen.retried = true;
      this.saveError = null;
    }
    // A cached transcript can open Edit before the first socket welcome.
    if (reconnected && !this.base && this.active !== "interact" && this.message === "readError") {
      this.read();
    }
    this.describe();
    this.syncPublished();
    this.schedule();
  }

  // Freeze one cut synchronously. Success covers that version only.
  flush() {
    clearTimeout(this.timer);
    this.timer = null;
    if (this.saving) return this.saving;
    if (this.recovered) return;
    if (this.noticeCuts.length && (this.blocked || this.comparison || this.needsComparison)) {
      this.settleNoticeCuts(this.savedSnapshot?.revision ?? this.base, Infinity, true);
    }
    if ((!this.pending && !this.noticeCuts.length) || this.reading || this.syncing ||
        this.savedSnapshot || this.composing || !this.connected || this.blocked || this.comparison ||
        this.needsComparison) return;
    if (!this.frozen) {
      while (this.noticeCuts.length) {
        const cut = this.noticeCuts[0];
        if (!cut.conflict && (this.guarded || !sameFiles(cut.files, this.original))) break;
        this.settleNoticeCuts(this.base, cut.version, !!cut.conflict);
      }
      if (!this.pending && !this.noticeCuts.length) return;
      const cut = this.noticeCuts[0];
      const snapshot = cut?.files ?? this.draft;
      const basePieces = cut?.pieces ?? this.pieces;
      const patches = sourcePatches(this.original, basePieces, this.guarded);
      this.frozen = {
        basePieces,
        proposal: {
          base: this.base, request_id: this.requestId(), patches, include_changes: true,
          ...(this.guarded ? { require_current: true } : {}),
        },
        files: { ...snapshot }, version: cut?.version ?? this.editVersion,
      };
      const frozenAnchors = anchors(this.frozen.files);
      const afterCut = (pieces) => Object.fromEntries(files.map((file) => [
        file, pieces[file] === basePieces[file] ? frozenAnchors[file] :
          piecesAfterCut(this.original[file], basePieces[file], pieces[file]),
      ]));
      this.pieces = !cut || this.editVersion === cut.version ? frozenAnchors : afterCut(this.pieces);
      for (const waiting of this.noticeCuts) {
        if (waiting.conflict) continue;
        waiting.baseFiles = this.frozen.files;
        waiting.pieces = waiting === cut ? frozenAnchors : afterCut(waiting.pieces);
      }
    }
    this.saveError = null;
    this.persist();
    // If writing the frozen identity fails, remove the older snapshot before
    // sending. Otherwise it could be recovered and sent with a different ID.
    if (this.storageFailed && (this.notices.length || !this.storage.remove())) {
      this.describe();
      return;
    }
    this.saving = this.publish(this.frozen);
    this.describe();
    return this.saving;
  }

  async saveCall(op, params) {
    let timer;
    try {
      return await Promise.race([
        this.call(op, params),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error("Save response timed out")), saveDeadline);
        }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  }

  // Only a definitive refusal releases the request ID. The draft and any
  // later notice cuts are still addressed to the unpublished frozen files.
  rejectProposal(frozen, conflict = false) {
    const basePieces = frozen.basePieces ?? Object.fromEntries(files.map((file) =>
      [file, piecesFor(this.original[file], frozen.files[file])]));
    const onBase = (pieces) => Object.fromEntries(files.map((file) => [file,
      pieces[file].flatMap((piece) => inserted(piece) ? [piece] :
        slices(basePieces[file], piece.start, piece.end,
          piece.start === piece.end ? { cut: true } : includePoints)),
    ]));
    this.pieces = onBase(this.pieces);
    this.frozen = null;
    if (conflict) {
      this.needsComparison = true;
      this.publication = null;
      this.settleNoticeCuts(this.base, Infinity, true);
      return;
    }
    for (const cut of this.noticeCuts) {
      if (cut.version <= frozen.version || cut.conflict) continue;
      cut.pieces = onBase(cut.pieces);
      cut.baseFiles = this.original;
    }
    this.blocked = this.editVersion === frozen.version;
    this.saveError = this.blocked ? "rejected" : null;
    this.settleNoticeCuts(this.base, frozen.version, true);
  }

  async publish(frozen) {
    try {
      if (!frozen.revision) {
        const result = await this.saveCall("source.edit", frozen.proposal);
        if (result.status !== "ok") {
          this.latest = Math.max(this.latest ?? 0, result.current ?? 0);
          this.rejectProposal(frozen, result.status === "conflict");
          return;
        }
        frozen.revision = result.revision;
        frozen.changes = result.changes;
        this.persist();
      }
      const result = await this.saveCall("source.read", { revision: frozen.revision });
      if (result.revision !== frozen.revision) throw new Error("Unexpected saved revision");
      this.latest = Math.max(this.latest ?? 0, result.published_revision);
      this.savedSnapshot = { ...result, changes: frozen.changes };
      this.settleNoticeCuts(result.revision, frozen.version, false);
      this.retryPublication();
    } catch (error) {
      if (!frozen.revision && rejectedEdits.has(error.code)) {
        this.rejectProposal(frozen);
      } else {
        this.saveError = "unconfirmed";
      }
    } finally {
      this.saving = null;
      this.persist();
      this.describe();
      this.syncPublished();
      this.schedule();
      if (!this.pending) this.settled();
    }
  }

  async syncPublished() {
    this.retryPublication();
    if (this.active === "interact" || !this.base || this.latest <= this.base ||
        this.frozen || this.saving || this.reading || this.syncing || this.composing ||
        this.blocked || !this.connected || this.comparison || this.publication?.revision === this.latest) return;
    const base = this.base;
    const target = this.latest;
    this.syncing = true;
    this.describe();
    try {
      const result = await this.saveCall("source.read", { changes_since: base });
      if (this.base === base && result.revision > base) {
        this.latest = Math.max(this.latest, result.published_revision);
        this.publication = result;
        this.retryPublication();
      }
    } catch {
      // The visible draft remains usable. Reconnect or Refresh can retry.
    } finally {
      this.syncing = false;
      if (this.latest > target) this.syncPublished();
      this.describe();
      this.schedule();
    }
  }

  retryPublication() {
    if (this.recovered || this.composing || this.reading || this.blocked || this.comparison) return;
    const saved = this.savedSnapshot;
    const result = saved ?? this.publication;
    if (!result || !saved && (this.active === "interact" || this.frozen || this.saving)) return;
    if (!saved && result.revision <= this.base) {
      this.publication = null;
      return;
    }
    const original = saved ? this.frozen.files : this.original;
    let ranges = this.publicationRanges.get(result);
    if (!ranges) {
      ranges = files.map((file) => {
        // The owner records code-point ranges. Editor selections use UTF-16.
        const changes = result.changes?.[file];
        if (!changes) return original[file] === result.files[file] ? [] :
          publicationEdits(original[file], result.files[file]);
        if (!changes.length) return [];
        const at = offsets(original[file]);
        return changes.map(([start, end, text, origin]) => ({
          start: at[start], end: at[end], text, inferred: origin === "inferred",
        }));
      });
      this.publicationRanges.set(result, ranges);
    }
    const updates = files.map((file, index) =>
      mergeFile(original[file], result.files[file], this.draft[file], this.pieces[file], ranges[index]));
    if (updates.some(({ groups }) => groups)) {
      this.settleNoticeCuts(saved ? result.revision : this.base, Infinity, true);
      this.comparison = { result, updates };
      this.conversion = null;
      this.describe();
      return;
    }
    // Send pending patches against the revision they were authored on.
    // Only the owner can acknowledge them, even if the snapshots match.
    if (!saved && !this.needsComparison && this.pending) return;
    const draft = Object.fromEntries(files.map((file, index) => [file, updates[index].draft]));
    const pieces = Object.fromEntries(files.map((file, index) => [file, updates[index].pieces]));

    const file = this.active === "edit" ? markdown : this.file;
    const edits = updates[files.indexOf(file)].edits;
    const doc = this.active === "edit" && this.frame?.contentDocument;
    const markupChanged = draft[markdown] !== this.draft[markdown];
    const position = this.capturePosition() ??
      (this.projectionBlocked ? this.position.get(markdown, this.draft[markdown]) : undefined);
    const mapped = remapPosition(position, edits);
    if (position && !mapped) return;

    const presentation = doc && draftPresentation(draft[markdown], result.files[markdown], result.presentation);
    const stylesChanged = presentation && (draft["artifact.css"] !== this.draft["artifact.css"] ||
      presentation.replace !== this.richReplace);
    let rich;
    if (presentation && this.rich && (markupChanged || presentation.prefix !== this.richPrefix)) {
      if (this.selected(doc) && !position?.selection) return;
      rich = this.project(doc, draft[markdown], presentation.prefix, null);
      const offsets = rich.spans.filter(({ node, text }) => node?.nodeType === 3 && text)
        .map(({ offsets }) => offsets);
      if (mapped?.selection?.some((at) => !offsets.some((range) => range.includes(at)))) return;
    }

    const previousBase = this.base;
    // Only the next revision of this exact frozen batch can carry a gesture.
    const unchangedSave = saved && result.revision === previousBase + 1 &&
      this.latest === result.revision && sameFiles(this.frozen.files, result.files) &&
      sameFiles(this.draft, draft) && !rich && !stylesChanged;

    this.rebaseNoticeCuts(original, result.files, ranges);
    this.adopt(result);
    this.draft = draft;
    this.pieces = pieces;
    this.visibleSaved = null;
    this.publication = null;
    if (updates.some(({ edits }) => edits.length)) this.conversion = null;
    this.needsComparison = false;
    if (saved) {
      this.guarded = false;
      this.comparisonInput = null;
      this.acknowledged = { revision: result.revision, version: this.frozen.version };
      this.frozen = null;
      this.savedSnapshot = null;
      this.saveError = null;
    }
    this.position.remember(this.active, file, draft[file], mapped);
    if (this.active === "source" && edits.length && this.textarea) {
      this.textarea.value = draft[file];
      this.restorePosition();
    }
    if (this.active === "edit" && (this.projectionBlocked || doc && !presentation)) {
      this.render();
    }
    if (rich) {
      this.blockCaret = undefined;
      this.typing = this.conversion = this.selection = null;
      this.richPrefix = presentation.prefix;
      this.install(doc, rich);
    }
    if (doc && this.rich && stylesChanged) {
      this.richReplace = presentation.replace;
      this.installStyles(doc);
    }
    if (doc && (rich || stylesChanged)) this.restorePosition(document.activeElement === this.frame);
    if (unchangedSave) this.acknowledgeDrag?.(previousBase);
    this.persist();
    this.describe();
    if (this.latest > this.base) queueMicrotask(() => this.syncPublished());
    this.schedule();
    if (!this.pending) this.settled();
  }

  async openComparison() {
    await this.syncPublished();
    if (!this.comparison || this.composing || this.dialog?.open || this.root.hidden) return;
    const comparison = this.comparison;
    const { result, updates } = comparison;
    const dialog = this.dialog = document.createElement("dialog");
    dialog.className = "canvas-v5-comparison";
    const title = document.createElement("h2");
    title.textContent = this.label("canvas.editor.compare");
    dialog.setAttribute("aria-label", title.textContent);
    const revisions = document.createElement("p");
    revisions.textContent = this.label("canvas.editor.compareRevision", { revision: result.revision });
    dialog.append(title, revisions);
    const choices = [];
    for (const [index, { groups }] of updates.entries()) {
      if (!groups) continue;
      for (const group of groups) {
        if (group.text !== undefined) continue;
        // Distinct conflicts can collapse onto the same published point.
        const identity = [result.revision, files[index], group.start, group.end, group.local];
        const key = JSON.stringify([...identity, group.originalStart, group.originalEnd]);
        const legacy = this.comparisonInput?.[JSON.stringify(identity)];
        const unique = legacy !== undefined && !groups.some((other) => other !== group &&
          other.start === group.start && other.end === group.end && other.local === group.local);
        const section = document.createElement("fieldset");
        const legend = document.createElement("legend");
        legend.textContent = files[index];
        section.append(legend);
        for (const side of ["original", "local", "published"]) {
          const label = document.createElement("strong");
          label.textContent = this.label("canvas.editor." + side);
          const value = document.createElement("pre");
          value.textContent = group[side] || this.label("canvas.editor.empty");
          section.append(label, value);
        }
        const field = document.createElement("textarea");
        const label = document.createElement("label");
        label.textContent = this.label("canvas.editor.combine");
        label.append(field);
        const value = this.comparisonInput?.[key] ?? (unique ? legacy : undefined);
        const choice = { group, value, composing: false };
        choices.push(choice);
        field.value = choice.value ?? "";
        const set = (value) => {
          choice.value = value;
          (this.comparisonInput ??= {})[key] = value;
          this.persist();
          apply.disabled = choices.some((item) => item.value === undefined || item.composing);
        };
        const actions = document.createElement("div");
        this.button(actions, "keepLocal", () => { field.value = group.local; set(group.local); });
        this.button(actions, "keepPublished", () => { field.value = group.published; set(group.published); });
        const sync = () => {
          const old = choice.value ?? "";
          const { start, end, text } = textareaEdit(old, field.value);
          set(old.slice(0, start) + text + old.slice(end));
        };
        field.addEventListener("compositionstart", () => {
          choice.composing = true;
          apply.disabled = true;
        });
        field.addEventListener("compositionend", () => { choice.composing = false; sync(); });
        field.addEventListener("input", (event) => {
          if (!choice.composing && !event.isComposing) sync();
        });
        section.append(actions, label);
        dialog.append(section);
      }
    }
    const actions = document.createElement("footer");
    this.button(actions, "cancelComparison", () => dialog.close());
    const apply = this.button(actions, "applyResolution", () => {
      for (const { group, value } of choices) group.text = value;
      this.resolveComparison(comparison);
      dialog.close();
    });
    apply.disabled = choices.some(({ value }) => value === undefined);
    dialog.append(actions);
    dialog.addEventListener("close", () => dialog.remove(), { once: true });
    this.root.append(dialog);
    dialog.showModal();
  }

  resolveComparison({ result, updates }) {
    this.capturePosition();
    for (const [index, file] of files.entries()) {
      const update = updates[index];
      const resolved = update.groups ?
        applyComparison(result.files[file], this.draft[file], update) : update;
      this.draft[file] = resolved.draft;
      this.pieces[file] = resolved.pieces;
    }
    this.adopt(result);
    this.frozen = this.savedSnapshot = this.publication = this.comparison = null;
    this.visibleSaved = this.acknowledged = this.saveError = null;
    this.needsComparison = false;
    this.guarded = true;
    this.editVersion += 1;
    this.persist();
    this.render();
    this.flush();
  }

  capturePosition() {
    if (this.root.hidden || !this.draft) return;
    if (this.active === "source" && this.textarea?.clientHeight) {
      const source = this.draft[this.file];
      const position = captureSource(this.textarea, source);
      this.position.remember("source", this.file, source, position);
      return position;
    }
    const doc = this.frame?.contentDocument;
    if (this.active === "edit" && doc?.body && this.rich && this.frame.getBoundingClientRect().height) {
      const position = captureDocument(doc, richPosition(this.rich));
      this.position.remember("edit", markdown, this.rich.source, position);
      return position;
    }
  }

  restorePosition(select = true) {
    if (this.active === "source" && this.textarea?.clientHeight) {
      const source = this.draft[this.file];
      restoreSource(this.textarea, source, this.position.get(this.file, source));
    } else if (this.active === "edit" && this.rich) {
      const position = this.position.get(markdown, this.rich.source);
      restoreDocument(this.frame.contentDocument, richPosition(this.rich), position, select);
    }
  }

  render() {
    this.cancelDrag?.();
    this.cancelDrag = null;
    this.acknowledgeDrag = null;
    this.projectionBlocked = false;
    this.surface.replaceChildren();
    this.textarea = null;
    this.frame = null;
    this.rich = null;
    this.generatedButtons = [];
    this.editorSheets = [];
    this.selection = null;
    this.describe();
    if (!this.original || this.active === "interact") return;
    if (this.active === "source") this.renderSource();
    else this.renderRich();
  }

  renderSource() {
    const select = document.createElement("pick-chip");
    select.setAttribute("aria-label", this.label("canvas.editor.file"));
    select.options = files;
    select.value = this.file;
    const textarea = this.textarea = document.createElement("textarea");
    textarea.setAttribute("aria-label", this.file);
    textarea.spellcheck = false;
    textarea.value = this.draft[this.file];
    const undo = [], redo = [];
    let tracked = this.draft[this.file], coordinateSource, basis;
    select.onPick = (_event, file) => {
      this.capturePosition();
      undo.length = redo.length = 0;
      this.file = file;
      tracked = textarea.value = this.draft[this.file];
      textarea.setAttribute("aria-label", this.file);
      this.restorePosition();
    };
    let edge = Infinity, anchor, retyped;
    const forgetSelection = () => { retyped = undefined; };
    textarea.addEventListener("blur", forgetSelection);
    textarea.addEventListener("pointerdown", forgetSelection);
    textarea.addEventListener("keydown", (event) => {
      if (/^(Arrow|Home|End|Page)/.test(event.key)) forgetSelection();
    });
    textarea.addEventListener("compositionstart", () => {
      forgetSelection();
      const { selectionStart, selectionEnd, value } = textarea;
      anchor = { type: "insertCompositionText", start: selectionStart, end: selectionEnd, value };
      edge = selectionStart;
      this.composing = true;
      select.disabled = true;
      this.describe();
    });
    textarea.addEventListener("compositionend", (event) => {
      this.composing = false;
      select.disabled = false;
      sync(event);
      queueMicrotask(() => this.syncPublished());
      this.describe();
      this.schedule();
    });
    textarea.addEventListener("beforeinput", (event) => {
      if (this.composing || event.isComposing) return;
      const { selectionStart, selectionEnd, value } = textarea;
      const prior = retyped;
      forgetSelection();
      if (prior && event.inputType === "insertText" && prior.value === value &&
          prior.pieces === this.pieces[this.file] &&
          prior.end === selectionStart && selectionStart === selectionEnd) {
        edge = prior.start;
        anchor = prior;
        return;
      }
      // A typed character replaces the full selection, even if it matches
      // its first or last character. Only bulk input needs to recover
      // unchanged outer text and line endings from a whole-field snapshot.
      const typed = event.inputType === "insertText" && /^.$/u.test(event.data);
      const whole = selectionStart === 0 && selectionEnd === value.length;
      edge = whole && !typed ? Infinity : selectionStart;
      anchor = { type: event.inputType, start: selectionStart, end: selectionEnd, value };
    });
    const sync = (event) => {
      const limit = edge, gesture = anchor;
      const composed = event.type === "compositionend";
      const inputType = composed ? "insertCompositionText" : event.inputType;
      edge = Infinity;
      anchor = undefined;
      const old = this.draft[this.file], visible = lf(old), next = textarea.value;
      const history = inputType === "historyUndo" ? undo : inputType === "historyRedo" ? redo : null;
      const previous = history?.at(-1);
      if (visible === next && !previous?.repairPaste) {
        // Typing "xy" over a selected "x" starts with a no-op. Keep its
        // selection for the next keystroke without creating a dirty draft.
        if (inputType === "insertText" && gesture?.type === inputType &&
            gesture.value === visible && gesture.start < gesture.end &&
            event.data === visible.slice(gesture.start, gesture.end) &&
            textarea.selectionStart === gesture.end && textarea.selectionEnd === gesture.end) {
          retyped = { ...gesture, pieces: this.pieces[this.file] };
        }
        return;
      }
      if (old !== tracked) undo.length = redo.length = 0;
      // Pieces address the frozen proposal during a save, then the saved file.
      // An unchanged acknowledgement keeps those coordinates. A new source
      // invalidates old spans without retaining every saved file in history.
      const source = (this.frozen?.files ?? this.original)[this.file];
      if (source !== coordinateSource) {
        coordinateSource = source;
        basis = Symbol();
      }
      const change = (...edits) => {
        redo.length = 0;
        this.applyChanges(this.file, edits, undo, basis);
        tracked = this.draft[this.file];
      };
      if (history) {
        // Native history can group several inputs and move the caret. Only
        // replay their exact ranges if they reconstruct the browser's value.
        const to = history === undo ? redo : undo;
        const edits = [];
        let source = old;
        while (history.length) {
          const edit = history.pop();
          edits.push(edit);
          source = source.slice(0, edit.start) + edit.text + source.slice(edit.end);
          // Chromium can redo only the deletion half of a whole-field paste
          // over a trailing newline. Once verified, use the same group for
          // its inverse too: native history still expects the empty field.
          const paste = edits.length === previous.pasteSize;
          const repair = paste && (previous.repairPaste ||
            (history === redo && !next && source && visible.endsWith("\n")));
          if (repair || lf(source) === next) {
            if (repair) textarea.value = source;
            this.applyChanges(this.file, edits, to, basis);
            if (paste) {
              to.at(-1).pasteSize = edits.length;
              to.at(-1).repairPaste = !!repair;
            }
            tracked = source;
            return;
          }
        }
        // Untracked history must not guess which repeated occurrence changed.
        to.length = 0;
        const edit = textareaEdit(old, next);
        tracked = old.slice(0, edit.start) + edit.text + old.slice(edit.end);
        this.change(this.file, publicationEdit(old, tracked));
        return;
      }
      if (gesture && gesture.type === inputType && /^delete.*(?:Backward|Forward)$/.test(gesture.type)) {
        const caret = textarea.selectionStart;
        const backward = gesture.type.endsWith("Backward");
        const selected = gesture.start !== gesture.end;
        // A collapsed backward deletion runs from the new to the old caret.
        // Forward deletion keeps the caret at the start of the removed text.
        const start = selected || !backward ? gesture.start : caret;
        const end = selected || backward ? gesture.end : start + visible.length - next.length;
        if (gesture.value === visible && start === caret && caret === textarea.selectionEnd &&
            end > start && next === visible.slice(0, start) + visible.slice(end)) {
          const edit = textareaEdit(old, next, start);
          // Check that translating through whole source units retained the
          // browser's range, including around surrogate pairs and CRLF.
          if (lf(old.slice(0, edit.start)).length === start &&
              lf(old.slice(0, edit.end)).length === end) {
            change(edit);
            return;
          }
        }
        // Keep ambiguous occurrences in the changed range if the gesture
        // does not account for the snapshot.
        const edit = textareaEdit(old, next);
        const snapshot = old.slice(0, edit.start) + edit.text + old.slice(edit.end);
        change(publicationEdit(old, snapshot));
        return;
      }
      if (limit !== Infinity && gesture && gesture.type === inputType &&
          gesture.type.startsWith("insert") && gesture.value === visible) {
        const { start, end } = gesture;
        const tail = visible.length - end;
        const caret = next.length - tail;
        if (caret >= start && caret === textarea.selectionStart && caret === textarea.selectionEnd &&
            next.slice(0, start) === visible.slice(0, start) &&
            next.slice(caret) === visible.slice(end) &&
            (!composed || next.slice(start, caret) === event.data)) {
          // A verified selection owns both boundaries, even when the new
          // text has the same suffix as the selected text.
          const edit = textareaEdit(old, next, start, tail);
          if (lf(old.slice(0, edit.start)).length === start && lf(old.slice(edit.end)).length === tail) {
            change(edit);
            return;
          }
        }
      }
      if (composed) {
        // If the commit cannot be verified, cover both the starting
        // selection and all ambiguous occurrences in the final snapshot.
        const tail = gesture ? visible.length - gesture.end : Infinity;
        const edit = textareaEdit(old, next, limit, tail);
        const snapshot = old.slice(0, edit.start) + edit.text + old.slice(edit.end);
        const aligned = publicationEdit(old, snapshot);
        const start = Math.min(edit.start, aligned.start);
        const end = Math.max(edit.end, aligned.end);
        change({ start, end, text: snapshot.slice(start, snapshot.length - (old.length - end)) });
        return;
      }
      if (limit === Infinity) {
        const edits = bulkEdits(old, visible, next);
        change(...edits);
        if (inputType === "insertFromPaste" && gesture?.start === 0 && gesture.end === visible.length) {
          undo.at(-1).pasteSize = edits.length;
        }
      } else change(textareaEdit(old, next, limit));
    };
    textarea.addEventListener("input", (event) => {
      if (!this.composing && !event.isComposing) sync(event);
    });
    textarea.addEventListener("selectionchange", () => {
      if (retyped && (textarea.selectionStart !== retyped.end || textarea.selectionEnd !== retyped.end)) {
        forgetSelection();
      }
      this.retryPublication();
    });
    this.surface.append(select, textarea);
    this.restorePosition();
    if (this.focusSource) {
      (this.focusSource === "file" ? select : textarea).focus();
      this.focusSource = null;
    }
  }

  renderRich() {
    const frame = this.frame = document.createElement("iframe");
    frame.title = this.label("canvas.editor.edit");
    frame.dataset.canvasEditor = "";
    frame.setAttribute("sandbox", "allow-same-origin");
    frame.srcdoc = shell.replace("img-src blob:; font-src blob:;", "img-src 'none'; font-src 'none';");
    frame.addEventListener("load", () => {
      if (this.active !== "edit" || this.frame !== frame || !frame.isConnected) return;
      const doc = frame.contentDocument;
      themeDocument(doc, this.theme());
      const presentation = draftPresentation(this.draft[markdown], this.original[markdown], this.presentation);
      if (!presentation) {
        this.projectionBlocked = true;
        this.frame = null;
        frame.remove();
        this.describe();
        return;
      }
      const { prefix } = presentation;
      this.richReplace = presentation.replace;
      const caretStyle = doc.createElement("style");
      caretStyle.textContent = `
        :where([${this.marker}-prose]) { white-space: break-spaces; }
        /* Use the gap itself for the caret instead of adding a paragraph's margins. */
        [${this.marker}-gap] { margin-block: 0; line-height: 1; }
        :is(p,h1,h2,h3,h4,h5,h6):has(+ [${this.marker}-gap]) { margin-bottom: 0; }
        [${this.marker}-gap] + :is(p,h1,h2,h3,h4,h5,h6) { margin-top: 0; }
        /* With scripts disabled an empty canvas has no fallback content
           to give it a box. Keep its authored size available in Edit. */
        :where(canvas:empty) {
          display: inline-block;
          width: attr(width px, 300px);
          height: attr(height px, 150px);
        }
        button[${this.marker}-generated] {
          all: revert !important;
          display: block !important;
          box-sizing: border-box !important;
          max-width: 100% !important;
          min-height: 36px !important;
          margin: .25rem 0 .65rem !important;
          padding: .2rem .55rem !important;
          border: 1px solid currentColor !important;
          border-radius: .35rem !important;
          background: var(--bg, #fff) !important;
          color: var(--ink, #222) !important;
          font: 600 .82rem/1.35 system-ui, sans-serif !important;
          overflow-wrap: anywhere !important;
          cursor: pointer !important;
        }
        button[${this.marker}-generated]::before {
          content: attr(aria-label) !important;
        }
        [data-canvas-drag-handle], [data-canvas-drop] {
          all: revert !important;
          position: fixed !important;
          z-index: 2147483647 !important;
        }
        [data-canvas-drag-handle] {
          touch-action: none !important;
          width: 44px !important;
          height: 44px !important;
          background: var(--bg, #fff) !important;
          color: var(--ink, #222) !important;
          border: 1px solid currentColor !important;
          border-radius: .4rem !important;
          cursor: grab !important;
        }
        [data-canvas-drop] {
          pointer-events: none !important;
          background: #167fd6 !important;
          box-shadow: 0 0 0 1px white !important;
        }
        [data-canvas-drag-handle][hidden], [data-canvas-drop][hidden] {
          display: none !important;
        }
        @media (pointer: coarse) {
          button[${this.marker}-generated] { min-height: 44px !important; }
        }
      `;
      doc.head.append(caretStyle);
      this.installStyles(doc);
      const rich = this.project(doc, this.draft[markdown], prefix);
      this.install(doc, rich);
      doc.body.contentEditable = "true";
      doc.body.setAttribute("aria-label", this.label("canvas.editor.edit"));
      doc.addEventListener("keydown", this.shortcut, true);
      this.richPrefix = prefix;
      doc.addEventListener("selectionchange", () => {
        const range = this.selected(doc);
        if (range) this.selection = range.cloneRange();
        this.retryPublication();
      });
      doc.addEventListener("keydown", (event) => {
        if (!event.isTrusted || event.defaultPrevented || event.isComposing || event.altKey ||
            !(event.ctrlKey || event.metaKey)) return;
        const key = event.key.toLowerCase();
        if (event.shiftKey && key === "v") {
          this.literalChord = true;
          return;
        }
        if (event.shiftKey) return;
        const format = { b: "bold", i: "emphasis", "`": "inlineCode" }[key];
        if (format && this.selected(doc)?.collapsed === false) {
          event.preventDefault();
          this.format(doc, this.richPrefix, format);
        } else if (key === "z" && this.undo(doc, this.richPrefix)) event.preventDefault();
      });
      doc.addEventListener("keyup", () => { this.literalChord = false; });
      doc.addEventListener("paste", (event) => {
        if (!event.isTrusted) return;
        event.preventDefault();
        const literal = this.literalPaste || this.literalChord;
        this.literalPaste = this.literalChord = false;
        this.describe();
        if (event.clipboardData) this.paste(doc, this.richPrefix, event.clipboardData.getData("text/plain"),
          event.clipboardData.getData("text/html"), literal);
      });
      let composition;
      doc.addEventListener("compositionstart", () => {
        this.typing = null;
        const selection = doc.getSelection();
        if (!selection.rangeCount) return;
        const range = selection.getRangeAt(0);
        composition = {
          start: this.point(range.startContainer, range.startOffset),
          end: this.point(range.endContainer, range.endOffset),
        };
        this.composing = true;
        this.describe();
      });
      doc.addEventListener("compositionend", (event) => {
        if (!composition) return;
        const { start, end } = composition;
        composition = null;
        this.composing = false;
        this.install(doc, this.project(doc, this.draft[markdown], this.richPrefix), start?.at, end?.at);
        const selection = doc.getSelection();
        if (event.data && start && end && selection.rangeCount) {
          const range = selection.getRangeAt(0);
          this.edit(doc, this.richPrefix, "insertText", event.data,
            this.point(range.startContainer, range.startOffset),
            this.point(range.endContainer, range.endOffset));
        } else this.describe(event.data ? "refused" : undefined);
        queueMicrotask(() => this.syncPublished());
        this.schedule();
      });
      doc.addEventListener("beforeinput", (event) => {
        if (event.inputType === "insertFromDrop" || event.inputType === "deleteByDrag") event.preventDefault();
        else if (!this.composing) this.richInput(doc, event, this.richPrefix);
      });
      this.dragSelection(doc);
      const active = frame.ownerDocument.activeElement;
      const canSelect = active === frame.ownerDocument.body || active === frame ||
        this.toolbar.contains(active);
      this.restorePosition(canSelect);
    }, { once: true });
    this.surface.append(frame);
  }

  dragSelection(doc) {
    const win = doc.defaultView;
    const host = this.frame.ownerDocument;
    const handle = doc.createElement("button");
    handle.type = "button";
    handle.tabIndex = -1;
    handle.dataset.canvasDragHandle = "";
    handle.setAttribute("aria-label", this.label("canvas.editor.drag"));
    handle.textContent = this.label("canvas.editor.move");
    const line = doc.createElement("div");
    line.dataset.canvasDrop = "";
    line.setAttribute("aria-hidden", "true");
    line.hidden = handle.hidden = true;
    doc.documentElement.append(handle, line);
    const touch = win.matchMedia("(pointer: coarse)");
    let gesture;
    const available = () => this.active === "edit" && this.frame?.isConnected &&
      this.frame.contentDocument === doc && !this.composing;
    const positionHandle = () => {
      const range = this.selected(doc);
      const rect = range && !range.collapsed && range.getClientRects()[0];
      handle.hidden = !touch.matches || !available() || !rect || rect.bottom < 0 ||
        rect.top > win.innerHeight || !!gesture;
      if (handle.hidden) return;
      const x = Math.max(0, Math.min(rect.right + 6, win.innerWidth - 44));
      const y = Math.max(0, Math.min(rect.bottom, win.innerHeight - 44));
      handle.style.setProperty("left", x + "px", "important");
      handle.style.setProperty("top", y + "px", "important");
    };
    const currentProjection = (drag) => available() && drag.rich === this.rich;
    const currentDraft = (drag) => currentProjection(drag) &&
      drag.base === this.base && drag.latest === this.latest;
    this.acknowledgeDrag = (previousBase) => {
      if (!gesture || !currentProjection(gesture) || gesture.base !== previousBase) return;
      if (gesture.latest !== previousBase && gesture.latest !== this.base) return;
      gesture.base = gesture.latest = this.base;
    };
    const caret = (x, y) => {
      if (x < 0 || y < 0 || x >= win.innerWidth || y >= win.innerHeight) return;
      const hit = doc.elementFromPoint(x, y);
      if (!doc.body.contains(hit) || hit.closest(`[inert], [${this.marker}-generated]`)) return;
      const range = doc.createRange();
      const position = doc.caretPositionFromPoint?.(x, y);
      const legacy = !position && doc.caretRangeFromPoint?.(x, y);
      const node = position?.offsetNode ?? legacy?.startContainer;
      const offset = position?.offset ?? legacy?.startOffset;
      if (!node) return;
      range.setStart(node, offset);
      range.collapse(true);
      const blank = hit.closest("p");
      const point = this.rich.nodes.get(blank)?.blank
        ? this.point(blank, 0) : this.point(node, offset);
      if (point && hit.contains(point.span.node)) return { range, point };
      // Blank margins at the ends of rendered lines can hit an ancestor.
      if (point && point.span.node.parentElement?.contains(hit)) return { range, point };
    };
    // A mobile tap can reach a paragraph while Chromium leaves the caret
    // in the previous one. Only repair a collapsed selection outside the
    // hit paragraph, and only at a verified source position.
    doc.addEventListener("click", (event) => {
      if (!event.isTrusted || event.pointerType !== "touch" || event.defaultPrevented ||
          !available() || gesture || event.shiftKey) return;
      const paragraph = event.target.closest("p");
      const range = this.selected(doc);
      if (!paragraph || !range?.collapsed || paragraph.contains(range.startContainer)) return;
      const point = caret(event.clientX, event.clientY)?.point;
      if (point && paragraph.contains(point.span.node)) {
        doc.getSelection().collapse(point.span.node, point.offset);
      }
    });
    const destination = (event) => {
      const target = caret(event.clientX, event.clientY);
      if (!target) return;
      const { span, at } = target.point;
      const blank = span.blank;
      const next = blank && this.rich.authored.find((block) => block.start >= at);
      const previous = blank && !next && this.rich.authored.findLast((block) => block.end <= at);
      const block = span.paragraph ?? span.block ?? (next || previous);
      if (gesture.blocks && blank && block) {
        return { ...target, block, after: !!previous, rect: span.node.getBoundingClientRect() };
      }
      if (!gesture.blocks || !block) {
        const rect = target.range.getBoundingClientRect();
        return { ...target, rect, vertical: true };
      }
      let node = target.point.span.node.parentElement;
      while (node.parentElement !== doc.body) node = node.parentElement;
      const rect = node.getBoundingClientRect();
      const after = event.clientY >= rect.top + rect.height / 2;
      return { ...target, block, after, rect };
    };
    const finish = () => {
      const current = gesture;
      gesture = null;
      current?.hostEvents.abort();
      line.hidden = true;
      if (current && doc.documentElement.hasPointerCapture(current.id)) {
        doc.documentElement.releasePointerCapture(current.id);
      }
      positionHandle();
      return current;
    };
    this.cancelDrag = finish;
    const cancelPointer = (event) => {
      if (event.isTrusted && event.pointerId === gesture?.id &&
          event.pointerType === gesture.pointerType) finish();
    };
    doc.addEventListener("selectionchange", positionHandle);
    win.addEventListener("scroll", positionHandle);
    win.addEventListener("resize", positionHandle);
    for (const event of ["dragstart", "dragover", "drop"]) {
      // Only a trusted pointer captured by this document can move source.
      doc.addEventListener(event, (event) => event.preventDefault(), true);
    }
    doc.addEventListener("pointerdown", (event) => {
      if (!event.isTrusted || !available() || gesture || !event.isPrimary || event.button ||
          event.shiftKey || event.altKey || event.ctrlKey || event.metaKey) return;
      const range = this.selected(doc);
      if (!range || range.collapsed) return;
      const { clientX: x, clientY: y, pointerId: id } = event;
      if (event.pointerType === "touch" ? event.target !== handle :
          !Array.from(range.getClientRects()).some((r) =>
            x >= r.left && x < r.right && y >= r.top && y < r.bottom)) return;
      event.preventDefault();
      const start = this.point(range.startContainer, range.startOffset);
      const end = this.point(range.endContainer, range.endOffset);
      const blocks = this.selectedBlocks(start, end);
      const hostEvents = new AbortController();
      gesture = { id, x, y, start, end, blocks, rich: this.rich, range: range.cloneRange(),
        pointerType: event.pointerType, base: this.base, latest: this.latest, hostEvents };
      doc.documentElement.setPointerCapture(id);
      // The host can receive the release even when the editor requested capture.
      for (const type of ["pointerup", "pointercancel"]) {
        host.addEventListener(type, cancelPointer, { capture: true, signal: hostEvents.signal });
      }
      positionHandle();
    });
    doc.addEventListener("pointermove", (event) => {
      if (!event.isTrusted || gesture?.id !== event.pointerId) return;
      if (!currentDraft(gesture)) return finish();
      gesture.moved ||= Math.hypot(event.clientX - gesture.x, event.clientY - gesture.y) >= 5;
      if (!gesture.moved) return;
      const target = destination(event);
      line.hidden = !target;
      if (!target) return;
      const { rect, vertical, after } = target;
      for (const [property, value] of Object.entries({
        left: rect.left, top: after ? rect.bottom : rect.top,
        width: vertical ? 2 : rect.width, height: vertical ? rect.height : 3,
      })) line.style.setProperty(property, value + "px", "important");
    });
    doc.addEventListener("pointerup", (event) => {
      if (!event.isTrusted || gesture?.id !== event.pointerId) return;
      if (!currentDraft(gesture)) return finish();
      const target = destination(event);
      const current = finish();
      const range = this.selected(doc);
      if (!range || range.compareBoundaryPoints(Range.START_TO_START, current.range) ||
          range.compareBoundaryPoints(Range.END_TO_END, current.range)) return;
      if (!current.moved) {
        if (current.pointerType !== "touch" && target) doc.getSelection().collapse(target.range.startContainer, target.range.startOffset);
        return;
      }
      if (target) this.moveSelection(doc, this.richPrefix, current, target);
    });
    for (const event of ["pointercancel", "lostpointercapture"]) {
      doc.addEventListener(event, cancelPointer);
    }
    win.addEventListener("blur", (event) => { if (event.isTrusted) finish(); });
    doc.addEventListener("keydown", (event) => {
      if (!gesture || !event.isTrusted || event.key !== "Escape") return;
      event.preventDefault();
      finish();
    }, true);
  }

  selectedBlocks(start, end) {
    const first = start?.span.paragraph, last = end?.span.paragraph;
    if (!first?.ordinary || !last?.ordinary) return;
    const spans = this.rich.spans.filter((span) => span.node && span.text);
    const leading = spans.find((span) => span.paragraph === first);
    const trailing = spans.findLast((span) => span.paragraph === last);
    // Outer formatting delimiters are authored bytes even when no caret
    // can land before or after them in the rendered selection.
    if (start.at !== leading?.offsets[0] || end.at !== trailing?.offsets.at(-1)) return;
    return { first, last };
  }

  moveSelection(doc, prefix, { start, end, blocks }, target) {
    const refuse = () => this.describe("refused");
    if (!start || !end || start.at >= end.at) return refuse();
    const source = this.draft[markdown];
    const point = target.point;
    if (point.at >= start.at && point.at <= end.at) return;
    let move, left = 0, right = end.at - start.at;
    if (blocks) {
      const { first, last } = blocks;
      if (!target.block) return refuse();
      move = moveBlocks(source, prefix, first, last, target.block, target.after,
        (html) => this.blockMarkup(doc, html));
      if (move === null) return;
      left = start.at - first.start;
      right = end.at - first.start;
    } else if (start.span === end.span && !start.span.blank && !start.span.edge &&
        !point.span.blank && !point.span.edge &&
        start.span.html === point.span.html &&
        !start.span.node.parentElement.closest("code, pre") &&
        !point.span.node.parentElement.closest("code, pre")) {
      move = { start: start.at, end: end.at, at: point.at, offset: 0, text: source.slice(start.at, end.at) };
    }
    if (!move) return refuse();
    const { start: from, end: to, at, text, offset } = move;
    const edits = [{ start: from, end: to, text: "" }, { start: at, end: at, text }]
      .sort((a, b) => b.start - a.start || b.end - a.end);
    const next = edits.reduce((draft, edit) =>
      draft.slice(0, edit.start) + edit.text + draft.slice(edit.end), source);
    if (next === source) return;
    const rich = this.project(doc, next, prefix, null);
    if (!blocks) {
      const moved = start.span.text.slice(start.offset, end.offset);
      const expected = new Map([[start.span, start.span.text], [point.span, point.span.text]]);
      const inline = [{ span: start.span, from: start.offset, to: end.offset, text: "" },
        { span: point.span, from: point.offset, to: point.offset, text: moved }]
        .sort((a, b) => b.from - a.from);
      for (const edit of inline) {
        const value = expected.get(edit.span);
        expected.set(edit.span, value.slice(0, edit.from) + edit.text + value.slice(edit.to));
      }
      let html = this.rich.html;
      for (const [span, value] of expected) {
        const marker = `<!--${this.marker}:${this.rich.spans.indexOf(span)}-->`;
        html = html.replace(marker + escape(span.text), () => marker + escape(value));
      }
      if (this.projectionMarkup(rich.html) !== this.projectionMarkup(html)) return refuse();
    }
    const inserted = at + offset - (at >= to ? to - from : 0);
    if (!this.locate(rich, inserted + left) || !this.locate(rich, inserted + right)) return refuse();
    this.install(doc, rich, inserted + left, inserted + right);
    this.applyChanges(markdown, edits);
  }

  installStyles(doc) {
    for (const sheet of this.editorSheets ?? []) sheet.remove();
    const previous = doc.head.lastChild;
    inertDocument(doc, "", this.draft["artifact.css"], this.richReplace, undefined, true);
    this.editorSheets = Array.from(doc.head.childNodes).slice(
      Array.from(doc.head.childNodes).indexOf(previous) + 1,
    );
    this.frame.dataset.canvasEditor = this.richReplace ? "replace" : "extend";
  }

  project(doc, source, prefix, blockCaret = this.blockCaret) {
    const rich = projectSource(doc, source, prefix, this.marker, blockCaret);
    rich.source = source;
    rich.nodes = new WeakMap();
    rich.body = inertDocument(doc, rich.html, "", false, (marker, node) => {
      if (!marker.startsWith(this.marker + ":")) return;
      const span = rich.spans[Number(marker.slice(this.marker.length + 1))];
      if (!span || span.text !== node.data || node.parentElement?.closest("[inert]")) return;
      span.node = node;
      rich.nodes.set(node, span);
    });
    for (const node of rich.body.querySelectorAll(`[${this.marker}]`)) {
      const span = rich.spans[Number(node.getAttribute(this.marker))];
      if (!span?.blank && !span?.edge) continue;
      node.removeAttribute(this.marker);
      if (span.blank?.gap) node.setAttribute(this.marker + "-gap", "");
      span.node = node;
      if (span.edge) {
        span.node = doc.createTextNode("");
        node.replaceWith(span.node);
      }
      rich.nodes.set(span.node, span);
    }
    return rich;
  }

  install(doc, rich, at, end = at) {
    const win = doc.defaultView;
    const scroll = [win.scrollX, win.scrollY];
    doc.body.replaceChildren(rich.body);
    this.rich = rich;
    this.showGenerated(doc, rich.source);
    const start = this.locate(rich, at), finish = this.locate(rich, end);
    if (start && finish) doc.getSelection().setBaseAndExtent(...start, ...finish);
    win.scrollTo(...scroll);
  }

  showGenerated(doc, source) {
    for (const button of this.generatedButtons ?? []) button.remove();
    this.generatedButtons = [];
    const origin = this.generated;
    if (!origin || !origin.unknown && !origin.locations.length) return;

    let blocks = [];
    if (origin.revision === this.base && source === this.original[markdown] && origin.locations.length) {
      const expected = originBlocks(inertMarkdown(doc, source.slice(this.prefix)));
      const actual = originBlocks(doc.body).filter((node) => !this.rich.nodes.get(node)?.blank);
      const text = (node) => node.textContent.replace(/\s+/g, " ").trim();
      // Positions are ordinal within this exact revision, even for repeated prose.
      // Refuse the mapping if the rich projection changed the block sequence.
      if (expected.length === actual.length && expected.every((node, index) =>
        node.localName === actual[index].localName && text(node) === text(actual[index]))) {
        blocks = actual;
      }
    }

    const indicator = (known) => {
      const button = doc.createElement("button");
      button.type = "button";
      button.contentEditable = "false";
      button.setAttribute(this.marker + "-generated", "");
      button.setAttribute("aria-label", this.label(known
        ? "canvas.editor.generatedScript" : "canvas.editor.generatedUnknown"));
      button.addEventListener("click", (event) => {
        if (!event.isTrusted || this.active !== "edit" || this.composing) return;
        if (known) this.file = "artifact.js";
        this.focusSource = known ? "text" : "file";
        this.mode("source");
      });
      this.generatedButtons.push(button);
      return button;
    };
    let unknown = origin.unknown;
    for (const location of origin.locations) {
      const block = blocks[Math.floor(location / 2)];
      if (block) block[location % 2 ? "before" : "after"](indicator(true));
      else unknown = true;
    }
    if (unknown) doc.body.prepend(indicator(false));
  }

  locate(rich, at) {
    for (const span of rich.spans) {
      const offset = span.offsets.indexOf(at);
      if (offset >= 0 && span.node && !span.node.parentElement?.closest("[inert]")) return [span.node, offset];
    }
  }

  point(node, offset) {
    let span = this.rich.nodes.get(node);
    if (!span && node === this.frame?.contentDocument.body) {
      const editable = Array.from(node.children).filter((child) =>
        !child.hasAttribute(this.marker + "-generated"));
      if (editable.length === 1) {
        span = this.rich.nodes.get(editable[0]);
        if (span?.blank) offset = 0;
      }
    }
    if (!span && node.nodeType === 1) {
      // Chromium may place a caret before or after a child at inline edges.
      const following = node.childNodes[offset];
      const previous = node.childNodes[offset - 1];
      span = this.rich.nodes.get(following) ?? this.rich.nodes.get(previous);
      offset = this.rich.nodes.has(following) ? 0 : span?.text.length;
    }
    const at = span?.offsets[offset];
    if (at !== undefined && !span.node.parentElement?.closest("[inert]")) return { at, span, offset };
  }

  selected(doc) {
    const selection = doc.getSelection();
    const range = selection.rangeCount && selection.getRangeAt(0);
    if (range && doc.body.contains(range.commonAncestorContainer)) return range;
  }

  actionRange(doc) {
    if (this.active !== "edit" || this.composing) return;
    const range = this.selected(doc) ?? this.selection;
    if (!range || !doc.body.contains(range.commonAncestorContainer)) return;
    const start = this.point(range.startContainer, range.startOffset);
    const end = this.point(range.endContainer, range.endOffset);
    if (start && end) return { start, end };
  }

  action(doc, prefix, from, to, text, expected, at, end = at) {
    const source = this.draft[markdown];
    const blockCaret = this.blockCaret === undefined ? null
      : this.blockCaret < to ? this.blockCaret : this.blockCaret + text.length - (to - from);
    const rich = this.project(doc, source.slice(0, from) + text + source.slice(to), prefix, blockCaret);
    if (!this.locate(rich, at) || !this.locate(rich, end) ||
        this.blockMarkup(doc, rich.html) !== this.blockMarkup(doc, expected)) return false;
    doc.body.focus();
    this.install(doc, rich, at, end);
    this.selection = this.selected(doc)?.cloneRange();
    this.change(markdown, { start: from, end: to, text });
    this.blockCaret = blockCaret ?? undefined;
    return true;
  }

  markedRun(span) {
    const index = this.rich.spans.indexOf(span);
    if (span.blank) return `<p ${this.marker}="${index}"><br></p>`;
    if (span.edge) return `<span ${this.marker}="${index}"></span>`;
    return `<!--${this.marker}:${index}-->` + escape(span.text);
  }

  format(doc, prefix, name) {
    const range = this.actionRange(doc);
    if (!range || range.start.at === range.end.at) return this.describe("refused");
    const { start, end } = range;
    const { span } = start;
    const source = this.draft[markdown];
    const { tag, aliases, delimiter } = formats[name];
    const parent = span.node.parentElement;
    const other = end.span;
    if (other !== span && (span.html !== other.html || other.node.parentElement !== parent ||
        other.paragraph !== span.paragraph || tag === "code")) return this.describe("refused");
    let run = this.markedRun(span);
    let value = escape(span.text.slice(start.offset, end.offset));
    const before = escape(span.text.slice(0, start.offset));
    const after = escape(other.text.slice(end.offset));
    const selected = source.slice(start.at, end.at);
    if (other !== span) {
      const first = this.rich.html.indexOf(run);
      const lastRun = this.markedRun(other);
      const last = this.rich.html.indexOf(lastRun, first + run.length);
      if (first < 0 || last < 0 || other.edge) return this.describe("refused");
      value = escape(span.text.slice(start.offset)) + this.rich.html.slice(first + run.length, last) +
        escape(other.text.slice(0, end.offset));
      run = this.rich.html.slice(first, last + lastRun.length);
    }
    const enclosing = parent.closest(aliases);
    if (enclosing) {
      if (other !== span || enclosing !== parent || parent.childNodes.length !== 1 || parent.attributes.length) {
        return this.describe("refused");
      }
      const left = span.offsets[0], right = span.offsets.at(-1);
      const htmlOpen = `<${parent.localName}>`, htmlClose = `</${parent.localName}>`;
      const delimiters = [delimiter, delimiter.replace(/\*/g, "_")];
      const wrapper = [[htmlOpen, htmlClose], ...delimiters.map((d) => [d, d])]
        .find(([open, close]) => source.slice(left - open.length, left).toLowerCase() === open &&
          source.slice(right, right + close.length).toLowerCase() === close);
      if (!wrapper) return this.describe("refused");
      const [open, close] = wrapper;
      const wrap = (text, start, end) => text ? start + text + end : "";
      const leftText = wrap(source.slice(left, start.at), open, close);
      const visible = span.text.slice(start.offset, end.offset);
      const selectedText = tag === "code" && !span.html && /[^\w ]/.test(visible) ? literalText(visible) : selected;
      const text = leftText + selectedText + wrap(source.slice(end.at, right), open, close);
      const expected = this.rich.html.replace(htmlOpen + run + htmlClose, () =>
        wrap(before, htmlOpen, htmlClose) + value + wrap(after, htmlOpen, htmlClose));
      const at = left - open.length + leftText.length;
      if (expected !== this.rich.html && this.action(doc, prefix, left - open.length,
          right + close.length, text, expected, at, at + selectedText.length)) return;
      return this.describe("refused");
    }
    if (!value.trim() || /[\r\n]/.test(selected) || parent.closest("code, pre")) return this.describe("refused");
    const expected = this.rich.html.replace(run, () => before + `<${tag}>${value}</${tag}>` + after);
    const wrappers = [[`<${tag}>`, `</${tag}>`]];
    if (!span.html && (tag !== "code" || selected === span.text.slice(start.offset, end.offset) && !selected.includes("`"))) {
      wrappers.unshift([delimiter, delimiter]);
    }
    for (const [open, close] of wrappers) {
      const at = start.at + open.length;
      if (this.action(doc, prefix, start.at, end.at, open + selected + close, expected,
          at, at + selected.length)) return;
    }
    this.describe("refused");
  }

  async pasteFromHost() {
    const doc = this.frame?.contentDocument;
    if (!doc || !this.actionRange(doc)) return this.describe("refused");
    this.literalPaste = !this.literalPaste;
    this.describe(this.literalPaste ? "pasteReady" : "");
    doc.body.focus();
    if (!this.literalPaste) return;
    const selection = this.selected(doc)?.cloneRange();
    const draft = this.draft[markdown];
    try {
      const text = await navigator.clipboard.readText();
      const current = this.selected(doc);
      if (!this.literalPaste || doc !== this.frame?.contentDocument || draft !== this.draft[markdown] ||
          !selection || !current || current.compareBoundaryPoints(Range.START_TO_START, selection) ||
          current.compareBoundaryPoints(Range.END_TO_END, selection)) return;
      this.literalPaste = false;
      this.describe("");
      if (text) this.paste(doc, this.richPrefix, text, "", true);
    } catch {
      // If direct access is unavailable, the next native Paste is literal.
    }
  }

  paste(doc, prefix, plain, html, asLiteral) {
    const range = this.actionRange(doc);
    if (!range || range.start.span !== range.end.span) return this.describe("refused");
    const { start, end } = range;
    const { span } = start;
    if (!plain && !html) return;
    const parent = span.node.parentElement;
    const code = parent?.closest("code, pre");
    const input = lf(plain).replace(/\0/g, "\uFFFD");
    const breaks = (value) => value.replace(/(?<!\n)\n(?!\n)/g, "<br>");
    const rich = !asLiteral && !code && html ? clipboardMarkup(doc, html) : null;
    let { text, rendered } = rich?.text ? rich
      : { text: breaks(literalText(input)), rendered: breaks(escape(input)) };
    if (code) {
      const raw = this.draft[markdown];
      const markdownCode = !span.html && /`$/.test(raw.slice(0, span.offsets[0]));
      if (input.includes("\n") || markdownCode && input.includes("`")) return this.describe("refused");
      text = markdownCode ? input : escape(input);
      rendered = escape(input);
    }
    if (/\n\n/.test(text) && !span.blank && (!span.paragraph?.ordinary || parent.localName !== "p")) {
      return this.describe("refused");
    }
    const replacement = escape(span.text.slice(0, start.offset)) +
      rendered.replace(/\n{2,}/g, "</p><p>") + escape(span.text.slice(end.offset));
    const expected = this.rich.html.replace(this.markedRun(span), () =>
      span.blank ? `<p>${replacement}</p>` : replacement);
    const { before = "", after = "" } = span.blank ?? {};
    if (span.blank?.html) text = replacement;
    if (this.action(doc, prefix, start.at, end.at, before + text + after, expected,
        start.at + before.length + text.length)) return;
    this.describe("refused");
  }

  richInput(doc, event, prefix) {
    if (!event.isTrusted || !event.cancelable) return;
    if (event.inputType === "historyUndo") {
      if (this.undo(doc, prefix)) event.preventDefault();
      return;
    }
    event.preventDefault();
    const selection = doc.getSelection();
    if (!selection.rangeCount) return;
    const live = selection.getRangeAt(0);
    const target = event.getTargetRanges()[0] ?? live;
    const point = (range, edge) => this.point(range[edge + "Container"], range[edge + "Offset"]);
    const deletion = /^deleteContent(?:Backward|Forward)$/.test(event.inputType);
    // Browser deletion ranges can cross block boundaries. Use the live caret
    // to distinguish that gesture from an explicit mixed selection.
    const caret = point(live, "start");
    let start = point(target, "start"), end = point(target, "end");
    if (deletion && live.collapsed && caret && start?.span.paragraph !== end?.span.paragraph) {
      start = end = caret;
    }
    // Equivalent visual positions around a mark have different authored
    // offsets. Continue from the live caret restored by the previous edit.
    if (event.inputType === "insertText" && live.collapsed && caret) start = end = caret;
    this.edit(doc, prefix, event.inputType, event.data ?? "", start, end, live.collapsed,
      event.inputType === "insertText" && live.collapsed && !event.isComposing);
  }

  edit(doc, prefix, type, value, start, end, collapsed = false, typed = false) {
    const run = this.typing;
    this.typing = null;
    const refuse = () => this.describe("refused");
    if (!start || !end) return refuse();
    const source = this.draft[markdown];
    const span = start.span;
    const paragraph = span.paragraph;
    const backward = type === "deleteContentBackward";
    const deletion = backward || type === "deleteContentForward" || type === "deleteContent";
    const enter = type === "insertParagraph";
    if (!deletion && !enter && type !== "insertText" || /[\r\n\0]/.test(value)) return refuse();
    let from = start.at, to = end.at, text = value, caret;
    let structural = false;
    if (span.blank && start.span === end.span) {
      const { before, after, html } = span.blank;
      if (deletion || enter && (span.blank.block || html)) return;
      const content = enter ? "\n\n" : html ? escape(value) : value;
      text = before + content + after;
      caret = from + before.length + content.length;
      structural = true;
    } else if (deletion && collapsed && start.at === end.at && paragraph?.ordinary) {
      const index = this.rich.paragraphs.indexOf(paragraph);
      const neighbor = this.rich.paragraphs[index + (backward ? -1 : 1)];
      if (!neighbor?.ordinary || (backward ? from !== paragraph.start : from !== paragraph.end)) return;
      from = backward ? neighbor.end : paragraph.end;
      to = backward ? paragraph.start : neighbor.start;
      if (!/^(?:\r\n|\r|\n)[ \t\r\n]*$/.test(source.slice(from, to))) return refuse();
      structural = true;
    } else if (enter && paragraph?.ordinary && paragraph === end.span.paragraph &&
               span.node.parentElement?.localName === "p" && end.span.node.parentElement?.localName === "p" &&
               (span === end.span || from === to)) {
      text = "\n\n";
      structural = true;
    } else {
      if (span !== end.span || enter) return refuse();
      if (deletion && from === to) return;
      if (span.html) text = value.replace(/[&<>]/g, (char) => `&#${char.charCodeAt(0)};`);
      if (paragraph?.ordinary && from === paragraph.start && to === paragraph.end && !text) structural = true;
    }
    const blockCaret = () => {
      if (span.blank?.block || this.blockCaret === undefined) return null;
      return this.blockCaret < to ? this.blockCaret : this.blockCaret + text.length - (to - from);
    };
    const project = () => this.project(doc, source.slice(0, from) + text + source.slice(to),
      prefix, blockCaret());
    let rich = project();
    caret ??= from + text.length;
    const index = this.rich.spans.indexOf(span);
    const expected = span.text.slice(0, start.offset) + value + span.text.slice(end.offset);
    const marker = `<!--${this.marker}:${index}-->`;
    const previous = span.edge ? `<span ${this.marker}="${index}"></span>` : marker + escape(span.text);
    const unchangedMarkup = this.rich.html.replace(previous, () => marker + escape(expected));
    const validText = () => rich.spans[index]?.text === expected && rich.spans[index].node &&
      rich.html === unchangedMarkup;
    const typing = typed && from === to && !span.html && !span.node.parentElement?.closest("code, pre")
      ? ((run?.node === span.node && run.end === from ? run.text : "") + value) : "";
    if (!structural && typing && this.complete(doc, prefix, span, start.offset, typing, from, value, previous)) return;
    const literal = (input) => input.replace(/[ -/:-@[-`{-~]/g, entity);
    const atCaret = () => this.locate(rich, caret);
    const validBlank = () => {
      const position = atCaret();
      const next = position && rich.nodes.get(position[0]);
      const paragraph = span.blank.html
        ? next?.html && next.node.parentElement.localName === "p" : next?.paragraph?.ordinary;
      return paragraph && next.text.slice(0, position[1]).endsWith(value);
    };
    const validInsertion = () => span.blank ? validBlank() : atCaret() && (structural || validText());
    if (!deletion && !enter && !span.html && (!validInsertion() || typing && value.includes("<"))) {
      const replacement = literal(value);
      if (replacement !== value) {
        const { before = "", after = "" } = span.blank ?? {};
        text = before + replacement + after;
        caret = from + before.length + replacement.length;
        rich = project();
      }
    }
    const position = atCaret();
    if (!position || structural && rich.nodes.get(position[0])?.paragraph?.ordinary === false ||
        span.blank && !enter && !validBlank()) return refuse();
    if (!structural) {
      if (!validText()) return refuse();
      const nodes = new WeakMap();
      for (const [at, nextSpan] of rich.spans.entries()) {
        nextSpan.node = this.rich.spans[at].node;
        if (nextSpan.node) nodes.set(nextSpan.node, nextSpan);
      }
      rich.nodes = nodes;
      this.rich = rich;
      if (span.html && / $/.test(expected)) span.node.parentElement?.setAttribute(this.marker + "-prose", "");
      span.node.data = expected;
      doc.getSelection().collapse(...this.locate(rich, caret));
    } else this.install(doc, rich, caret);
    const nextBlockCaret = blockCaret();
    this.change(markdown, { start: from, end: to, text });
    this.blockCaret = nextBlockCaret ?? undefined;
    if (typing) this.typing = { node: this.locate(rich, caret)[0], end: caret, text: typing };
  }

  // Check the whole projection for incidental parsing changes outside the
  // intended fragment. Source coordinates still come from the original run.
  projectionMarkup(html) {
    return html.replace(new RegExp(`<!--${this.marker}:\\d+-->| ${this.marker}-prose=""|<span ${this.marker}="\\d+"></span>`, "g"), "");
  }

  blockMarkup(doc, html) {
    const template = doc.createElement("template");
    const blank = new RegExp(`<p ${this.marker}="\\d+"><br></p>`, "g");
    template.innerHTML = this.projectionMarkup(html.replace(blank, ""));
    return Array.from(template.content.childNodes)
      .filter((node) => node.nodeType !== 3 || node.data.trim())
      .map((node) => node.nodeType === 1 ? node.outerHTML : node.nodeType + ":" + node.data)
      .join("\0");
  }

  complete(doc, prefix, span, offset, typing, end, value, previous) {
    const fragment = completedMarkup(doc, typing);
    if (!fragment) return false;
    const left = offset - (fragment.raw.length - value.length);
    if (left < 0 || !fragment.raw.endsWith(value) ||
        span.text.slice(left, offset) + value !== fragment.raw) return false;
    const start = span.offsets[left];
    if (start === undefined) return false;
    const source = this.draft[markdown];
    const replacement = escape(span.text.slice(0, left)) + fragment.html + escape(span.text.slice(offset));
    const caret = start + fragment.raw.length;
    const rich = this.project(doc, source.slice(0, start) + fragment.raw + source.slice(end),
      prefix, fragment.block ? caret : null);
    let expected = this.rich.html.replace(previous, () => replacement);
    if (fragment.block) {
      if (!span.paragraph?.ordinary || start !== span.paragraph.start || end !== span.paragraph.end) return false;
      const paragraph = `<p ${this.marker}-prose="">${previous}</p>`;
      if (!this.rich.html.includes(paragraph)) return false;
      expected = this.rich.html.replace(paragraph, () => fragment.html);
      if (this.blockMarkup(doc, rich.html) !== this.blockMarkup(doc, expected)) return false;
    } else if (this.projectionMarkup(rich.html) !== this.projectionMarkup(expected)) return false;
    if (!this.locate(rich, caret)) return false;
    const literalMarkup = this.projectionMarkup(this.rich.html.replace(previous, () =>
      escape(span.text.slice(0, offset) + value + span.text.slice(offset))));
    this.install(doc, rich, caret);
    this.change(markdown, { start, end, text: fragment.raw });
    if (fragment.block) this.blockCaret = caret;
    this.conversion = { start, end: caret, raw: fragment.raw, kind: fragment.kind, prefix, literalMarkup };
    this.describe();
    return true;
  }

  canUndo() {
    return !!this.conversion && !this.composing &&
      (this.latest <= this.base || !!this.frozen && !this.blocked);
  }

  undo(doc, prefix = this.conversion?.prefix) {
    if (!this.canUndo() || !this.rich || doc !== this.frame?.contentDocument) return false;
    const { start, end, raw, kind, literalMarkup } = this.conversion;
    const source = this.draft[markdown];
    if (source.slice(start, end) !== raw) return false;
    const project = (text) => this.project(doc, source.slice(0, start) + text + source.slice(end), prefix, null);
    let text = kind === "html" ? raw.replace(/[&<>]/g, escape) : raw.replace(/[*_~]/g, entity);
    let rich = project(text);
    if (this.projectionMarkup(rich.html) !== literalMarkup) {
      // Markup inside a fragment can also be significant in the surrounding
      // Markdown after the tags are escaped.
      text = raw.replace(/[!-\/:-@[-`{-~]/g, (char) => /[&<>]/.test(char) ? escape(char) : entity(char));
      rich = project(text);
    }
    const caret = start + text.length;
    const position = this.locate(rich, caret);
    const span = position && rich.nodes.get(position[0]);
    if (!span?.text.slice(0, position[1]).endsWith(raw) || this.projectionMarkup(rich.html) !== literalMarkup) {
      this.describe("refused");
      return false;
    }
    this.install(doc, rich, caret);
    this.change(markdown, { start, end, text });
    return true;
  }
}
