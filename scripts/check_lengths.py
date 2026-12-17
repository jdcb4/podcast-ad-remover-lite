"""Check maintained Python sources from explicit files or directories. No dependencies."""

import ast
import sys
import tokenize
from collections.abc import Iterator
from pathlib import Path

SKIP = {".git", ".venv", "__pycache__", "node_modules", "build", "dist", "generated", "coverage"}


def sources(roots: list[str]) -> Iterator[Path]:
    for name in roots:
        root = Path(name)
        if not root.exists():
            raise FileNotFoundError(root)
        candidates = root.rglob("*.py") if root.is_dir() else [root]
        for path in candidates:
            if path.suffix != ".py" or path.name.endswith(("_pb2.py", "_pb2_grpc.py")):
                continue
            if not SKIP.intersection(path.parts) and not path.is_symlink():
                yield path


def code_lines(path: Path) -> set[int]:
    ignored = {
        tokenize.COMMENT,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.ENDMARKER,
        tokenize.ENCODING,
    }
    lines: set[int] = set()
    with path.open("rb") as stream:
        for token in tokenize.tokenize(stream.readline):
            if token.type not in ignored:
                lines.update(range(token.start[0], token.end[0] + 1))
    return lines


def check(path: Path) -> Iterator[str]:
    tree = ast.parse(path.read_bytes(), filename=str(path))
    lines = code_lines(path)
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and ast.get_docstring(node, clean=False) is not None
        ):
            doc = node.body[0]
            lines.difference_update(range(doc.lineno, (doc.end_lineno or doc.lineno) + 1))
    test_file = (
        "tests" in path.parts or path.name.startswith("test_") or path.name.endswith("_test.py")
    )
    limit = 1000 if test_file else 800
    if len(lines) > limit:
        yield f"{path}:1 file has {len(lines)} code lines (limit {limit})"
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        limit = 200 if test_file and node.name.startswith("test_") else 120
        count = sum(
            line in lines for line in range(node.lineno, (node.end_lineno or node.lineno) + 1)
        )
        if count > limit:
            yield f"{path}:{node.lineno} {node.name} has {count} code lines (limit {limit})"


def main(roots: list[str]) -> int:
    paths = sorted(set(sources(roots)))
    if not paths:
        print("No Python files found. Supply explicit source roots.", file=sys.stderr)
        return 2
    failures = [issue for path in paths for issue in check(path)]
    for issue in failures:
        print(issue)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
