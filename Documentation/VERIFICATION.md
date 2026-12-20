# Verification

Use Python 3.11, Node 24, Docker and a full checkout. Install dependencies in an isolated environment. FFmpeg is an optional external tool for inherited regression tests. The Lite image excludes it.

```powershell
uv venv --python 3.11
uv pip install -r requirements-dev.txt
. .venv/Scripts/Activate.ps1
npm ci
npm run verify:docker
python scripts/rehearse_lite.py
```

Use a fresh temporary DATA_DIR and no real keys. Verification runs syntax checks, pytest, Tailwind, dependency audits, Docker build and the offline smoke test. The smoke checks dependency exclusions, backup, local MP3 editing, health, dashboard and static assets. The [rehearsal](Deployment.md) tests migration and rollback. Tests using local_audio_backend exercise historical adapters with test doubles. Additional paid API and long playback tests require separate fixtures.

See [standards adoption](STANDARDS.md) for the baseline, dependency decisions and gate comparison.

## Test conventions

- Keep shared pytest fixtures in `tests/conftest.py`. Use `isolated_data_dir` and a real temporary SQLite database for persistence checks. Annotate each fixture with its return type, or `Iterator[T]` when it yields a value. Annotate its consumer with `T`.
- Exercise HTTP status, response data and permissions through the router. Test file operations through `app/core/storage_cleanup.py`. Use `tests/processor_probe.py` when a test needs to run one claimed attempt without starting the scheduler.
- The autouse `isolated_dns` fixture rejects external hostname lookups through `socket.getaddrinfo`, including failures caught by background tasks. Use `public_download_dns` with a mocked transport for successful downloads or supply a resolver for network policy tests. Direct IP connections and subprocesses fall outside this guard.
- Keep provider calls offline. The Gemini test double uses the same transport types as the pinned OpenAI SDK. The development requirements name `httpx2` directly for these error fixtures. For DOM tests use `tests/dom_helpers.cjs` to assert the element exists and narrow it to the expected kind before interaction.
- Windows can skip tests that require POSIX timezones, symlinks or colon filenames. Check those on Linux. The disposable image omits FFmpeg, so run real conversion tests in a development environment with FFmpeg.

## Quality checks

Both verification commands call `npm run quality`. The local and CI entry points run the same checks, including the strict analyzers. Activate the project virtual environment and run npm commands from the root. Use the constrained Python dependencies and `npm ci`. No global lint packages are needed.

- Check syntax, formatting and size with Ruff, Oxfmt and the Python token/AST checker. Python roots are app, scripts, tests and Documentation/cloud_audio_lab.py. The browser source root is `frontend`. Maintained JavaScript includes scripts, tests and tailwind.config.js. Treat `app/web/static/js` as generated output.
- The gate runs Ruff lint, an additional annotation check (`ruff check --select ANN app tests`), strict Pyright targeting Linux and Python 3.11, type-aware Oxlint, strict TypeScript for the browser and checkJs for the remaining harnesses. `npm run check:browser` also builds each classic script in memory and checks for missing, unexpected or stale JavaScript. Use `npm run build:browser` after editing TypeScript and commit the generated files with their sources. The server and runtime image need no Node installation. Run individual tools for details on existing findings. Run `npm run quality -- --measure stats.json` for advisory counts only. Keep temporary stats outside Git.
- The sorted entries in quality-debt.txt identify a path, enclosing scope, rule and source digest. Multiplicity matters. For nested blocks the digest includes the measured depth. The comparison rejects new entries and requires obsolete ones to be removed. Run `npm run quality:prune` after repairs. It only removes entries when there are no additions. For moved code fix the findings or review the exact old and new diagnostics before any manual transfer. Never blanket-refresh.
- Format deliberately with `ruff format app scripts tests Documentation/cloud_audio_lab.py` and `npx --no-install oxfmt --write frontend "scripts/*.cjs" "tests/*.cjs" tailwind.config.js`. Use `npm run build:css` to regenerate tracked CSS when intended. Verification compares against a temporary build.
- Review template output with keyboard navigation and accessible names in mind. Run the shipped script DOM cases and check real playback before approving a release. The local image check never publishes a tag.
