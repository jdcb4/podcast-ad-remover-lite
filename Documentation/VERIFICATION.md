# Verification

Verification runs locally. GitHub hosts the repository with Actions disabled. Pushes and pull requests do not run checks. Before merging or qualifying a candidate, run the full check on the exact revision and record the commit, platform, results and skips in the review.

Use Python 3.11, Node 24, FFmpeg, Docker and a full Git checkout. FFmpeg exercises the inherited audio conversion tests on the development machine. The Lite runtime image excludes it.

```powershell
uv venv --python 3.11
uv pip install -r requirements-dev.txt
. .venv/Scripts/Activate.ps1
npm ci
npm run verify:full
```

- `npm run verify` runs quality and syntax checks, pytest, the Tailwind comparison and dependency audits. Review warnings against the [scoped audit exceptions](../SECURITY.md#pillow-imagemath-audit-exception-2026-12-23). Run `python -m pip_audit --strict` to see the raw Python findings.
- `npm run verify:docker` adds the local image build and offline smoke test.
- `npm run verify:full` requires FFmpeg and includes both sets of checks plus `python scripts/rehearse_lite.py`.

The verification process uses a temporary data directory and synthetic session key. Keep real credentials out of the checkout. The dependency audits and image build can require network access. The smoke checks dependency exclusions, backup, local MP3 editing, health, dashboard and static assets. The [rehearsal](Deployment.md) tests migration and rollback. Tests using local_audio_backend exercise historical adapters with test doubles. Additional paid API and long playback tests require separate fixtures.

See [standards adoption](STANDARDS.md) for the baseline, dependency decisions and gate comparison.

## Test conventions

- Keep shared pytest fixtures in `tests/conftest.py`. Use `isolated_data_dir` and a real temporary SQLite database for persistence checks. Annotate each fixture with its return type, or `Iterator[T]` when it yields a value. Annotate its consumer with `T`.
- Exercise HTTP status, response data and permissions through the router. Test file operations through `app/core/storage_cleanup.py`. Use `tests/processor_probe.py` when a test needs to run one claimed attempt without starting the scheduler.
- The autouse `isolated_dns` fixture rejects external hostname lookups through `socket.getaddrinfo`, including failures caught by background tasks. Use `public_download_dns` with a mocked transport for successful downloads or supply a resolver for network policy tests. Direct IP connections and subprocesses fall outside this guard.
- Keep provider calls offline. The Gemini test double uses the same transport types as the pinned OpenAI SDK. The development requirements name `httpx2` directly for these error fixtures. For DOM tests use `tests/dom_helpers.cjs` to assert the element exists and narrow it to the expected kind before interaction.
- Windows can skip tests that require POSIX timezones, symlinks or colon filenames. Check those on Linux. The disposable image omits FFmpeg, so run real conversion tests in a development environment with FFmpeg.

## Quality checks

All three verification commands call `npm run quality`. Activate the project virtual environment and run npm commands from the root. Use the constrained Python dependencies and `npm ci`. No global lint packages are needed.

- Check syntax, formatting and size with Ruff, Oxfmt and the Python token/AST checker. Python roots are app, scripts, tests and Documentation/cloud_audio_lab.py. The browser source root is `frontend`. Maintained JavaScript includes scripts, tests and tailwind.config.js. Treat `app/web/static/js` as generated output.
- The gate runs Ruff lint, an additional annotation check (`ruff check --select ANN app tests scripts Documentation/cloud_audio_lab.py`), strict Pyright targeting Linux and Python 3.11, type-aware Oxlint, strict TypeScript for the browser and checkJs for the remaining harnesses. `npm run check:browser` also builds each classic script in memory and checks for missing, unexpected or stale JavaScript. Use `npm run build:browser` after editing TypeScript and commit the generated files with their sources. The server and runtime image need no Node installation. Run individual tools for details on existing findings. Run `npm run quality -- --measure stats.json` for advisory counts only. Keep temporary stats outside Git.
- Keep `quality-debt.txt` empty. The gate rejects findings and a nonempty ledger even when no comparison file is provided. `npm run quality:prune` can remove resolved historical entries. Never refresh the ledger to accept a change.
- Format deliberately with `ruff format app scripts tests Documentation/cloud_audio_lab.py` and `npx --no-install oxfmt --write frontend "scripts/*.cjs" "tests/*.cjs" tailwind.config.js`. Use `npm run build:css` to regenerate tracked CSS when intended. Verification compares against a temporary build.
- Review template output with keyboard navigation and accessible names in mind. Run the shipped script DOM cases and check real playback before approving a release. The local image check never publishes a tag.

## Release promotion

Promotion still requires explicit approval. Use a clean checkout on `main` matching the exact commit on `origin/main` and in the history of `origin/dev`. The release tool checks the immutable Lite digest, version, commit labels and Linux AMD64 platform. It runs full local verification against the pulled image, skips the rebuild and checks the checkout again before tagging. A failed check or `--skip-verify` blocks promotion. GitHub CLI and hosted check results are no longer required.
