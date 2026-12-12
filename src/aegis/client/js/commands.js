// The composer's command menu: one list for typing "/" and for Alt+/.
//
// Everything it shows comes from `commands.list`: names, hints, descriptions,
// sources, models, efforts. It decides only which rows match what is typed;
// the server resolves and runs the line (commands.py).
import { modelMeta } from "./models.js";

// The legacy TUI's scorer (legacy/aegis/commands/fuzzy.py): a case-insensitive
// subsequence, +2 per character that follows the previous match, +3 at a word
// start, and -0.01 per character of length so shorter names win ties.
export function fuzzy(query, text) {
  const q = query.toLowerCase();
  const t = text.toLowerCase();
  let score = 0;
  let last = -2;
  const positions = [];
  let j = 0;
  for (let i = 0; i < t.length && j < q.length; i++) {
    if (t[i] !== q[j]) continue;
    if (i === last + 1) score += 2;
    if (i === 0 || /[\s:_\-/.]/.test(t[i - 1])) score += 3;
    positions.push(i);
    last = i;
    j++;
  }
  if (j < q.length) return null;
  return { score: score - 0.01 * t.length, positions };
}

// A query of several words matches when every word does, each as a
// subsequence of the whole text. A person types a model's name as its words
// ("mimo flash"), and a model id has no spaces, so the single-string scorer
// above would drop every row (#1029). The Journal's search splits the query
// the same way (journal/fuzzy.py).
export function fuzzyWords(query, text) {
  const words = query.trim().split(/\s+/).filter(Boolean);
  if (words.length < 2) return fuzzy(query.trim(), text);
  let score = 0;
  const positions = new Set();
  for (const word of words) {
    const m = fuzzy(word, text);
    if (!m) return null;
    score += m.score;
    for (const p of m.positions) positions.add(p);
  }
  return { score, positions: [...positions].sort((a, b) => a - b) };
}

const RANK = { aegis: 0, claude: 1 };

function ranked(query, rows, key, match = fuzzy) {
  if (!query) return rows.map((r) => ({ ...r, positions: [] })); // the list's own order: aegis first
  return rows
    .map((r, i) => ({ r, i, m: match(query, key(r)) }))
    .filter((x) => x.m)
    .sort((a, b) => b.m.score - a.m.score || (RANK[a.r.source] ?? 2) - (RANK[b.r.source] ?? 2) || a.i - b.i)
    .map((x) => ({ ...x.r, positions: x.m.positions }));
}

// The values an argument kind takes. `model` picks the efforts it offers.
function values(kind, catalog, model, t) {
  if (kind === "models")
    return catalog.models.map((m) => ({ v: m.value, doc: `${m.label} · ${modelMeta(m)}. ${m.doc}`, source: m.efforts.length ? "effort" : "" }));
  if (kind === "permissions") return catalog.permissions.map((p) => ({ v: p, doc: "", source: "" }));
  if (kind === "tutorials") return (catalog.tutorials || []).map((t) => ({ v: t.id, doc: t.title, source: "" }));
  if (kind === "workflows")
    return (catalog.workflows || []).map((w) => ({ v: w.id, doc: w.title, source: w.source === "builtin" ? t("commands.builtIn") : "" }));
  if (kind === "efforts") {
    const m = catalog.models.find((x) => model && (x.value === model || x.resolved === model)) || null;
    return (m ? m.efforts : ["low", "medium", "high", "xhigh", "max"]).map((e) => ({ v: e, doc: "", source: "" }));
  }
  return [];
}

// /spawn's flags as commands.parse_spawn reads them: each before the prompt,
// each but --quiet followed by its value. null: a value with no fixed list.
const SPAWN_FLAGS = {
  quiet: [null, "commands.flag.quiet"],
  model: ["models", "commands.flag.model"],
  effort: ["efforts", "commands.flag.effort"],
  permission: ["permissions", "commands.flag.spawnPermission"],
  cwd: [null, "commands.flag.cwd"],
};

// `before`: the whole words after `/spawn`; `partial`: the one being typed.
// The first word is the agent, `agent@server` for a linked server's; flags
// follow; the first other word starts the prompt, which completes nothing.
function spawnChoices(before, partial, catalog, t) {
  const agents = catalog.agents || [];
  if (!before.length) return agents;
  let pending = null;
  let model = agents.find((a) => a.v === before[0])?.model;
  for (const w of before.slice(1)) {
    if (pending) {
      if (pending === "model") model = w;
      pending = null;
      continue;
    }
    const flag = w.startsWith("--") ? SPAWN_FLAGS[w.slice(2)] : undefined;
    if (!flag) return [];
    if (w !== "--quiet") pending = w.slice(2);
  }
  if (pending === "model") return "models";
  if (pending) return values(SPAWN_FLAGS[pending][0], catalog, model, t);
  if (!partial.startsWith("-")) return [];
  return Object.entries(SPAWN_FLAGS)
    .filter(([f]) => !before.includes(`--${f}`))
    .map(([f, [, doc]]) => ({ v: `--${f}`, doc: t(doc), source: "" }));
}

// /handoff's flags as commands.parse_handoff reads them: each before the text.
const HANDOFF_FLAGS = {
  agent: ["agents", "commands.flag.handoffAgent"],
  model: ["models", "commands.flag.model"],
  effort: ["efforts", "commands.flag.effort"],
  permission: ["permissions", "commands.flag.handoffPermission"],
  cwd: [null, "commands.flag.cwd"],
};

// `before`: the whole words after `/handoff`; the first that is no flag starts
// the text, which completes nothing.
function handoffChoices(before, partial, catalog, meta, t) {
  let pending = null;
  let model = meta && meta.model;
  for (const w of before) {
    if (pending) {
      if (pending === "model") model = w;
      pending = null;
      continue;
    }
    if (!w.startsWith("--") || !HANDOFF_FLAGS[w.slice(2)]) return [];
    pending = w.slice(2);
  }
  if (pending === "model") return "models";
  if (pending === "agent") return catalog.agents || [];
  if (pending) return values(HANDOFF_FLAGS[pending][0], catalog, model, t);
  if (!partial.startsWith("-")) return [];
  return Object.entries(HANDOFF_FLAGS)
    .filter(([f]) => !before.includes(`--${f}`))
    .map(([f, [, doc]]) => ({ v: `--${f}`, doc: t(doc), source: "" }));
}

// /announce's flags stand anywhere (commands.parse_announce); a word that
// does not start with "-" is the text, which completes nothing.
function announceChoices(before, partial, t) {
  if (!partial.startsWith("-") || before.at(-1) === "--until") return [];
  return [
    ["--until", t("commands.flag.until")],
    ["--critical", t("commands.flag.critical")],
  ]
    .filter(([f]) => !before.includes(f))
    .map(([v, doc]) => ({ v, doc, source: "" }));
}

// The @ word being typed at `caret` (mentions.py): in the run of mentions a
// line starts with, it names an agent or a session; after the first other
// word it only puts a session's handle into the text. null when the caret is
// in no such word, or the line starts with @@, an escaped @.
export function mentionAt(line, caret) {
  if (line.startsWith("@@")) return null;
  const before = line.slice(0, caret);
  const m = /(^|\s)@(!?(?:s:)?)([A-Za-z0-9._-]*)$/.exec(before);
  if (!m) return null;
  const start = caret - m[3].length - m[2].length - 1;
  const lead = /^(@!?(s:)?[A-Za-z0-9._@-]+\s+)*$/.test(line.slice(0, start));
  return { start, end: caret, flag: m[2], q: m[3], lead };
}

// The rows for the @ word at `caret`. `sessions`: {handle, title, busy} of the
// open sessions this one may mention. Each row's insert is the whole new line,
// with `caret` just after the name it put in.
export function completeMention(line, caret, catalog, sessions, t) {
  const at = mentionAt(line, caret);
  if (!at) return { items: [] };
  // A linked server's agent (name@server) runs nowhere from here: not listed.
  const agents = at.lead && !at.flag ? (catalog.agents || []).filter((a) => !a.v.includes("@")).map((a) => ({ v: a.v, doc: a.doc, source: t("commands.mention.agent") })) : [];
  const live = sessions.map((s) => ({ v: s.handle, doc: s.title || "", source: t(s.busy ? "commands.mention.busy" : "commands.mention.session") }));
  const rest = line.slice(at.end).replace(/^\S*\s*/, "");
  const items = ranked(at.q, [...agents, ...live], (c) => c.v).map((c) => {
    const head = `${line.slice(0, at.start)}@${at.flag}${c.v} `;
    return {
      insert: head + rest,
      caret: head.length,
      label: `@${c.v}`,
      positions: c.positions.map((p) => p + 1),
      hint: "",
      doc: c.doc,
      source: c.source,
    };
  });
  return { items };
}

// The names a line's leading mentions use that are neither an agent nor a
// session here, for the composer's outline. A name@server is the far
// server's to check.
export function unknownMentions(line, catalog, sessions) {
  if (!line.startsWith("@") || line.startsWith("@@")) return [];
  const names = new Set([...(catalog.agents || []).map((a) => a.v), ...sessions.map((s) => s.handle)]);
  const out = [];
  for (const m of line.matchAll(/@!?(?:s:)?([A-Za-z0-9._-]+)(@[A-Za-z0-9._-]+)?(?:\s+|$)/gy)) {
    if (!m[2] && !names.has(m[1])) out.push(m[1]);
  }
  return out;
}

// What a line can become. `meta` is the session's card: its model, for /effort.
export function complete(line, catalog, meta, t) {
  if (!line.startsWith("/") || line.startsWith("//")) return { items: [] };
  const sp = line.indexOf(" ");
  if (sp < 0) {
    const items = ranked(line.slice(1), catalog.commands, (c) => c.name).map((c) => ({
      insert: `/${c.name} `,
      label: `/${c.name}`,
      positions: c.positions.map((p) => p + 1),
      hint: c.hint,
      doc: c.doc,
      source: c.source,
    }));
    return { items };
  }
  const name = line.slice(1, sp);
  const cmd = catalog.commands.find((c) => c.name === name);
  if (!cmd || !cmd.args) return { items: [] };
  let partial, head, choices;
  if (cmd.args === "spawn" || cmd.args === "announce" || cmd.args === "handoff") {
    const words = line.slice(sp + 1).split(" ");
    partial = words.pop();
    head = line.slice(0, line.length - partial.length);
    const before = words.filter(Boolean);
    const flagChoices = (before) =>
      cmd.args === "spawn"
        ? spawnChoices(before, partial, catalog, t)
        : cmd.args === "handoff"
          ? handoffChoices(before, partial, catalog, meta, t)
          : announceChoices(before, partial, t);
    choices = flagChoices(before);
    // While typing a model flag, allow more than one search word. Once a
    // known model id was entered, subsequent words belong to the prompt.
    const modelFlag = before.lastIndexOf("--model");
    if (!choices.length && partial && modelFlag >= 0 && modelFlag < before.length - 1) {
      const modelWords = before.slice(modelFlag + 1);
      if (![...modelWords, partial].some((word) => word.startsWith("--")) &&
          !catalog.models.some((model) => model.value === modelWords[0]) &&
          flagChoices(before.slice(0, modelFlag + 1)) === "models") {
        const start = head.lastIndexOf(" --model ") + " --model ".length;
        partial = line.slice(start).trimStart();
        head = line.slice(0, line.length - partial.length);
        choices = "models";
      }
    }
  } else {
    partial = line.slice(sp + 1).trim();
    if (cmd.args !== "models" && partial.includes(" ")) return { items: [] };
    head = `/${name} `;
    choices = cmd.args === "models" ? "models" : values(cmd.args, catalog, meta && meta.model, t);
  }
  const match = choices === "models" ? fuzzyWords : fuzzy;
  if (choices === "models") choices = values("models", catalog, null, t);
  const items = ranked(partial, choices, (c) => c.v, match).map((c) => ({
    insert: `${head}${c.v} `,
    label: c.v,
    positions: c.positions,
    hint: "",
    doc: c.doc,
    source: c.source,
  }));
  return { items };
}

function rowNode(item, on) {
  const r = document.createElement("div");
  r.className = `cmd-row${on ? " on" : ""}`;
  const nm = document.createElement("span");
  nm.className = "nm";
  const hit = new Set(item.positions || []);
  [...item.label].forEach((ch, i) => {
    if (hit.has(i)) {
      const b = document.createElement("b");
      b.textContent = ch;
      nm.append(b);
    } else nm.append(ch);
  });
  const cell = (cls, text) => {
    const n = document.createElement("span");
    n.className = cls;
    n.textContent = text || "";
    return n;
  };
  r.append(nm, cell("hn", item.hint), cell("dc", item.doc), cell("src", item.source));
  return r;
}

export class CommandMenu {
  // load(): Promise<catalog> for the focused session, or null when there is none.
  // run(line): send a line from the overlay. getLine/setLine: the composer.
  // getCaret/sessions: where the caret is in the line, and the sessions an @
  // completes (completeMention); without them the menu completes / alone.
  constructor({ box, rows, filter, load, run, getLine, setLine, meta, t, getCaret, sessions }) {
    Object.assign(this, { box, rows, filter, load, run, getLine, setLine, meta, t, getCaret, sessions });
    this.items = [];
    this.at = 0;
    this.catalog = null;
    this.overlay = false;
    rows.addEventListener("mousedown", (ev) => {
      const r = ev.target.closest(".cmd-row");
      if (!r) return;
      ev.preventDefault();
      this.at = [...rows.children].indexOf(r);
      this.accept();
    });
    filter.addEventListener("input", () => this.refresh());
    filter.addEventListener("keydown", (ev) => {
      if (this.onKey(ev)) return;
      if (ev.key === "Enter") {
        ev.preventDefault();
        const line = filter.value.trim();
        this.close();
        if (line) this.run(line);
      }
    });
  }

  get isOpen() {
    return !this.box.hidden;
  }

  line() {
    return this.overlay ? this.filter.value : this.getLine();
  }

  setText(v, caret) {
    if (this.overlay) this.filter.value = v;
    else this.setLine(v, caret);
  }

  // The @ word at the caret, inline only: the overlay types commands.
  mention() {
    if (this.overlay || !this.sessions || !this.getCaret) return null;
    return mentionAt(this.getLine(), this.getCaret());
  }

  async show() {
    this.catalog = await this.load();
    if (!this.catalog) return;
    this.box.hidden = false;
    this.refresh();
  }

  openInline() {
    this.overlay = false;
    this.filter.hidden = true;
    return this.show();
  }

  async openOverlay(prefix = "/") {
    this.overlay = true;
    this.filter.hidden = false;
    this.filter.value = prefix;
    await this.show();
    this.filter.focus();
  }

  close() {
    this.box.hidden = true;
    this.overlay = false;
    this.filter.hidden = true;
  }

  refresh() {
    if (!this.catalog) return;
    const line = this.line();
    const at = this.mention();
    if (!at && (!line.startsWith("/") || line.startsWith("//"))) {
      if (!this.overlay) this.close();
      return;
    }
    this.items = (at ? completeMention(line, this.getCaret(), this.catalog, this.sessions(), this.t) : complete(line, this.catalog, this.meta(), this.t)).items.slice(0, 50);
    this.at = 0;
    this.rows.replaceChildren(...this.items.map((it, i) => rowNode(it, i === this.at)));
    // Nothing to offer, as in /spawn's prompt (#764): the inline menu stays
    // open, to come back as the line changes, but shows nothing.
    this.box.classList.toggle("empty", !this.items.length && !this.overlay);
  }

  // Whether the line names a known command, for the composer's outline. An
  // incomplete catalog (claude gave no command list) cannot tell.
  known(line) {
    if (line.startsWith("@")) return !this.catalog || !this.sessions || !unknownMentions(line, this.catalog, this.sessions()).length;
    if (!this.catalog || !this.catalog.complete) return true;
    const name = line.slice(1).split(/\s/)[0];
    return !name || this.catalog.commands.some((c) => c.name === name);
  }

  move(d) {
    if (!this.items.length) return;
    this.at = (this.at + d + this.items.length) % this.items.length;
    [...this.rows.children].forEach((r, i) => r.classList.toggle("on", i === this.at));
    this.rows.children[this.at]?.scrollIntoView({ block: "nearest" });
  }

  accept() {
    const it = this.items[this.at];
    if (!it) return;
    this.setText(it.insert, it.caret);
    this.refresh();
  }

  // Tab accepts; Enter accepts while that would change the line, and is left
  // to the caller (send) once the line is a whole command. An aegis command
  // whose required argument is missing never sends: Enter opens its
  // arguments. One whose argument is optional (`[page]`) sends as it is.
  onKey(ev) {
    if (!this.isOpen || this.box.classList.contains("empty")) return false;
    const line = this.line();
    const it = this.items[this.at];
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      this.move(ev.key === "ArrowDown" ? 1 : -1);
      return true;
    }
    if (ev.key === "Escape") {
      ev.preventDefault();
      ev.stopPropagation();
      this.close();
      return true;
    }
    if (ev.key === "Tab" && it) {
      ev.preventDefault();
      this.accept();
      return true;
    }
    if (ev.key === "Enter" && !ev.shiftKey && it && it.insert.trimEnd() !== line.trimEnd()) {
      ev.preventDefault();
      this.accept();
      return true;
    }
    if (ev.key === "Enter" && !ev.shiftKey) {
      const name = line.slice(1).split(/\s/)[0];
      const cmd = this.catalog?.commands.find((c) => c.name === name);
      if (cmd?.args && cmd.hint.startsWith("<") && !line.trim().includes(" ")) {
        ev.preventDefault();
        this.setText(`/${name} `);
        this.refresh();
        return true;
      }
    }
    return false;
  }
}
