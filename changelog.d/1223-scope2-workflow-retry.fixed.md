- **A workflow retry after a quota failure stays on the same quota.** A
  workflow node with `retries` used to send the same step back to pending and
  start the next attempt from the agent's cascade; once the failed model was
  cooling, the automatic retry picked the next model, so the same task
  continued on another provider's quota. The retry is now pinned to the model
  whose quota failed, recorded with the failure and folded from the persisted
  run, so a restart keeps it too. A judge retried after a quota failure is
  pinned the same way. A non-quota failure may still fall across providers, and
  a new task, a manual retry or an edit are still explicit choices.
  Addresses CONSTITUTION.md SCOPE-2.
help: config#cascades
