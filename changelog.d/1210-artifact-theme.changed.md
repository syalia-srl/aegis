- **Artifact pages that keep the skeleton stylesheet stay readable on dark themes.** Author `:root` overrides and a non-existent `--fg` token used to leave muted copy and secondary buttons nearly invisible under Cobalt; the host now pins theme variables, `button.secondary` uses `--ink`, and `artifact_send` refuses those footguns.
help: artifacts#theme-tokens
