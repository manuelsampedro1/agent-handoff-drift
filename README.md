# agent-handoff-drift

Audit a coding-agent handoff or continuation note against the repository that
the next agent will actually inherit.

The goal is simple: catch stale handoff claims before another model spends
context on a false repo state.

## What It Checks

- Referenced repo files that no longer exist.
- `HEAD` or commit claims that do not match the current repository.
- Branch claims that do not match the checked-out branch.
- "working tree is clean" claims when `git status --porcelain` is not empty.
- Successful command claims that lack minimal evidence such as an exit code,
  output, log, receipt, or report reference.

## Install

```sh
python3 -m pip install -e .
```

## Usage

```sh
agent-handoff-drift examples/handoffs/good-handoff.md --repo .
```

Gate a handoff before continuing:

```sh
agent-handoff-drift handoff.md --repo /path/to/repo --fail-on medium --min-score 80
```

Write a report:

```sh
agent-handoff-drift handoff.md --repo . --write-report /tmp/handoff-drift.md
```

Emit JSON for automation:

```sh
agent-handoff-drift handoff.md --repo . --format json
```

## Output

Markdown output includes:

- repo snapshot,
- score and status,
- findings with line numbers,
- referenced files,
- next-agent rule.

JSON output includes the same data for CI or agent-run ledgers.

## Local Verification

```sh
make test
make lint
make build
make smoke
```

## Why This Exists

Context can be well scoped and still stale. A continuation note can say the
tree is clean while local edits exist, point the next agent at deleted files, or
claim tests passed without preserving evidence. This tool turns those drifts
into a small preflight gate.
