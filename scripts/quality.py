"""Compare strict diagnostics to reviewed debt. Run from the project root via npm."""

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import NamedTuple

PY = ["app", "scripts", "tests", "Documentation/cloud_audio_lab.py"]
JS = ["frontend", "tests", "scripts", "tailwind.config.js"]
BASE = Path("quality-debt.txt")
HARD = {
    "C901",
    "PLR0917",
    "F821",
    "RUF006",
    "E722",
    "reportImportCycles",
    "typescript(no-floating-promises)",
    "reportUndefinedVariable",
    "eslint(complexity)",
    "eslint(max-depth)",
    "eslint(max-params)",
    "eslint(max-lines)",
    "eslint(max-lines-per-function)",
}


class Issue(NamedTuple):
    path: str
    row: int
    rule: str
    message: str
    column: int = 0


def run(name: str, *args: str, diagnostic: bool = False) -> str:
    binary = shutil.which(name)
    if not binary:
        raise FileNotFoundError(name)
    result = subprocess.run([binary, *args], capture_output=True, encoding="utf8", timeout=180)
    allowed = {0, 1, 2} if name == "tsc" else {0, 1}
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    if result.returncode not in (allowed if diagnostic else {0}) or (
        result.returncode and not result.stdout.strip()
    ):
        sys.exit(result.stdout or f"{name} exited {result.returncode}")
    return result.stdout


def js_files() -> list[str]:
    return sorted(
        f.as_posix()
        for root in map(Path, JS)
        for f in (root.rglob("*") if root.is_dir() else [root])
        if f.suffix in {".js", ".cjs", ".ts"}
    )


def diagnostics() -> Iterator[Issue]:
    lint = json.loads(run("ruff", "check", "--output-format=json", *PY, diagnostic=True))
    for d in lint:
        yield Issue(
            d["filename"], d["location"]["row"], d["code"], d["message"], d["location"]["column"]
        )
    types = json.loads(
        run("pyright", "--pythonpath", sys.executable, "--outputjson", diagnostic=True)
    )
    for d in types["generalDiagnostics"]:
        yield Issue(
            d["file"],
            d["range"]["start"]["line"] + 1 if "range" in d else 0,
            d.get("rule", "pyright"),
            d["message"],
            d["range"]["start"]["character"] + 1 if "range" in d else 0,
        )
    ox = json.loads(run("oxlint", "--type-aware", "--format", "json", *JS, diagnostic=True))
    for d in ox["diagnostics"]:
        yield Issue(
            d["filename"],
            d["labels"][0]["span"]["line"],
            d["code"],
            d["message"],
            d["labels"][0]["span"]["column"],
        )
    for line in run("tsc", "--noEmit", "--pretty", "false", diagnostic=True).splitlines():
        if line.startswith(" ") or not line:
            continue
        match = re.fullmatch(r"(.+)\((\d+),(\d+)\): error (TS\d+): (.*)", line)
        if not match:
            raise ValueError(line)
        yield Issue(match[1], int(match[2]), match[4], match[5], int(match[3]))


@cache
def js_ranges() -> dict[str, list[tuple[int, int, str]]]:
    return json.loads(run("node", "scripts/js_symbols.cjs", *js_files()))


@cache
def index(path: str) -> dict[int, tuple[str, str]]:
    source = Path(path).read_text(encoding="utf-8-sig")
    rows = {n: ("", s.strip()) for n, s in enumerate(source.splitlines(), 1)}
    if path.endswith(".py"):
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                for i in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                    parent, line = rows[i]
                    rows[i] = (parent + "/" + node.name, line)
    else:
        for start, end, symbol in js_ranges()[path]:
            for i in range(start, end + 1):
                rows[i] = (symbol, rows[i][1])
    return rows


def key(issue: Issue) -> str:
    path = Path(issue.path).resolve().relative_to(Path.cwd()).as_posix()
    if not issue.row:
        message = issue.message.replace(chr(92), "/")
        return f"{path} <module> {issue.rule} " + "/".join(re.findall(r"app/[\w/]+[.]py", message))
    scope, source = index(path)[issue.row]
    if issue.rule in {"PLR1702", "eslint(max-depth)"}:
        source += issue.message
    if not path.endswith(".py"):
        source = scope + "\n" + source
        scope = re.sub(r"/[^/]*[^\w/][^/]*", "/<callback>", scope)
    digest = hashlib.sha256(source.encode()).hexdigest()[:16]
    return f"{path} {scope or '<module>'} {issue.rule} {digest}"


def evidence(issue: Issue) -> str:
    # Keep the reviewed legacy key intact. Compare native messages separately across revisions.
    native = f"{issue.column} {issue.message}"
    return f"{key(issue)} {hashlib.sha256(native.encode()).hexdigest()}"


def check_roots() -> None:
    for name in [*PY, *JS]:
        root = Path(name)
        if not root.exists() or (
            root.is_dir()
            and not any(
                p.is_file() and p.suffix in ({".py"} if name in PY else {".js", ".cjs", ".ts"})
                for p in root.rglob("*")
            )
        ):
            raise ValueError(f"Missing or empty source root: {root}")


def check_base(debt: Counter[str], trusted: Path) -> None:
    additions = debt - Counter(trusted.read_text(encoding="utf8").splitlines())
    if additions:
        raise ValueError(f"Debt grew relative to the trusted base by {additions.total()} entries")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prune", action="store_true")
    parser.add_argument("--measure", type=Path)
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args()
    check_roots()
    if not args.measure:
        print(run("npm", "run", "check:browser"))
        print(run(sys.executable, "scripts/check_lengths.py", *PY))
        print(run("ruff", "format", "--check", *PY))
        print(run("ruff", "check", "--select", "ANN", *PY))
        print(run("oxfmt", "--check", *js_files()))
    issues = list(diagnostics())
    stats = Counter(i.rule for i in issues)
    print(len(issues), "diagnostics", stats.most_common(10))
    if args.measure:
        Path(args.measure).write_text(json.dumps(stats, indent=2))
        return 0
    debt = Counter(BASE.read_text(encoding="utf8").splitlines())
    if debt and not args.prune:
        raise SystemExit("The quality ledger must stay empty. Fix findings and run quality:prune.")
    if base := os.environ.get("QUALITY_BASE"):
        check_base(debt, Path(base))
    if args.evidence:
        args.evidence.write_text(
            "".join(k + "\n" for k in sorted(map(evidence, issues))), encoding="utf8"
        )
    if previous := os.environ.get("QUALITY_EVIDENCE"):
        check_base(Counter(map(evidence, issues)), Path(previous))
    remaining = debt.copy()
    failures = 0
    for issue in issues:
        identity = key(issue)
        if remaining[identity] and issue.rule not in HARD:
            remaining[identity] -= 1
        else:
            failures += 1
            print(f"{issue.path}:{issue.row} {issue.rule} {issue.message}")
    print(f"{failures} new or blocking, {remaining.total()} resolved")
    if args.prune and not failures:
        BASE.write_text(
            "".join(k + "\n" for k in sorted((debt - remaining).elements())),
            encoding="utf8",
            newline="\n",
        )
    return int(bool(failures or (remaining.total() and not args.prune)))


if __name__ == "__main__":
    sys.exit(main())
