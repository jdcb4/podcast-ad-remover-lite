# Podcast Ad Remover Lite

This private project is independent of the original application. Work from dev. Keep main for approved releases. No approval from the original repository authorizes publication or deployment here. Verify the remote before pushing. Use only the Lite image namespace jdcb4/podcast-ad-remover-lite.

Read Documentation/PROJECT_INDEX.md and relevant linked guides, then inspect the current implementation. Preserve SQLite and media compatibility, existing provider choices and public feed identities. Never delete, reset or rewrite user data during development. Schema changes need migrations and backup and rollback instructions.

Use local tests and isolated temporary fixtures. Never use production data for candidate qualification. The retired standing development deployment must stay offline. A new persistent environment requires explicit approval. Follow homelab-ops for deployment planning. Ask before any production cutover, container stop or recreation, changes to mounts or networking, registry publication, release or promotion.

Run npm run verify before completing changes. For image or migration changes also run npm run verify:docker and python scripts/rehearse_lite.py. Update relevant documentation. Keep package and lock versions aligned. Update Documentation/CHANGELOG.md with version changes. Commit coherent verified changes. Never commit keys, session secrets, local databases, downloaded audio, transcripts or models.

Read QUALITY.md and Documentation/VERIFICATION.md before editing maintained Python, JavaScript or tests. Run npm run quality locally. Fix new findings and prune resolved entries with npm run quality:prune. Do not regenerate the baseline to accept a change. Review moved symbols, failure paths, accessibility and dependency boundaries. Keep standalone formatting changes separate. The quality gate also runs inside both verification commands.
