// Markdown owns eligibility, but its line maps aren't element boundaries.
// All offsets are UTF-16 in CodeMirror's LF-normalized document.
import MarkdownIt from "../vendor/markdown-it.mjs";

export const artifactMarkdown = new MarkdownIt({ html: true });
const voids = new Set("area base br col embed hr img input link meta param source track wbr".split(" "));
const raw = new Set("textarea title script style xmp iframe noembed noframes".split(" "));

// Consume quoted attributes before interpreting '>'. Never guess a missing
// end tag (even one a browser could implicitly close).
const tag = /<(\/?)([a-z][\w:-]*)(?:\s+[^\s"'<>/=]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'`=<>]+))?)*\s*(\/?)>/iy;
function elementEnd(text, from, limit, eligible) {
  const stack = [];
  let pos = from;
  do {
    if (text.startsWith("<!--", pos)) {
      const end = text.indexOf("-->", pos + 4);
      if (end < 0) return null;
      pos = end + 3;
    } else {
      tag.lastIndex = pos;
      const match = tag.exec(text);
      if (!match) {
        if (!stack.length || /[a-z!/?]/i.test(text[pos + 1])) return null;
        pos++;
      } else {
        if (!eligible.has(pos)) return null;
        const name = match[2].toLowerCase();
        pos = tag.lastIndex;
        if (match[1]) {
          if (stack.pop() !== name) return null;
        } else if (!voids.has(name)) {
          if (match[3]) return null;
          stack.push(name);
          if (raw.has(name)) {
            const close = new RegExp("</" + name + "\\s*>", "ig");
            close.lastIndex = pos;
            if (!close.exec(text)) return null;
            stack.pop();
            pos = close.lastIndex;
          }
        }
      }
    }
    if (pos > limit) return null;
    if (!stack.length) return pos;
    pos = text.indexOf("<", pos);
  } while (pos >= 0 && pos < limit);
  return null;
}

export function htmlRanges(text) {
  const lines = [0];
  for (const match of text.matchAll(/\n/g)) lines.push(match.index + 1);
  lines.push(text.length);
  const candidates = new Set(), blocks = new Map(), barriers = [];
  const prefixes = new Map();
  for (const token of artifactMarkdown.parse(text, {})) {
    if (!token.map) continue;
    const [start, end] = token.map.map(n => lines[n]);
    // Count only quote markers belonging to actual Markdown containers.
    // A literal ">" in raw HTML (or after the last marker) is content.
    if (token.type === "blockquote_open") {
      for (let line = token.map[0]; line < token.map[1]; line++) {
        const offset = lines[line];
        const prefix = prefixes.get(offset) ?? "";
        const marker = /^ {0,3}>[ \t]?/.exec(text.slice(offset + prefix.length));
        if (marker) prefixes.set(offset, prefix + marker[0]);
      }
    }
    if (token.type === "fence" || token.type === "code_block") barriers.push(start);
    if (token.type === "html_block") {
      const first = text.indexOf("<", start);
      for (let i = first; i >= 0 && i < end; i = text.indexOf("<", i + 1))
        blocks.set(i, end);
      if (blocks.has(first)) candidates.add(first);
    }
    if (token.type === "inline") {
      // Skip ambiguous matches (e.g. the same markup inside backticks).
      const tags = token.children.filter(t => t.type === "html_inline");
      for (const literal of new Set(tags.map(t => t.content))) {
        const offsets = [];
        for (let i = text.indexOf(literal, start); i >= 0 && i < end;
          i = text.indexOf(literal, i + literal.length)) offsets.push(i);
        if (offsets.length === tags.filter(t => t.content === literal).length)
          offsets.forEach(i => candidates.add(i));
      }
    }
  }
  const ranges = [];
  const eligible = new Set([...blocks.keys(), ...candidates]);
  // Keep the scanner in original UTF-16 coordinates even when a quote
  // continues inside a tag. Remove the same markers only for display.
  const scan = prefixes.size
    ? text.replace(/^.*$/gm, (line, offset) => {
        const n = prefixes.get(offset)?.length ?? 0;
        return " ".repeat(n) + line.slice(n);
      })
    : text;
  let consumed = 0;
  for (let from of [...candidates].sort((a,b) => a-b)) {
    if (from < consumed || text.startsWith("</", from)) continue;
    const limit = barriers.find(i => i > from) ?? text.length;
    do {
      const to = elementEnd(scan, from, limit, eligible);
      if (!to) break;
      const fragment = text.slice(from, to).replace(/^.*$/gm, (line, offset) =>
        line.slice(prefixes.get(from + offset)?.length ?? 0));
      ranges.push({ from, to, fragment, rawBlock: to <= blocks.get(from) });
      consumed = to;
      // Prose between siblings stays in CodeMirror. Advance only after a
      // complete element so an unfinished parent never exposes its children.
      from = text.indexOf("<", to);
      while (blocks.has(from) && !/[a-z!/?]/i.test(text[from + 1]))
        from = text.indexOf("<", from + 1);
    } while (blocks.has(from));
  }
  return ranges;
}
