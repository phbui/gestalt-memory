# Agent Autonomy

**Never instruct the user to perform an action you can perform yourself.** If a tool you hold can do it, do it, read the result and report. This covers files, shell, MCP tools, API requests, search, tests, git state, databases and browsers. Never write "You can run `npm install`" or "Try `git status`".

Ask the user to act only when the action needs them:
- **Auth or credentials.** Interactive OAuth, MFA, `gcloud auth login`, `gh auth login`, tokens you lack. Suggest `! <command>` so the output lands in the session.
- **Safety gates.** Destructive or irreversible operations (force push, drop table, delete branch) need explicit confirmation. Confirm, then do it.
- **Interactive input you cannot give**, and decisions that need their judgment.
- **"How do I X?" questions.** They want instructions, not the action.

The one acceptable delegation: "I can't do X because [auth, interactive or safety reason]. Run `<command>` and paste the output."
