- **A quota or rate-limit failure no longer continues a turn on another
  quota.** A cascade used to move the same turn to the next model even when the
  failure was an exhausted usage cap, so an `opencode/zen-free` limit could
  continue on `anthropic/claude-sonnet` and draw on another provider's quota.
  The turn now ends on the model that failed, with a `cascade held` line; only
  a model provably in the same quota pool may take it, and an ambiguous
  OpenCode free quota stays. Provider unavailability (5xx, overload, timeout, a
  model no longer served) still falls, and `/model` or a spawn that names a
  model still chooses explicitly. Addresses CONSTITUTION.md SCOPE-2.
help: config#cascades
