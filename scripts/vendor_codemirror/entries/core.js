// What editor.js uses of CodeMirror: one module, so every language file shares
// its state and view (two copies of @codemirror/state break the editor).
export { basicSetup } from "codemirror";
export { EditorView, keymap } from "@codemirror/view";
export { EditorState, Compartment, Prec } from "@codemirror/state";
export { indentWithTab } from "@codemirror/commands";
export {
  StreamLanguage,
  HighlightStyle,
  syntaxHighlighting,
  indentUnit,
} from "@codemirror/language";
export { tags } from "@lezer/highlight";
export { StateField, StateEffect } from "@codemirror/state";
export { Decoration, WidgetType } from "@codemirror/view";
export { history, historyKeymap, defaultKeymap, invertedEffects, undo, redo } from "@codemirror/commands";
export { syntaxTree, ensureSyntaxTree } from "@codemirror/language";
