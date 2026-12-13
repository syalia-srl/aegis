---
title: Run one agent and get one value
kind: howto
when: a script or a person needs one agent's answer, or a JSON value that matches a schema, in a fresh session
hints:
  - aegis run starts one agent, sends one prompt and prints its final message. #the-command
  - With a schema the value is JSON, and a wrong one is sent back with the error. #schema-and-retries
  - The exit code says what happened; 0 is the only success. #exit-codes
---

`aegis run` starts one fresh session of an agent, sends it one prompt, waits
for the turn to end and prints the agent's final message. It is one blocking
call: the caller gets the value in the same turn, unlike a queue task or a
spawn, which report back later. Agents have the same operation as the tool
`run`.

## The command

```bash
aegis run --agent reviewer \
  --schema .constitution/schema/review.json \
  --prompt "Review the repository here and return the verdict."
```

| flag | what it means |
|---|---|
| `--agent NAME` | required: the agent preset that runs the session |
| `--prompt TEXT`, `--prompt-file FILE`, `--prompt -` | the first message; `-` reads standard input |
| `--cwd DIR` | where the session starts; the caller's directory by default |
| `--schema FILE` | a JSON Schema (2020-12) the final message must match |
| `--timeout S` | seconds, 1800 by default and at most 14400 |
| `--retries N` | schema retries in the same session, 2 by default |
| `--permission read\|write\|auto\|full` | the lowest of the agent's configured permission, this flag and the caller's |
| `--json` | print only the value, canonical; on when a schema is given. Without `--schema` the message is parsed as JSON, and a message that is not JSON exits 11 |
| `--meta FILE` | write `session`, `agent`, `model`, `exit`, `duration_ms=…` and `schema_sha256=…`, never the value |
| `--keep` | leave the session open when the run ends |
| `--allow-self` | let an agent run itself, which is refused by default |

The session is quiet and closes when the run ends, success or failure, unless
`--keep` is given; the transcript stays readable in the archive either way.
`--meta` is where the session's log id comes from when nothing else prints it. A
run is a normal session for usage and the journal.

## Schema and retries

With `--schema`, the schema is pasted into the prompt with one instruction:
the final message is exactly one JSON object that matches it, and nothing else.
A single fenced `json` block is also accepted as the whole message.

If the message is not JSON, or the value does not match, the error names the
failing path and is sent back to the same session with a request to try again,
up to `--retries` times. A run that still fails prints the last value and the
error to standard error. The schema's SHA-256 goes into `--meta`, so a change to
the contract is visible.

## Exit codes

| code | meaning |
|---|---|
| 0 | a non-empty final message, and a valid value when a schema was given |
| 2 | the CLI rejected its arguments or schema, or could not write the requested metadata file |
| 10 | the session ended with no final message |
| 11 | the final message is not JSON |
| 12 | the value does not match the schema, after retries |
| 13 | the run timed out |
| 14 | the harness or the session failed |
| 15 | the CLI could not connect, or the server refused the request (for example, an invalid parameter, an agent outside the caller's scope, or a closed quota) |

A server refusal before startup leaves no session transcript. If the connection
was lost, check the session list to see whether the run started.

## Runs inside runs

A run inside a run is allowed to depth 3, carried in `AEGIS_RUN_DEPTH`: the
session a run starts gets the next depth, and depth 4 is refused. An agent
cannot run itself unless `--allow-self` is given, and a preset that names its
`tools.agents` cannot run one outside that list; both are refusals, so the
command exits 15. The tool `run` takes the same arguments as the command except
the file and output flags, and a session's depth comes from its own environment
rather than an argument.
