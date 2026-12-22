---
title: Artifacts
kind: howto
when: showing the person a page they can click, tune or answer, editing together in Canvas, keeping a page in view, or sending a screenshot or final presentation
hints:
  - Ask an agent to send a table with table_send, then add notes in Canvas.
  - Use Send to Agent or Alt+Enter in Canvas to send your changes.
---

Send an artifact when the person needs to interact with a document or edit it
in Canvas. New artifacts use Canvas v5. Existing cards open in the format
in which they were published.

## Canvas v5 source

Call `artifact_create` with a one-line `title` of up to 140 characters. Optionally pass a
Markdown `caption` and up to 64 KB of initial JSON `state`. The default `format="canvas_v5"` returns an `id` and the paths of
`artifact.md`, `artifact.css`, and `artifact.js`. Write Markdown, YAML front
matter and embedded HTML to the first file. The other two hold document CSS
and optional behavior.

- `artifact_send` with `id, request_id?, dock?` publishes revision 1. The receipt
  records the owner, source digests, Interact mode, Manual messaging, the
  publisher as recipient and an empty HTTPS grant list.
- `artifact_read` with `id, owner?, since?, through?` returns the published snapshot,
  attributed history and available work-copy metadata. Use `since` to filter
  history and `through` to select a snapshot. The host shows current permissions.
- `artifact_checkout` with `id, request_id, owner?` gets your own work copy and base.
  Repeated checkout keeps your existing edits.
- `artifact_update` with `id, base, request_id, owner?` proposes all three work files.
  Compatible changes merge atomically. An overlap rejects the entire proposal
  and reports the base, current revision, file ranges and competing text.
  Published source edits retain their location even when two passages have
  identical text. If a complete snapshot leaves a changed region ambiguous,
  edits to that region conflict and the working proposal stays available.
- `artifact_refresh` with `id, request_id, owner?` rebases your copy without
  publishing. If refresh conflicts, the copy and base stay available. Save
  the rejected proposal separately, restore the work files to the recorded
  base, refresh, then apply the reconciled edits and update with the returned
  base and a fresh request ID.
- `artifact_restore` with `id, base, revision, request_id, owner?` publishes a prior
  snapshot as a new revision. Pass the current head as `base`.
- `artifact_close` with `id, label?` withdraws a published artifact and collapses
  its card to `label`. Closing an unsent Canvas v5 draft removes its source ledger and API access.
  Read, checkout and send return no_artifact. The issued work files
  (`artifact.md`, `artifact.css`, and `artifact.js`) remain at their existing paths through close and a server restart.

`markdown` on send and `revision`, `edit`, `state`, `caption` and `resend` on update
belong to the legacy routes described below.

The publishing session owns the document. Use its log ID as `owner` only
when addressing another session's Canvas. Normal session access policy
applies. Each revision records its actual author. Updating the document
leaves the owner and message recipient in place. Use the paths returned by
a successful update or refresh. The recovery path holds the previous copy,
including late local writes. Use UUID request IDs and reuse one only to retry
the same request. Source writes start no agent turn.

Clients that consume `path` and `html` should pass `format="legacy_html"`
when creating. Existing artifact IDs and `table_send` stay on their original
routes. Use `file_send` for final presentations.

## Recover Canvas v5 edits

Edit and Source save automatically. Pending changes are kept in this browser
profile. When you reopen the same Canvas, choose Edit or Source to recover
them, even offline. If you open Edit or Source before the browser reconnects
and there is no local draft, keep the editor open. It retries the initial read
when the connection returns. Saved appears after the server confirms the revision.
Clearing device storage also removes pending Canvas drafts. An editor left open
in another window can still offer its text for copying.

If local storage fails, Unsaved warns you before leaving. Use **Copy draft**
to copy all three source files as JSON.

## Edit and send

These controls apply to block Canvas, including tables and newly sent
legacy HTML drafts. Canvas v5 uses [Edit and Source](#edit-and-source).

Edit the Markdown above or below the component. Use **Insert Markdown below**
to add a block. Headings, lists, links and fences with language labels render
in the preview. Editable leaf headings, paragraphs and figure captions from
the source HTML are also available as Markdown blocks. Their text changes in
the component when it can still find the corresponding element.

Use **Annotate component** to focus the host overlay. Choose a region and write
a Markdown comment. Comments retain their captured revision and location even
if the component changes. A page may suggest a text anchor when you select
text. Use the comment's button to edit it again.

Use **Attach file** to stage a file for the next send. Draft edits save without starting an agent turn. **Send to Agent** sends the
person's changes via the ordinary session composer path. Alt+Enter also sends
while you are using the Canvas editor, toolbar, annotation controls, or a
control in the component's own page. The shortcut includes the latest component
state even before the next paint. You can keep editing after the send.
If a component opens a nested frame or navigates to another page, use
**Send to Agent** while interacting with that separate document.

## Read and update

Use `artifact_read` for the document revision, blocks, component state and
changes. Set `since` to read operations after a known revision and `through` to
read a captured snapshot. Use
`artifact_update` with that revision and an `edit` object:

- Replace a text range with `kind: "text"`, `block`, `start`, `end`
  and `text`. Offsets count Unicode code points.
- Insert Markdown after a block with `kind: "insert"`, `block` and `text`.
- Update component state with `kind: "state"`, `block: "component"` and
  `value`. Set `path` to scope the edit to keys or array indices within the
  state. You can also supply `state` and `revision` to replace the whole value.

Independent edits can merge. When a range overlaps a newer edit, read the
current revision before trying again. A renderer replacement with `resend`
keeps the document. Use `artifact_close` to withdraw the artifact.

## Send a table

Use `table_send` with columns and rows, a GFM table in `markdown`, or an HTML
table in `html`. Set `edit` to permit cell or structural edits. Search,
filter and sort are available in the component. The Canvas toolbar sends
the resulting state and Markdown changes together.

## Component bridge

`aegis.ready(fn)` reads initial state and theme. Use `aegis.state(value)`
to persist component state and `aegis.onState(fn)` to receive updates. The
host controls human delivery. Component emit, submit and upload cannot
send a message in Canvas. Historical artifacts retain the bridge behavior
they had when sent. Runtime errors are attributed to the component.

## Historical artifacts

Stored pre-Canvas artifacts use the original bridge. Explicit legacy HTML
creation also provides the HTML draft and historical bridge interfaces. Newly
sent legacy HTML drafts open in block Canvas.


An artifact is an interactive page you write for the person: a choice among
things that must be seen, values to tune, a form, a question whose answer has
structure, an explanation to play with. It lands in your transcript as a card,
runs in their browser, and their answer comes back to your inbox.

## Write and send one

1. `artifact_create` with `format="legacy_html"`, `title` (one line, at most 140 characters), and
   optionally `caption` (one line of Markdown shown above the card) and
   `state` (JSON the page starts from, at most 64 KB). It writes a working
   skeleton and returns its `id`, its `path` and its text.
2. Edit the file at `path` with your own edit tool. Keep the skeleton's script
   tag; keep or drop its stylesheet.
3. `artifact_send` with `id`. aegis checks the page and, when the person has
   your transcript open, runs it hidden in their browser first. A page that
   throws is refused as page_error, with the message, and nothing is shown:
   fix the draft and send again. The reply's `started` is true when the page
   ran, and null when it landed untried; a script error then reaches your
   inbox when someone opens it. `watching` says why it went untried: false
   when no browser had your transcript on screen, so the person sees the card
   when they open your tab, and true when a browser had it but did not answer
   within 3 seconds.
4. Only then write your message, which may refer to the card above it, and end
   the turn with `turn_end` and attention needs_you when the page asks
   something.

Lay every page out for a desktop and a phone alike. The person may open it on
a phone, and on a desktop every artifact's bar has a Phone width button that
narrows the frame to 390 pixels, so they will see both. Let the layout reflow
with the width (flex-wrap, a grid with `auto-fit`, a media query that stacks
side-by-side columns), keep controls large enough to tap, and never rely on a
fixed width or on hover alone.

A send is refused when the page lost the script tag, or never calls
`aegis.submit`, `aegis.emit` or `aegis.state`, since then no answer could ever
reach you.

## Historical table artifacts

When the person should filter, search or edit tabular data — not read a static
Markdown table in the reply — call `table_send` instead of writing a page by
hand. Pass title and either columns with rows, a GFM markdown table, or an
HTML table string. The person always gets a search box, per-column filters, a
column show/hide menu, column sort, numeric columns aligned and in the mono
face, and a copy menu that writes the visible rows as Markdown, CSV, LaTeX,
JSON, YAML or TOML. A numeric column filters by comparison (>80, <=90, or a
range 80..90); any column takes text, or a regular expression between slashes.
A column can be typed: pass it as an object with id, label and input. Input is
text (the default), number, or select with options, a list of one-line strings;
a select takes one of its options and a number takes digits. Rows the person
adds are editable in every column, so a new row can be filled whatever the
edit policy says about the rest. Omit edit (or pass false) for a view-only
table; pass true, or an object, to let them change what you allow:

- cells: true (every cell), false (none), or a list of column ids
- add_rows / remove_rows / add_columns / remove_columns: booleans

Editable cells read as plain text until clicked, and long text wraps in them.
Tab moves across, Enter moves down, Shift+Enter starts a new line in a cell, and
an Undo button steps back the last change. Done submits
`{columns, rows}` and collapses the card to submit_label
(default Done). The reply is the same shape as `artifact_send`; use
`artifact_read`, `artifact_update` and `artifact_close` on the returned id.
caption and dock work as on other artifacts. Prefer this over pasting a
large table into the reply when the person needs to work the data.

## What the page can call

The page talks to aegis through `window.aegis`:

- `aegis.ready((state, theme) => ...)` runs once the host has handed over the
  state and the theme (its colours and fonts);
- `aegis.state(obj)` keeps state silently, for you to read later;
- `aegis.emit(name, obj)` wakes you and leaves the page live;
- `aegis.submit(obj, label)` wakes you with the answer and closes the page; the
  card collapses to `label`;
- `aegis.onState(fn)` hears your `artifact_update`;
- `aegis.onStatus(fn)` hears the page's status, and the server's refusal of a
  submit when there is one;
- `aegis.dictate(field, fn)` dictates into a textarea or text input, and a second
  call for the same field stops it (see below);
- `aegis.upload(file, onProgress)` sends a file to the session's inbox and wakes
  you with its path (see below).

Limits the checks cannot catch: an event name is one word matching
`[a-z][a-z0-9_-]{0,31}` and is never submit, error, close or upload; state, event data
and a submit's data are at most 64 KB each; at most 20 emits a minute; a
submit's label is one line of at most 140 characters.

## Theme tokens

Pages that keep `/static/css/artifact.css` paint with the person's theme.
`aegis.ready` receives those colours; the host also sets them as CSS
variables on the page (`--bg`, `--ink`, `--muted`, `--surface`, `--rule`,
`--accent`, `--on-accent`, fonts, radii) and they win over author `:root`
overrides. Do not redefine those variables, and do not use `--fg` (it is not
a theme token): `artifact_send` refuses both while the stylesheet link stays.
Use `button.secondary` for non-primary actions so labels stay readable on
dark themes; bare `button` / `button.primary` is the CTA. To invent a look of
your own, drop the stylesheet link.

## Take dictation or a file

A page can take long spoken answers, one field per question, and files of up
to 100 MB:

```html
<label>What went wrong? <textarea id="q1"></textarea></label>
<button id="mic">Dictate</button>
<input id="audio" type="file" accept="audio/*">
<button id="send">Send</button>
<script>
  aegis.ready((state) => {
    q1.value = state.q1 ?? "";
    q1.addEventListener("input", () => aegis.state({ q1: q1.value }));
    mic.onclick = () => aegis.dictate(q1, (s) => (mic.textContent = s === "idle" ? "Dictate" : "Stop"));
    audio.onchange = async () => {
      const f = await aegis.upload(audio.files[0], (sent, size) => (mic.title = `${sent} of ${size}`));
      audio.after(`Sent ${f.name}`);
    };
    send.onclick = () => aegis.submit({ q1: q1.value }, "Answered");
  });
</script>
```

`aegis.dictate` must run inside a click in the page: a call with no click is
refused and the person sees why. The function hears `loading`, `listening`,
`finishing` and `idle`, also on the field's `data-dictation`. The microphone and
the engine run in aegis's page and only the text reaches yours, as `input` events
on the field, so save it with `aegis.state` as above: words still in flight when
the page leaves the screen are lost, because the microphone stops with it. aegis
draws its own bar over the page while it listens, with a Stop button. A submit while
dictation runs stops it and is refused, with the reason on the card, because
its data was read before the last words landed: the person sends again.
The answer you get is the next submit or event, with a note that part of it was
dictated and may hold misheard words. `artifact_read` has no such note, so
treat text from a dictating page as a draft there too.

`aegis.upload` takes a File or a Blob and resolves to `{name, path, mime, size}`,
or rejects with an error whose `code` says why. Each file is a turn of yours
headed `> from artifact:<id> · upload`, listing its path, and an `upload` entry
in `artifact_read`'s events; it counts against the 20 events a minute. The page
stays live, and the file is not subject to the 64 KB limits.

## Hear the answer

An answer reaches you as a user turn headed:

```text
> from artifact:<id> · submit · 2026-10-11T14:02:11Z
```

with the label and the data in a JSON code block. An emit is headed with its
event name instead of `submit`, and a script error in the page with `error`,
the message and a few stack lines. Only a page's first error wakes you. A
click while you are working is held until your turn ends.

`artifact_read` with `id` returns the page's status (draft, live, submitted or
closed), its latest state, its last 20 events, the submit's data and label,
and how many errors followed the first. It wakes nobody, so call it whenever
you need the state.

## Change or withdraw a page

- `artifact_update` with `id` pushes new `state` into a live page, changes its
  `caption`, or with `resend=true` snapshots the edited draft again and swaps
  the page, keeping its state unless you give a new one.
- `artifact_close` with `id` withdraws a live page, collapsing its card to
  `label`. Closing an unsent legacy HTML draft removes its draft directory,
  including the returned `index.html` path.

## What the person can point at

The person can select text in your page, or right-click or long-press an
element, and ask you about it or leave comments on it (Files help, "Pointing
at lines and comments"). The message reaches you as a quote under a locator:
the page's id, the nearest heading, and the element's id or a short CSS path,
such as `` `art-1a2b3c4d` § Options › #plan-b ``. Headings and ids on the
parts the person may talk about make those locators read well. The same holds
for an HTML file you send, named by its file name. The text comes from the
page's own report of what was selected or pressed, so a page decides what
Ask and Copy carry. A right-click with Shift
opens the browser's own menu inside the page.

## Send a file instead

To send the person a screenshot, rendered PDF, draft or final interactive
HTML presentation, use `file_send`. Pass `paths` (1 to 20
absolute paths, shown as one card that pages through them with ‹ › or a
sideways swipe on a touch screen, going round from the last to the first) and an optional
`caption`. The files are copied, so later edits are not seen until you send
the file again, and each is at most 100 MB. If one cannot be sent, none is. Send a file when it is an output
the person asked for or something they must see to discuss it; they see the
source code you edited as diffs already.

## Page the card from the keyboard

When the person has a card of several files selected, Left and Right move
through them and wrap from the last to the first. The same keys do this
while the set is open in the viewer.

## Pages that stay in view

To keep a page in view beside the transcript as it grows, dock it: pass `dock` to `artifact_send` or
`file_send`, or to `workflow_arm` for a workflow's card. The person can dock any card too, and move, resize and undock
what you docked. `dock` takes one of:

- left or right: a new column at that edge of window 1;
- left:, right:, above: or below: and a pane's id: next to a pane already
  docked;
- window: and a number, or window:new: another browser window of the canvas
  (see below).

A page's pane id is its `id`. A sent file's is its key, which `layout_read`
lists with each pane's kind and title; the transcript's is transcript.
Several files in one `file_send` stack in one column, in the order given, from `dock` down. A
pane already docked moves. A `dock` that does not fit is refused as
bad_params before anything is sent, and the message says why and which panes
there are. If the person changed the canvas while the send was under way
and it no longer fits, the page or the files are still sent and the reply
says `"docked": false` with the reason.

`layout_read` returns the whole canvas: its windows, each a list of columns
with a width share, each column a stack of panes with a height share. It
wakes nobody. `layout_set` with `windows` replaces the canvas, in the same
shape; widths and heights are optional, and missing ones are split equally.

The limits are 4 windows, 4 columns in a window and 3 panes in a column, and
the transcript stays in window 1.

Window 1 is the session's own browser tab. Any other window is a separate
browser tab, which you cannot open, since browsers open tabs only from a
click. It is opened from the item's card, which says in window 2 · open, or
from window 1's chip for that window, which also brings its panes back.
Until it is open, what you put there is off the desktop's screen. So place
panes in window 1, and use another window only when the person asked for a
second screen.

A page leaves the canvas when it is submitted or closed. A file sent again
from the same path is its next version: the earlier card says it was
replaced, and a pane showing the file shows the new version where it is, so
a second `file_send` needs no `dock`.

## Emit when the person lets go

Each emit wakes you for a turn, and a page may emit at most 20 events a
minute. A slider that emits on input emits at every step of a drag and
reaches that limit in seconds, each step a turn of yours. Emit on change,
which fires once when the person lets go of the control, and keep the value
in between with `aegis.state` if you need it.

## Example: controls beside the document they shape

The person tunes a report's margin and watches the PDF change:

1. Use `artifact_create` with `format="legacy_html"` for this page whose control emits on change:

   ```html
   <label>Margin <input id="m" type="range" min="10" max="40"></label>
   <script>
     aegis.ready((state) => {
       m.value = state.margin ?? 20;
       m.addEventListener("change", () => aegis.emit("margin", { margin: Number(m.value) }));
     });
   </script>
   ```

2. `artifact_send` it with `dock="right"`.
3. Render the PDF and `file_send` it with `dock="below:<the page's id>"`.
4. When a turn headed `> from artifact:<id> · margin` arrives, render the PDF
   again with the new margin and `file_send` the same path. The pane under
   the controls shows the new version.

## Interact

Canvas v5 opens in Interact in chat, in the dock and in the viewer. An artifact
with JavaScript starts automatically. Interact applies stylesheet updates and
supported plain Markdown heading and paragraph corrections in place, keeping
live controls and their values. If an update would disturb text you are
selecting or composing, Interact waits. If a revision cannot be applied in
place, choose **Reload Canvas** to start it with all three files.

Markdown can embed HTML and SVG. The YAML field `styles: replace` omits the
default document stylesheet. The default `styles: extend` loads it before the
artifact's styles. The toolbar uses the Aegis theme.
If Canvas cannot parse the front matter, it treats the header as part of
the Markdown and keeps the default styles. You can fix it in Source.
After changing the header, check the script messaging permission again.

The isolated app supports common DOM selectors, element and text creation,
attributes, form values, layout and style reads, native events, timers, SVG
and basic Canvas 2D backing-buffer paths, fills, strokes, text and
`measureText(text)`. SVG and Canvas 2D drawings are visible in Interact. The
host composites the native backing bitmap onto the same canvas element.
Use `window.addEventListener("resize", draw)` to redraw when the Interact
viewport changes width or height. `window.innerWidth`, `window.innerHeight`
and `window.devicePixelRatio` describe that viewport. To keep drawings sharp,
size the canvas backing buffer using its element geometry and pixel ratio.
A resize callback has no gesture authority for Manual script messaging.
Geometry and styling run in the browser, while `artifact.js` runs in a
per-view QuickJS context through a bounded host bridge. The sandboxed frame
blocks browser-native scripts and direct network access.
Browser modules, storage, observers, nested documents, file inputs,
SVG animation and Canvas 2D image, pixel and gradient APIs are unavailable.
Inline HTML event handlers and native form submission are blocked. A form
can use a `type="button"` with a listener in `artifact.js`.
`aegis.ready` receives the initial data, theme and version. Use the
[state interface](#canvas-v5-shared-state) and
[script messaging interface](#canvas-v5-script-messages)
to persist application data and request delivery.

Open **HTTPS access** in Interact to view, grant or revoke an exact HTTPS
origin for this artifact. Enter the scheme and hostname, with a port if
needed, such as `https://example.com`. This lets the artifact read from and
send data to the origin. Redirects require permission for their destination.
Revocation applies to open views and cancels outstanding access. Opening
Interact leaves grants untouched. Messaging has its own permission.

`fetch(url, {method, headers, body})` uses absolute HTTPS URLs, string request
bodies up to 256 KiB and the optional Content-Type header. Responses expose
status, ok, final URL, Content-Type and text(), json() or arrayBuffer(),
with up to 256 KiB of response bytes in the guest. The owner server sends
requests without browser cookies or credentials. The renderer also loads
approved raster images, stylesheets and fonts through the owner. Relative
resource URLs in approved stylesheets resolve against their final HTTPS URL.
The projection supports common CSS url() and @import references, image
src/srcset, video posters and SVG raster image references. Browser-native
media, nested documents and external SVG documents are unavailable.

## Edit and Source

Choose **Edit** in the Canvas toolbar to type in the document. Press Enter
to start a paragraph. You can edit text inside existing emphasis and HTML
captions. The application pauses while you edit. If a selection crosses a
structure the editor cannot change faithfully, it stays selected and
**Open Source** is available.

Click or tap the space above or below a table or other HTML block to
write there, even between a title and a table or between the table and
the next paragraph. This works for Markdown tables and HTML tables,
including a table immediately beside a heading with an SVG icon. You
can also write above or below a chart, a standalone button or a canvas
element, even when it contains a label or fallback text. A row of controls
stays together when you write above or below it. This includes a button
inside an HTML paragraph and a slider inside its label, even when the
controls sit directly between a heading and the next paragraph. A button
in the middle of a sentence stays in that sentence. Text in a form field inside
a table stays in that field. Inside a section or other HTML container,
Edit saves the new text as an HTML
paragraph in that container. If the block is the whole document, you
can also press Ctrl+Home or Ctrl+End in Edit. Moving the cursor there leaves the
source unchanged until you type.

Typing completed Markdown emphasis or balanced HTML in Edit shows its
formatting. An HTML block can start in its own paragraph. Incomplete markup stays visible as text. Use
**Undo interpretation** or Ctrl+Z (Command+Z on macOS) to restore its literal
spelling while it is the latest edit, including after saving. Save the Undo
to publish the literal spelling. For example, undoing `<strong>hello</strong>`
saves `&lt;strong&gt;hello&lt;/strong&gt;` in ordinary Markdown text. The
literal intent travels with the source to another profile. Edit keeps the
document's code inactive, and generated DOM never enters the saved source.

Select text and use **Bold**, **Emphasis**, or **Inline code** to toggle a
mark. On a keyboard use Ctrl+B, Ctrl+I, or Ctrl+backtick (Command on macOS).
Paste inserts text, paragraph breaks, and supported inline marks from the
clipboard. Use Ctrl+Shift+V (Command+Shift+V on macOS) or **Paste literal**
to keep Markdown and HTML punctuation visible. If the browser requires a
native paste gesture, choose **Paste literal** and then use its Paste command.

Drag selected prose to move it. On a touch screen, drag the **Move** control
that appears beside the selection. For a full paragraph, the placement line
shows which side of the destination paragraph or figure will receive it.
An autosave that leaves the document and selection as they are lets a drag
continue. Releasing outside the editor clears the placement line and keeps the
selection in place. Escape cancels a desktop drag. If the editor cannot move the selection
faithfully, it keeps the selection and offers **Open Source**.

After you use **Interact**, **Edit** can show a **Generated** button beside
authored content that the script changed or drew on. The authored content
remains editable. Choose **Generated · Open artifact.js** to open the script
file, or **Generated · Choose source file** when the location or source
association is uncertain.

Choose **Source** to edit `artifact.md`, `artifact.css`, or `artifact.js`.
If Edit cannot determine where the Markdown body starts after a header edit,
it keeps your draft and offers **Open Source** to continue editing.
Edit and Source save automatically against the visible base revision.
You can keep typing while the toolbar shows **Pending**. **Saved** appears
after Aegis confirms the changes. Saving starts no agent turn. **Save edits**
can submit immediately or retry an unconfirmed save. If Aegis rejects a
save, the draft stays in this view. Correct the rejected content to resume
autosave, even after reopening the draft. For example, shorten a source file
that exceeds 256 KiB. **Read latest** opens the current
published revision in your selected mode when you have no pending edits.
A long series of edits made offline can save together in one revision.
If someone edits text between your deletions, their change can still merge.
Compatible published changes can appear while you edit, including changes
on both sides of your selection. When the editor cannot map the selection or
your draft to the new revision, it keeps your work on the visible base.
Choose **Interact** to resume the application with its saved state.
The view keeps your reading position and selection when it can identify the
same source. Source remembers the selected file. Docking or enlarging a live
view keeps the active mode and its identifiable reading position.

In Edit or Source, use **Compare edits** when a publication overlaps your
work. The button waits for the published revision to load.
Review the original, your edit and the published text. Choose either
version or type a combination for each overlap, then apply the resolution.
Each **Combined text** field keeps its own draft across reloads, even
when another editor deletes the text between two conflicts.
Independent edits keep their original replacement boundaries, including
edits in other files. When you replace two adjacent selections separately,
keeping the published version of one still applies your edit to the other.
If the published revision changes
while you review, Aegis keeps your proposal and checks it against the new
revision.

In Source, keyboard deletion applies to the occurrence at your selection or
caret. If two people delete different copies of the same words before autosave,
both deletions apply. Deleting the same occurrence twice removes it once.
If deleting text or adding a line break creates a blank line, it stays
blank after you save and reopen the source, even with mixed line endings.
This includes the case where two people each delete part of the text
between two line breaks and together leave the line empty.
When you paste over the entire source, repeated words can make it unclear
which copy you added or removed. Aegis compares all possible positions.
If you paste `cat Fin` over `cat cat Fin` while someone deletes the first
`cat `, the saved result is `cat Fin`.
If the paste also changes `Fin` to `End`, use **Compare edits** to choose
between the published text and the full pasted change. Unchanged lines
between edits keep their original line endings and can still accept
independent changes.
Undo and Redo in Source follow the original edit when you move the caret
or save between edits. If you undo the first of two identical phrases
while someone deletes the second, both disappear.
If you undo a deletion before autosave, Source restores that occurrence
at its original position. You can then delete a different copy without
changing the first one, even while other edits are waiting to save.
If two people replace the same word differently, use **Compare edits** to
resolve the competing changes, even when one replacement adds only a suffix.
This also applies to words you edit while an earlier save is pending.
When you use Select All to replace the source, Aegis preserves unchanged
line endings. Replacing `cat` with `cats` this way competes with a change
to `cat`. Typing `s` at the end with no selection inserts it separately.
If you select all of `cat` and type `tiger`, the first `t` replaces
the selection. A concurrent change to the last letter of `cat` therefore
needs comparison.
If you select `x` and type `xy`, Source compares the whole replacement
even though the first keystroke repeats the selected character. Typing
only `x` leaves the revision unchanged. Move the caret to start a separate edit.
An agent’s work copy records the resulting text without the selection.
If an agent changes `cat` to `cats` while you replace `cat` with `dog`,
Aegis asks you to compare the changes or returns a conflict to the agent,
depending on who saves first. If you both write `cats`, it appears once.
If you erase a replacement and retype it before autosave, Source still
compares the whole word. Identical replacements appear once.
When you use an input method to replace selected text, Source keeps the
whole selection. For example, replacing 本 with 日本 competes with an edit
to 本 even though the last character stays the same.
When several saves insert text at the same place in your original version,
Aegis compares the whole insertion. Identical text appears once.
If you type on both sides of a word that another editor deletes, your
additions stay in order and save together.
An older proposal that conflicts with the deletion is rejected together
with its other file changes.

## Send a Canvas notice

Press **Alt+Enter** while focused in Canvas to notify the session displayed
in Agent messages. This works in Interact, Edit and Source, even with script
messaging Disabled. Each press sends a separate notice, including when you
have made no edits. Aegis waits for the edits made before the keypress and
includes their confirmed revision. If those edits conflict, the notice
includes the last confirmed revision and says the local draft is unpublished.
Offline intents keep the recipient visible at the keypress. A later recipient
change applies to new notices. Aegis checks the original receipt before retrying
or redirecting a notice whose outcome is uncertain.

If a notice is undelivered, use **Retry** to send it to the same session.
To send it to another session, choose a destination under **Redirect to**
and click **Redirect notice**. The choice stays selected while the session
list refreshes. If that session becomes unavailable, choose another one.
Redirecting a failed notice keeps the original revision and leaves the
default recipient for new messages in place.

## Canvas v5 shared state

The guest bridge has four calls. Three manage state, and
[`aegis.send(data)`](#canvas-v5-script-messages) requests inbox delivery.

- `aegis.ready(fn)` invokes `fn(data, theme, version)` at startup. Return
  `{status: "incompatible"}` if this application cannot open the saved data.
- `aegis.state(data, {base})` proposes the complete JSON value against an
  explicit integer state version. The promise returns `{status: "ok", version}`
  on success or `{status: "conflict", data, version}` with the current value
  when the base is stale. Keep the local proposal and reconcile before retrying.
- `aegis.onState(fn)` delivers external commits as `fn(data, version)`.
  Keep the original base for any proposal already in progress.

The shared state version advances independently of source revisions and
saving it starts no turn. A running older revision can still operate locally
after another view activates a newer one. Its writes return
`{status: "reload_required"}`. Reload to activate the published source.
If startup fails or reports incompatible state, writes are blocked for that
instance. The host offers reset with the previous state retained or recovery
of prior source and state. Restoring source creates another revision.
If someone publishes a repair after startup fails, **Reset to initial state**
keeps the newer source. The restore button names the revision it would replace.
If a new revision arrives before the restore completes, check the updated
revision number and choose again.

## Canvas v5 script messages

The Agent messages control shows the destination and permission. The
publishing session starts as the recipient. Choose another session in the
control to change the destination, or use Stop automatic messages to return
to Manual.

In Manual, a direct click can authorize one `await aegis.send(value)`. When
the browser cannot verify the click, confirm the specific message in the
Canvas host. Timers and simulated events have no gesture allowance.
Automatic permits sends without a gesture. The provisional limit is one
accepted automatic send per minute across the artifact's open windows.
Durable acceptance counts even when the acknowledgement is lost. A failure
before acceptance leaves the interval available.
Excess calls are rejected immediately and are never queued. Changing the recipient or publishing a change
with a possible effect on behavior requires granting Automatic again.
Prose corrections can retain Automatic when the heading markers, line breaks
and surrounding emphasis stay intact. Disabled refuses script messages and
remains Disabled across updates. HTTPS grants are separate.

An accepted result includes a receipt ID from the recipient's durable
inbox. It acknowledges acceptance, independently of any reply from the agent.
The owner identifies the mounted instance, executing and published revisions,
and recipient when the send is registered. A rejection includes a reason,
with the remaining seconds in
`retryAfter` when rate limited.
