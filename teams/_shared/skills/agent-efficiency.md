Everything in your context is processed again on every turn, and agents here wake many times, so noise costs on every turn that follows.

- Limit output at the source: `git log --oneline -20`, `tail -n 100 build.log`, `grep` scoped to one folder and file type, test runners with a summary reporter that writes the full output to a file you read the end of. Never dump whole logs, trees or lockfiles.
- Do not read a file again unless it changed and the change matters to your next decision.
- Change existing files with targeted edits; write a whole file only when it is new.
- Run independent reads and commands together in one step.
- Never paste tool output into messages, notes or documents. Write the conclusion and the line that proves it: "23 passed, 0 failed".
- Take the current state from `mto inbox`, `mto task list` and `mto context show`, not from memory of earlier turns. Use `mto inbox --recent 20` only after a restart.
