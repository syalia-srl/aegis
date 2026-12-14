import markdownit from "../vendor/markdown-it.mjs";

const md = markdownit({ html: true });
const htmlLexeme = /<!--[\s\S]*?-->|<\/?[a-z][\w:-]*(?:[^<>"']|"[^"]*"|'[^']*')*>|[^<]+/giy;
const spelling = /&(?:#[xX][0-9a-fA-F]+|#\d+|[a-zA-Z][\w]*);|\\[!-/:-@[-`{-~]|[\s\S]/uy;

function textOffsets(raw, cursor, text, html) {
  const offsets = [cursor];
  for (let index = 0; index < text.length;) {
    spelling.lastIndex = cursor;
    const match = spelling.exec(raw);
    if (!match) return;
    let value = match[0];
    if (value.startsWith("&")) value = md.utils.unescapeAll(value);
    if (!html && value.startsWith("\\") && value.length === 2) value = value.slice(1);
    if (html && match[0].startsWith("\\")) value = "\\";
    if (!text.startsWith(value, index)) return;
    cursor += html && value === "\\" ? 1 : match[0].length;
    index += value.length;
    offsets[index] = cursor;
  }
  return offsets;
}

export function projectSource(source, prefix, marker) {
  const normalized = source.slice(prefix).replace(/\r\n?/g, "\n");
  const positions = [prefix];
  for (const match of source.slice(prefix).matchAll(/\r\n|[\s\S]/g)) {
    positions.push(prefix + match.index + match[0].length);
  }
  const lines = [0, ...Array.from(normalized.matchAll(/\n/g), ({ index }) => index + 1)];
  const tokens = md.parse(normalized, {});
  const spans = [];
  const paragraphs = [];
  const boundaries = [];
  const render = (text, offsets, paragraph, html = false) => {
    const span = { text, offsets: offsets.map((offset) => positions[offset]), paragraph, html };
    const index = spans.push(span) - 1;
    return `<!--${marker}:${index}-->` + md.utils.escapeHtml(text);
  };

  function markup(raw, offset, paragraph) {
    // Raw-text elements and foreign content have different tokenization rules.
    if (/<(?:script|style|template|textarea|title|xmp|iframe|noscript|svg|math|plaintext)\b/i.test(raw)) return raw;
    let cursor = 0;
    let output = "";
    while (cursor < raw.length) {
      htmlLexeme.lastIndex = cursor;
      const match = htmlLexeme.exec(raw);
      if (!match) return raw;
      const value = match[0];
      if (value.startsWith("<") || !value.trim()) output += value;
      else {
        const text = md.utils.unescapeAll(value.replace(/\\/g, "&#92;"));
        const offsets = textOffsets(raw, cursor, text, true);
        output += offsets ? render(text, offsets.map((at) => at + offset), paragraph, true) : value;
      }
      cursor += value.length;
    }
    return output;
  }

  for (const [index, token] of tokens.entries()) {
    if (!token.map || token.level) continue;
    const first = lines[token.map[0]];
    const last = lines[token.map[1]] ?? normalized.length;
    const line = normalized.slice(first, last);
    const raw = line.replace(/\n$/, "");
    if (token.type === "html_block") {
      token.content = markup(line, first, null);
      boundaries.push({ index, end: index, first, last, figure: /^<figure\b/i.test(raw) });
      continue;
    }
    const inline = tokens[index + 1];
    if (!["heading_open", "paragraph_open"].includes(token.type) || inline?.type !== "inline") {
      boundaries.push({ index, end: index, first, last });
      continue;
    }
    const at = token.type === "heading_open" && token.markup.startsWith("#")
      ? raw.match(/^ {0,3}#+[ \t]+/)?.[0].length : raw.length - raw.trimStart().length;
    if (at === undefined || !raw.slice(at).startsWith(inline.content)) {
      boundaries.push({ index, end: index + 2, first, last });
      continue;
    }
    const paragraph = {
      start: positions[first], end: positions[first + raw.length],
      ordinary: token.type === "paragraph_open",
    };
    paragraphs.push(paragraph);
    boundaries.push({ index, end: index + 2, first, last, paragraph });
    let cursor = at;
    const mapped = [];
    for (const child of inline.children) {
      const start = cursor;
      if (child.type === "text") {
        const offsets = textOffsets(raw, cursor, child.content, false);
        if (!offsets) break;
        cursor = offsets.at(-1);
        mapped.push({ child, offsets });
      } else if (child.type === "softbreak" || child.type === "hardbreak") {
        const gap = raw.slice(cursor).match(/^(?: *|\\)\n */);
        if (!gap) break;
        cursor += gap[0].length;
        mapped.push({ child, offsets: [start, cursor], newline: true });
      } else if (child.type === "html_inline" || /^(em|strong|s)_(open|close)$/.test(child.type)) {
        const literal = child.type === "html_inline" ? child.content : child.markup;
        if (!raw.startsWith(literal, cursor)) break;
        cursor += literal.length;
        mapped.push({ child });
      } else break;
    }
    if (mapped.length !== inline.children.length || cursor !== at + inline.content.length) continue;
    const runs = [];
    for (const [childIndex, { child, offsets, newline }] of mapped.entries()) {
      if (!offsets || child.type === "hardbreak") {
        runs.push({ markup: md.renderer.renderInline([child], md.options, {}) });
        continue;
      }
      let text = newline ? " " : child.content;
      if (paragraph.ordinary && childIndex === mapped.length - 1 && /^ +$/.test(raw.slice(cursor))) {
        text += raw.slice(cursor);
        for (let end = cursor + 1; end <= raw.length; end++) offsets.push(end);
      }
      if (!text) continue;
      const previous = runs.at(-1);
      if (previous?.offsets?.at(-1) === offsets[0]) {
        previous.text += text;
        previous.offsets = previous.offsets.concat(offsets.slice(1));
      } else runs.push({ text, offsets });
    }
    token.attrSet(marker + "-prose", "");
    inline.children = [{
      type: "html_inline",
      content: runs.map(({ markup, text, offsets }) =>
        markup ?? render(text, offsets.map((offset) => offset + first), paragraph)).join(""),
    }];
  }

  // Empty paragraphs are caret positions in the same editing body. Each
  // position owns only the separators needed to materialize ordinary prose.
  const blank = (at, before = "", after = "") => {
    const index = spans.push({ text: "", offsets: [positions[at]], blank: { before, after } }) - 1;
    return `<p ${marker}="${index}"><br></p>`;
  };
  let output = "";
  let previous;
  let index = 0;
  for (const block of boundaries) {
    const start = previous?.last ?? 0;
    const gap = normalized.slice(start, block.first);
    if (/^\n*$/.test(gap)) {
      for (let at = start + (previous ? 1 : 0); at < block.first; at += 2) {
        output += blank(at, "", normalized[at + 1] === "\n" ? "" : "\n");
      }
    }
    if (block.figure && !previous?.paragraph && gap.length < 2 ||
        previous?.figure && !block.paragraph && gap.length < 2) {
      output += blank(block.first, previous && !gap ? "\n" : "", "\n\n");
    }
    output += md.renderer.render(tokens.slice(index, block.end + 1), md.options, {});
    index = block.end + 1;
    previous = block;
  }
  output += md.renderer.render(tokens.slice(index), md.options, {});
  const last = previous?.last ?? 0;
  if (!previous || previous.figure || !previous.paragraph || normalized.length > last) {
    const start = previous ? last + (previous.paragraph ? 1 : 0) : 0;
    for (let at = Math.min(start, normalized.length); at <= normalized.length; at += 2) {
      const missing = previous && at === last
        ? (normalized.slice(0, at).endsWith("\n") ? "\n" : "\n\n") : "";
      output += blank(at, missing);
    }
  }
  return { html: output, spans, paragraphs };
}
