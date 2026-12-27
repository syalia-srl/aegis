---
title: Artifacts
kind: howto
when: showing the person a page they can click, tune or answer, editing together in the document, keeping a page in view, or sending a screenshot or final presentation
hints:
  - Ask an agent to send a table with table_send, then add notes in the document.
  - Use Send to Agent or Alt+Enter in the document to send your changes.
---

Use a message for conversation, code and static Markdown tables. Use
`file_send` for deliverables including standalone HTML. Use an artifact
for shared editing, data exploration and questions that return answers.

## Edit and send

Open the viewer or dock the card to fill the space below the toolbar.
The document follows the pane as you resize it.

Call `artifact_create` with `title="Report"`. Markdown is the default. Write the three
absolute paths in `paths` (`md`, `css`, `js`), then call
`artifact_send` with the id and `revision=0`. The three UTF-8 files together can use
256 KiB. Read the current revision with `artifact_read` and the id or pass
`revision` to retrieve a published snapshot. Reading keeps the draft intact.
To update, prepare **all three files** and call `artifact_update` with
the base revision. An older client must upgrade if it omits the revision or passes a markdown field. The draft is kept. On conflict, compare your files with the current
snapshot and agree on the result before publishing against the new base.

In the card, Interactive runs the JS file. Rich Edit and Source edit the
same draft and save silently. A conflict displays both versions. Keep mine
retries your draft against the version shown. Use published discards your
local queue, including pending sends. Keep the tab open until the save
finishes. Reloading that tab recovers the queue.

When the agent publishes, a clean card refreshes automatically. A focused
editor keeps your place and offers **Load published**. If a conflict changes a queued
send, use **Discard send**, check the result, select any attachment again
and press **Send to Agent** to authorize a new message.

In Interactive, use `aegis.ready(({state, theme}) => { … })` for startup,
`aegis.state({response: {qty: 4}, view: {sort: "qty"}})` for a silent save
(up to 64 KiB), and `aegis.onState(fn)` for confirmed values. Ordinary prose
and CSS edits keep form answers. Changing a field, its label or the script
starts the form with fresh state. Older versions stay in history.
**Send to Agent** or Alt+Enter sends changes since the last accepted
send for this artifact. The first send compares against the initial files,
supplied answers and generated table. New form answers are included.
Unchanged values, search, filters and other view settings stay out of the
message. A selected attachment still goes with it. Sending again without
edits reports no changes. **Retry** repeats the original request.

Source edits give the character offset, number of characters to remove
and text to insert. Offsets and response paths count from zero in the
previous version. For example, the path `["rows", 0, 1]` means the first
row and second column. A splice gives a start index, count to delete and
items to insert. Apply multiple edits from the end backwards. For tables,
apply column changes first, keeping cells by column id and starting new
columns blank. Then apply cell changes at the original row numbers, followed
by row insertions and deletions. When source
edits exceed 4 KiB, the message flags omissions. Use `artifact_read` with
the specified revision if you need the exact files.

Use `artifact_close` with the id to end editing. Show on the closed card
reveals the saved document and links to download each source file.

## Example form

Write this in artifact.md and leave artifact.css empty.

```html
<label>Notes <input id="notes"></label>
```

In artifact.js restore the notes and record every change. Ask the person
to press Send to Agent when ready. Script code cannot authorize a send.

```js
aegis.ready(({state}) => {
  const box = document.querySelector("#notes");
  box.value = state?.response?.notes ?? "";
  box.oninput = () => aegis.state({response: {notes: box.value}});
});
```

## Send a table

`table_send` creates and publishes the three files. Supply columns and rows,
a GFM table in `markdown`, or a table in `html`. For example:

```json
{"title":"Stock","columns":["Product",{"id":"qty","label":"Quantity","input":"number"}],"rows":[["Tea",2]],"edit":{"cells":["qty"]}}
```

A column takes text, number or select (with options). Omit edit for a
read-only grid. Use true for all cells, or specify cells by column id
and enable add_rows, remove_rows, add_columns or remove_columns as needed.
Search, filters, sort and hidden columns persist in view. Copy exports
visible data. Send reports grid changes. Changing 2 to 4 in Interactive
preserves the original HTML. To change the initial value edit artifact.md
in Rich Edit or Source. Switch to Interactive to see saved changes.
If you changed the same cell in both places, the new source value wins.
Other edits follow uniquely identifiable rows. If you added or removed a
row in Interactive, editing another row in Source keeps that change when
the rows can be matched safely. Ambiguous rows use the source values.
You can send directly from either editor. Send waits for pending saves
and excludes edits made after you pressed the button. The server checks the response against the policy
on Send. Renaming a header keeps the column id, type and edit
permission. Keep one table with the `tbl-data` class, one header row and
the original number and order of columns. Other tables and fenced examples
are separate. If the grid is invalid, discard the failed send, correct the
markup or value in Source, wait for Saved and send again. If an autosave
caught an incomplete table or number, repairing it restores compatible
edits and view settings, even after reload. Changing the script clears them.

## Theme tokens

Use the theme passed to ready. For example, assign theme["--ink"] to
the text color and theme["--bg"] to the background.

## Historical artifacts

Older HTML pages retain their original bridge. Canvas documents retain
their blocks, annotations, attachments in sent messages and editing controls.
Open or show a closed card to inspect it. Use the original HTML link with
`?download=1` for the stored source. Reading preserves its format.

## Pages written with no connection

A page's `aegis.state(...)` save that the connection cannot carry is not lost.
The device keeps the latest one for each page, the card shows "No connection:
your changes are saved on this device and will be sent when it returns", and
the page hears it as `sync: "device"` in `aegis.onStatus(fn)` (also
`data-sync="device"` on its root element). If the page reloads meanwhile, or
the tab is closed and opened again, it starts from what the person did, not
from the server's older state. When the server answers again the saved state
goes out by itself and the note goes away (`sync` is null). Only the latest
state is kept, as for any save, and a page that has been answered or closed
drops it. Submitting, emitting and uploading still need the connection: they
say so on the card and the person tries again. A page can ignore all this and
still keep its work. The same holds for a page open in the viewer or a pane,
and Canvas documents keep their own queue (see Edit and send).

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

## Standalone Markdown prototype

From a source checkout, run `python3 -m http.server 8765 --bind 127.0.0.1`
and open [the local example](http://127.0.0.1:8765/scripts/demo/markdown-artifact.html).
In Interactive, add a sighting. In Rich Edit, tap the table to edit its HTML,
then move the caret into the paragraph below to see the result. Source has
tabs for Markdown, CSS and JavaScript. **Save locally** stores the three
texts for the next visit in this browser at this address. Running the
document again resets its controls. The prototype cannot send anything to
an agent.
