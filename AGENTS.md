# AGENTS.md

## Goal

`agent-handoff-drift` audits coding-agent handoff notes against the live repo
state before another agent continues.

## Constraints

- Keep the tool dependency-free and local-first.
- Use Python 3 standard library only.
- Do not require network access.
- Do not store secrets, tokens, or private handoff content in examples.
- Prefer precise findings over broad unsupported claims.

## Verification

Run before closing meaningful changes:

```sh
make test
make lint
make build
make smoke
```

If publishing, also run:

```sh
git diff --check
```

## Product Rule

Block only evidence that contradicts or weakens a handoff. Do not pretend this
tool can prove every claim in a note; it is a drift preflight, not a full fact
checker.

## Closeout

Report the exact commands run, the result, any residual false-positive risk,
and whether the repo was published or only verified locally.
