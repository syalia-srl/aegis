import markdownit from "../vendor/markdown-it.mjs";

const md = markdownit({ html: true });
const htmlToken = /<!--[\s\S]*?-->|<\/?[a-z][\w:-]*(?:[^<>"']|"[^"]*"|'[^']*')*>/;
const htmlLexeme = new RegExp(htmlToken.source + "|[^<]+", "giy");
const spelling = /&(?:#[xX][0-9a-fA-F]+|#\d+|[a-zA-Z][\w]*);|\\[!-/:-@[-`{-~]|[\s\S]/uy;

const phrasing = new Set("abbr b bdi bdo cite code del dfn em i ins kbd mark q rp rt ruby s samp small span strong sub sup time u var".split(" "));
const blocks = new Set("address article aside blockquote caption colgroup dd div dl dt figcaption figure footer h1 h2 h3 h4 h5 h6 header hgroup li main nav ol p pre section table tbody td tfoot th thead tr ul".split(" "));
const voidTags = new Set(["br", "col", "hr", "wbr"]);
const flowContainers = new Set("address article aside blockquote div footer header main nav section".split(" "));
const embedded = new Set("audio button canvas img input meter output picture progress select svg textarea video".split(" "));
const htmlVoid = new Set([...voidTags, ..."area base embed img input link meta param source track".split(" ")]);

function componentGap(left, right) {
  // Don't split ordinary prose or a run of inline controls.
  if (blocks.has(left.name) && right.row || left.row && blocks.has(right.name)) return true;
  return blocks.has(left.name) && blocks.has(right.name) &&
    (!/^(?:p|h[1-6])$/.test(left.name) || !/^(?:p|h[1-6])$/.test(right.name));
}

function controlWrapper(name) {
  return name === "p" || name === "label" || name === "a" || phrasing.has(name);
}

// Inspect the rendered structure without mounting it. A wrapper can
// contain several controls, but prose outside their labels stays editable.
function componentRow(doc, html) {
  const template = doc.createElement("template");
  template.innerHTML = html;
  let found = false;
  function controlsOnly(parent) {
    for (const child of parent.childNodes) {
      if (child.nodeType === 3 && child.data.trim()) return false;
      if (child.nodeType !== 1) continue;
      const name = child.localName;
      if (embedded.has(name) || name === "label" && child.control) {
        found = true;
      } else if (name === "p" || name === "a" || phrasing.has(name)) {
        if (!controlsOnly(child)) return false;
      } else if (name !== "br" && name !== "wbr") return false;
    }
    return true;
  }
  return controlsOnly(template.content) && found;
}

function completedHTML(doc, typed) {
  const stack = [];
  let outer, shape, supported;
  // An unmatched opener can contain apparent tags in a quoted attribute
  // or comment. Stop there before considering any of those inner tokens.
  const tokens = new RegExp(htmlToken.source + "|<(?=[a-z!?/])", "gi");
  for (const match of typed.matchAll(tokens)) {
    if (match[0] === "<") return;
    const tag = /^<(\/?)([a-z][\w:-]*)/i.exec(match[0]);
    if (!tag) continue;
    const name = tag[2].toLowerCase();
    if (tag[1]) {
      if (!/^<\/[a-z][\w:-]*\s*>$/i.test(match[0]) || stack.pop() !== name) return;
    } else {
      if (!stack.length) {
        outer = match.index;
        shape = [];
        supported = true;
      }
      shape.push(stack.length + ":" + name);
      supported &&= phrasing.has(name) || blocks.has(name) || voidTags.has(name);
      if (!voidTags.has(name)) {
        if (/\/\s*>$/.test(match[0])) return;
        stack.push(name);
      }
    }
    if (stack.length || match.index + match[0].length !== typed.length) continue;
    if (!supported) return;
    const raw = typed.slice(outer);
    // Compare the explicit nesting to the browser's inert parse. In particular,
    // implicit paragraph closes and table reparenting cannot change the edit.
    const template = doc.createElement("template");
    template.innerHTML = raw;
    const parsed = [];
    function visit(parent, depth) {
      for (const child of parent.children) {
        parsed.push(depth + ":" + child.localName);
        visit(child, depth + 1);
      }
    }
    visit(template.content, 0);
    if (parsed.join() !== shape.join() || template.content.childNodes.length !== 1) return;
    const documentTokens = md.parse(raw, {});
    if (documentTokens.length === 1 && documentTokens[0].type === "html_block") {
      return { raw, html: raw, kind: "html", block: true };
    }
    if (shape.some((item) => blocks.has(item.split(":")[1]))) return;
    const inline = md.parseInline(raw, {})[0].children;
    if (!inline.every((token) => token.type === "text" || token.type === "html_inline" ||
        /^(em|strong|s)_(open|close)$/.test(token.type))) return;
    return { raw, html: md.renderer.renderInline(inline, md.options, {}), kind: "html" };
  }
}

export function completedMarkup(doc, typed) {
  if (typed.endsWith(">")) return completedHTML(doc, typed);
  if (!/[*_~]$/.test(typed) || /[<`]/.test(typed)) return;
  for (const match of typed.matchAll(/([*_~])\1*/g)) {
    const raw = typed.slice(match.index);
    const tokens = md.parseInline(raw, {})[0].children.filter((token) => token.type !== "text" || token.content);
    if (/^(em|strong|s)_open$/.test(tokens[0]?.type) &&
        /^(em|strong|s)_close$/.test(tokens.at(-1)?.type) &&
        tokens.every((token) => token.type === "text" || /^(em|strong|s)_(open|close)$/.test(token.type))) {
      // The first and last tokens must delimit one fragment.
      let depth = 0;
      if (tokens.some(({ nesting }, index) => !(depth += nesting) && index < tokens.length - 1)) continue;
      return { raw, html: md.renderer.renderInline(tokens, md.options, {}), kind: "markdown" };
    }
  }
}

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

export function projectSource(doc, source, prefix, marker, blockCaret) {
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
  const authored = [];
  const render = (text, offsets, paragraph, html = false) => {
    const span = { text, offsets: offsets.map((offset) => positions[offset]), paragraph, html };
    const index = spans.push(span) - 1;
    return `<!--${marker}:${index}-->` + md.utils.escapeHtml(text);
  };

  // Empty paragraphs are caret positions in the same editing body. Each
  // position owns only the separators needed to materialize ordinary prose.
  const blank = (at, before = "", after = "", block = false) => {
    const index = spans.push({ text: "", offsets: [positions[at]], blank: { before, after, block } }) - 1;
    return `<p ${marker}="${index}"><br></p>`;
  };

  function markup(raw, offset, block) {
    // Markdown can group several sibling elements into one HTML token.
    // Inside a flow container the new paragraph must itself be HTML.
    let stack = [];
    const foreign = [];
    let previous, foreignRoot;
    let cursor = 0;
    const output = [];

    // A paragraph or label can contain a control row or ordinary prose.
    // Reserve its preceding gap until its complete source is available.
    function finish(element, end) {
      previous = null;
      if (!element.flow) return;
      const { name, start, left, gap } = element;
      const row = embedded.has(name) || controlWrapper(name) && componentRow(doc, raw.slice(start, end));
      if (!stack.length) block.firstRow ??= row;
      previous = { name, row, end };
      if (!left || !componentGap(left, previous)) return;
      const newline = raw.slice(left.end, start).indexOf("\n");
      const at = offset + left.end + newline + 1;
      if (stack.length) {
        output[gap] = blank(at, "<p>", "</p>");
        spans.at(-1).blank.html = true;
      } else output[gap] = blank(at, newline < 0 ? "\n\n" : "\n", "\n\n");
      spans.at(-1).blank.gap = true;
    }

    while (cursor < raw.length) {
      htmlLexeme.lastIndex = cursor;
      const match = htmlLexeme.exec(raw);
      if (!match) return raw;
      const value = match[0];
      const tag = /^<(\/?)([a-z][\w:-]*)/i.exec(value);
      const name = tag?.[2].toLowerCase();
      let element;
      if (!foreign.length && stack && tag && !tag[1]) {
        const flow = !stack.length || stack.at(-1).flow && flowContainers.has(stack.at(-1).name);
        element = { name, start: cursor, flow, left: previous };
        if (previous) element.gap = output.push("") - 1;
        previous = null;
        // A textarea can contain arbitrary tag-like text. Copy through
        // its matching end tag without treating any of it as HTML.
        if (name === "textarea" || name === "title") {
          const close = new RegExp("</" + name + "\\s*>", "gi");
          close.lastIndex = htmlLexeme.lastIndex;
          if (!close.exec(raw)) return raw;
          output.push(raw.slice(cursor, close.lastIndex));
          cursor = close.lastIndex;
          finish(element, cursor);
          continue;
        }
        if (/^(?:script|style|template|xmp|iframe|noscript|plaintext)$/.test(name)) return raw;
      }
      // Keep foreign subtrees byte-for-byte, including their titles and
      // self-closing shapes. Their contents cannot supply editing anchors.
      if (foreign.length || name === "svg" || name === "math") {
        if (!foreign.length) foreignRoot = element;
        if (name === "svg" || name === "math") {
          if (tag[1]) {
            if (foreign.pop() !== name) return raw;
          } else if (!/\/>$/.test(value)) foreign.push(name);
        }
        output.push(value);
        cursor += value.length;
        if (!foreign.length && foreignRoot) finish(foreignRoot, cursor);
        continue;
      }
      if (tag && stack) {
        if (tag[1]) {
          const open = stack.pop();
          if (open?.name !== name) stack = null;
          else finish(open, htmlLexeme.lastIndex);
        } else if (htmlVoid.has(name)) finish(element, htmlLexeme.lastIndex);
        else stack.push(element);
      } else if (value.trim()) previous = null;
      if (value.startsWith("<") || !value.trim()) output.push(value);
      else {
        const text = md.utils.unescapeAll(value.replace(/\\/g, "&#92;"));
        const offsets = textOffsets(raw, cursor, text, true);
        if (offsets) {
          output.push(render(text, offsets.map((at) => at + offset), null, true));
          spans.at(-1).block = block;
        } else output.push(value);
      }
      cursor += value.length;
    }
    return output.join("");
  }

  for (const [index, token] of tokens.entries()) {
    if (!token.map || token.level) continue;
    const first = lines[token.map[0]];
    const last = lines[token.map[1]] ?? normalized.length;
    const line = normalized.slice(first, last);
    const raw = line.replace(/\n$/, "");
    const tag = /^<([a-z][\w:-]*)/i.exec(raw.trimStart())?.[1].toLowerCase();
    // Inserting Markdown above a canvas can leave that element and its
    // siblings in an inline token. Retain the same HTML boundaries there.
    const inline = tokens[index + 1];
    const children = inline?.children;
    const embeddedRun = token.type === "paragraph_open" && (embedded.has(tag) || controlWrapper(tag)) &&
      children?.at(-1)?.type === "html_inline";
    const row = token.type === "paragraph_open" && children?.some((child) => child.type === "html_inline") &&
      componentRow(doc, md.renderer.renderInline(children, md.options, {}));
    const sibling = embeddedRun && !row &&
      children.every((child) => child.type === "html_inline" || child.type === "text") &&
      children.some(({ type, content }) => type === "html_inline" &&
        blocks.has(/^<([a-z][\w:-]*)/i.exec(content)?.[1].toLowerCase()));
    if (token.type === "html_block" || row || sibling) {
      const block = { start: positions[first], end: positions[first + raw.length] };
      authored.push(block);
      // Keep the row in one formatted paragraph. Block siblings must
      // instead render outside the paragraph.
      if (sibling) {
        token.hidden = tokens[index + 2].hidden = true;
        inline.children = [{ type: "html_inline", content: markup(raw, first, block) }];
      } else if (!row) token.content = markup(line, first, block);
      // Markdown also classifies comments, metadata and ordinary HTML
      // paragraphs as blocks. They need no extra writing space above them.
      const component = row || block.firstRow ||
        tag && !["p", "script", "style", "template", "title", "link", "meta"].includes(tag);
      boundaries.push({
        index, end: row || sibling ? index + 2 : index, first, last, component,
        caret: positions[first + raw.length] === blockCaret ? first + raw.length : undefined,
      });
      continue;
    }
    if (token.type === "table_open") {
      // Render the complete table before adding the next gap.
      let end = index + 1;
      while (tokens[end].level) end++;
      boundaries.push({ index, end, first, last, component: true });
      continue;
    }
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
    authored.push(paragraph);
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
      } else if (child.type === "code_inline") {
        const literal = child.markup + child.content + child.markup;
        if (child.content.includes("\n") || !raw.startsWith(literal, cursor)) break;
        cursor += child.markup.length;
        const offsets = [cursor];
        let index = 0;
        for (const point of child.content) {
          index += point.length;
          offsets[index] = cursor + index;
        }
        cursor += index + child.markup.length;
        mapped.push({ child, offsets });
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
      if (child.type === "code_inline") {
        runs.push({ text: child.content, offsets, code: true });
        continue;
      }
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
      if (!previous?.code && previous?.offsets?.at(-1) === offsets[0]) {
        previous.text += text;
        previous.offsets = previous.offsets.concat(offsets.slice(1));
      } else runs.push({ text, offsets });
    }
    const lastChild = mapped.findLast(({ child }) => child.type !== "text" || child.content)?.child;
    if (/^(em|strong|s)_close$/.test(lastChild?.type) ||
        lastChild?.type === "html_inline" && /^<\//.test(lastChild.content)) {
      const trailing = raw.slice(cursor);
      if (/^ *$/.test(trailing)) {
        if (trailing) runs.push({ text: trailing, offsets: Array.from({ length: trailing.length + 1 }, (_, index) => cursor + index) });
        else {
          runs.push({ edge: true });
        }
      }
    }
    token.attrSet(marker + "-prose", "");
    inline.children = [{
      type: "html_inline",
      content: runs.map(({ markup, text, offsets, edge, code }) => {
        if (markup !== undefined) return markup;
        if (!edge) {
          const content = render(text, offsets.map((offset) => offset + first), paragraph);
          return code ? "<code>" + content + "</code>" : content;
        }
        const index = spans.push({ text: "", offsets: [positions[first + cursor]], paragraph, edge }) - 1;
        return `<span ${marker}="${index}"></span>`;
      }).join(""),
    }];
  }

  let output = "";
  let previous;
  let index = 0;
  for (const block of boundaries) {
    const start = previous?.last ?? 0;
    const gap = normalized.slice(start, block.first);
    const beforeGap = output.length;
    if (/^\n*$/.test(gap)) {
      for (let at = start + (previous ? 1 : 0); at < block.first; at += 2) {
        output += blank(at, "", normalized[at + 1] === "\n" ? "" : "\n");
      }
    }
    // The gap has its own caret even beside editable prose or a heading.
    // Reuse a source blank or the caret after a just-completed HTML block.
    if ((block.component || previous?.component) &&
        output.length === beforeGap && previous?.caret === undefined) {
      output += blank(block.first, previous && !gap ? "\n" : "", "\n\n");
      if (previous?.paragraph || block.paragraph) spans.at(-1).blank.gap = true;
    }
    output += md.renderer.render(tokens.slice(index, block.end + 1), md.options, {});
    if (block.caret !== undefined) {
      const after = normalized.slice(block.caret);
      output += blank(block.caret, "\n\n", after && !after.startsWith("\n\n") ? "\n" : "", true);
    }
    index = block.end + 1;
    previous = block;
  }
  output += md.renderer.render(tokens.slice(index), md.options, {});
  const last = previous?.last ?? 0;
  if ((!previous?.paragraph || normalized.length > last) &&
      (previous?.caret === undefined || last < normalized.length)) {
    const start = previous ? last + (previous.paragraph ? 1 : 0) : 0;
    for (let at = Math.min(start, normalized.length); at <= normalized.length; at += 2) {
      const missing = previous && at === last
        ? (normalized.slice(0, at).endsWith("\n") ? "\n" : "\n\n") : "";
      output += blank(at, missing);
    }
  }
  return { html: output, spans, paragraphs, authored };
}

// Validate the reordered Markdown in its actual context. Rendering each
// compartment in isolation would miss joins, delimiter changes and HTML
// blocks that swallow following prose.
export function moveBlocks(source, prefix, first, last, target, after, signature) {
  let start = first.start, end = last.end;
  const at = after ? target.end : target.start;
  if (at >= start && at <= end) return null;
  const raw = source.slice(start, end);
  const line = /\r\n|\r|\n/;
  // CRLF is indivisible, even when there is only one break at an edge.
  const breaks = /(?:\r\n|\r(?!\n)|(?<!\r)\n)[ \t]*(?:\r\n|\r(?!\n)|(?<!\r)\n)/;
  const following = new RegExp("^" + breaks.source).exec(source.slice(end));
  const preceding = new RegExp(breaks.source + "(?![\\s\\S])").exec(source.slice(prefix, start));
  const gap = following?.[0] ?? preceding?.[0];
  if (following) end += gap.length;
  else if (preceding) start -= gap.length;
  if (at > start && at < end) return null;
  const newline = (gap ?? source.slice(prefix)).match(line)?.[0] ?? "\n";
  const join = gap ?? newline + newline;
  const text = after ? join + raw : raw + join;
  const before = at < start;
  const head = source.slice(prefix, before ? at : start);
  const middle = source.slice(before ? at : end, before ? start : at);
  const tail = source.slice(before ? end : at);
  const next = before ? head + text + middle + tail : head + middle + text + tail;
  const render = (part) => md.render(part);
  const expected = (before ? [head, raw, middle, tail] : [head, middle, raw, tail])
    .map(render).join("");
  const original = (before ? [head, middle, raw, tail] : [head, raw, middle, tail])
    .map(render).join("");
  if (signature(render(source.slice(prefix))) !== signature(original) ||
      signature(render(next)) !== signature(expected)) return;
  return { start, end, at, text, offset: after ? join.length : 0 };
}
