# Quality and maintainability

Applies to maintained TypeScript and Python code. Follow documented project decisions. Use the shared defaults when starting a project or carrying out an approved migration.

## Size and complexity

| Unit | Preferred | Maximum |
|---|---:|---:|
| Ordinary function or method | 60 code lines | 120 |
| React component with JSX | 100 | 200 |
| Individual test | 100 | 200 |
| Source file | 400 | 800 |
| Test file | 600 | 1,000 |
| Positional parameters | 4 | 6 |
| Nested control blocks | 3 | 4 |
| Cyclomatic complexity | 10 | 20 |

Use the preferred values as prompts to review design. Maximums block new violations where enforced. Exclude blank and comment-only lines. Count nested implementations toward their parent. Ignore generated output, dependency folders and builds. Agree specific exceptions for generated schemas, fixtures or unusually declarative data. Avoid blanket exclusions for domain code.

Split by responsibility. Separate parsing, validation, business decisions, persistence and presentation where they change independently. Extract functions with explicit inputs and meaningful results. Check behaviour before and after splitting. Avoid numbered steps, forwarding-only wrappers, arbitrary files, shared mutable context bags, dense one-liners and suppressions introduced to get below a threshold. Use parameter objects or keyword-only parameters when they clarify a real concept.

## What blocks completion

- Preserve strict types. Validate external data at entry points. Use typed values internally. Reject unjustified escape hatches, unsafe casts and unhandled promises or coroutines.
- Keep failure visible. Preserve error context, bound retries and avoid silent replacement data. Never log secrets. Review timeouts and resource ownership at I/O boundaries.
- Keep dependencies acyclic and respect each project's import boundaries. Domain code stays independent of UI and infrastructure. Keep shared contracts browser-safe. Keep test implementations out of production code.
- Give state and persistence a clear owner. Avoid reassigning arguments. Prefer immutable inputs. Document intentional in-place operations when they materially improve performance or reflect a library contract.
- Protect test quality. No focused tests, unexplained skips, weakened assertions, or unreviewed snapshot updates. An exception needs a reason and a condition for removal. For defects add a failing regression case first where feasible.
- Preserve accessible names, keyboard access, semantic controls and visible focus. Include interaction checks alongside automated accessibility lint.
- Review a new dependency against the platform, existing dependencies, maintenance and the cost of implementing it locally. Record meaningful decisions.

## Human and agent review

Warnings require judgement. Review unnecessary checks, deeply nested expressions, unsafe assumptions, expensive repeated copying, fragile test timing and duplicate implementations. Keep one owner for shared behaviour. Remove obsolete paths within the agreed scope. Avoid speculative compatibility layers and unrelated cleanup. Explain non-obvious constraints in comments.

A narrow suppression should identify the exact rule and explain why the normal check is inappropriate. Do not alter thresholds, ignore lists, fixtures or types to get a passing run. If a tool reports a false positive, isolate it and document the evidence. State what remains unverified.

## Migrating an established project

1. Record the existing check commands, tool versions, source roots, generated files, local changes and current failures. Run existing checks first.
2. Agree which behaviours matter. Keep checks for genuine project requirements. Discard inherited style rules that add little value.
3. Run candidate checks in isolation. Compare findings, test representative failures and inspect formatter differences. Keep formatting-only commits separate from behavioural edits.
4. For a dirty baseline, capture existing findings by rule, path and enclosing symbol with a source fingerprint for ambiguous cases. Review changes to renamed or moved code. Block new findings and growth of existing over-limit units. Remove resolved entries. Do not reject unrelated work for existing debt.
5. Until a project implements its baseline comparison, use a reviewed diff and the old required checks. The supplied configs alone enforce whole-project limits. A changed-file filter cannot distinguish old and new violations within one file.
6. Switch scripts, lockfile, local verification, editor and project instructions together. Remove superseded packages only after equivalent behaviour has been demonstrated or differences accepted. Keep the old setup recoverable in version control.

## Lite application

Use the [project verification guide](Documentation/VERIFICATION.md#quality-checks). Maintain browser logic as strict TypeScript under `frontend`. Use the existing Jinja templates and CommonJS test harnesses. Apply ordinary function limits to the TypeScript sources. Rebuild classic scripts with `npm run build:browser`. Verification recompiles browser assets and Tailwind CSS and compares the bytes. Review HTML, inline event attributes and keyboard navigation alongside the rendered DOM tests. The build tools are development dependencies only.

The application, tests, scripts and offline lab share the explicit Python annotation check, strict Pyright and Ruff rules. Keep setup failures visible, type the inputs used by fakes and check failure behaviour through public interfaces where possible. The CommonJS DOM harnesses use strict checkJs and type-aware Oxlint. See [test conventions](Documentation/VERIFICATION.md#test-conventions).

Keep low-level frame editing and transcript validation independent of HTTP handlers. HTTP handlers delegate SQL to repositories and persistence services. Avoid adding direct database access to domain policies. Retain compatibility paths while historical database and media tests require them. See [migration findings and exceptions](Documentation/QUALITY_MIGRATION.md).
