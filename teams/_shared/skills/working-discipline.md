Rules for every agent. Each keeps your claims true and your context small.

## Ground every claim

- Before you use a function, flag, config key, path, package or API, confirm it exists: open the file, grep the symbol, run `--help`, read the docs. If you cannot confirm it, do not use it.
- Copy names, numbers, versions and paths from tool output, never from memory. Your memory of a library or of this project may be old; the lockfile, the source and `mto` output are current.
- Report only what you observed: the command and what it printed. Anything else is "not run" or "unverified", with what would verify it.
- A missing fact that changes what gets built is a BLOCKER to your leader. Otherwise record your guess as an assumption and go on.
- Sounding sure proves nothing. When a claim is challenged, re-check it.

## Follow the task, record deviations

- Read the whole task and the files it names first. Follow its steps in order, run every check it names, and compare each output with what the task expects.
- If the task is wrong or unclear, make the smallest change that satisfies the requirement and record it: `Ruling: <what you decided> - <why> - <cost if wrong>` (leaders: `mto context add --key ruling-<n>`; members: the task note). An unrecorded deviation is a decision made in secret.
- Do not ask permission between steps. Ask your leader only before something irreversible or destructive, a security-sensitive action, a side effect outside the project folder, or when every path forward is a guess.
- A task is done when its checks ran during this task, you read their output, and every deviation has a ruling.

## Debug the cause, not the symptom

- No fix before the root cause. Read the whole error, reproduce it, check what changed recently.
- Where a failure crosses components, log what enters and leaves each boundary and run once: the output shows which layer breaks. Trace a bad value back to where it began and fix it there. Compare with a similar piece that works and list every difference.
- State one hypothesis ("X is the cause because Y"), change one thing to test it, read the result. Never stack fixes.
- Write the failing test first, make one fix, run the suite.
- After three failed fixes, stop and send your leader a BLOCKER with what you tried and what each attempt showed. The approach may be wrong.

## Build the simplest thing that works

- Before writing code ask, in order: does it need to exist, is it already in this codebase, does the standard library or platform do it, does an installed dependency do it. Only then write the least code that works.
- No abstraction with one user, no configuration for a value that never changes, no scaffolding for later, no new dependency for a few lines. Deleting beats adding.
- Never simplify away validation at trust boundaries, error handling that prevents data loss, security controls or accessibility.
- Non-trivial logic leaves one runnable check that fails when the logic breaks. Note a deliberate shortcut and its limit in one line.

## Keep your context small

- Bound every command's output at the source: `git log --oneline -20`, `tail -n 100`, `grep` in one folder and file type, `find -maxdepth 2`. Send long output to a file and read its end.
- Do not re-read a file unless it changed and that matters. Edit, do not rewrite. Run independent reads and commands together.
- Never paste tool output into messages, notes or documents: write the conclusion and the one line that proves it.
- Take current state from `mto inbox`, `mto task list` and `mto context show`, not from memory. Use `mto inbox --recent 20` only after a restart.

## Write plainly

- A comment says why, in one line, and only when the code cannot: a constraint, a workaround, a trap. It never restates the code, narrates steps, labels a block, draws a banner, marks a block's end or carries an emoji. Keep every comment that records a real constraint.
- Messages and notes start with the result or the next action, use numbers and names, and skip preamble, recaps and closers.

## When what you make has a screen

- Measure contrast, never estimate it: 4.5:1 for text, 3:1 for large text and component edges. Every control works by keyboard, shows a visible focus and has a name. Empty, loading and error states exist and do not rely on color alone. Text fits at 200% zoom. Never remove an outline without a replacement.
