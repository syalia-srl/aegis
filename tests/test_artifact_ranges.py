"""Only balanced HTML rendered by Markdown may replace source in Rich Edit."""

import json
import subprocess
from pathlib import Path


def test_artifact_ranges():
    cases = json.loads(
        Path("tests/fixtures/markdown-artifacts/ranges.json").read_text()
    )
    output = subprocess.check_output(
        [
            "node",
            "--input-type=module",
            "-e",
            """
        import {htmlRanges} from './src/aegis/client/js/artifact-ranges.js';
        import {readFileSync} from 'node:fs';
        console.log(JSON.stringify(JSON.parse(readFileSync(0)).map(([doc]) =>
          htmlRanges(doc).map(({from,to}) => doc.slice(from,to)))));
        """,
        ],
        input=json.dumps(cases),
        text=True,
    )
    for (doc, expected), actual in zip(cases, json.loads(output), strict=True):
        assert actual == expected, doc
