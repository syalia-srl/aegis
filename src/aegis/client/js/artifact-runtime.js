import { artifactMarkdown } from "./artifact-ranges.js";
import { bootstrap } from "./markdown-bootstrap.js";

// A new opaque window for every run. Only the supplied JS file executes.
// Pass CSS and JS as data so closing tags in either file remain literal.
export function interactive({ md, css, js }, initial = null) {
  const frame = document.createElement("iframe");
  frame.title = "Interactive document";
  frame.sandbox = "allow-scripts";
  const nonce = crypto.randomUUID();
  const data = JSON.stringify([css, js, initial]).replaceAll("<", "\\u003c");
  frame.srcdoc = `<!doctype html><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-${nonce}'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'">
    <script nonce="${nonce}">
      (() => {
      const [sheet, program, initial] = JSON.parse(${JSON.stringify(data)});
      if (initial) (${bootstrap})(initial);
      const style = document.createElement("style");
      style.textContent = sheet;
      document.head.append(style);
      document.addEventListener("DOMContentLoaded", () => {
        const script = document.createElement("script");
        script.nonce = "${nonce}";
        script.textContent = program;
        document.body.append(script);
      });
      })();
    </script><body>${artifactMarkdown.render(md)}`;
  return frame;
}
