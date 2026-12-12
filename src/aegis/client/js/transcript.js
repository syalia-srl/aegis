// The transcript: every entry's data, and rows for the tail of it.
//
// Only the last WINDOW entries are rows in the DOM; scrolling near the top
// mounts the PAGE before them. Every layout costs a hover hit test and a paint
// that walk all mounted rows, and a keystroke always lays out, so mounting a
// long transcript whole made typing cost grow with its length (#157). Mounted
// rows are always a suffix of the transcript. The data of a tab not on screen
// is kept by app.js (stash and restore), and a row the wire sent without its
// detail fetches it when it opens (transcript/wire.py).
//
// It follows the bottom while the reader is at the bottom; once they scroll
// up, new entries light the navigator's latest button instead of moving the
// page. Rows skip
// layout off screen (content-visibility in client.css) and take their real
// height when they near the viewport, so while following, a change in the
// list's height pins it to the bottom again. Only the reader moving up lets
// go: a scroll event that reads short because the list grew after toBottom()
// keeps following.
//
// It also watches what the reader has seen: an unread agent message on screen
// for a second is reported through onRead. Only mounted unread rows are
// observed, and a row is unobserved as it is replaced or dropped.
//
// The fold levels hide the work between what was said: at level 1 the tool
// calls, thinking and notes, at level 2 everything but the messages. Each run
// of entries whose `fold` (set by the server) is within the level is drawn as
// one line on its first mounted row, and the rest of the run is hidden (fold()).
// The latest recap is the exception: it stays shown at every level. Hidden rows stay mounted, so the
// window above still holds; the walks below skip them.

import { applyKinds, fadeTables, hhmm, markdown, render, update } from "./entries.js";
import { labelsFor } from "./labels.js";
import { CARET_ICON, icon } from "./glyphs.js";
import { unwatch, watch } from "./highlight.js";
import * as menu from "./menu.js";
import { offsetsIn, rangeIn } from "./quote.js";
import { fadeReply } from "./streaming.js";

const WINDOW = 200;

// A row replaced while one of its controls has focus (a detail fetched, a
// patch) hands the focus to the same control in its new node. Without it, an
// answer landing after Tab reached the row's summary dropped the focus on the
// page, and the next Enter went nowhere.
// A selection inside its body goes over too, by text offsets: a person
// selecting in a reply as it streams keeps the selection, and its bar.
const FOCUSABLE = "summary, button, a[href]";
function swap(old, n) {
  const a = document.activeElement;
  const at = a && old.contains(a) ? [...old.querySelectorAll(FOCUSABLE)].indexOf(a) : -1;
  const sel = getSelection();
  const r = sel.rangeCount && !sel.isCollapsed ? sel.getRangeAt(0) : null;
  const body = old.querySelector(":scope > .body");
  const kept = r && body?.contains(r.startContainer) && body.contains(r.endContainer) ? offsetsIn(body, r) : null;
  // A new row skips layout at its 40 px placeholder (client.css) until it is
  // drawn a frame later: a reply streaming in, replaced at every delta,
  // shrank the list for that frame and the view jumped up and back (#668).
  // The new row's placeholder is the old row's height.
  n.style.containIntrinsicSize = `auto ${old.offsetHeight}px`;
  old.replaceWith(n);
  if (at >= 0) n.querySelectorAll(FOCUSABLE)[at]?.focus({ preventScroll: true });
  const again = kept && n.querySelector(":scope > .body") && rangeIn(n.querySelector(":scope > .body"), kept);
  if (again) {
    sel.removeAllRanges();
    sel.addRange(again);
  }
}
const PAGE = 100;
const NEAR_TOP_PX = 400;

export class Transcript {
  constructor(scroller, list, jump, { loadDetail, statPaths = null, onRead = () => {}, onSelect = () => {}, onReply = () => {}, seen = () => true, base = null, opener = null, renderers = {}, t = labelsFor("en") } = {}) {
    this.scroller = scroller;
    // The mount's label table; the standalone page passes none and reads
    // English, as it does until b9 labels the whole client.
    this.t = t;
    this.list = list;
    this.jump = jump;
    // Where this transcript's files live: null means the page's own default
    // (entries.js's fileBase, which app.js sets per tab); "" is a mount with
    // no prefix, and "/aegis[/via/<server>]" a host's. A part sets it before
    // each switch; render(entry, { base }) uses it.
    this.base = base;
    // The host's own tool cards: tool name -> (entry, el) => boolean. Empty
    // for the standalone page, which draws every row itself.
    this.renderers = renderers;
    this.opener = opener; // what a sent file's or artifact's Open does
    this.entries = new Map(); // id -> entry, in transcript order
    this.nodes = new Map(); // id -> row, for the mounted suffix
    this.opened = new Map(); // id -> open, for rows whose details the reader toggled
    this.touched = new Set();
    this.following = true;
    this.bottomAt = 0; // the scrollTop toBottom() last left the view at
    this.selected = null; // an entry id: apply() replaces nodes, ids stay
    this.sinceId = null; // the entry the "new since you left" divider sits above
    this.sinceText = "";
    // The latest user entry, shown at the pane's top while its row is above
    // the reading area (the sticky request, #1196). It is data, not a mounted
    // row: on reopening a long transcript the row may be above the window.
    this.pinId = null;
    this.pinText = "";
    this.pinKey = "";
    this.pinCanExpand = false;
    this.pinExpanded = false;
    this.pinFrame = 0;
    this.userIds = []; // user entry ids, transcript order: the candidates
    this.userAt = new Map(); // id -> its index in userIds
    this.ord = new Map(); // entry id -> transcript position, for unmounted ones
    this.nextOrd = 0;
    this.pin = document.createElement("div");
    this.pin.className = "reqpin";
    this.pin.hidden = true;
    const pinTime = document.createElement("span");
    pinTime.className = "t";
    const pinGlyph = document.createElement("span");
    pinGlyph.className = "reqpin-glyph";
    pinGlyph.append(icon("pin"));
    this.pinTextNode = document.createElement("div");
    this.pinTextNode.className = "reqpin-text";
    this.pinMsg = document.createElement("div");
    this.pinMsg.className = "reqpin-msg";
    this.pinMore = document.createElement("button");
    this.pinMore.type = "button";
    this.pinMore.setAttribute("aria-expanded", "false");
    this.pinMore.className = "reqpin-more";
    this.pinMore.hidden = true;
    this.pinMore.append(icon("caret-d"));
    this.pinMoreLabel = document.createElement("span");
    this.pinMore.append(this.pinMoreLabel);
    this.pinTextNode.append(this.pinMsg, this.pinMore);
    this.pin.append(pinTime, pinGlyph, this.pinTextNode);
    this.scroller.parentElement?.insertBefore(this.pin, this.scroller);
    this.pinMore.addEventListener("click", () => this.togglePin());
    this.onSelect = onSelect; // after every selection change: each path ends in mark()
    this.onReply = onReply; // an agent reply that arrived whole, or stopped streaming (speak.js)
    this.loadDetail = loadDetail; // ids -> Promise of whole entries
    this.rev = -1; // the highest revision seen: what a resubscribe asks since
    this.reset = false; // a snapshot is due after the socket came back
    this.full = new Map(); // id -> the whole entry, fetched when its row opened
    this.fetching = new Set();
    this.foldLevel = 0; // 0 everything shown; 1 the work folded; 2 all but the messages
    this.openRuns = new Set(); // the first entry id of each run the reader opened
    this.headOf = new Map(); // id of a hidden row -> id of the row drawing its run's line
    this.marked = false; // some mounted row carries a fold mark
    this.mountedVoice = false; // a voice block has been mounted in this view
    // Tab walks the rows' summaries and buttons; the row holding focus is the selection.
    list.addEventListener("focusin", (ev) => {
      const r = ev.target.closest(".row");
      if (!r) return;
      this.selected = r.dataset.id;
      this.mark();
    });
    scroller.addEventListener("scroll", () => {
      // A scroll that is not the hold's own lets go of the held row (mountEarlier).
      if (this.held && this.scroller.scrollTop !== this.held.at) this.held = null;
      // A scroll event comes a frame after the scroll. When the list grew in
      // between (a card's frame sizing itself, a row leaving its placeholder
      // height), the event of toBottom's own scroll reads "not at the bottom";
      // only a move up from where toBottom left the view lets go (#359).
      const kept = this.following && this.scroller.scrollTop >= this.bottomAt;
      this.following = this.atBottom() || kept;
      if (kept && !this.atBottom()) this.toBottom();
      if (this.following) this.jump.classList.remove("new");
      this.fillTop();
      this.schedulePin();
    });
    jump.addEventListener("click", () => this.toBottom());
    // A row the reader opened or closed keeps that state across updates and
    // across being unmounted and mounted again.
    list.addEventListener("click", (ev) => {
      const id = ev.target.closest("summary")?.closest(".row")?.dataset.id;
      if (id) this.touched.add(id);
      const line = ev.target.closest(".runline");
      if (line) this.toggleRun(line.parentElement);
    });
    list.addEventListener(
      "toggle",
      (ev) => {
        const id = ev.target.closest(".row")?.dataset.id;
        if (id && this.touched.has(id)) this.opened.set(id, ev.target.open);
        if (id && ev.target.open) this.fetch(id);
      },
      true, // toggle does not bubble
    );
    new ResizeObserver(() => {
      if (this.following) this.toBottom();
      else if (this.held?.node.isConnected) this.hold();
      this.schedulePin();
    }).observe(list);
    // Reading: an unread agent message counts as read once its row has been
    // seen for a second while the page is visible and focused. Seen means half
    // of the row is visible, or it fills half the view: a reply taller than
    // twice the view is never half visible. The observer calls back only when
    // the ratio crosses a threshold, and a row five views tall never passes
    // 0.2, so the thresholds step every 1%. seen() is false while the
    // transcript is laid out but hidden (another of the canvas's tabs is
    // open); a row is read only after a second seen once it shows again.
    this.onRead = onRead;
    this.since = new Map(); // id -> when it was first seen
    this.sent = new Set(); // ids reported and not yet echoed back as read
    this.watch = new IntersectionObserver(
      (items) => {
        for (const it of items) {
          const id = it.target.dataset.id;
          // Ids repeat across sessions: a late entry for a dropped node is not
          // this session's row.
          if (this.nodes.get(id) !== it.target) continue;
          const seen =
            it.isIntersecting &&
            (it.intersectionRatio >= 0.5 ||
              it.intersectionRect.height >= it.rootBounds.height / 2);
          // A replaced row's new node keeps the time its old one was first seen.
          if (!seen) this.since.delete(id);
          else if (!this.since.has(id)) this.since.set(id, performance.now());
        }
      },
      { root: scroller, threshold: Array.from({ length: 101 }, (_, i) => i / 100) },
    );
    // A reply's paths, asked once when it nears the view (path.stat): the
    // answer is kept by entry id, so a redraw draws it without a call.
    this.statPaths = statPaths;
    this.kinds = new Map(); // id -> kinds, for this session's replies
    this.statting = new Set();
    this.gen = 0; // bumped by clear(): an answer for an older transcript is dropped
    this.refWatch = new IntersectionObserver(
      (items) => {
        for (const it of items) {
          if (!it.isIntersecting) continue;
          this.refWatch.unobserve(it.target);
          const id = it.target.dataset.id;
          if (this.nodes.get(id) !== it.target || this.statting.has(id)) continue;
          this.statting.add(id);
          const gen = this.gen;
          this.statPaths(id)
            .then(({ kinds }) => {
              if (gen !== this.gen) return;
              this.kinds.set(id, kinds);
              const n = this.nodes.get(id);
              if (n) applyKinds(n, kinds, this.t);
            })
            .catch(() => {}) // the refs stay pending, and still open on a click
            .finally(() => gen === this.gen && this.statting.delete(id));
        }
      },
      { root: scroller, rootMargin: "600px 0px" },
    );
    const looking = () => document.visibilityState === "visible" && document.hasFocus() && seen();
    const restart = () => {
      for (const id of this.since.keys()) this.since.set(id, performance.now());
    };
    window.addEventListener("focus", restart);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") restart();
    });
    setInterval(() => {
      if (!seen()) restart();
      if (!looking()) return;
      const now = performance.now();
      const ids = [];
      for (const [id, t] of this.since) {
        if (now - t >= 1000 && this.entries.get(id)?.unread && !this.sent.has(id)) ids.push(id);
      }
      if (ids.length) {
        for (const id of ids) this.sent.add(id);
        this.onRead(ids);
      }
    }, 300);
  }

  atBottom() {
    const s = this.scroller;
    return s.scrollHeight - s.scrollTop - s.clientHeight < 48;
  }

  toBottom() {
    this.scroller.scrollTop = this.scroller.scrollHeight;
    this.bottomAt = this.scroller.scrollTop;
    this.following = true;
    this.jump.classList.remove("new");
    this.schedulePin();
  }

  // -- the nearest request -----------------------------------------------

  // The user entries in transcript order, with each one's position, so the
  // candidate below is a binary search rather than a walk of the mounted rows
  // on every scroll (#1198). Rebuilt on a snapshot, a restore or a clear;
  // deltas add and drop one at a time.
  indexPin() {
    this.userIds = [];
    this.userAt = new Map();
    this.ord = new Map();
    let at = 0;
    for (const [id, e] of this.entries) {
      this.ord.set(id, at++);
      if (e.kind === "user") {
        this.userAt.set(id, this.userIds.length);
        this.userIds.push(id);
      }
    }
    this.nextOrd = at;
  }

  // An entry arrived: it is the newest, so it sorts after every other, and
  // joins the candidate list when it is the reader's own message.
  indexAdd(e) {
    this.ord.set(e.id, this.nextOrd++);
    if (e.kind !== "user") return;
    this.userAt.set(e.id, this.userIds.length);
    this.userIds.push(e.id);
  }

  // An entry went away; the candidate index closes over the gap.
  indexDrop(id) {
    this.ord.delete(id);
    const at = this.userAt.get(id);
    if (at === undefined) return;
    this.userAt.delete(id);
    this.userIds.splice(at, 1);
    for (let i = at; i < this.userIds.length; i++) this.userAt.set(this.userIds[i], i);
  }

  // What the pinned row says: its text, or the names of what it attached when
  // it has no text. Attachments are never replayed, only named.
  pinTextFor(e) {
    const md = String(e.md ?? "");
    if (md.trim()) return md;
    const names = (e.detail?.files || []).map((f) => f.name).filter(Boolean);
    return names.join(", ");
  }

  // A frame of quiet collects a scroll, a patch and a resize into one update.
  schedulePin() {
    if (this.pinFrame) return;
    this.pinFrame = requestAnimationFrame(() => {
      this.pinFrame = 0;
      this.updatePin();
    });
  }

  // Whether this entry's whole original row is above the reading area's top.
  // An unmounted entry is above when it sits before the first mounted one:
  // mounted rows are a suffix, so everything unmounted precedes them. A row
  // with no box (a hidden pane) is not above, and a row any part of which is
  // visible is not either.
  pinAbove(id, top) {
    const row = this.nodes.get(id);
    if (row) {
      const r = row.getBoundingClientRect();
      return r.height > 0 && r.bottom <= top + 0.5;
    }
    const first = this.list.firstElementChild;
    const at = first ? this.ord.get(first.dataset.id) : undefined;
    return at !== undefined && this.ord.get(id) < at;
  }

  // The user entry whose whole row is nearest above the reading area's top:
  // above A and B, A; while B is partly visible, still A; once B is wholly
  // past it, B. None at the top, or above every message. The candidates are
  // in transcript order and the predicate flips once, so a binary search
  // finds the last one above without reading every row.
  pinCandidate() {
    const ids = this.userIds;
    if (!ids.length) return null;
    const top = this.scroller.getBoundingClientRect().top;
    let lo = 0;
    let hi = ids.length - 1;
    let found = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (this.pinAbove(ids[mid], top)) {
        found = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    return found < 0 ? null : ids[found];
  }

  // Show the candidate's text over the reading area. A different candidate
  // starts collapsed; the same one keeps what the reader opened.
  updatePin() {
    const id = this.pinCandidate();
    const entry = id ? this.entries.get(id) : null;
    const text = entry ? this.pinTextFor(entry) : "";
    if (id !== this.pinId || text !== this.pinText) {
      this.pinId = id;
      this.pinText = text;
      this.pinKey = "";
      this.pinExpanded = false;
      unwatch(this.pinMsg);
      if (String(entry?.md ?? "").trim()) {
        this.pinMsg.replaceChildren(markdown(text, { breaks: true, t: this.t }));
        for (const fence of this.pinMsg.querySelectorAll(".fence")) watch(fence);
      } else {
        this.pinMsg.textContent = text;
      }
      this.pinMsg.scrollTop = 0;
    }
    if (!id || !text) {
      this.pin.hidden = true;
      this.pinCanExpand = false;
      this.applyPinState();
      return;
    }
    this.pin.hidden = false;
    const width = this.scroller.clientWidth;
    const key = `${id}\u0000${text}\u0000${width}`;
    const resized = key !== this.pinKey;
    if (resized) {
      this.pinKey = key;
      this.measurePin();
    }
    this.applyPinState();
    if (resized && (!this.pinCanExpand || this.pinExpanded)) fadeTables(this.pinMsg);
  }

  // Whether the text needs a disclosure: more than the two wrapped lines the
  // collapsed header shows. Measured unclamped, before the next paint.
  measurePin() {
    const msg = this.pinMsg;
    this.pinMore.hidden = true;
    msg.classList.remove("clamp");
    const style = getComputedStyle(msg);
    const line = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.5 || 21;
    const full = msg.scrollHeight;
    this.pinCanExpand = full > line * 2 + 1;
    if (!this.pinCanExpand) this.pinExpanded = false;
  }

  applyPinState() {
    const t = this.pinTextNode;
    const clamp = this.pinCanExpand && !this.pinExpanded;
    this.pinMsg.classList.toggle("clamp", clamp);
    this.pinMsg.inert = clamp;
    t.classList.toggle("expanded", this.pinExpanded);
    t.style.maxHeight = this.pinExpanded ? `${Math.round(this.scroller.clientHeight / 2)}px` : "";
    this.pinMore.hidden = !this.pinCanExpand;
    this.pinMore.setAttribute("aria-expanded", String(this.pinExpanded));
    const label = this.t(this.pinExpanded ? "transcript.pin.hide" : "transcript.pin.show");
    if (this.pinMoreLabel.textContent !== label) this.pinMoreLabel.textContent = label;
  }

  togglePin() {
    if (!this.pinCanExpand) return;
    this.pinExpanded = !this.pinExpanded;
    this.pinMsg.scrollTop = 0;
    this.applyPinState();
    if (this.pinExpanded) fadeTables(this.pinMsg);
  }

  // The entry to draw: the fetched whole one while it is still current.
  whole(e) {
    const f = this.full.get(e.id);
    return f && f.rev === e.rev ? f : e;
  }

  mount(e) {
    if (e.detail?.realtime && e.detail.capture_state !== "ended") this.mountedVoice = true;
    const n = render(this.whole(e), { base: this.base ?? undefined, open: this.opener, renderers: this.renderers, t: this.t });
    for (const f of n.querySelectorAll(".fence")) watch(f);
    if (this.statPaths && n.querySelector(".md code.ref[data-index]")) {
      const known = this.kinds.get(e.id);
      if (known) applyKinds(n, known, this.t);
      else this.refWatch.observe(n);
    }
    if (n.querySelector(".md .tw")) requestAnimationFrame(() => fadeTables(n));
    if (this.opened.has(e.id)) {
      const d = n.querySelector("details");
      if (d) d.open = this.opened.get(e.id);
      if (d?.open) this.fetch(e.id);
    }
    // Every path that mounts the divider's row draws the divider with it.
    if (e.id === this.sinceId) {
      n.classList.add("since");
      n.dataset.since = this.sinceText;
    }
    this.nodes.set(e.id, n);
    if (e.unread) this.watch.observe(n);
    return n;
  }

  // A row swapped out or dropped: nothing watches it any more.
  drop(n) {
    unwatch(n);
    this.refWatch.unobserve(n);
  }

  // A row opened: fetch what the wire left out, unless it is here and current.
  // An upsert that lands while the fetch is out fetches again once it answers.
  fetch(id) {
    const e = this.entries.get(id);
    if (!e?.detail?.more || this.whole(e) !== e || this.fetching.has(id)) return;
    this.fetching.add(id);
    this.loadDetail([id])
      .then((got) => {
        this.fetching.delete(id);
        for (const f of got) {
          this.full.set(f.id, f);
          const cur = this.entries.get(f.id);
          const old = this.nodes.get(f.id);
          if (cur && old && cur.rev === f.rev) {
            this.drop(old);
            swap(old, this.mount(cur));
          }
        }
        this.fold();
        this.mark();
        const f = got.find((x) => x.id === id);
        if (f && this.entries.get(id)?.rev !== f.rev && this.nodes.get(id)?.querySelector("details")?.open) this.fetch(id);
      })
      .catch((e) => {
        this.fetching.delete(id);
        // Not cached: opening the row again once the connection is back fetches.
        if (e?.code === "offline")
          for (const n of this.nodes.get(id)?.querySelectorAll(".loading") || [])
            n.textContent = this.t("transcript.needsConnection");
      });
  }

  // The socket's state, from the page or the part that owns this transcript.
  // After a close, the next whole transcript is the server's, even when its
  // store is shorter than what this tab held (a restart cuts the tail).
  connection(state) {
    if (state !== "open") this.reset = true;
  }

  // A whole snapshot of the session already shown (a reconnect the server
  // answers in full, a gap in the patches) keeps the divider where it was;
  // switching sessions clears it (stash, clear).
  snapshot(data) {
    // A snapshot is the whole transcript at the revision it was taken. One
    // taken before a delta this tab already applied would take that delta's
    // rows away: on a busy server the mount's first snapshot can land after a
    // live turn's upserts, and the reply vanishes. The first after a reconnect
    // is authoritative; any other one that is not newer keeps the newer rows
    // (#961). A live entry grows without moving its revision, so an equal
    // revision can still be behind it: keep what this tab drew when the
    // snapshot is missing that entry or has less of it. Any other equal
    // snapshot replaces, as a switch to a session whose ids repeat does.
    const force = this.reset;
    this.reset = false;
    const behind =
      Number.isFinite(data.rev) &&
      (data.rev < this.rev ||
        (data.rev === this.rev &&
          [...this.entries].some(([id, e]) => {
            if (!e.live) return false;
            const got = data.entries.find((n) => n.id === id);
            return !got || String(got.md || "").length < String(e.md || "").length;
          })));
    if (!force && behind) return;
    const { sinceId, sinceText } = this;
    this.clear();
    this.sinceId = sinceId;
    this.sinceText = sinceText;
    this.rev = data.rev;
    for (const e of data.entries) this.entries.set(e.id, e);
    this.indexPin();
    const frag = document.createDocumentFragment();
    for (const e of data.entries.slice(-WINDOW)) frag.append(this.mount(e));
    this.list.replaceChildren(frag);
    this.keepMenu();
    this.fold();
    this.mark();
    this.toBottom();
    this.fillTop();
    this.schedulePin();
  }

  // A delta: what changed since the revision this tab held, removals first.
  resume(data) {
    this.reset = false;
    this.apply([...data.removed.map((id) => ({ remove: id })), ...data.entries.map((e) => ({ upsert: e }))], { live: false });
    this.rev = Math.max(this.rev, data.rev);
  }

  // Hands over this tab's data and starts empty; restore() takes it back.
  stash() {
    const s = {
      entries: this.entries,
      full: this.full,
      opened: this.opened,
      touched: this.touched,
      openRuns: this.openRuns,
      rev: this.rev,
    };
    this.entries = new Map();
    this.full = new Map();
    this.opened = new Map();
    this.touched = new Set();
    this.openRuns = new Set();
    this.clear();
    return s;
  }

  restore(s) {
    this.clear();
    const { entries, full, opened, touched, openRuns, rev } = s;
    Object.assign(this, { entries, full, opened, touched, openRuns, rev });
    this.indexPin();
    const frag = document.createDocumentFragment();
    for (const e of [...this.entries.values()].slice(-WINDOW)) frag.append(this.mount(e));
    this.list.replaceChildren(frag);
    this.keepMenu();
    this.fold();
    this.mark();
    this.toBottom();
    this.fillTop();
    this.schedulePin();
  }

  // The PAGE entries before the first mounted row, mounted above it, with the
  // reader's place kept: the row that was first stays where it was on screen.
  // In the prose view that is the first row shown, or the line of its run once
  // the run's line moves up to a row mounted above it.
  // False when every entry is already mounted.
  mountEarlier() {
    const start = this.entries.size - this.nodes.size;
    if (start <= 0) return false;
    const ids = [...this.entries.keys()].slice(Math.max(0, start - PAGE), start);
    const ref = [...this.list.children].find((n) => this.shown(n));
    const top = ref?.getBoundingClientRect().top;
    const frag = document.createDocumentFragment();
    for (const id of ids) frag.append(this.mount(this.entries.get(id)));
    this.list.prepend(frag);
    this.fold();
    const now = ref && this.nodes.get(this.headOf.get(ref.dataset.id) ?? ref.dataset.id);
    if (now) this.scroller.scrollTop += now.getBoundingClientRect().top - top;
    // The rows just mounted take their real heights a frame later. The
    // browser's scroll anchoring would keep the place, but in that frame
    // mount()'s fadeTables reads each table's widths, and Chromium does not
    // anchor across the layout that read forces; so the row stays held until
    // the reader scrolls.
    if (now) this.held = { node: now, top: now.getBoundingClientRect().top, at: this.scroller.scrollTop };
    this.schedulePin();
    return true;
  }

  // Puts the held row back where mountEarlier left it.
  hold() {
    const h = this.held;
    this.scroller.scrollTop += h.node.getBoundingClientRect().top - h.top;
    h.at = this.scroller.scrollTop;
  }

  // Mounts earlier pages while the reader is near the top. One page is enough
  // unless the prose view hid most of it.
  fillTop() {
    while (this.scroller.scrollTop < NEAR_TOP_PX && this.mountEarlier());
  }

  // `live` false for a resume: what arrived while the tab was away is not news.
  apply(ops, { live = true } = {}) {
    let added = false;
    let freed = 0; // the height of a row removed in this batch, not yet taken over
    let freedReply = null; // a finalized block may replace its live id
    const replies = [];
    for (const op of ops) {
      if (op.upsert) {
        const e = op.upsert;
        if (e.rev > this.rev) this.rev = e.rev;
        const prev = this.entries.get(e.id);
        const known = prev !== undefined;
        this.entries.set(e.id, e);
        if (!known) this.indexAdd(e);
        if (!e.unread) {
          this.sent.delete(e.id);
          this.since.delete(e.id);
        }
        const done = e.kind === "prose" && !e.live && (!known || prev.live);
        const old = this.nodes.get(e.id);
        if (old) {
          if (update(e, old, prev, { base: this.base ?? undefined, open: this.opener, renderers: this.renderers, t: this.t }))
            this.nodes.set(e.id, old);
          else {
            this.watch.unobserve(old);
            this.drop(old);
            const n = this.mount(e);
            if (live && e.kind === "prose" && (e.live || prev?.live)) fadeReply(old, n);
            swap(old, n);
          }
        }
        else if (!known) {
          const n = this.mount(e);
          if (live && e.kind === "prose" && (e.live || freedReply)) fadeReply(freedReply, n);
          freedReply = null;
          // A whole block replaces its live entry under a new id: removed,
          // then appended. The new row's placeholder is the removed row's
          // height, so the list does not shrink for a frame (#668).
          if (freed) n.style.containIntrinsicSize = `auto ${freed}px`;
          freed = 0;
          this.list.append(n);
          added = true;
        }
        // A known entry above the mounted rows changes only its data.
        if (done && live) replies.push(e.id);
      } else if (op.remove !== undefined) {
        const wasLive = this.entries.get(op.remove)?.live;
        this.entries.delete(op.remove);
        this.indexDrop(op.remove);
        const old = this.nodes.get(op.remove);
        if (old) {
          if (wasLive && old.matches(".prose")) freedReply = old;
          freed = old.offsetHeight;
          this.watch.unobserve(old);
          this.drop(old);
          old.remove();
        }
        this.since.delete(op.remove);
        this.nodes.delete(op.remove);
      }
    }
    if (this.following) {
      // Rows above the window go while the reader is at the bottom.
      while (this.nodes.size > WINDOW + PAGE) {
        const first = this.list.firstElementChild;
        this.nodes.delete(first.dataset.id);
        this.watch.unobserve(first);
        this.drop(first);
        this.since.delete(first.dataset.id);
        first.remove();
      }
    }
    this.keepMenu();
    this.fold();
    this.mark();
    if (this.following) this.toBottom();
    else if (added) this.jump.classList.add("new");
    this.schedulePin();
    for (const id of replies) this.onReply(id);
  }

  // An open menu's row, after the rows changed: redrawn, the menu follows
  // the new node; gone (a patch removed it, a snapshot or a switch replaced
  // the list), it closes. Only the one open target is checked: no observer.
  keepMenu() {
    menu.dropDetached(); // a card's page redrawn with its row
    const c = menu.current();
    if (!c || c.target.isConnected || !c.target.matches(".row[data-id]")) return;
    const n = this.nodes.get(c.target.dataset.id);
    if (n?.isConnected) menu.retarget(n);
    else menu.close();
  }

  clear() {
    this.entries.clear();
    this.userIds = [];
    this.userAt.clear();
    this.ord.clear();
    this.nextOrd = 0;
    this.pinId = null;
    this.pinText = "";
    this.pinKey = "";
    this.pinCanExpand = false;
    this.pinExpanded = false;
    this.pinMsg.scrollTop = 0;
    this.pin.hidden = true;
    this.applyPinState();
    this.nodes.clear();
    this.opened.clear();
    this.touched.clear();
    this.full.clear();
    this.fetching.clear();
    this.rev = -1;
    this.following = true;
    this.selected = null;
    this.sinceId = null;
    this.openRuns.clear();
    this.headOf.clear();
    this.marked = false;
    this.mountedVoice = false;
    unwatch(this.pinMsg);
    this.pinMsg.textContent = "";
    this.watch.disconnect();
    unwatch(this.list);
    this.refWatch.disconnect();
    this.kinds.clear();
    this.statting.clear();
    this.gen++;
    this.since.clear();
    this.sent.clear();
    this.list.replaceChildren();
    this.keepMenu();
  }

  // -- the selection --------------------------------------------------------

  // Reply chips live in a status row after #entries (#1220). j/k can land on
  // it; Tab then walks only that row's buttons (walk), not the whole UI.
  repliesRow() {
    const n = this.scroller.querySelector(':scope > .row.replies[data-id="replies"]');
    return n && !n.hidden ? n : null;
  }

  rowOf(id) {
    if (!id) return null;
    return this.nodes.get(id) || (id === "replies" ? this.repliesRow() : null);
  }

  // Puts the mark on the selected entry's current node; a removed entry
  // clears the selection.
  mark() {
    this.list.querySelector(".row.sel")?.classList.remove("sel");
    this.scroller.querySelector(":scope > .row.sel")?.classList.remove("sel");
    const n = this.selected ? this.rowOf(this.selected) : null;
    if (n) n.classList.add("sel");
    else this.selected = null;
    this.list.querySelector(".row.since")?.classList.remove("since");
    const s = this.sinceId ? this.nodes.get(this.headOf.get(this.sinceId) ?? this.sinceId) : null;
    if (s) {
      s.classList.add("since");
      s.dataset.since = this.sinceText;
    }
    this.onSelect();
    return n;
  }

  // "New since you left": a style on the row it sits above, never a row of its
  // own, so j/k and the navigator cannot land on it. Placed once, when the tab
  // is opened, after the last read agent message before the first unread one,
  // and left there while the tab stays open.
  setSince(text) {
    this.sinceText = text;
    const ids = [...this.entries.keys()];
    const firstUnread = ids.findIndex((id) => this.entries.get(id).unread);
    if (firstUnread < 0) {
      this.sinceId = null;
    } else {
      let at = firstUnread;
      for (let i = firstUnread - 1; i >= 0; i--) {
        const e = this.entries.get(ids[i]);
        if (e.kind === "prose") break;
        if (e.kind === "user") {
          at = i;
          break;
        }
        at = i;
      }
      this.sinceId = ids[at];
    }
    this.mark();
  }

  // A hidden row is selected through the line of its run.
  select(id) {
    this.selected = id === "replies" ? id : (this.headOf.get(id) ?? id);
    const n = this.mark();
    if (!n) return;
    // A focused summary in another row would take the next Enter.
    const a = document.activeElement;
    if ((this.list.contains(a) || this.repliesRow()?.contains(a)) && !n.contains(a)) {
      this.scroller.focus({ preventScroll: true });
    }
    n.scrollIntoView({ block: "nearest" });
  }

  // The row the reader is looking at: the last whose top is on screen.
  inView() {
    const bottom = this.scroller.getBoundingClientRect().bottom;
    const rows = [...this.list.children];
    for (let i = rows.length - 1; i >= 0; i--) {
      if (this.shown(rows[i]) && rows[i].getBoundingClientRect().top < bottom) return rows[i];
    }
    return null;
  }

  shown(n) {
    return !this.headOf.has(n.dataset.id);
  }

  pick() {
    if (!this.selected) this.select(this.inView()?.dataset.id || null);
  }

  // The find bar's step (js/find.js): the entry's row mounted, its run open,
  // selected and centered. The row it returns may still be skipping layout.
  reveal(id) {
    while (!this.nodes.has(id) && this.mountEarlier());
    const n = this.nodes.get(id);
    if (!n) return null;
    if (n.dataset.fold && !n.classList.contains("run-open")) {
      this.openRuns.add(this.nodes.get(this.headOf.get(id) ?? id).dataset.run);
      this.fold();
    }
    this.following = false;
    this.selected = id;
    this.mark();
    n.scrollIntoView({ block: "center" });
    return n;
  }

  // Opens a row's details as the reader would, so they stay open.
  open(id) {
    const d = this.nodes.get(id)?.querySelector("details");
    if (!d || d.open) return;
    this.touched.add(id);
    d.open = true;
  }

  // Walking up past the first mounted row mounts the page before it.
  // Past the last entry, j lands on the reply-chip row when it is showing (#1220).
  move(delta, keep = () => true) {
    if (this.selected && !this.rowOf(this.selected)) {
      this.selected = null;
      this.mark();
    }
    const replies = this.repliesRow();
    if (this.selected === "replies") {
      if (delta > 0) return;
      const last = [...this.list.children].reverse().find((row) => this.shown(row) && keep(row));
      if (last) this.select(last.dataset.id);
      return;
    }
    let n = this.selected ? this.nodes.get(this.selected) : null;
    if (!n) return this.pick();
    for (;;) {
      const next = delta > 0 ? n.nextElementSibling : n.previousElementSibling;
      if (!next && delta < 0 && this.mountEarlier()) continue;
      if (!next && delta > 0) {
        if (replies && keep(replies)) this.select("replies");
        return;
      }
      n = next;
      if (!n || (this.shown(n) && keep(n))) break;
    }
    if (n) this.select(n.dataset.id);
  }

  // Tab / Shift+Tab: only the selected row's buttons (keys.js walk). From the
  // reply row that is how a keyboard reaches Insert/Spawn without cycling chrome.
  walk(ev) {
    if (this.selected && !this.rowOf(this.selected)) {
      this.selected = null;
      this.mark();
    }
    if (!this.selected) this.pick();
    const n = this.rowOf(this.selected);
    if (!n) return;
    const items = [...n.querySelectorAll(FOCUSABLE)].filter(
      (el) => !el.disabled && el.getClientRects().length > 0,
    );
    if (!items.length) return;
    const back = !!ev?.shiftKey;
    const at = items.indexOf(document.activeElement);
    const next =
      at < 0 ? (back ? items[items.length - 1] : items[0]) : items[(at + (back ? -1 : 1) + items.length) % items.length];
    next.focus({ preventScroll: true });
    n.scrollIntoView({ block: "nearest" });
  }

  moveTurn(delta) {
    this.move(delta, (n) => n.classList.contains("user"));
  }

  // -- the navigator: agent messages ---------------------------------------

  isProse = (n) => n.classList.contains("prose");

  message(delta) {
    if (!this.selected) this.pick();
    this.move(delta, this.isProse);
  }

  firstUnread() {
    const id = [...this.entries.keys()].find((i) => this.entries.get(i).unread);
    if (!id) return this.edge(true);
    while (!this.nodes.has(id) && this.mountEarlier());
    this.select(id);
  }

  // The last agent message's first line at the top, where its reading starts;
  // the latest button goes to its end. Stops following, as reveal() does.
  lastMessage() {
    const last = [...this.entries.values()].findLast((e) => e.kind === "prose");
    if (!last) return;
    while (!this.nodes.has(last.id) && this.mountEarlier());
    const n = this.nodes.get(last.id);
    if (!n) return;
    this.following = false;
    this.selected = last.id;
    this.mark();
    n.scrollIntoView({ block: "start" });
  }

  // "2 unread · message 3 of 4": counts over every entry, not only the mounted.
  position() {
    const prose = [...this.entries.values()].filter((e) => e.kind === "prose");
    const unread = prose.filter((e) => e.unread).length;
    const at = this.selected ? prose.findIndex((e) => e.id === this.selected) : -1;
    return { index: at < 0 ? prose.length : at + 1, total: prose.length, unread };
  }

  // The first entry is mounted on the way: an explicit jump may pay for it.
  edge(last) {
    if (!last) while (this.mountEarlier());
    if (last) {
      this.toBottom();
      if (this.repliesRow()) return this.select("replies");
    }
    const n = last ? this.list.lastElementChild : this.list.firstElementChild;
    if (n) this.select(n.dataset.id);
  }

  // On a run's line, Enter opens or closes the run, not the row's details.
  toggle() {
    const n = this.selected ? this.nodes.get(this.selected) : null;
    if (n?.dataset.fold === "head") return this.toggleRun(n);
    const d = n?.querySelector("details");
    if (!d) return;
    this.touched.add(this.selected);
    d.open = !d.open;
  }

  press() {
    const n = this.selected ? this.rowOf(this.selected) : null;
    n?.querySelector("a.btn, button:not(.copy), button.rp")?.click();
  }

  // Left and Right (keys.js): the selected row's file card, round as its
  // ‹ › buttons do. A row with one file, or none, has no pager.
  pageFile(d) {
    const n = this.selected ? this.nodes.get(this.selected) : null;
    n?.querySelector(d < 0 ? ".fcard .pager .prev" : ".fcard .pager .next")?.click();
  }

  // -- the fold levels ------------------------------------------------------

  // The row the reader looks at stays on screen across the switch.
  setFoldLevel(level) {
    const at = this.selected || this.inView()?.dataset.id;
    this.foldLevel = level;
    this.list.classList.toggle("prose-view", level > 0);
    this.fold();
    if (this.selected) this.selected = this.headOf.get(this.selected) ?? this.selected;
    this.mark();
    if (this.following) this.toBottom();
    else if (at) this.nodes.get(this.headOf.get(at) ?? at)?.scrollIntoView({ block: "nearest" });
    this.fillTop();
  }

  toggleRun(head) {
    const key = head.dataset.run;
    if (this.openRuns.has(key)) this.openRuns.delete(key);
    else this.openRuns.add(key);
    this.fold();
    this.select(head.dataset.id);
  }

  // Each run of consecutive entries folded at this level gets its line on its first mounted
  // row; the rest of the run is hidden while the run is closed. The line is
  // counted from the whole run's data, so a run that starts above the mounted
  // rows still says all it holds. A run of system notes alone stays as it is:
  // each is one line already. A node whose part did not change is not written.
  fold() {
    if (!this.foldLevel && !this.marked && (!this.mountedVoice || !this.list.querySelector(".voice-block"))) return;
    this.headOf.clear();
    const marked = new Set();
    let run = [];
    let type = null;
    const close = (next) => {
      const voice = type?.startsWith("voice:");
      const rows = run.map((e) => this.nodes.get(e.id)).filter(Boolean);
      if (rows.length && (voice ? run.length > 1 : run.some((e) => e.kind !== "system"))) {
        const open = this.openRuns.has(run[0].id);
        const head = rows[0];
        for (const n of rows) {
          const part = n === head ? "head" : "in";
          if (n.dataset.fold !== part) {
            if (n.dataset.fold === "head") n.querySelector(":scope > .runline")?.remove();
            n.dataset.fold = part;
          }
          n.classList.toggle("run-open", open);
          if (!open && n !== head) this.headOf.set(n.dataset.id, head.dataset.id);
          marked.add(n);
        }
        head.dataset.run = run[0].id;
        drawLine(head, run, next, open, this.t, voice);
      }
      run = [];
    };
    // A typed message, agent intervention or capture-ended row ends a voice
    // run, even if the surrounding entries fold at the prose view's level.
    const recap = this.foldLevel && [...this.entries.values()].findLast((e) => e.kind === "recap")?.id;
    for (const e of this.entries.values()) {
      const next = e.detail?.realtime && e.detail.capture_state !== "ended" ? `voice:${e.detail.realtime}`
        : e.fold && e.fold <= this.foldLevel && e.id !== recap ? "prose" : null;
      if (run.length && next !== type) close(e);
      if (next) run.push(e);
      type = next;
    }
    if (run.length) close(null);
    for (const n of this.list.querySelectorAll(".row[data-fold]")) {
      if (marked.has(n)) continue;
      if (n.dataset.fold === "head") n.querySelector(":scope > .runline")?.remove();
      delete n.dataset.fold;
      delete n.dataset.run;
      n.classList.remove("run-open");
    }
    this.marked = marked.size > 0;
    if (this.headOf.has(this.selected)) this.selected = this.headOf.get(this.selected);
    this.schedulePin();
  }
}

// A run's line, as a button laid out like a row: its time, a caret, and what
// the run holds.
function drawLine(head, run, next, open, t, voice) {
  let b = head.querySelector(":scope > .runline");
  if (!b) {
    b = document.createElement("button");
    b.type = "button";
    b.className = "runline";
    for (const cls of ["t", "g", "rs"]) {
      const s = document.createElement("span");
      s.className = cls;
      b.append(s);
    }
    head.prepend(b);
  }
  const [t0, g, rs] = b.children;
  const latest = voice ? run.at(-1) : run[0];
  const text = voice
    ? `${latest.md} · ${t("dictation.realtimeBlocks", { count: run.length })}`
    : runText(run, next, t);
  const time = hhmm(latest.ts);
  b.setAttribute("aria-expanded", String(open));
  const caret = CARET_ICON[open ? "open" : "shut"];
  if (t0.textContent !== time) t0.textContent = time;
  if (g.dataset.caret !== caret) {
    g.dataset.caret = caret;
    g.replaceChildren(icon(caret));
  }
  if (rs.textContent !== text) rs.textContent = text;
  b.classList.toggle("running", run.some((e) => e.status === "running"));
  b.title = open ? t("transcript.run.fold") : t("transcript.run.show");
}

// What the rest of a run holds, by kind, in this order: "2 notes". Each entry
// names its key for one and for many; the plural is chosen here.
const COUNTED = [
  ["thinking", "transcript.run.thought", "transcript.run.thoughts"],
  ["system", "transcript.run.note", "transcript.run.notes"],
  ["inbox", "transcript.run.inbox", "transcript.run.inboxPlural"],
  ["file", "transcript.run.file", "transcript.run.files"],
  ["artifact", "transcript.run.page", "transcript.run.pages"],
  ["error", "transcript.run.error", "transcript.run.errors"],
  ["recap", "transcript.run.recap", "transcript.run.recaps"],
];

// "14 tool calls · Bash ×8, Read ×3, Edit · 2 thoughts · 1 failed · 4m 12s".
// The time runs from the run's first entry to the entry after it; a run still
// working names the tool it is in instead. A card of several files counts each.
function runText(run, next, t) {
  const count = (n, one, many) => `${n} ${n === 1 ? t(one) : t(many)}`;
  const tools = run.filter((e) => e.kind === "tool");
  const parts = [];
  if (tools.length) {
    const by = new Map();
    for (const e of tools) by.set(e.title, (by.get(e.title) || 0) + 1);
    const names = [...by].sort((a, b) => b[1] - a[1]);
    const listed = names.slice(0, 4).map(([name, n]) => (n > 1 ? `${name} ×${n}` : name));
    if (names.length > 4) listed.push(t("transcript.run.moreTools", { n: names.length - 4 }));
    parts.push(count(tools.length, "transcript.run.toolCall", "transcript.run.toolCalls"), listed.join(", "));
  }
  for (const [kind, one, many] of COUNTED) {
    const n = run.filter((e) => e.kind === kind).reduce((a, e) => a + (e.detail?.files?.length || 1), 0);
    if (n) parts.push(count(n, one, many));
  }
  const failed = tools.filter((e) => e.status === "err").length;
  if (failed) parts.push(t("transcript.run.failed", { n: failed }));
  const live = tools.find((e) => e.status === "running");
  if (live) parts.push(t("transcript.run.running", { what: [live.title, live.summary].filter(Boolean).join(": ") }));
  else {
    const end = next?.ts ?? run.at(-1).ts;
    if (end && run[0].ts && end - run[0].ts >= 1) parts.push(took(end - run[0].ts, t));
  }
  return parts.join(" · ");
}

function took(secs, t) {
  const s = Math.round(secs);
  if (s < 60) return t("transcript.run.clockSeconds", { n: s });
  if (s < 3600) return t("transcript.run.clockMinutes", { m: Math.floor(s / 60), s: s % 60 });
  return t("transcript.run.clockHours", { h: Math.floor(s / 3600), m: Math.floor((s % 3600) / 60) });
}
