#!/usr/bin/env python3
"""Shows where the wall time of the bazel-diff recipe goes, stage by stage.

Runs base `generate-hashes`, `git checkout`, head `generate-hashes` and `get-impacted-targets` on a
workspace whose HEAD~1 and HEAD are the two revisions (see gen_polyglot.py). Bazel is reached
through a shim that records when each subprocess started and ended, so the bazel-diff binary is
measured unmodified: whatever wall time no Bazel subprocess covers is bazel-diff's own.

    python3 tools/perf/stage_profile.py --binary bazel-bin/src/bazel-diff --workspace /tmp/poly

This explains one binary. To compare two, use perf_proof.py.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

STAGES = ("cold base", "warm base", "head", "impacted")

SHIM = """\
#!/bin/bash
start=$EPOCHREALTIME
{bazel} "$@"
code=$?
printf '%s\\t%s\\t%s\\n' "$start" "$EPOCHREALTIME" "${{*//[$'\\n\\t']/ }}" >> {log}
exit $code
"""


def describe(arguments: str) -> str:
    """Names a logged command line by its Bazel command, dropping options and temporary paths."""
    words = [word for word in arguments.split() if not word.startswith("--")]
    if not words:
        return "?"
    if words[0] == "mod":
        return " ".join(words[:2])
    return words[0]


def parse_log(text: str) -> list[tuple[str, float, float]]:
    calls = []
    for line in text.splitlines():
        start, end, arguments = line.split("\t", 2)
        calls.append((describe(arguments), float(start), float(end)))
    return calls


def covered_seconds(calls: list[tuple[str, float, float]]) -> float:
    """Length of the union of the calls' intervals: overlapping calls count once."""
    total, reached = 0.0, float("-inf")
    for _, start, end in sorted(calls, key=lambda call: call[1]):
        total += max(0.0, end - max(start, reached))
        reached = max(reached, end)
    return total


def summarize(wall: float, calls: list[tuple[str, float, float]]) -> dict[str, float]:
    row = {"wall": wall}
    for name, start, end in calls:
        row[f"bazel {name}"] = row.get(f"bazel {name}", 0.0) + end - start
    row["bazel-diff itself"] = wall - covered_seconds(calls)
    return row


def median_rows(rows: list[dict[str, float]]) -> dict[str, float]:
    names = list(dict.fromkeys(name for row in rows for name in row))
    return {name: statistics.median(row.get(name, 0.0) for row in rows) for name in names}


def render(results: dict[str, dict[str, float]]) -> str:
    names = list(dict.fromkeys(name for row in results.values() for name in row))
    lines = ["| ms | " + " | ".join(results) + " |", "|---|" + "---:|" * len(results)]
    for name in names:
        cells = (f"{row[name] * 1000:.0f}" if name in row else "" for row in results.values())
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--binary", type=Path, required=True, help="bazel-diff executable")
    parser.add_argument("--workspace", type=Path, required=True, help="clean git repository with two commits")
    parser.add_argument("--bazel", default="bazel")
    parser.add_argument("--iterations", type=int, default=3)
    parser.add_argument("--skip-cold", action="store_true", help="leave the Bazel server running")
    parser.add_argument("--generate-arg", action="append", default=[], help="extra generate-hashes argument")
    parser.add_argument("--json", type=Path, help="also write every sample here")
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("--iterations must be positive")
    bazel = shutil.which(args.bazel)
    if bazel is None:
        parser.error(f"no Bazel executable {args.bazel}")
    workspace, binary = args.workspace.resolve(), str(args.binary.resolve())

    def git(*command: str) -> str:
        return subprocess.run(
            ["git", "-C", str(workspace), *command], check=True, capture_output=True, text=True
        ).stdout.strip()

    if git("status", "--porcelain"):
        parser.error(f"{workspace} has uncommitted changes")
    original = git("symbolic-ref", "--short", "-q", "HEAD")
    base, head = git("rev-parse", "HEAD~1"), git("rev-parse", "HEAD")
    samples: dict[str, list[dict[str, float]]] = {}
    with tempfile.TemporaryDirectory(prefix="stage-profile-") as scratch_name:
        scratch = Path(scratch_name)
        log, shim = scratch / "log", scratch / "bazel"
        shim.write_text(SHIM.format(bazel=shlex.quote(os.path.abspath(bazel)), log=shlex.quote(str(log))))
        shim.chmod(0o755)
        hashes = {"base": scratch / "base.json", "head": scratch / "head.json"}
        impacted = scratch / "impacted.txt"

        def measure(stage: str, *command: str) -> None:
            log.write_text("")
            started = time.perf_counter()
            done = subprocess.run(
                [binary, command[0], "-w", str(workspace), "-b", str(shim), *command[1:]],
                check=False,
                capture_output=True,
                text=True,
            )
            wall = time.perf_counter() - started
            if done.returncode:
                raise SystemExit(f"{stage} failed ({done.returncode}):\n{done.stderr}")
            samples.setdefault(stage, []).append(summarize(wall, parse_log(log.read_text())))

        def generate(stage: str, output: Path) -> None:
            measure(stage, "generate-hashes", *args.generate_arg, str(output))

        try:
            for iteration in range(-1, args.iterations):
                git("checkout", "-q", base)
                if iteration < 0:
                    # Untimed: fetches external repositories and fills the page cache.
                    generate("warm-up", hashes["base"])
                    continue
                if not args.skip_cold:
                    subprocess.run([bazel, "shutdown"], cwd=workspace, check=True, capture_output=True)
                    generate("cold base", hashes["base"])
                generate("warm base", hashes["base"])
                git("checkout", "-q", head)
                generate("head", hashes["head"])
                measure(
                    "impacted", "get-impacted-targets",
                    "-sh", str(hashes["base"]), "-fh", str(hashes["head"]), "-o", str(impacted),
                )
        finally:
            git("checkout", "-q", original or head)
        targets = len(json.loads(hashes["head"].read_text()).get("hashes", {}))
        changed = len(impacted.read_text().splitlines())
    results = {stage: median_rows(samples[stage]) for stage in STAGES if stage in samples}
    print(f"{targets} hashed targets, {changed} impacted; median of {args.iterations}\n")
    print(render(results))
    if args.json:
        args.json.write_text(json.dumps(samples, indent=2) + "\n")


if __name__ == "__main__":
    main()
