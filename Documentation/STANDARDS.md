# Lite standards adoption

The reference point is dev commit db72d02ebb8de94b81a0f4eb9e3e842dfb23713c.
The local application follows Coding Standards 0.1 for existing Python and server-rendered browser applications.

## Before changes

On Windows with Python 3.11.15, Node 24.16 and npm 11.13 the committed gate matched all
10,544 diagnostics and found zero new or stale entries. The 214 Python files passed
Ruff formatting and 24 JS, declaration and harness files passed Oxfmt. The existing
verification passed on retry with 847 tests passed and eight platform skips. Sydney
dashboard dates exceeded the 15-second DOM timeout on the first run. Both zone cases
passed independently without changing that timeout.

| Root | Diagnostics |
|---|---:|
| Production Python | 4,275 |
| Production JavaScript | 1,466 |
| Tests | 4,659 |
| Scripts and lab | 144 |

The pre-change totals by tool were 8,095 Pyright, 845 Ruff, 832 Oxlint and 772 checkJs.
These are overlapping observations. The original scope, source, rule and multiplicity
are recoverable from quality-debt.txt at this commit. The original draft migration
did not preserve the earlier individual observations. See [the trial](QUALITY_MIGRATION.md).

## Reviewing changes

Never replace the accepted ledger with an analyser dump. Pull requests compare its
multiset to the base revision via QUALITY_BASE. Prune only resolved keys. For a
like-for-like comparison, run `npm run quality -- --evidence PATH` on the clean base
and set QUALITY_EVIDENCE to that file on the candidate. This additionally compares
the native diagnostic column and message digest, so a changed type on unchanged
source is visible. Use matching dependencies and the same operating system.
Review relocations and improvements individually. Protect CI configuration, gate
scripts, locks and ignore lists in review. Test and release checks are independent.
