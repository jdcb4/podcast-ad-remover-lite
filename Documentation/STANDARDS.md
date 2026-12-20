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

## After the production migration

The same Windows environment and the original accepted ledger produced the following
results after pruning. Browser analysis now targets strict TypeScript source. A separate
build check compares all generated JavaScript with the tracked files.

| Scope | Remaining diagnostics | Entries removed |
|---|---:|---:|
| Production Python | 0 | 4,275 |
| Browser source | 0 | 1,466 |
| Tests | 3,523 | 1,136 |
| Scripts and lab | 130 | 14 |
| **Total** | **3,653** | **6,891** |

All 835 application functions have parameter and return annotations, excluding implicit
receivers. The 27 TypeScript entry points replace 18 browser scripts and nine blocks of
template logic. These counts describe the migration revision. They are not permanent
targets or a measure of test coverage.

## After the test suite migration

At revision `0c0120b` the test ledger held 3,523 diagnostics in 74 files. A single
missing annotation could generate several messages. We compared pytest collection
before and after the migration, preserving all 932 case identifiers and adding a
malformed dependency-audit regression. The stricter annotation check also covers
helpers, fixtures, methods and nested functions that did not appear in that ledger.

| Scope | Remaining diagnostics | Entries removed in this phase |
|---|---:|---:|
| Production Python and browser source | 0 | 0 |
| Tests and DOM harnesses | 0 | 3,523 |
| Scripts and lab | 19 | 111 |
| **Total** | **19** | **3,634** |

## After the tooling migration

The final 19 entries at `7401c43` were resolved. The release tool validates
Docker output and verifies the release locally (13 findings). The dry-run CLI
loads the application after resolving the project path (three). The offline audio
lab checks the frame header before writing its seek table (three). Four additional
CLI return annotations brought the entire maintained Python tree under the same rule.

**All four scopes now have zero recorded diagnostics.** The gate rejects a
nonempty ledger. This measures the configured checks. Some internal
SQLite settings, template contexts and third-party metadata still have dynamic fields.
The access flags, queued processing inputs and data used to edit audio are checked at
runtime. Keep narrowing the remaining mappings as their consumers change. Review inline
event attributes separately before tightening the UI content security policy.

## Reviewing changes

Run [full local verification](VERIFICATION.md) before merging. GitHub Actions is
disabled. For historical comparisons, set QUALITY_BASE to a trusted copy of the
earlier ledger. Never replace the ledger with an analyser dump. For a
like-for-like comparison, run `npm run quality -- --evidence PATH` on the clean base
and set QUALITY_EVIDENCE to that file on the candidate. This additionally compares
the native diagnostic column and message digest, so a changed type on unchanged
source is visible. Use matching dependencies and the same operating system.
Review relocations and improvements individually. Review verification scripts, locks and
ignore lists alongside the code changes.

## Implementation choices

- Keep Python, FastAPI, SQLite, Jinja, Tailwind and npm. The existing Pydantic dependency validates inbound requests, settings, stored records, queued work and provider output. The service deliberately accepts unknown SDK metadata while the fields used for editing are validated. The application rejects unknown request properties, malformed processing flags and unsupported snapshot versions.
- Browser code lives under `frontend`. The TypeScript compiler checks code without emission. The locked esbuild development dependency produces standalone scripts for the existing templates. Its in-memory build also checks the tracked assets. This keeps TypeScript imports and shared runtime parsers without adding a browser framework or a production Node process. Tests execute the compiled assets, including invalid refresh and recovery with a server-produced payload.
- Keep SQL in persistence services and repositories. Handlers obtain validated models or projections. A manual download owns one immediate transaction covering episode eligibility, retention state and the job. Claim validation precedes commit. A worker can only publish while its claim is current.
- A failed settings read stops the operation. A legacy out-of-range redirect limit is bounded to 0–50, with an explicit warning and the previous default for malformed legacy values. An existing but invalid transcription cache stops processing before another upload. Unversioned valid slices and historical Python-literal transcripts remain readable.
- Do not expose source URLs through generated feeds or report metadata. The public feed and media routes are separate from the versioned management API. See [security](../SECURITY.md) and [migration](Deployment.md).
