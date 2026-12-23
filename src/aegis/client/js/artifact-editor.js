import {
  Compartment, EditorState, EditorView, StateEffect, StateField, basicSetup, invertedEffects,
} from "../vendor/codemirror/core.mjs";
import { language, langOf } from "./editor.js";

const preview = new Compartment();
const restore = StateEffect.define();
const separators = StateField.define({
  create: () => [],
  update(old, tr) {
    // Undo of a grouped edit carries the snapshots newest first.
    const snapshots = tr.effects.filter(e => e.is(restore));
    if (snapshots.length) return snapshots.at(-1).value;
    if (!tr.docChanged) return old;
    const doc = tr.startState.doc;
    const next = [];
    let cursor = 0;
    tr.changes.iterChanges((from, to, _a, _b, inserted) => {
      const index = doc.lineAt(from).number - 1;
      if (inserted.lines === 1 && doc.lineAt(to).number === index + 1) return;
      while (cursor < index) next.push(old[cursor++]);
      cursor = doc.lineAt(to).number - 1;
      for (let i = 1; i < inserted.lines; i++)
        next.push(old[index] ?? old[index - 1] ?? "\n");
    });
    return cursor || next.length ? next.concat(old.slice(cursor)) : old;
  },
});

export function buffer(text, extensions = []) {
  return EditorState.create({
    doc: text,
    extensions: [
      basicSetup, EditorView.lineWrapping, preview.of([]), extensions,
      separators.init(() => text.match(/\r\n?|\n/g) ?? []),
      invertedEffects.of(tr => tr.docChanged ? [restore.of(tr.startState.field(separators))] : []),
    ],
  });
}

export function source(state) {
  const endings = state.field(separators);
  let result = "";
  for (let n = 1; n <= state.doc.lines; n++)
    result += state.doc.line(n).text + (endings[n - 1] ?? "");
  return result;
}

export function setPreview(view, extension) {
  view.dispatch({ effects: preview.reconfigure(extension) });
}

export async function artifactEditor(parent, files, onChange) {
  const views = {};
  for (const [file, text] of Object.entries(files)) {
    const state = buffer(text, [
      await language(langOf("artifact." + file)),
      EditorView.updateListener.of(update => {
        if (update.docChanged) onChange?.();
      }),
    ]);
    const view = views[file] = new EditorView({ parent, state });
    view.dom.hidden = true;
  }
  return {
    show(file, extension = []) {
      const active = views[file];
      for (const view of Object.values(views)) view.dom.hidden = view !== active;
      if (file === "md") setPreview(active, extension);
      active.requestMeasure();
      return active;
    },
    files: () => Object.fromEntries(Object.entries(views).map(([k, v]) => [k, source(v.state)])),
  };
}
