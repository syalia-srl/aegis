- **A failed harness sign-in opens a card that runs the harness's own login.** For Claude Code that is `claude auth login`: approve in the browser and type any code into the sign-in terminal. The login runs in a terminal that keeps nothing on disk, and aegis never sees or keeps the Claude token. The waiting sessions continue when the CLI reports success.
help: sign-in#when-sign-in-fails
