# Lite draft standards trial · 17 December 2026

**Decision.** Keep the size and complexity limits, regression tests and strict tools. Use a shrinking list of findings for the existing project. The gate works, but Lite still has 10,779 diagnostics. This is a local development candidate on `quality/draft-migration`. The previously qualified image from `6b9e7c6` does not cover these changes.

## Measured results

The baseline was clean Git dev at `6b9e7c6`. I ran the old verification first and inventoried the draft findings before editing. For a like-for-like comparison I measured the untouched archive again with the final configuration, Node and jsdom declarations and the same Python environment. The initial exploratory run without those declarations produced different counts. Each diagnostic counts separately, including multiple messages for one cause and overlap between tools.

| Check | Before | After |
| --- | ---: | ---: |
| Python files / functions above maximum | 3 / 7 | 0 / 0 |
| Python complexity over 20 / more than six positional parameters | 5 / 14 | 0 / 0 |
| Python excessive nesting diagnostics | 52 | 39 |
| Bare except / broad except | 3 / 55 | 0 / 54 |
| Unretained asyncio tasks / detected Python import cycles | 2 / 9 | 0 / 0 |
| Ruff total, including import order | 1,740 | 859 |
| Pyright strict total, including warnings | 9,389 | 8,316 |
| Missing parameter types / unknown member types | 1,397 / 2,356 | 1,029 / 2,052 |
| Unknown argument types / incompatible arguments | 1,510 / 264 | 1,593 / 280 |
| JS complexity / floating promises | 2 / 9 | 0 / 0 |
| JS misused promises / unsafe calls / unsafe arguments | 21 / 150 / 74 | 20 / 135 / 80 |
| Type-aware Oxlint total | 856 | 832 |
| TypeScript checkJs total | 802 | 772 |
| All diagnostics | 12,787 | 10,779 |

Python code lines exclude comments, blanks and docstrings. Episode orchestration fell from 395 to 90 lines, schema initialization from 263 to 17, AI settings from 226 to 27, system settings from 153 to 115 and bulk subscription settings from 152 to 109. The former 2,697-line router now registers feature routers. The largest app file is ai_services.py at 677. Eleven app modules and 45 app functions still exceed preferred review sizes. The limits also apply to tests at their own thresholds.

## What changed and why

- One scheduler still owns job execution. Episode stages separate verified reuse, transcription, timeline classification, rendering and publication. Retry input must match its digest before becoming active. Optional introduction assembly stages a candidate so a partial write cannot destroy the clean episode.
- Unexpected legacy ALTER failures now abort startup and close the connection. Previously a simulated disk error could be swallowed. Duplicate historical columns remain supported. No schema or media layout change.
- Separate provider error policy, settings resolution and shared edit ranges eliminated detected dependency cycles. Repositories split by entity. Feature routers share templates. Typed immutable forms separate provider settings. Tests cover malformed feed credentials and precedence, malformed episode pages, interrupted output, migration failure, cache corruption and quality checks.
- Ruff 0.15.15, Pyright 1.1.414, Oxlint 1.98.0 with type-aware analysis, Oxfmt 0.83.0 and TypeScript 6.0.3 reuse Python 3.11 and Node 24 tooling. No React stack or runtime lint dependencies. JavaScript remains unbundled. Template markup and inline code still need review. Tailwind builds to a temporary file for comparison.
- The [verification commands](VERIFICATION.md#quality-checks) cover 213 Python files and 24 JS, declaration and CommonJS files. The hosted workflow invoked the same gate during this trial. [Current verification](VERIFICATION.md) runs locally. In an isolated Linux copy an undefined name triggered three findings and a failing exit. Pruning removed 21 findings after typing the dialog contract and 61 more after removing trailing spaces in SQL strings. The branch diff passed git diff --check.

## Exceptions and judgement

- The migration records remaining findings at the **post-refactor** boundary. It does not prove that each finding predates the migration. Some argument diagnostics increased as types and interfaces changed. The 1.11 MB ledger contains 5,959 app, 4,676 test, 141 script and three lab findings. Fix typed provider responses and SQLite row contracts next. Retire entries as touched. Run the underlying tools when investigating the ledger. A fingerprint identifies a line and scope, not every distinct expression on that line.
- Keep strict reporting and explicit review of changed branches. The 39 nesting findings remain blocked from growing. Address the legacy transcription, storage and worker paths by responsibility. Existing third-party SDK errors and dynamic test doubles need review. Keep absent legacy inference packages out of the runtime. Acyclic imports alone do not guarantee separation of SQL from handlers.
- Review FastAPI dependency defaults separately. The 116 B008 hits include deliberate Depends and Form declarations. Fifteen F811 entries include imported pytest fixtures shadowed by test parameters. Prefer Annotated and common fixtures when updating those paths. Avoid global exemptions. Async DOM event callbacks still need individual review even where they catch errors internally.
- Keep formatting separate. Commit `4ccd7d0` changed 206 files (+13,207 / -6,968), including import sorting. Three tests failed on source spelling and layout alone. Runtime filter registration and normalized AST checks now survive formatting. Prefer a one-time mechanical pass for explicit migrations and avoid it on ordinary fixes. The pinned frontend lock gained about a thousand lines. The draft would benefit from a maintained baseline utility, examples for dependency injection and pytest fixtures, and guidance for plain JS with Jinja.

## Verification and release judgement

The Linux suite ran against code revision `dce093e`. After that run the only application diff was trailing whitespace inside embedded SQL, verified with git diff --ignore-space-at-eol. The full Windows and offline Docker checks below were repeated after cleanup. Python 3.11.15, pytest 9.1.1, Node 24.16.0 and npm 11.13.0 were used on Windows.

| Run | Result |
| --- | --- |
| Original npm run verify | 134.5 s to a DOM timeout, 806 passed and eight skipped. Both timezone cases passed on retry without extending the 15 s limit. No valid clean speed comparison. |
| npm run verify during migration | 115.0 s, 818 passed and eight skipped. The final JS types and confirmation handler were then verified in the Docker suite. |
| Final quality comparison with pruning | 13.0 s. Windows matched all 10,779 recorded entries with zero new or stale findings. Linux and Windows matched at 10,840 before SQL whitespace cleanup. |
| Final npm run verify:docker | 111.2 s including Windows pytest (818 passed, eight OS-specific skips in 87.3 s), CSS comparison, audits, local image build and offline container smoke. |
| Isolated Linux pytest | 826 passed in 85.9 s with networking disabled. The eight Windows skips cover time zones, symlinks and legacy filenames. Both platforms reported one Starlette/AnyIO deprecation warning. |
| python scripts/rehearse_lite.py | Synthetic 2.1.1 migration, repeated startup and snapshot restoration passed. |

Local image `podcast-ad-remover-lite:verify` has ID `sha256:5c508802ef995996d7b12a650ac674e8d6a8618472dad7708599a464975134fb`. Docker reported 406,871,528 bytes. The smoke exercised dependency exclusions, migration, backup, MP3 editing, startup, health, dashboard and static assets. No paid inference or production data was used.

**Ready for review and candidate qualification.** GitHub-hosted verification, a clean dev candidate build, real provider calls, full-length playback, manual keyboard review and live migration were not run for this revision. Recheck the exact candidate in isolation before approval. Earlier paid trials and release decisions do not qualify it. No publication, promotion, credential edits or deployment occurred.
