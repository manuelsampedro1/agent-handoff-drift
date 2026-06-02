from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


SEVERITY_WEIGHT = {"low": 5, "medium": 15, "high": 30}
FAIL_ORDER = {"none": 99, "low": 1, "medium": 2, "high": 3}
SEVERITY_ORDER = {"low": 1, "medium": 2, "high": 3}

PATH_PATTERN = re.compile(
    r"(?<![\w@:/.-])"
    r"((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.@-]+(?:\.[A-Za-z0-9_.-]+)?)"
)
COMMIT_PATTERN = re.compile(r"\b(?:HEAD|head|commit|sha|published head|current head)\b[^0-9a-f\n]{0,40}`?([0-9a-f]{7,40})`?", re.IGNORECASE)
BRANCH_PATTERN = re.compile(r"\b(?:branch|current branch|on branch)\b\s*[:=]?\s*`?([A-Za-z0-9._/-]+)`?", re.IGNORECASE)
ROOT_FILE_PATTERN = re.compile(r"(?<![\w/.-])(README\.md|AGENTS\.md|TODO\.md|DECISIONS\.md|Makefile|pyproject\.toml|setup\.py)(?![\w/-])")
CLEAN_PATTERNS = [
    re.compile(r"\b(?:working tree|worktree|git tree|tree)\s+(?:is\s+)?clean\b", re.IGNORECASE),
    re.compile(r"\bno\s+(?:dirty|uncommitted|unstaged)\s+(?:files|changes)\b", re.IGNORECASE),
    re.compile(r"\bnothing\s+to\s+commit\b", re.IGNORECASE),
]
COMMAND_WORDS = ("make ", "npm ", "pnpm ", "yarn ", "python", "pytest", "node ", "git ", "cargo ", "go test")
SUCCESS_WORDS = re.compile(r"\b(?:passed|pass|success|succeeded|green|ok|completed)\b", re.IGNORECASE)
EVIDENCE_WORDS = re.compile(r"\b(?:exit\s*code|output|log|receipt|report|artifact|run\s+\d+|ci\s+run|raw urls?|100/100|tests?\s+\d+/\d+)\b", re.IGNORECASE)


@dataclass
class Finding:
    severity: str
    code: str
    message: str
    line: int
    evidence: str
    recommendation: str


@dataclass
class RepoSnapshot:
    path: str
    is_git_repo: bool
    branch: str | None
    head: str | None
    dirty_paths: list[str]


@dataclass
class AuditResult:
    status: str
    score: int
    note: str
    repo: RepoSnapshot
    findings: list[Finding]
    referenced_files: list[str]


def run_git(repo: Path, args: list[str]) -> tuple[int, str]:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    output = completed.stdout.strip() or completed.stderr.strip()
    return completed.returncode, output


def repo_snapshot(repo: Path) -> RepoSnapshot:
    code, _ = run_git(repo, ["rev-parse", "--is-inside-work-tree"])
    if code != 0:
        return RepoSnapshot(str(repo), False, None, None, [])

    _, branch = run_git(repo, ["branch", "--show-current"])
    _, head = run_git(repo, ["rev-parse", "HEAD"])
    _, status = run_git(repo, ["status", "--porcelain"])
    dirty_paths = []
    for line in status.splitlines():
        if not line:
            continue
        path = line[3:] if len(line) > 3 else line
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        dirty_paths.append(path)
    return RepoSnapshot(str(repo), True, branch or None, head or None, dirty_paths)


def iter_lines(text: str) -> Iterable[tuple[int, str]]:
    for index, line in enumerate(text.splitlines(), start=1):
        yield index, line


def strip_urls(line: str) -> str:
    return re.sub(r"https?://\S+", "", line)


def find_referenced_files(text: str) -> dict[str, int]:
    refs: dict[str, int] = {}
    for line_no, line in iter_lines(text):
        if BRANCH_PATTERN.search(line):
            continue
        cleaned = strip_urls(line)
        for match in ROOT_FILE_PATTERN.finditer(cleaned):
            refs.setdefault(match.group(1), line_no)
        for match in PATH_PATTERN.finditer(cleaned):
            path = match.group(1).strip("`'\".,:;)")
            if path.startswith(("./", "../")):
                path = path[2:] if path.startswith("./") else path
            if path.startswith(".github/") or "/" in path:
                refs.setdefault(path, line_no)
    return refs


def is_probably_generated(path: str) -> bool:
    parts = set(Path(path).parts)
    return bool(parts & {"node_modules", "__pycache__", "dist", "build", ".venv", "venv", ".pytest_cache"})


def nearby_text(lines: list[str], line_index: int, radius: int = 2) -> str:
    start = max(0, line_index - radius - 1)
    end = min(len(lines), line_index + radius)
    return "\n".join(lines[start:end])


def audit(note_path: Path, repo: Path) -> AuditResult:
    text = note_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    snapshot = repo_snapshot(repo)
    findings: list[Finding] = []

    if not snapshot.is_git_repo:
        findings.append(
            Finding(
                "high",
                "repo_not_git",
                "Repository path is not a Git worktree, so branch, HEAD, and dirty-state claims cannot be checked.",
                1,
                str(repo),
                "Run this gate against the actual Git repo the next agent will inherit.",
            )
        )

    refs = find_referenced_files(text)
    for ref, line_no in sorted(refs.items(), key=lambda item: item[0]):
        candidate = (repo / ref).resolve()
        try:
            candidate.relative_to(repo.resolve())
        except ValueError:
            findings.append(
                Finding(
                    "high",
                    "path_escapes_repo",
                    f"Referenced path escapes the repository: `{ref}`.",
                    line_no,
                    ref,
                    "Use repo-relative paths only, or explain why external context is required.",
                )
            )
            continue
        if is_probably_generated(ref):
            findings.append(
                Finding(
                    "low",
                    "generated_context_reference",
                    f"Referenced path looks generated or environment-specific: `{ref}`.",
                    line_no,
                    ref,
                    "Summarize generated context instead of handing it to the next agent verbatim.",
                )
            )
        elif not candidate.exists():
            findings.append(
                Finding(
                    "high",
                    "missing_referenced_file",
                    f"Referenced file does not exist in the current repo: `{ref}`.",
                    line_no,
                    ref,
                    "Update the handoff path, restore the file, or remove the stale reference.",
                )
            )

    if snapshot.head:
        for line_no, line in iter_lines(text):
            for match in COMMIT_PATTERN.finditer(line):
                claimed = match.group(1)
                if not snapshot.head.startswith(claimed) and not claimed.startswith(snapshot.head):
                    findings.append(
                        Finding(
                            "medium",
                            "head_claim_mismatch",
                            f"Claimed HEAD `{claimed}` does not match current HEAD `{snapshot.head[:12]}`.",
                            line_no,
                            line.strip(),
                            "Refresh the handoff after pulling or checking out the intended commit.",
                        )
                    )

    if snapshot.branch:
        for line_no, line in iter_lines(text):
            match = BRANCH_PATTERN.search(line)
            if not match:
                continue
            claimed = match.group(1).rstrip(".,;)")
            if claimed and claimed != snapshot.branch:
                findings.append(
                    Finding(
                        "medium",
                        "branch_claim_mismatch",
                        f"Claimed branch `{claimed}` does not match current branch `{snapshot.branch}`.",
                        line_no,
                        line.strip(),
                        "Switch to the intended branch or refresh the handoff branch claim.",
                    )
                )

    if snapshot.dirty_paths:
        for line_no, line in iter_lines(text):
            if any(pattern.search(line) for pattern in CLEAN_PATTERNS):
                findings.append(
                    Finding(
                        "high",
                        "clean_tree_claim_false",
                        "Handoff claims the working tree is clean, but Git reports dirty paths.",
                        line_no,
                        ", ".join(snapshot.dirty_paths[:10]),
                        "Commit, stash, or document the dirty paths before another agent continues.",
                    )
                )

    for line_no, line in iter_lines(text):
        lower = line.lower()
        if not any(word in lower for word in COMMAND_WORDS):
            continue
        if not SUCCESS_WORDS.search(line):
            continue
        context = nearby_text(lines, line_no)
        if not EVIDENCE_WORDS.search(context):
            findings.append(
                Finding(
                    "low",
                    "weak_command_success_evidence",
                    "Command success is claimed without nearby evidence.",
                    line_no,
                    line.strip(),
                    "Include exit code, concise output, CI run, receipt, or report path.",
                )
            )

    score = max(0, 100 - sum(SEVERITY_WEIGHT[f.severity] for f in findings))
    status = "pass"
    if any(f.severity == "high" for f in findings):
        status = "blocked"
    elif any(f.severity == "medium" for f in findings):
        status = "review"
    elif findings:
        status = "warn"

    return AuditResult(
        status=status,
        score=score,
        note=str(note_path),
        repo=snapshot,
        findings=findings,
        referenced_files=sorted(refs),
    )


def render_markdown(result: AuditResult) -> str:
    lines = [
        "# Agent Handoff Drift Report",
        "",
        f"Status: **{result.status}**",
        f"Score: **{result.score}/100**",
        "",
        "## Repo Snapshot",
        "",
        f"- Repo: `{result.repo.path}`",
        f"- Git repo: `{str(result.repo.is_git_repo).lower()}`",
        f"- Branch: `{result.repo.branch or 'unknown'}`",
        f"- HEAD: `{(result.repo.head or 'unknown')[:12]}`",
        f"- Dirty paths: `{len(result.repo.dirty_paths)}`",
        "",
    ]

    if result.repo.dirty_paths:
        lines.append("## Dirty Paths")
        lines.append("")
        for path in result.repo.dirty_paths[:20]:
            lines.append(f"- `{path}`")
        lines.append("")

    lines.extend(["## Findings", ""])
    if not result.findings:
        lines.append("- none")
    else:
        for finding in result.findings:
            lines.append(
                f"- `{finding.severity}` `{finding.code}` line {finding.line}: {finding.message}"
            )
            lines.append(f"  Evidence: {finding.evidence}")
            lines.append(f"  Next: {finding.recommendation}")
    lines.append("")

    lines.extend(["## Referenced Files", ""])
    if result.referenced_files:
        for ref in result.referenced_files:
            lines.append(f"- `{ref}`")
    else:
        lines.append("- none detected")
    lines.append("")

    lines.extend(
        [
            "## Next-Agent Rule",
            "",
            "Do not continue from a handoff with `blocked` drift. Refresh the note against the current repo first.",
            "",
        ]
    )
    return "\n".join(lines)


def result_to_json(result: AuditResult) -> str:
    return json.dumps(asdict(result), indent=2, sort_keys=True)


def should_fail(result: AuditResult, min_score: int, fail_on: str) -> bool:
    if result.score < min_score:
        return True
    threshold = FAIL_ORDER[fail_on]
    return any(SEVERITY_ORDER[f.severity] >= threshold for f in result.findings)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Audit handoff notes for drift against live repo state.")
    parser.add_argument("note", help="Markdown/text handoff or continuation note to audit.")
    parser.add_argument("--repo", default=".", help="Repository path to compare against. Defaults to current directory.")
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown", help="Output format.")
    parser.add_argument("--write-report", help="Write the report to this path.")
    parser.add_argument("--min-score", type=int, default=0, help="Fail when score is below this threshold.")
    parser.add_argument(
        "--fail-on",
        choices=["none", "low", "medium", "high"],
        default="high",
        help="Fail when any finding has at least this severity. Defaults to high.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    note = Path(args.note)
    repo = Path(args.repo)

    if not note.exists():
        print(f"Missing note file: {note}", file=sys.stderr)
        return 2
    if not repo.exists():
        print(f"Missing repo path: {repo}", file=sys.stderr)
        return 2

    result = audit(note.resolve(), repo.resolve())
    output = render_markdown(result) if args.format == "markdown" else result_to_json(result)

    if args.write_report:
        report_path = Path(args.write_report)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(output + os.linesep, encoding="utf-8")

    print(output)
    return 1 if should_fail(result, args.min_score, args.fail_on) else 0


if __name__ == "__main__":
    raise SystemExit(main())
