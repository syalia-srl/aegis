"""CodeMirror offsets, line endings and history without a browser."""

import subprocess


def test_artifact_buffers():
    subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            r"""
        import assert from "node:assert/strict";
        import {buffer, source, setPreview} from "./src/aegis/client/js/artifact-editor.js";
        import {undo, redo, EditorView} from "./src/aegis/client/vendor/codemirror/core.mjs";
        const crlf = buffer("a\r\nb\r\nc");
        assert.equal(crlf.doc.line(3).from, 4);
        assert.equal(source(crlf).indexOf("c"), 6);
        const table = "<table></table>";
        const md = "😀\r\n" + table + "\nAfter\r\n";
        const files = [md, "a\nb\r\nc\r", "x\r\n"];
        const states = files.map(s => buffer(s));
        const dispatch = spec => { states[0] = states[0].update(spec).state };
        const target = () => ({state: states[0], dispatch});
        const check = expected => assert.deepEqual(states.map(source), [expected, ...files.slice(1)]);
        const start = states[0].doc.line(2).from;
        assert.equal(start, 3);
        dispatch({selection:{anchor:1, head:start}});
        for(let i=0;i<10;i++){
          setPreview(target(), i%2 ? [] : EditorView.lineWrapping);
          assert.equal(states[0].selection.main.head,start);
          assert.equal(states[0].selection.main.anchor,1);
          check(md);
        }
        dispatch({changes:{from:0, insert:"A\n"}});
        check("A\r\n"+md);
        dispatch({userEvent:"input.paste",changes:[{from:0, insert:table},{from:start+2,to:start+2+table.length}]});
        check(table+"A\r\n"+md.replace(table,""));
        assert(undo(target()));
        check("A\r\n"+md);
        assert(undo(target()));
        check(md);
        dispatch({changes:{from:0,to:states[0].doc.length,insert:"new"}});
        check("new");
        assert(undo(target()));
        check(md);
        assert(redo(target()));
        check("new");
        assert(undo(target()));
        for (let i=0; i<3; i++) {
          dispatch({userEvent:"input.type",changes:{from:0,insert:"\n"}});
          check("\r\n".repeat(i+1)+md);
        }
        assert(undo(target()));
        check(md);
        """,
        ],
        check=True,
    )
